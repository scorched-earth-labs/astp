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
"""Storage contract for author commitments and erasure (SPEC 8.0.0 DRAFT, not ratified).

Kept apart from ``StructuralStore``, so an adapter on an earlier version keeps
working. One that implements both is on 8.0.0 (:func:`as_record_store`). Two roles: :class:`RecordStoreV8` is the authoritative structural
store, and :class:`Vault` holds content and salts. Each store method is atomic,
and each is safe to repeat. ``astp.adapters.memory_v8`` holds the reference
implementations.
"""

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from astp.core.codicil_v1 import ChainedCodicil, ErasureTombstoneV2
from astp.core.ledger_v2 import LedgerEntry
from astp.core.seal_v4 import SegmentSealInputV4
from astp.core.seal_version import SealVersion


SEGMENT_STATES = frozenset({"CREATED", "ACTIVE", "PENDING_HITL", "CLOSING", "CRYSTALLIZED"})   # G-1 freezes every other
CODICIL_STATES = frozenset({"CLOSED", "SEALED", "ARCHIVED"})


class _Row(BaseModel):
    model_config = ConfigDict(frozen=True)


class SegmentRow(_Row):
    node_id: UUID
    episode_id: UUID
    node_type: str = "segment"
    schema_version: str
    sequence_index: int
    content_hash: str
    parent_node_id: Optional[UUID] = None
    ephemeral: bool = False
    authored_by: Optional[str] = None
    author_commitment: Optional[str] = None
    author_salt_id: Optional[str] = None
    author_erasure_state: str = "present"
    descriptor_hash: Optional[str] = None
    evidence_hash: Optional[str] = None
    content_hash_form: Optional[str] = None

    def seal_input(self) -> SegmentSealInputV4:
        """The fields a version 4 leaf hashes. Refused until the author commitment is stored."""
        if self.author_commitment is None:
            raise ValueError(f"Segment {self.node_id} has no author commitment: assign the Episode's older authors first (SPEC 5.2.3)")
        return SegmentSealInputV4(**{f: getattr(self, f) for f in SegmentSealInputV4.model_fields})


class CodicilRow(_Row):
    """A chained codicil with its side-channel author. ``record`` is what
    ``record_hash`` was computed from."""
    codicil: ChainedCodicil
    author: Optional[str] = None
    author_erasure_state: str = "present"
    record: Optional[dict] = None


class OlderCodicil(_Row):
    """A codicil written before 8.0.0, which has no chain."""
    codicil_id: UUID
    content_hash: str
    created_at: datetime
    author: Optional[str] = None


class Erasable(_Row):
    """Content other than an author that can be erased, with its side-channel pointers."""
    kind: str                                  # a tombstone target_kind
    target_hash: str
    entry_id: Optional[UUID] = None
    segment_ids: Tuple[UUID, ...] = ()
    refs: Tuple[str, ...] = ()                 # vault keys, salts first
    state: str = "present"
    pending: bool = False                      # a gate still INVOKED: its text is erased once it concludes


class ErasureJob(_Row):
    """Everything needed to finish an erasure. It does not hold the erased name as
    such; ``eraser`` may be the same person, so it is cleared when the job is done."""
    job_id: UUID                               # also the tombstone's and its carrier's identifier
    episode_id: UUID
    tombstone: ErasureTombstoneV2
    refs: Tuple[str, ...] = ()
    eraser: Optional[str] = None
    author_checks: Dict[str, str] = {}         # witness commitment_hash -> "self" or "not_self" (G-12), kept for good
    done: bool = False


class Vault(ABC):
    @abstractmethod
    def put(self, ref: str, value: bytes) -> None: ...

    @abstractmethod
    def get(self, ref: str) -> Optional[bytes]: ...

    @abstractmethod
    def destroy(self, ref: str) -> None:
        """Destroy the value for good. Destroying one that is gone does nothing.
        A vault that cannot be reached MUST raise: that is not the same as gone."""


class RecordStoreV8(ABC):
    @abstractmethod
    def episode(self, episode_id: UUID) -> Tuple[str, Optional[datetime], Optional[str]]:
        """``(status, sealed_at, episode_root_hash)``."""

    @abstractmethod
    def seal_version(self, episode_id: UUID) -> Optional[SealVersion]:
        """What was fixed at the Episode's first write under 8.0.0, if anything was."""

    @abstractmethod
    def fix_seal_version(self, episode_id: UUID, value: SealVersion) -> SealVersion:
        """Store it if there is none, as one compare-and-set, so that two first
        writes agree. Returns the one in force. It never changes."""

    @abstractmethod
    def uncommittable_nodes(self, episode_id: UUID) -> List[str]:
        """Structural nodes and gates written before 8.0.0 that no manifest can
        hold (SPEC §5.8.2), by identifier."""

    @abstractmethod
    def segment_rows(self, episode_id: UUID) -> List[SegmentRow]:
        """Every Segment, ephemeral ones included, in sequence order."""

    @abstractmethod
    def add_segment(self, row: SegmentRow) -> bool:
        """False, and no write, if the row has no author commitment,
        ``sequence_index`` is not the next one, the Episode takes no Segment or is
        fixed on a seal version other than 4, or the author's salt is no longer the current
        one. True if the same row is already there."""

    @abstractmethod
    def author_salt(self, episode_id: UUID, author: str) -> Optional[str]:
        """The ``salt_id`` this author writes under in this Episode now."""

    @abstractmethod
    def set_author_salt(self, episode_id: UUID, author: str, salt_id: str) -> str:
        """Set it if there is none. Returns the one in force."""

    @abstractmethod
    def assign_authors(self, episode_id: UUID, values: Dict[UUID, Tuple[str, str]], salts: Dict[str, str], audit: dict) -> bool:
        """Store ``{segment_id: (commitment, salt_id)}``, the authors' salts and
        the audit record together. False, and no write, if this Episode already
        has an assignment or is sealed, or if ``values`` misses an older Segment."""

    @abstractmethod
    def is_assigned(self, episode_id: UUID) -> bool: ...

    @abstractmethod
    def chain(self, episode_id: UUID) -> List[CodicilRow]: ...

    @abstractmethod
    def older_codicils(self, episode_id: UUID) -> List[OlderCodicil]: ...

    @abstractmethod
    def append_codicil(self, row: CodicilRow) -> bool:
        """False, and no write, unless it names the current head, the Episode takes
        a codicil and the author's salt is the current one. True if the same
        codicil is already there."""

    @abstractmethod
    def erasable(self, kind: str, target_hash: str) -> Optional[Erasable]: ...

    @abstractmethod
    def job(self, job_id: UUID) -> Optional[ErasureJob]: ...

    @abstractmethod
    def start_job(self, job: ErasureJob, intent: LedgerEntry, author: Optional[str] = None) -> bool:
        """In one write: store the job and its ledger intent, retire the target's
        salt so that no later record can use it, and clear the target as
        ``clear_target`` does, so that nothing listed is served from here on.
        ``author`` is given for an ``author`` job and is not stored. False, and no
        write, if that author wrote anything the job does not list.

        A store that holds witness records also writes each of ``author_checks`` to
        its record as ``author_check``, clears those marked ``self``
        (``witness_v3.clear_self_witness``), and from then on stores any new record
        on a node by that author with ``not_possible``."""

    @abstractmethod
    def clear_target(self, job: ErasureJob) -> None:
        """Null every stored copy of what the job erases and mark it ``tombstoned``."""

    @abstractmethod
    def finish_job(self, job_id: UUID) -> None: ...

    @abstractmethod
    def ledger(self, episode_id: UUID) -> List[LedgerEntry]: ...

    @abstractmethod
    def add_intent(self, entry: LedgerEntry) -> None: ...

    @abstractmethod
    def change_intent(self, read: LedgerEntry, new: LedgerEntry) -> bool:
        """The conditional status change of SPEC §12.7 rule 8."""


def as_record_store(store: Any) -> Optional[RecordStoreV8]:
    """The store as an 8.0.0 record store, or None if its adapter has not moved to
    8.0.0. This is what decides how the shared operations write: an adapter
    that implements both contracts gets 8.0.0 records, any other gets the
    records it always got."""
    return store if isinstance(store, RecordStoreV8) else None
