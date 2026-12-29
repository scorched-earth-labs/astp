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
"""In-memory reference stores for ``astp.adapters.base_v8`` (SPEC 8.0.0 DRAFT, not ratified)."""

from datetime import datetime
from typing import Dict, List, Optional, Tuple
from uuid import UUID

from astp.adapters.base_v8 import (
    CODICIL_STATES, SEGMENT_STATES, CodicilRow, Erasable, ErasureJob, OlderCodicil, RecordStoreV8, SegmentRow, Vault)
from astp.adapters.memory import InMemoryStore
from astp.core.branching import BranchPointNode, BranchTerminusNode, DepartureForkPointNode, ForkPointNode, MergePointNode
from astp.core.context_v1 import ContextEntryNode, context_entry_hash
from astp.core.ledger_v2 import LedgerEntry, may_change_status
from astp.core.seal_version import SealVersion
from astp.core.structural_members import structural_member_hash


class InMemoryVault(Vault):
    def __init__(self):
        self.values: Dict[str, bytes] = {}

    def put(self, ref, value):
        self.values[ref] = value

    def get(self, ref):
        return self.values.get(ref)

    def destroy(self, ref):
        self.values.pop(ref, None)


class InMemoryRecordStoreV8(RecordStoreV8):
    def __init__(self):
        self.episodes: Dict[UUID, Tuple[str, Optional[datetime], Optional[str]]] = {}
        self._segments: Dict[UUID, List[SegmentRow]] = {}
        self._salts: Dict[Tuple[UUID, str], str] = {}
        self._assigned: set = set()
        self._chains: Dict[UUID, List[CodicilRow]] = {}
        self._older: Dict[UUID, List[OlderCodicil]] = {}
        self._erasable: Dict[Tuple[str, str], Erasable] = {}
        self._jobs: Dict[UUID, ErasureJob] = {}
        self._ledger: Dict[UUID, LedgerEntry] = {}
        self._versions: Dict[UUID, SealVersion] = {}
        self.uncommittable: Dict[UUID, List[str]] = {}
        self.audit: List[dict] = []

    def episode(self, episode_id):
        return self.episodes[episode_id]

    def seal_version(self, episode_id):
        return self._versions.get(episode_id)

    def fix_seal_version(self, episode_id, value):
        return self._versions.setdefault(episode_id, value)

    def uncommittable_nodes(self, episode_id):
        return list(self.uncommittable.get(episode_id, []))

    def load_older_segment(self, row):
        """Put in a Segment as an earlier version left it. Not a write under 8.0.0."""
        self._segments.setdefault(row.episode_id, []).append(row)

    def segment_rows(self, episode_id):
        return sorted(self._segments.get(episode_id, []), key=lambda s: s.sequence_index)

    def add_segment(self, row):
        rows = self._segments.setdefault(row.episode_id, [])
        if row in rows:
            return True
        current = self._salts.get((row.episode_id, row.authored_by)) if row.authored_by else None
        if (self.episodes[row.episode_id][0] not in SEGMENT_STATES or row.author_commitment is None
                or self._versions.get(row.episode_id, SealVersion()).version != 4 or any(s.node_id == row.node_id for s in rows)
                or row.sequence_index != max((s.sequence_index for s in rows), default=-1) + 1
                or (row.author_salt_id is not None and row.author_salt_id != current)):
            return False
        rows.append(row)
        return True

    def author_salt(self, episode_id, author):
        return self._salts.get((episode_id, author))

    def set_author_salt(self, episode_id, author, salt_id):
        return self._salts.setdefault((episode_id, author), salt_id)

    def assign_authors(self, episode_id, values, salts, audit):
        rows = self._segments.get(episode_id, [])
        older = {s.node_id for s in rows if s.author_commitment is None}
        if episode_id in self._assigned or self.episodes[episode_id][1] is not None or older != set(values):
            return False
        self._segments[episode_id] = [
            s.model_copy(update=dict(zip(("author_commitment", "author_salt_id"), values[s.node_id]))) if s.node_id in values else s
            for s in rows]
        self._salts.update({(episode_id, author): salt_id for author, salt_id in salts.items()})
        self._assigned.add(episode_id)
        self.audit.append(audit)
        return True

    def is_assigned(self, episode_id):
        return episode_id in self._assigned

    def chain(self, episode_id):
        return list(self._chains.get(episode_id, []))

    def older_codicils(self, episode_id):
        return list(self._older.get(episode_id, []))

    def append_codicil(self, row):
        c = row.codicil
        rows = self._chains.setdefault(c.episode_id, [])
        if any(r.codicil == c for r in rows):
            return True
        head = rows[-1].codicil.codicil_hash if rows else None
        if row.author is not None and c.author_salt_id is not None and c.author_salt_id != self._salts.get((c.episode_id, row.author)):
            return False
        if (self.episodes[c.episode_id][0] not in CODICIL_STATES or c.prior_codicil_hash != head or c.codicil_sequence != len(rows) + 1
                or any(r.codicil.codicil_id == c.codicil_id for r in rows)):
            return False
        rows.append(row)
        self.audit.append({"delta_type": "CODICIL_APPENDED", "episode_id": str(c.episode_id), "codicil_sequence": c.codicil_sequence,
                           "codicil_hash": c.codicil_hash})
        return True

    def erasable(self, kind, target_hash):
        return self._erasable.get((kind, target_hash))

    def job(self, job_id):
        return self._jobs.get(job_id)

    def start_job(self, job, intent, author=None):
        t = job.tombstone
        if t.target_kind == "author" and self._salts.get((job.episode_id, author)) != t.target_hash:
            return False
        if t.target_kind == "author" and t.target_hash is not None:
            now = {s.node_id for s in self._segments.get(job.episode_id, []) if s.author_salt_id == t.target_hash}
            # the rest are from before 8.0.0, in an Episode that was sealed without salts
            rest = {s.author_salt_id for s in self._segments.get(job.episode_id, []) if s.node_id in set(t.segment_ids) - now}
            if not now <= set(t.segment_ids) or rest - {None}:
                return False
            self._salts = {k: v for k, v in self._salts.items() if not (k[0] == job.episode_id and v == t.target_hash)}
        if t.target_kind == "author":
            self._older[job.episode_id] = [c.model_copy(update={"author": None}) if c.author == author else c
                                           for c in self._older.get(job.episode_id, [])]
        self._jobs[job.job_id] = job
        self._ledger[intent.intent_id] = intent
        self.clear_target(job)
        return True

    def clear_target(self, job):
        t = job.tombstone
        if t.target_kind != "author":
            e = self._erasable[(t.target_kind, t.target_hash)]
            self._erasable[(t.target_kind, t.target_hash)] = e.model_copy(update={"refs": (), "state": "tombstoned"})
            return
        gone = {"author_erasure_state": "tombstoned"}
        self._segments[job.episode_id] = [
            s.model_copy(update={**gone, "authored_by": None}) if s.node_id in t.segment_ids else s
            for s in self._segments.get(job.episode_id, [])]
        if t.target_hash is not None:
            self._chains[job.episode_id] = [
                r.model_copy(update={**gone, "author": None}) if r.codicil.author_salt_id == t.target_hash else r
                for r in self._chains.get(job.episode_id, [])]

    def finish_job(self, job_id):
        self._jobs[job_id] = self._jobs[job_id].model_copy(update={"done": True, "eraser": None})

    def ledger(self, episode_id):
        return [e for e in self._ledger.values() if e.episode_id == episode_id]

    def add_intent(self, entry):
        self._ledger[entry.intent_id] = entry

    def change_intent(self, read, new):
        if not may_change_status(self._ledger[read.intent_id], read_status=read.status, read_recovery_started_at=read.recovery_started_at):
            return False
        self._ledger[read.intent_id] = new
        return True


def _delegate(name):
    return lambda self, *args: getattr(self.record, name)(*args)


class InMemoryStoreV8(InMemoryStore, RecordStoreV8):
    """Both contracts in one store, so every operation writes 8.0.0 records.

    Segments, codicils, erasures and the ledger live in ``record``; everything
    else is as in ``InMemoryStore``. ``segments`` keeps what the other
    operations look up about a Segment, which never includes its author."""

    def __init__(self):
        super().__init__()
        self.record = InMemoryRecordStoreV8()

    async def create_segment(self, segment, episode_status):
        raise NotImplementedError("a Segment is committed through astp.core.erasure_v2.commit_segment")

    async def create_codicil(self, codicil):
        raise NotImplementedError("a codicil is appended through append_codicil")

    def spine_segments(self, episode_id):
        raise NotImplementedError("the spine of an 8.0.0 Episode is read with segments()")

    def write_completed_wil_entry(self, intent_id, operation, episode_id, node_id, timestamp):
        raise NotImplementedError("an 8.0.0 ledger entry is written with add_intent")

    def tombstone_context_entry(self, entry_id, tombstone, codicil):
        raise NotImplementedError("an 8.0.0 erasure is astp.core.erasure_v2.erase_content")

    def _with_episode(self, episode_id) -> InMemoryRecordStoreV8:
        e = self.episodes[str(episode_id)]
        sealed_at = e.get("sealed_at")
        self.record.episodes[episode_id] = (
            e["episode_status"], datetime.fromisoformat(sealed_at) if isinstance(sealed_at, str) else sealed_at, e.get("episode_root_hash"))
        return self.record

    def episode(self, episode_id):
        return self._with_episode(episode_id).episode(episode_id)

    def add_segment(self, row):
        if not self._with_episode(row.episode_id).add_segment(row):
            return False
        self._index_segment(row)
        return True

    def load_older_segment(self, row):
        self.record.load_older_segment(row)
        self._index_segment(row)

    def uncommittable_nodes(self, episode_id):
        out = self.record.uncommittable_nodes(episode_id)
        for kind, nodes in ((BranchPointNode, self.branch_points), (BranchTerminusNode, self.branch_termini), (ForkPointNode, self.fork_points),
                            (DepartureForkPointNode, self.departure_fork_points), (MergePointNode, self.merge_points)):
            for key, stored in nodes.items():
                if str(episode_id) not in (str(stored.get(f)) for f in ("episode_id", "origin_episode_id", "target_episode_id")):
                    continue
                try:
                    structural_member_hash(kind(**stored))
                except (ValueError, TypeError):
                    out.append(key)
        return out

    def _index_segment(self, row):
        self.segments[str(row.node_id)] = {
            "segment_id": str(row.node_id), "episode_id": str(row.episode_id), "sequence_index": row.sequence_index,
            "content_hash": row.content_hash, "schema_version": row.schema_version}

    def assign_authors(self, episode_id, values, salts, audit):
        return self._with_episode(episode_id).assign_authors(episode_id, values, salts, audit)

    def append_codicil(self, row):
        return self._with_episode(row.codicil.episode_id).append_codicil(row)

    def erasable(self, kind, target_hash):
        if kind != "context_entry":
            return self.record.erasable(kind, target_hash)
        for d in self.context_entries.values():
            entry = ContextEntryNode(**d)
            before = self.context_entries.get(str(entry.resolves)) if entry.resolves else None
            if context_entry_hash(entry, context_entry_hash(ContextEntryNode(**before)) if before else None) == target_hash:
                return Erasable(kind=kind, target_hash=target_hash, entry_id=entry.entry_id, state=entry.erasure_state,
                                refs=tuple(r for r in (entry.salt_ref, entry.content_ref) if r))
        return None

    def start_job(self, job, intent, author=None):
        t = job.tombstone
        if t.target_kind == "context_entry":            # the record store clears what it holds, so it needs to hold this
            self.record._erasable[(t.target_kind, t.target_hash)] = self.erasable(t.target_kind, t.target_hash)
        if not self._with_episode(job.episode_id).start_job(job, intent, author):
            return False
        self.clear_target(job)
        return True

    def clear_target(self, job):
        self.record.clear_target(job)
        if job.tombstone.target_kind == "context_entry":
            self.context_entries[str(job.tombstone.entry_id)].update(content_ref=None, salt_ref=None, erasure_state="tombstoned")

    segment_rows = _delegate("segment_rows")
    seal_version = _delegate("seal_version")
    fix_seal_version = _delegate("fix_seal_version")
    author_salt = _delegate("author_salt")
    set_author_salt = _delegate("set_author_salt")
    is_assigned = _delegate("is_assigned")
    chain = _delegate("chain")
    older_codicils = _delegate("older_codicils")
    job = _delegate("job")
    finish_job = _delegate("finish_job")
    ledger = _delegate("ledger")
    add_intent = _delegate("add_intent")
    change_intent = _delegate("change_intent")
