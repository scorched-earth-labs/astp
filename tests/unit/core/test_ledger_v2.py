# Copyright 2026 Scorched Earth Labs, LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""SPEC 8.0.0 ledger rules (§12.5 to §12.9)."""

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

from astp.core.ledger_v2 import (is_older_recovery_candidate, consultation_landed, episode_status_landed, recovery_action_without_hash,
                                 LedgerEntry, LedgerGap, coordinator_loss_gap_start, is_recovery_candidate, may_change_status,
                                 may_write_store, recovery_action, status_shows, verifier_conclusion)

T = datetime(2027, 1, 1, tzinfo=timezone.utc)
WINDOW = timedelta(hours=1)
MARGIN = dict(request_timeout=timedelta(minutes=8), clock_difference=timedelta(minutes=2))
A, B = "aa" * 32, "bb" * 32


def entry(status="PENDING", **kw):
    base = dict(intent_id=UUID(int=1), operation="SEGMENT_COMMIT", episode_id=UUID(int=2), subject_id="s",
                stores_involved=["authoritative_structural"], status=status, initiated_at=T)
    if status in ("COMPLETE", "NOT_PERFORMED"):
        base["concluded_at"] = T
    if status == "COMPLETE":
        base["completed_at"] = T
    if status in ("FAILED", "NOT_PERFORMED"):
        base["reason"] = "head_race"
    if status == "REPLAYING":
        base["recovery_started_at"] = T
    return LedgerEntry(**{**base, **kw})


@pytest.mark.parametrize("status,kw", [
    ("DONE", {}), ("PENDING", {"completed_at": T}), ("COMPLETE", {"completed_at": None}), ("NOT_PERFORMED", {"completed_at": T}),
    ("NOT_PERFORMED", {"reason": None}), ("FAILED", {"reason": None}), ("FAILED", {"concluded_at": T}),
    ("REPLAYING", {"recovery_started_at": None}),
])
def test_inconsistent_entries_are_refused(status, kw):
    with pytest.raises(ValueError):
        entry(status, **kw)


def candidate(e, hours, tier=1):
    return is_recovery_candidate(e, tier=tier, now=T + timedelta(hours=hours), window=WINDOW)


def test_recovery_candidates():
    assert not candidate(entry(), 0.5) and candidate(entry(), 2)
    assert not candidate(entry(), 2, tier=2)
    assert not candidate(entry("COMPLETE"), 2)
    assert not candidate(entry("NOT_PERFORMED"), 2)      # completed_at is NULL here: selecting on it would replay this
    assert candidate(entry("FAILED"), 2)
    assert not candidate(entry("FAILED", reason="hash_mismatch", unresolved=True), 2)
    with pytest.raises(ValueError):
        entry(unresolved=True)


def test_a_running_recovery_is_not_a_candidate_until_it_stalls():
    e = entry("REPLAYING", recovery_started_at=T + timedelta(hours=5))
    assert not candidate(e, 5.5) and candidate(e, 7)


def test_two_recoveries_cannot_both_claim_a_stalled_entry():
    stalled = entry("REPLAYING")
    read = dict(read_status=stalled.status, read_recovery_started_at=stalled.recovery_started_at)
    assert may_change_status(stalled, **read)
    claimed = entry("REPLAYING", recovery_started_at=T + timedelta(hours=2))
    assert not may_change_status(claimed, **read)


def test_recovery_actions():
    assert recovery_action(declared_hash=A, found_hash=A) == "finish_remaining_stores"
    assert recovery_action(declared_hash=A, found_hash=B) == "failed_unresolved"
    assert recovery_action(declared_hash=A, found_hash=None, reproduced_hash=A) == "write_then_complete"
    assert recovery_action(declared_hash=A, found_hash=None, reproduced_hash=B) == "not_performed"
    assert recovery_action(declared_hash=A, found_hash=None) == "not_performed"
    assert recovery_action(declared_hash=A, found_hash=None, reproduced_hash=A, checks_pass=False) == "not_performed"
    with pytest.raises(ValueError):
        recovery_action(declared_hash=None, found_hash=None)


def test_verifier_conclusions():
    at = lambda e, gaps=(): verifier_conclusion(e, at=T, gaps=gaps)
    assert at(entry("COMPLETE")) == "happened"
    assert at(entry("NOT_PERFORMED")) == "attempted_did_not_happen"
    assert {at(entry(s)) for s in ("PENDING", "FAILED", "REPLAYING")} == {"attempted_outcome_unknown"}
    assert at(None) == "did_not_happen"
    hour = timedelta(hours=1)
    gap = lambda a, b: LedgerGap(gap_id=UUID(int=3), started_at=a, ended_at=b, cause="coordinator_loss")
    assert at(None, [gap(T - hour, T + hour)]) == at(None, [gap(T - hour, None)]) == "unknown"
    assert at(None, [gap(T + hour, None)]) == at(None, [gap(T - 2 * hour, T - hour)]) == "did_not_happen"


def test_a_superseded_recovery_cannot_conclude():
    first = dict(read_status="REPLAYING", read_recovery_started_at=T)
    newer = entry("REPLAYING", recovery_started_at=T + timedelta(hours=2))
    assert not may_change_status(newer, **first)
    concluded = entry("NOT_PERFORMED", recovery_started_at=T)
    assert not may_change_status(concluded, **first)
    assert not may_change_status(concluded, read_status="NOT_PERFORMED", read_recovery_started_at=T)      # final


def test_a_late_writer_may_not_write_once_a_recovery_may_start():
    for minutes in (0, 50, 51, 59, 60, 61, 600):
        now = T + timedelta(minutes=minutes)
        sent = may_write_store(attempt_started_at=T, now=now, window=WINDOW, **MARGIN)
        assert sent == (minutes in (0, 50))
        applied_by = now + MARGIN["request_timeout"] + MARGIN["clock_difference"]
        assert not (sent and is_recovery_candidate(entry(), tier=1, now=applied_by, window=WINDOW))


def test_an_entry_the_last_scan_left_behind_is_inside_the_gap():
    scan = T + timedelta(minutes=30)                      # the entry, declared at T, is still inside its window
    assert not is_recovery_candidate(entry(), tier=1, now=scan, window=WINDOW)
    start = coordinator_loss_gap_start(last_scan_started_at=scan, window=WINDOW)
    gap = LedgerGap(gap_id=UUID(int=3), started_at=start, cause="coordinator_loss")
    assert verifier_conclusion(None, at=T, gaps=[gap]) == "unknown"


def test_an_unknown_status_shows_an_unknown_outcome():
    assert status_shows("SOMETHING_NEW") == "attempted_outcome_unknown"


@pytest.mark.parametrize("operation,status,action", [
    ("EPISODE_CLOSE", "ACTIVE", "not_performed"), ("EPISODE_CLOSE", "CLOSING", "not_performed"), ("EPISODE_CLOSE", "CLOSED", "finish_remaining_stores"),
    ("EPISODE_CLOSE", "SEALED", "finish_remaining_stores"), ("EPISODE_ARCHIVE", "SEALED", "not_performed"),
    ("EPISODE_ARCHIVE", "ARCHIVED", "finish_remaining_stores"), ("EPISODE_CLOSE", None, "failed_unresolved")])
def test_an_episode_that_exists_does_not_show_that_its_status_changed(operation, status, action):
    assert recovery_action_without_hash(episode_status_landed(operation, status)) == action


@pytest.mark.parametrize("node,found,participation,action", [
    (True, 3, True, "finish_remaining_stores"), (False, 0, False, "not_performed"), (True, 0, False, "append_missing_then_complete"),
    (True, 2, True, "append_missing_then_complete"), (True, 3, False, "append_missing_then_complete"), (False, 1, False, "failed_unresolved")])
def test_a_partial_consultation_is_neither_done_nor_absent(node, found, participation, action):
    landed = consultation_landed(node_found=node, exchanges_expected=3, exchanges_found=found, participation_found=participation)
    assert recovery_action_without_hash(landed, can_append_missing=node) == action


def test_a_tier_2_operation_is_never_recovered():
    assert not is_recovery_candidate(entry(), tier=2, now=T + 9 * WINDOW, window=WINDOW)


def test_the_stored_intent_says_which_attempt_closed_the_episode():
    mine, other = UUID(int=1), UUID(int=9)
    assert episode_status_landed("EPISODE_CLOSE", "CLOSED", intent_id=mine, recorded_intent=mine)
    assert episode_status_landed("EPISODE_CLOSE", "CLOSED", intent_id=mine, recorded_intent=other) is False


def test_a_group_is_named_and_counted_together():
    assert entry(group_id="f", group_size=3).group_size == 3
    for bad in ({"group_id": "f"}, {"group_size": 2}, {"group_id": "f", "group_size": 0}):
        with pytest.raises(ValueError):
            entry(**bad)


def test_two_stalled_seals_of_one_episode_do_not_both_conclude():
    same = dict(declared_hash=A, found_hash=A)                       # both computed the same root
    assert recovery_action(**same) == "finish_remaining_stores"
    assert recovery_action(**same, made_by_another_intent=True) == "not_performed"


def test_erased_in_the_meantime():
    assert recovery_action(declared_hash=A, found_hash=A, subject_erased=True) == "failed_unresolved"
    assert recovery_action(declared_hash=A, found_hash=None, operation="CONTENT_ERASE") == "failed_unresolved"      # never "did not happen"


def test_an_interrupted_erasure_is_resumed():
    erase = dict(declared_hash=A, operation="CONTENT_ERASE", erasure_fields_stored=True)
    # its tombstone can be reproduced and its carrier refused by G-1: that is not "did not happen"
    for more in ({}, dict(reproduced_hash=A), dict(reproduced_hash=A, checks_pass=False)):
        assert recovery_action(**erase, found_hash=None, **more) == "resume_erasure"
    assert recovery_action(**erase, found_hash=A, subject_erased=True) == "finish_remaining_stores"
    # it waits for its carrier: back to PENDING, and found again by a later scan
    waiting = entry("PENDING", recovery_started_at=T)
    assert candidate(waiting, 2) and verifier_conclusion(waiting, at=T) == "attempted_outcome_unknown"


def test_an_entry_from_before_8_0_0_has_its_own_test():
    ask = lambda done, hours=2, **kw: is_older_recovery_candidate(completed_at=done, initiated_at=T, tier=1, now=T + timedelta(hours=hours),
                                                                  window=WINDOW, **kw)
    assert ask(None) and not ask(T) and not ask(None, 0.5) and not ask(None, unresolved=True)


def test_a_gap_allows_for_two_clocks():
    start = coordinator_loss_gap_start(last_scan_started_at=T, window=WINDOW, clock_difference=timedelta(minutes=2))
    assert start == T - timedelta(minutes=62)
