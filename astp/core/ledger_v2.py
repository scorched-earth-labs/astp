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
"""SPEC 8.0.0 write intent ledger rules (DRAFT, not ratified).

SPEC §12.5 to §12.9. The entry schema and the decisions
made from it: what is a recovery candidate, who may claim one, how a recovery
ends, and what a verifier may conclude. No I/O; ``astp.core.wil`` is unchanged.
"""

from datetime import datetime, timedelta
from typing import Iterable, List, Optional
from uuid import UUID

from pydantic import BaseModel, model_validator

STATUSES = frozenset({"PENDING", "REPLAYING", "COMPLETE", "FAILED", "NOT_PERFORMED"})
FINAL = frozenset({"COMPLETE", "NOT_PERFORMED"})


class LedgerEntry(BaseModel):
    schema_version: str = "8.0.0"
    intent_id: UUID
    operation: str
    episode_id: UUID
    subject_id: Optional[str] = None
    stores_involved: List[str]
    last_completed_store: Optional[str] = None
    pre_state_hash: Optional[str] = None
    post_state_hash: Optional[str] = None
    status: str = "PENDING"
    initiated_at: datetime
    completed_at: Optional[datetime] = None
    concluded_at: Optional[datetime] = None
    recovery_started_at: Optional[datetime] = None
    reason: Optional[str] = None
    unresolved: bool = False                    # FAILED, and no recovery will try again
    group_id: Optional[str] = None              # shared by the entries of one operation that writes several records
    group_size: Optional[int] = None            # how many there are

    @model_validator(mode="after")
    def _consistent(self):
        if self.status not in STATUSES:
            raise ValueError(f"unknown status {self.status!r}")
        if (self.completed_at is not None) != (self.status == "COMPLETE"):
            raise ValueError("completed_at is set with COMPLETE and with nothing else")
        if (self.concluded_at is not None) != (self.status in FINAL):
            raise ValueError("concluded_at is set with COMPLETE and NOT_PERFORMED only")
        if self.status in ("FAILED", "NOT_PERFORMED") and not self.reason:
            raise ValueError(f"{self.status} needs a reason code")
        if self.unresolved and self.status != "FAILED":
            raise ValueError("only a FAILED entry is unresolved")
        if self.status == "REPLAYING" and self.recovery_started_at is None:
            raise ValueError("REPLAYING needs recovery_started_at")
        if (self.group_id is None) != (self.group_size is None) or (self.group_size is not None and self.group_size < 1):
            raise ValueError("group_id and group_size are set together")
        return self


class LedgerGap(BaseModel):
    """A period in which entries may have been lost or not written. Open while
    ``ended_at`` is NULL."""
    gap_id: UUID
    started_at: datetime
    ended_at: Optional[datetime] = None
    cause: str

    def covers(self, at: datetime) -> bool:
        return self.started_at <= at and (self.ended_at is None or at <= self.ended_at)


def is_recovery_candidate(entry: LedgerEntry, *, tier: int, now: datetime, window: timedelta) -> bool:
    if tier != 1 or entry.concluded_at is not None or entry.unresolved:
        return False
    since = entry.recovery_started_at if entry.status == "REPLAYING" else entry.initiated_at
    return now - since > window


def is_older_recovery_candidate(*, completed_at: Optional[datetime], initiated_at: datetime, tier: int, now: datetime, window: timedelta,
                                unresolved: bool = False) -> bool:
    """For an entry with no ``schema_version`` (SPEC §12.9). It has no
    ``concluded_at``, so a completed one would look open under the 8.0.0 test.
    It is concluded in one change and never passes through ``REPLAYING``."""
    return tier == 1 and completed_at is None and not unresolved and now - initiated_at > window


def may_change_status(stored: LedgerEntry, *, read_status: str, read_recovery_started_at: Optional[datetime]) -> bool:
    """The condition of every status change, as a compare-and-set. Status alone
    is not enough: two recoveries can both have read a stalled REPLAYING entry,
    and a superseded one must not overwrite the newer one's conclusion."""
    return stored.concluded_at is None and stored.status == read_status and stored.recovery_started_at == read_recovery_started_at


def may_write_store(*, attempt_started_at: datetime, now: datetime, window: timedelta, request_timeout: timedelta,
                    clock_difference: timedelta) -> bool:
    """Whether a write sent now is sure to have been applied or refused before
    another recovery may take over. A writer counts from ``initiated_at``, a
    recovery from its own ``recovery_started_at``. ``request_timeout`` bounds when
    the store can still apply the write, not only how long the client waits."""
    return now - attempt_started_at <= window - request_timeout - clock_difference


def coordinator_loss_gap_start(*, last_scan_started_at: datetime, window: timedelta, clock_difference: timedelta = timedelta(0)) -> datetime:
    """The latest ``started_at`` a coordinator-loss gap may have. The last scan
    left behind every entry still inside its window, by a clock that may differ."""
    return last_scan_started_at - window - clock_difference


def recovery_action(*, declared_hash: Optional[str], found_hash: Optional[str], reproduced_hash: Optional[str] = None,
                    checks_pass: bool = True, operation: Optional[str] = None, made_by_another_intent: bool = False,
                    subject_erased: bool = False, erasure_fields_stored: bool = False) -> str:
    """What a recovery does, from what the structural store holds. ``found_hash``
    is NULL when the record is absent. Not for operations whose declared hash is
    NULL: the implementation documents its own test for those.

    ``made_by_another_intent``: for a seal, the Episode stores the ``intent_id`` of
    another entry. ``subject_erased``: what the record is about was erased since,
    so the remaining stores will not be written.

    A ``CONTENT_ERASE`` with its tombstone's fields stored is resumed from them
    (SPEC §4.9.2). If its carrier must still wait, the entry goes back to
    ``PENDING``. It is never ``not_performed``."""
    if declared_hash is None:
        raise ValueError("no declared hash: use the operation's documented test")
    if found_hash is not None:
        if found_hash != declared_hash:
            return "failed_unresolved"
        if made_by_another_intent:
            return "not_performed"
        return "failed_unresolved" if subject_erased and operation != "CONTENT_ERASE" else "finish_remaining_stores"
    if operation == "CONTENT_ERASE":
        return "resume_erasure" if erasure_fields_stored else "failed_unresolved"
    if reproduced_hash != declared_hash or not checks_pass:
        return "not_performed"
    return "write_then_complete"


def status_shows(status: str) -> str:
    """A reader that meets an unknown status treats the outcome as unknown."""
    return {"COMPLETE": "happened", "NOT_PERFORMED": "attempted_did_not_happen"}.get(status, "attempted_outcome_unknown")


def verifier_conclusion(entry: Optional[LedgerEntry], *, at: datetime, gaps: Iterable[LedgerGap] = ()) -> str:
    """What one attempt's entry, or its absence, shows about a conforming writer."""
    if entry is None:
        return "unknown" if any(g.covers(at) for g in gaps) else "did_not_happen"
    return status_shows(entry.status)


# ── operations whose record has no protocol hash ────────────────────────────
# Each test answers True (it landed), False (it did not) or None (not known).

STATUS_PRODUCED = {"EPISODE_CLOSE": frozenset({"CLOSED", "CLOSING_PENDING_SEAL", "CRYSTALLIZATION_PENDING", "SEALING", "SEALED", "ARCHIVED"}),
                   "EPISODE_ARCHIVE": frozenset({"ARCHIVED"})}


def episode_status_landed(operation: str, status: Optional[str], *, intent_id: Optional[UUID] = None,
                          recorded_intent: Optional[UUID] = None) -> Optional[bool]:
    """The Episode always exists, so finding it shows nothing. Its status does,
    and the ``intent_id`` stored with the change says which attempt made it."""
    if status is None:
        return None
    return status in STATUS_PRODUCED[operation] and recorded_intent in (None, intent_id)


def missing_from_group(entries: Iterable[LedgerEntry], group_id: str) -> Optional[int]:
    """How many records of one operation never landed. None if no entry is in the group."""
    group = [e for e in entries if e.group_id == group_id]
    return max(e.group_size for e in group) - len({e.subject_id for e in group if e.status == "COMPLETE"}) if group else None


def consultation_landed(*, node_found: bool, exchanges_expected: int, exchanges_found: int, participation_found: bool) -> Optional[bool]:
    """All of it, none of it, or a part, which is not known to be either."""
    if node_found and participation_found and exchanges_found == exchanges_expected:
        return True
    return None if node_found or participation_found or exchanges_found else False


def recovery_action_without_hash(landed: Optional[bool], *, can_append_missing: bool = False) -> str:
    """``can_append_missing`` is for a consultation whose node is there: the pass
    that found the gap may append exactly the missing records. Otherwise the
    entry is marked unresolved, and no later pass takes it up."""
    if landed is None:
        return "append_missing_then_complete" if can_append_missing else "failed_unresolved"
    return "finish_remaining_stores" if landed else "not_performed"
