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
from astp.core.ledger_v2 import LedgerEntry, may_change_status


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
        self.audit: List[dict] = []

    def episode(self, episode_id):
        return self.episodes[episode_id]

    def segments(self, episode_id):
        return sorted(self._segments.get(episode_id, []), key=lambda s: s.sequence_index)

    def add_segment(self, row):
        rows = self._segments.setdefault(row.episode_id, [])
        if row in rows:
            return True
        current = self._salts.get((row.episode_id, row.authored_by)) if row.authored_by else None
        if (self.episodes[row.episode_id][0] not in SEGMENT_STATES or any(s.node_id == row.node_id for s in rows)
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
