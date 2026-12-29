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
"""Author assignment and erasure, SPEC 8.0.0 draft: whole, resumable, and cut off at every step."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from astp.adapters.base_v8 import CodicilRow, Erasable, OlderCodicil, SegmentRow
from astp.adapters.memory_v8 import InMemoryRecordStoreV8, InMemoryVault
from astp.core import erasure_v2 as E
from astp.core.codicil_v1 import ChainedCodicil, ErasureTombstoneV2, compute_codicil_hash_v1, verify_codicil_chain
from astp.core.seal_v4 import compute_author_commitment_v1, compute_component_commitment_v1

T = datetime(2027, 1, 1, tzinfo=timezone.utc)
EP, JOB, JOB2 = UUID(int=1), UUID(int=500), UUID(int=501)
HOW = dict(erased_at=T, erasure_authority="GDPR-Art17", erasure_request_id="r-1", agent_id="writer", session_id="s-1")
OPEN = ("ACTIVE", None, None)
SEALED = ("SEALED", T, "5a" * 32)


def old(i, author, ephemeral=False):
    return SegmentRow(node_id=UUID(int=10 + i), episode_id=EP, schema_version="4.0.0", sequence_index=i, content_hash=f"{i + 1:02x}" * 32,
                      authored_by=author, ephemeral=ephemeral)


def world(state=OPEN, authors=("ann", "agent", "ann"), older_codicils=0):
    store, vault = InMemoryRecordStoreV8(), InMemoryVault()
    store.episodes[EP] = state
    store._segments[EP] = [old(i, a, ephemeral=i == 2) for i, a in enumerate(authors)]
    store._older[EP] = [OlderCodicil(codicil_id=UUID(int=300 + i), content_hash="0c" * 32, created_at=T, author="ann") for i in range(older_codicils)]
    return store, vault


def erase(store, vault, author="ann", by="officer", job=JOB):
    return E.erase_author(store, vault, job_id=job, episode_id=EP, author=author, erased_by=by, **HOW)


def write(store, vault, author):
    commitment, salt_id = E.author_commitment(store, vault, EP, author)
    n = len(store.segment_rows(EP))
    return store.add_segment(SegmentRow(node_id=uuid4(), episode_id=EP, schema_version="8.0.0", sequence_index=n, content_hash="ee" * 32,
                                        authored_by=author, author_commitment=commitment, author_salt_id=salt_id))


def leaves(store):
    return {s.node_id: E._leaf(s) for s in store.segment_rows(EP) if s.author_commitment}


# ── assignment ──────────────────────────────────────────────────────────────

def test_every_older_segment_is_assigned_once_under_one_salt_per_author():
    store, vault = world()
    E.assign_older_authors(store, vault, EP, agent_id="writer", session_id="s")
    a, g, e = store.segment_rows(EP)
    assert a.author_salt_id == e.author_salt_id != g.author_salt_id and None not in (a.author_salt_id, g.author_salt_id)
    assert a.author_commitment == compute_author_commitment_v1("ann", vault.get(f"salt/{a.author_salt_id}"))
    before = store.segment_rows(EP)
    E.assign_older_authors(store, vault, EP, agent_id="writer", session_id="s")
    assert store.segment_rows(EP) == before and len(vault.values) == 2
    assert E.author_commitment(store, vault, EP, "ann") == (a.author_commitment, a.author_salt_id)    # new Segments use the same salt
    (audit,) = store.audit
    assert audit["human_actor"] is None and "ann" not in str(audit)


def test_a_missing_author_fails_the_assignment_as_a_whole():
    store, vault = world(authors=("ann", None))
    with pytest.raises(E.NoStoredAuthor):
        E.assign_older_authors(store, vault, EP, agent_id="writer", session_id="s")
    assert all(s.author_commitment is None for s in store.segment_rows(EP)) and not vault.values


def test_a_sealed_episode_is_never_assigned():
    store, vault = world(SEALED)
    with pytest.raises(E.ErasureRefused):
        E.assign_older_authors(store, vault, EP, agent_id="writer", session_id="s")
    values = {s.node_id: ("aa" * 32, "bb" * 32) for s in store.segment_rows(EP)}
    assert store.assign_authors(EP, values, {}, {}) is False            # the store refuses it too, if the seal lands in between


def test_two_writers_drawing_a_salt_for_one_author_keep_one():
    store, vault = world()
    real = store.set_author_salt

    def raced(episode_id, author, salt_id):
        store.set_author_salt = real
        E.author_commitment(store, vault, episode_id, author)
        return real(episode_id, author, salt_id)
    store.set_author_salt = raced
    _, salt_id = E.author_commitment(store, vault, EP, "new")
    assert list(vault.values) == [f"salt/{salt_id}"]


def test_an_ephemeral_tombstone_witnesses_nothing():
    store, vault = world()
    erase(store, vault)
    store._segments[EP][-1] = store._segments[EP][-1].model_copy(update={"ephemeral": True})
    assert E.erasure_witness(store, EP, tombstone_id=JOB) == "fail"


def test_the_writer_that_loses_the_assignment_uses_the_winner_s_values():
    store, vault = world()
    real = store.assign_authors

    def beaten(*args):
        store.assign_authors = real
        E.assign_older_authors(store, vault, EP, agent_id="other", session_id="s")
        return real(*args)
    store.assign_authors = beaten
    E.assign_older_authors(store, vault, EP, agent_id="writer", session_id="s")
    assert {f"salt/{s.author_salt_id}" for s in store.segment_rows(EP)} == set(vault.values)               # the loser's salts are gone
    assert len(store.audit) == 1


# ── erasing an author ───────────────────────────────────────────────────────

def check_erased(store, vault, before, author="ann"):
    job = store.job(JOB)
    assert job.done and job.eraser is None
    t = job.tombstone
    for s in store.segment_rows(EP):
        if s.node_id in t.segment_ids:
            assert s.authored_by is None and s.author_erasure_state == "tombstoned"
        if s.node_id in before:
            assert E._leaf(s) == before[s.node_id]                                                    # nothing sealed moves
    assert t.target_hash is None or vault.get(f"salt/{t.target_hash}") is None
    assert E.erasure_witness(store, EP, tombstone_id=JOB) == "pass"
    assert E.unwitnessed_erasures(store.segment_rows(EP), [t]) == []
    assert all(e.status in ("COMPLETE", "NOT_PERFORMED") for e in store.ledger(EP))
    carriers = [s for s in store.segment_rows(EP) if s.node_type == "erasure_tombstone"] + [
        r for r in store.chain(EP) if r.codicil.content_kind == "erasure_tombstone"]
    assert len(carriers) == 1
    done = [e for e in store.ledger(EP) if e.subject_id == str(JOB) and e.status == "COMPLETE"]
    assert sorted(e.operation == "CONTENT_ERASE" for e in done) == [False, True]                      # the erasure, and its carrier
    assert not any(c.author == author for c in store.older_codicils(EP))
    return carriers[0]


@pytest.mark.parametrize("state,older", [(OPEN, 0), (("CLOSED", None, None), 0), (("CLOSED", None, None), 2), (SEALED, 0), (SEALED, 2)])
@pytest.mark.parametrize("by", ["officer", "ann"])
def test_an_author_is_erased_whole(state, older, by):
    store, vault = world(state, older_codicils=older)
    if state[1] is None:
        E.assign_older_authors(store, vault, EP, agent_id="writer", session_id="s")
    before = leaves(store)
    assert erase(store, vault, by=by) == E.DONE
    carrier = check_erased(store, vault, before)
    t = store.job(JOB).tombstone
    assert len(t.segment_ids) == 2 and (t.target_hash is None) == (state is SEALED)                   # no salt existed before 8.0.0
    assert t.erased_by_salt_id != t.target_hash
    if state is OPEN:
        assert not carrier.ephemeral and carrier.author_salt_id == t.erased_by_salt_id
    for i in range(older):
        assert E.erasure_witness(store, EP, older_codicil_id=UUID(int=300 + i)) == "pass"
    assert erase(store, vault, by=by) == E.DONE                                                       # a repeat changes nothing
    check_erased(store, vault, before)


class Crash(Exception):
    pass


CHANGES = {"add_segment", "set_author_salt", "assign_authors", "append_codicil", "start_job", "clear_target", "finish_job", "add_intent",
           "change_intent", "put", "destroy"}


class Cut:
    """Passes calls through and dies just before or just after the n-th change."""
    def __init__(self, target, counter):
        self._target, self._counter = target, counter

    def __getattr__(self, name):
        value = getattr(self._target, name)
        if name not in CHANGES:
            return value

        def call(*args):
            c = self._counter
            c["n"] += 1
            if c["n"] == c["at"] and not c["after"]:
                raise Crash
            result = value(*args)
            if c["n"] == c["at"]:
                raise Crash
            return result
        return call


@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize("by", ["officer", "ann"])
@pytest.mark.parametrize("state,older,then", [(OPEN, 0, None), (OPEN, 0, SEALED), (("CLOSED", None, None), 2, None), (SEALED, 2, None)])
def test_an_erasure_cut_off_at_any_step_is_finished_by_repeating_it(state, older, then, by, after):
    at = 0
    while True:
        at += 1
        store, vault = world(state, older_codicils=older)
        if state[1] is None:
            E.assign_older_authors(store, vault, EP, agent_id="writer", session_id="s")
        before = leaves(store)
        counter = dict(n=0, at=at, after=after)
        try:
            erase(Cut(store, counter), Cut(vault, counter), by=by)
        except Crash:
            pass
        else:
            assert at > 8                                          # every change was cut at once
            break
        if then is not None:                                       # the Episode moved on while the erasure was down
            store.episodes[EP] = then
        assert erase(store, vault, by=by) == E.DONE
        check_erased(store, vault, before)


def test_an_erasure_starts_while_the_episode_is_sealing_and_its_tombstone_waits():
    for status in ("CLOSING_PENDING_SEAL", "CRYSTALLIZATION_PENDING", "SEALING"):
        store, vault = world((status, None, None))
        assert erase(store, vault) == E.PENDING
        assert [s.authored_by for s in store.segment_rows(EP)] == [None, "agent", None] and not store.job(JOB).done
        assert not store.chain(EP) and len(store.segment_rows(EP)) == 3
        store.episodes[EP] = SEALED
        assert erase(store, vault) == E.DONE


def test_a_seal_that_starts_mid_erasure_leaves_only_the_tombstone_pending():
    store, vault = world()
    real = store.clear_target

    def then_seal(job):
        real(job)
        store.episodes[EP] = ("SEALING", None, None)
    store.clear_target = then_seal
    assert erase(store, vault) == E.PENDING
    assert not store.job(JOB).done and E.erasure_witness(store, EP, tombstone_id=JOB) == "fail"
    assert E.unwitnessed_erasures(store.segment_rows(EP), []) and [e.status for e in store.ledger(EP)] == ["PENDING"]  # explained by its open intent
    store.clear_target = real
    store.episodes[EP] = SEALED
    assert erase(store, vault) == E.DONE
    assert store.chain(EP)[-1].codicil.episode_root_hash == SEALED[2]


def test_an_erased_author_who_writes_again_is_another_author():
    store, vault = world()
    E.assign_older_authors(store, vault, EP, agent_id="writer", session_id="s")
    gone = store.segment_rows(EP)[0].author_salt_id
    held = E.author_commitment(store, vault, EP, "ann")
    erase(store, vault)
    late = SegmentRow(node_id=uuid4(), episode_id=EP, schema_version="8.0.0", sequence_index=4, content_hash="ee" * 32, authored_by="ann",
                      author_commitment=held[0], author_salt_id=held[1])
    assert store.add_segment(late) is False                         # a writer still holding the old salt is refused
    assert write(store, vault, "ann")
    assert store.segment_rows(EP)[-1].author_salt_id not in (gone, None)
    assert store.segment_rows(EP)[-1].authored_by == "ann"


def test_an_author_who_writes_during_the_preparation_is_not_half_erased():
    store, vault = world()
    real = store.start_job

    def raced(*args):
        store.start_job = real
        assert write(store, vault, "ann")
        return real(*args)
    store.start_job = raced
    with pytest.raises(E.ErasureRefused):
        erase(store, vault)
    assert store.job(JOB) is None
    assert erase(store, vault) == E.DONE and len(store.job(JOB).tombstone.segment_ids) == 3


def test_nothing_to_erase_is_refused():
    store, vault = world()
    with pytest.raises(E.ErasureRefused):
        erase(store, vault, author="nobody")


def test_a_codicil_author_is_erased_too_and_the_chain_still_verifies():
    store, vault = world(SEALED)
    assert erase(store, vault, author="agent", by="ann") == E.DONE    # ann now has a codicil under a salt
    assert erase(store, vault, author="ann", by="officer", job=JOB2) == E.DONE
    first, second = store.chain(EP)
    assert first.author is None and first.author_erasure_state == "tombstoned" and second.author == "officer"
    t = store.job(JOB2).tombstone
    assert t.target_hash == first.codicil.author_salt_id and len(t.segment_ids) == 2      # with the Segments that never had a salt
    assert verify_codicil_chain([first.codicil, second.codicil], EP).ok


def test_a_moved_chain_head_is_not_performed_and_then_retried():
    store, vault = world(SEALED)
    real, other = store.append_codicil, UUID(int=777)

    def raced(row):
        store.append_codicil = real
        c = E._codicil(store.job(JOB), other, 1, None, SEALED[2], "text", "77" * 32, dict(author_commitment="88" * 32, author_salt_id="99" * 32), T)
        assert real(CodicilRow(codicil=c))
        return real(row)
    store.append_codicil = raced
    assert erase(store, vault) == E.PENDING
    assert erase(store, vault) == E.DONE
    assert [r.codicil.codicil_id for r in store.chain(EP)] == [other, JOB]
    assert [(e.operation, e.status) for e in store.ledger(EP)] == [
        ("CONTENT_ERASE", "COMPLETE"), ("CODICIL_APPEND", "NOT_PERFORMED"), ("CODICIL_APPEND", "COMPLETE")]


def test_the_intent_is_declared_before_anything_is_destroyed():
    store, vault = world()
    real = vault.destroy

    def checked(ref):
        assert [(e.operation, e.status) for e in store.ledger(EP)] == [("CONTENT_ERASE", "PENDING")]
        assert [s.authored_by for s in store.segment_rows(EP)] == [None, "agent", None]                   # and nothing listed is still served
        real(ref)
    vault.destroy = checked
    assert erase(store, vault) == E.DONE


def test_a_vault_that_cannot_be_reached_is_not_an_erasure():
    store, vault = world()
    real = vault.destroy

    def unreachable(ref):
        raise ConnectionError
    vault.destroy = unreachable
    with pytest.raises(ConnectionError):
        erase(store, vault)
    assert not store.job(JOB).done and E.erasure_witness(store, EP, tombstone_id=JOB) == "fail"
    vault.destroy = real
    assert erase(store, vault) == E.DONE


def test_a_segment_refused_by_an_erasure_leaves_no_content_behind():
    store, vault = world()
    E.assign_older_authors(store, vault, EP, agent_id="writer", session_id="s")
    commitment, salt_id = E.author_commitment(store, vault, EP, "ann")
    row = SegmentRow(node_id=uuid4(), episode_id=EP, schema_version="8.0.0", sequence_index=7, content_hash="ee" * 32, authored_by="ann",
                     author_commitment=commitment, author_salt_id=salt_id)
    vault.put("text", b"in flight")
    assert E.commit_segment(store, vault, row, ["text"]) is False and vault.get("text") is not None   # only out of order: kept for a retry
    assert erase(store, vault) == E.DONE
    row = row.model_copy(update={"sequence_index": 4})
    assert E.commit_segment(store, vault, row, ["text"]) is False and vault.get("text") is None
    vault.put("other", b"x")
    commitment, salt_id = E.author_commitment(store, vault, EP, "agent")
    good = row.model_copy(update={"authored_by": "agent", "author_commitment": commitment, "author_salt_id": salt_id})
    assert E.commit_segment(store, vault, good, ["other"]) is True and vault.get("other") is not None


def test_a_repeat_after_the_seal_finds_the_segment_carrier():
    store, vault = world()
    real = store.finish_job

    def die(job_id):
        raise ConnectionError
    store.finish_job = die
    with pytest.raises(ConnectionError):
        erase(store, vault)
    store.finish_job = real
    store.episodes[EP] = SEALED
    assert erase(store, vault) == E.DONE
    assert store.chain(EP) == [] and [s.node_type for s in store.segment_rows(EP)].count("erasure_tombstone") == 1


def codicil(store, vault, author, held=None):
    commitment, salt_id = held or E.author_commitment(store, vault, EP, author)
    rows = store.chain(EP)
    c = ChainedCodicil(codicil_id=uuid4(), episode_id=EP, codicil_sequence=len(rows) + 1, prior_codicil_hash=rows[-1].codicil.codicil_hash if rows else None,
                       content_kind="text", record_hash="77" * 32, author_commitment=commitment, author_salt_id=salt_id, created_at=T)
    return store.append_codicil(CodicilRow(codicil=c.model_copy(update={"codicil_hash": compute_codicil_hash_v1(c)}), author=author))


def test_a_codicil_cannot_be_written_under_a_retired_salt():
    store, vault = world(SEALED)
    held = E.author_commitment(store, vault, EP, "ann")
    assert erase(store, vault) == E.DONE
    assert codicil(store, vault, "ann", held) is False and codicil(store, vault, "ann") is True


@pytest.mark.parametrize("by", ["officer", "ann"])
def test_a_codicil_written_during_the_preparation_does_not_escape(by):
    store, vault = world(SEALED)                                      # ann has no salt here yet, so the tombstone would name none
    real = store.start_job

    def raced(*args):
        store.start_job = real
        assert codicil(store, vault, "ann")
        return real(*args)
    store.start_job = raced
    with pytest.raises(E.ErasureRefused):
        erase(store, vault, by=by)
    assert erase(store, vault, by=by) == E.DONE
    assert store.chain(EP)[0].author is None and store.job(JOB).tombstone.target_hash is not None


def test_an_erasure_does_not_claim_more_than_it_did():
    store, vault = world(SEALED)
    erase(store, vault)
    assert [E.author_erasure_reach(s) for s in store.segment_rows(EP)] == ["name removed, hash still open to guessing", "not erased"] + [
        "name removed, hash still open to guessing"]
    old_form = store.segment_rows(EP)[0].model_copy(update={"content_hash_form": "segment/2"})
    assert E.author_erasure_reach(old_form) == "name removed, hash still open to guessing"            # no salt ever protected it
    s = store.segment_rows(EP)[0].model_copy(update={"author_salt_id": "aa" * 32, "author_commitment": "bb" * 32})
    assert E.author_erasure_reach(s) == "name removed, hash still open to guessing"
    assert E.author_erasure_reach(s.model_copy(update={"content_hash_form": "segment/2"})) == "erased"


# ── other content ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", ["context_entry", "component", "segment_content", "gate_text"])
@pytest.mark.parametrize("state", [OPEN, SEALED])
def test_other_content_uses_the_same_operation(kind, state):
    store, vault = world(state)
    target = compute_component_commitment_v1("x/y", b"text")
    vault.put("s", b"salt"), vault.put("c", b"content")
    store._erasable[(kind, target)] = Erasable(kind=kind, target_hash=target, refs=("s", "c"),
                                              entry_id=UUID(int=60) if kind in ("context_entry", "gate_text") else None,
                                              segment_ids=(UUID(int=10),) if kind == "segment_content" else ())
    call = lambda job: E.erase_content(store, vault, job_id=job, episode_id=EP, kind=kind, target_hash=target, erased_by="officer", **HOW)
    assert call(JOB) == E.DONE == call(JOB)
    assert not {"s", "c"} & set(vault.values) and store.erasable(kind, target).state == "tombstoned"
    assert E.erasure_witness(store, EP, tombstone_id=JOB) == "pass"
    with pytest.raises(E.ErasureRefused):
        call(JOB2)


def test_salts_are_destroyed_before_the_text():
    store, vault = world(SEALED)
    order, target = [], "ab" * 32
    store._erasable[("gate_text", target)] = Erasable(kind="gate_text", target_hash=target, entry_id=UUID(int=60), refs=("salt", "text"))
    vault.destroy = order.append
    E.erase_content(store, vault, job_id=JOB, episode_id=EP, kind="gate_text", target_hash=target, erased_by="officer", **HOW)
    assert order == ["salt", "text"]


# ── CM-006 ──────────────────────────────────────────────────────────────────

def test_cm_006():
    store, vault = world(SEALED, older_codicils=2)
    known = UUID(int=300)
    assert E.erasure_witness(store, EP, older_codicil_id=known) == "unchained, before 8.0.0"
    erase(store, vault)
    assert E.erasure_witness(store, EP, older_codicil_id=known) == "pass"
    late = OlderCodicil(codicil_id=UUID(int=399), content_hash="0d" * 32, created_at=T - timedelta(1))
    store._older[EP].append(late)
    assert E.erasure_witness(store, EP, older_codicil_id=late.codicil_id) == "fail"                   # a chain exists and does not list it
    store._older[EP][0] = store._older[EP][0].model_copy(update={"content_hash": "0e" * 32})
    assert E.erasure_witness(store, EP, older_codicil_id=known) == "fail"
    assert E.erasure_witness(store, EP, tombstone_id=JOB) == "pass"
    row = store._chains[EP][1]
    store._chains[EP][1] = row.model_copy(update={"record": {**row.record, "erasure_authority": "another"}})
    assert E.erasure_witness(store, EP, tombstone_id=JOB) == "fail"
    store._chains[EP][1] = row
    assert E.erasure_witness(store, EP, tombstone_id=JOB) == "pass"
    store._chains[EP].pop(0)                                          # intact itself, in a chain that no longer verifies
    assert E.erasure_witness(store, EP, tombstone_id=JOB) == "fail"
    assert ErasureTombstoneV2(**row.record).tombstone_id == JOB


# ── Episodes that seal under an earlier version, and gates not concluded ────

@pytest.mark.parametrize("version", [3, 1])
def test_an_open_episode_on_an_earlier_version_is_erased_and_witnessed_at_close(version):
    store, vault = world(authors=("ann", None if version == 3 else "agent"))
    if version == 1:
        store.uncommittable[EP] = ["node-1"]
    assert erase(store, vault) == E.PENDING                              # the tombstone waits; the erasure does not
    assert [s.authored_by for s in store.segment_rows(EP)][0] is None and store.seal_version(EP).version == version
    assert not any(s.node_type == "erasure_tombstone" for s in store.segment_rows(EP))
    store.episodes[EP] = ("CLOSED", None, None)
    assert erase(store, vault) == E.DONE
    (row,) = store.chain(EP)
    assert row.record["target_hash"] is None and E.erasure_witness(store, EP, tombstone_id=JOB) == "pass"


def test_a_gate_that_is_still_open_is_erased_once_it_concludes():
    store, vault = world()
    vault.put("text", b"why")
    gate = Erasable(kind="gate_text", target_hash="77" * 32, entry_id=UUID(int=60), refs=("text",), pending=True)
    store._erasable[("gate_text", "77" * 32)] = gate
    ask = lambda: E.erase_content(store, vault, job_id=JOB, episode_id=EP, kind="gate_text", target_hash="77" * 32, erased_by="officer", **HOW)
    assert ask() == E.PENDING and vault.get("text") == b"why" and store.job(JOB) is None
    store._erasable[("gate_text", "77" * 32)] = gate.model_copy(update={"pending": False})
    assert ask() == E.DONE and vault.get("text") is None


def test_marks_salts_and_tombstones_that_disagree():
    store, vault = world()
    E.assign_older_authors(store, vault, EP, agent_id="writer", session_id="s")
    rows = store.segment_rows(EP)
    salts = {s.author_salt_id for s in rows if s.author_salt_id}
    ask = lambda segments, tombstones=(), left=salts, **kw: set(E.erasure_mismatches(segments, tombstones, existing_salts=left, **kw).values())
    marked = [rows[0].model_copy(update={"author_erasure_state": "tombstoned"})]
    names = [SimpleNamespace(target_kind="author", segment_ids=[rows[0].node_id])]
    assert ask(rows) == set() and ask(marked) == {"unwitnessed erasure"}
    assert ask(marked, names) == {"incomplete erasure"} and ask(marked, names, ()) == set()
    assert ask(rows[:1], left=()) == {"unexplained"} and ask(rows[:1], left=(), in_progress=True) == {"erasure in progress"}
