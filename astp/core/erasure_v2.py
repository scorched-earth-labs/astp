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
"""Author assignment and erasure as whole operations (SPEC 8.0.0 DRAFT, not ratified).

SPEC §5.2.3 and §4.9.

An erasure can stop at any point: a crash, a lost race, an Episode that starts
to seal. Its fields are stored before anything is destroyed, and every later step
may be repeated, so it is always finished and never undone. Call
:func:`run_erasure` again until it returns ``done``.
"""

import secrets
from datetime import datetime
from typing import Callable, Dict, Iterable, List, Optional, Tuple
from uuid import UUID, uuid4, uuid5

from astp.adapters.base_v8 import (
    CODICIL_STATES, SEGMENT_STATES, CodicilRow, ErasureJob, RecordStoreV8, SegmentRow, Vault)
from astp.core.codicil_v1 import (
    ChainedCodicil, ErasureTombstoneV2, compute_codicil_adoption_hash_v1, compute_codicil_hash_v1, compute_erasure_tombstone_hash_v2,
    verify_codicil_chain)
from astp.core.ledger_v2 import LedgerEntry
from astp.core.seal_v4 import SALT_LENGTH, compute_author_commitment_v1, compute_salt_id_v1, segment_leaf_hash_v3
from astp.core.seal_version import EpisodeNotOnVersion4, episode_seal_version
from astp.protocol.witness_v2 import WitnessRecordV2
from astp.protocol.witness_v3 import author_checks

DONE, PENDING = "done", "pending"
SCHEMA_VERSION = "8.0.0"


class NoStoredAuthor(EpisodeNotOnVersion4):
    """An older Segment has no author. The Episode takes no further Segment and
    seals under version 3."""


class ErasureRefused(ValueError):
    pass


# ── author commitments ──────────────────────────────────────────────────────

def _salt_ref(salt_id: str) -> str:
    return f"salt/{salt_id}"


def _draw(vault: Vault) -> Tuple[bytes, str]:
    salt = secrets.token_bytes(SALT_LENGTH)
    salt_id = compute_salt_id_v1(salt)
    vault.put(_salt_ref(salt_id), salt)
    return salt, salt_id


def author_commitment(store: RecordStoreV8, vault: Vault, episode_id: UUID, author: str) -> Tuple[str, str]:
    """``(commitment, salt_id)`` for the author's next record in this Episode. The
    first call draws the salt. An erased author gets a new one."""
    salt_id = store.author_salt(episode_id, author)
    if salt_id is None:
        _, mine = _draw(vault)
        salt_id = store.set_author_salt(episode_id, author, mine)
        if salt_id != mine:
            vault.destroy(_salt_ref(mine))
    return compute_author_commitment_v1(author, vault.get(_salt_ref(salt_id))), salt_id


def commit_segment(store: RecordStoreV8, vault: Vault, row: SegmentRow, refs: Iterable[str] = ()) -> bool:
    """Commit a Segment whose content is already in the vault under ``refs``. If
    its author was erased in the meantime, that content is destroyed: no tombstone
    will ever list it. After any other refusal it is kept, for the caller to retry.
    An Episode that seals under an earlier version takes no Segment at all."""
    if row.author_commitment is None:
        raise ValueError("a Segment written under 8.0.0 has an author commitment")
    v = episode_seal_version(store, row.episode_id, fix=True)
    if v.version != 4:
        raise EpisodeNotOnVersion4(f"Episode {row.episode_id} seals under version {v.version} ({v.why()}) and takes no further Segment")
    if store.add_segment(row):
        return True
    if row.author_salt_id is not None and store.author_salt(row.episode_id, row.authored_by) != row.author_salt_id:
        for ref in refs:
            vault.destroy(ref)
    return False


def assign_older_authors(store: RecordStoreV8, vault: Vault, episode_id: UUID, *, agent_id: str, session_id: str) -> None:
    """Give every Segment written before 8.0.0 its author commitment, once, before
    the Episode's first write under 8.0.0. ``agent_id`` and ``session_id`` name the
    writing component, never a person."""
    if store.is_assigned(episode_id):
        return
    if store.episode(episode_id)[1] is not None:
        raise ErasureRefused("a sealed Episode is never assigned")
    v = episode_seal_version(store, episode_id, fix=True)
    if v.version == 3:
        raise NoStoredAuthor(f"Episode {episode_id} has a Segment with no stored author")
    if v.version != 4:
        raise EpisodeNotOnVersion4(f"Episode {episode_id} seals under version {v.version}, which binds no author")
    older = [s for s in store.segment_rows(episode_id) if s.author_commitment is None]
    drawn = {author: _draw(vault) for author in {s.authored_by for s in older}}
    values = {s.node_id: (compute_author_commitment_v1(s.authored_by, drawn[s.authored_by][0]), drawn[s.authored_by][1]) for s in older}
    audit = {"delta_type": "AUTHOR_COMMITMENT_ASSIGNED", "episode_id": str(episode_id), "human_actor": None, "agent_id": agent_id,
             "session_id": session_id, "assigned": [[str(i), c, s] for i, (c, s) in values.items()]}
    if not store.assign_authors(episode_id, values, {a: salt_id for a, (_, salt_id) in drawn.items()}, audit):
        for _, salt_id in drawn.values():               # another writer was first: its values stand
            vault.destroy(_salt_ref(salt_id))
        if not store.is_assigned(episode_id):
            raise ErasureRefused("the Episode changed during the assignment; try again")


# ── the erasure ─────────────────────────────────────────────────────────────

def _start(store: RecordStoreV8, vault: Vault, job_id: UUID, episode_id: UUID, erased_by: str, author: Optional[str],
           describe: Callable[[], Tuple[dict, Tuple[str, ...]]], fields: dict, checks: Optional[Dict[str, str]] = None) -> ErasureJob:
    target, refs = describe()                               # before the eraser can be given a salt of their own
    if erased_by == author:
        # The new salt must exist before the tombstone does. It is not in force
        # until the start, so nothing can be written under it that the list misses.
        salt, salt_id = _draw(vault)
        commitment = compute_author_commitment_v1(erased_by, salt)
    else:
        commitment, salt_id = author_commitment(store, vault, episode_id, erased_by)
    job = ErasureJob(job_id=job_id, episode_id=episode_id, eraser=erased_by, refs=refs, author_checks=checks or {}, tombstone=ErasureTombstoneV2(
        tombstone_id=job_id, episode_id=episode_id, erased_by_commitment=commitment, erased_by_salt_id=salt_id, **target, **fields))
    intent = LedgerEntry(intent_id=job_id, operation="CONTENT_ERASE", episode_id=episode_id, subject_id=str(job_id),
                         stores_involved=["durable_content", "authoritative_structural"], pre_state_hash=target["target_hash"],
                         post_state_hash=compute_erasure_tombstone_hash_v2(job.tombstone), initiated_at=fields["erased_at"])
    if not store.start_job(job, intent, author):
        raise ErasureRefused("the author wrote again while the erasure was being prepared; try again")
    store.set_author_salt(episode_id, erased_by, salt_id)
    return job


def erase_author(store: RecordStoreV8, vault: Vault, *, job_id: UUID, episode_id: UUID, author: str, erased_by: str,
                 erased_at: datetime, erasure_authority: str, erasure_request_id: str, agent_id: str, session_id: str,
                 witness_records: Iterable[WitnessRecordV2] = ()) -> str:
    """Start an author erasure and run it as far as it will go. Repeating the call
    with the same ``job_id`` continues it. ``witness_records`` are those of a node
    this author wrote: whether each is a self-witness (G-12) is recorded in the
    start write, because it cannot be checked afterwards."""
    if store.job(job_id) is None:
        # in any state, a sealing Episode included: a seal reads commitments only, and the tombstone waits
        _, sealed_at, _ = store.episode(episode_id)
        if sealed_at is None and episode_seal_version(store, episode_id, fix=True).version == 4:
            assign_older_authors(store, vault, episode_id, agent_id=agent_id, session_id=session_id)

        def describe():
            salt_id = store.author_salt(episode_id, author)
            mine = [s.node_id for s in store.segment_rows(episode_id)
                    if (s.author_salt_id == salt_id if s.author_salt_id is not None else s.authored_by == author)]
            if not mine and salt_id is None:
                raise ErasureRefused("this Episode holds nothing by that author")
            return (dict(target_kind="author", target_hash=salt_id, segment_ids=mine), (_salt_ref(salt_id),) if salt_id else ())
        _start(store, vault, job_id, episode_id, erased_by, author, describe,
               dict(erased_at=erased_at, erasure_authority=erasure_authority, erasure_request_id=erasure_request_id),
               author_checks(witness_records, author))
    return run_erasure(store, vault, job_id, now=erased_at)


def erase_content(store: RecordStoreV8, vault: Vault, *, job_id: UUID, episode_id: UUID, kind: str, target_hash: str, erased_by: str,
                  erased_at: datetime, erasure_authority: str, erasure_request_id: str, agent_id: str, session_id: str) -> str:
    """The same operation for a context entry, a Segment's content, a component or a gate text."""
    if store.job(job_id) is None:
        _, sealed_at, _ = store.episode(episode_id)
        found = store.erasable(kind, target_hash)
        if found is None or found.state != "present":
            raise ErasureRefused("there is nothing there to erase")
        if found.pending:
            return PENDING                                  # a gate still INVOKED: it cannot be concluded without its context
        if sealed_at is None and episode_seal_version(store, episode_id, fix=True).version == 4:
            assign_older_authors(store, vault, episode_id, agent_id=agent_id, session_id=session_id)
        target = dict(target_kind=kind, target_hash=target_hash, entry_id=found.entry_id, segment_ids=list(found.segment_ids))
        _start(store, vault, job_id, episode_id, erased_by, None, lambda: (target, found.refs),
               dict(erased_at=erased_at, erasure_authority=erasure_authority, erasure_request_id=erasure_request_id))
    return run_erasure(store, vault, job_id, now=erased_at)


def run_erasure(store: RecordStoreV8, vault: Vault, job_id: UUID, *, now: datetime) -> str:
    """Finish a started erasure. ``done`` only when the salt and content are
    destroyed, every copy is cleared and the tombstone is in the record."""
    job = store.job(job_id)
    if job.done:
        return DONE
    for ref in job.refs:                                    # salts first: a short text can be guessed while its salt survives
        vault.destroy(ref)
    store.clear_target(job)
    if not _write_tombstone(store, vault, job, now):
        return PENDING                                      # its ledger entry stays open: once started, an erasure only goes forward
    for e in store.ledger(job.episode_id):
        if e.intent_id == job_id and e.concluded_at is None:
            _conclude(store, e, True, now)
    store.finish_job(job_id)
    return DONE


def _written(store: RecordStoreV8, job: ErasureJob, record_id: UUID) -> Optional[str]:
    """The hash of a record this job writes, if it is in the store."""
    for s in store.segment_rows(job.episode_id):
        if s.node_id == record_id:
            return _leaf(s)
    return next((r.codicil.codicil_hash for r in store.chain(job.episode_id) if r.codicil.codicil_id == record_id), None)


def _leaf(s: SegmentRow) -> str:
    return segment_leaf_hash_v3(s.seal_input())


def _conclude(store: RecordStoreV8, entry: LedgerEntry, performed: bool, now: datetime) -> None:
    store.change_intent(entry, entry.model_copy(update=(
        dict(status="COMPLETE", completed_at=now, concluded_at=now, last_completed_store="authoritative_structural") if performed
        else dict(status="NOT_PERFORMED", concluded_at=now, reason="superseded_or_refused"))))


def _write_tombstone(store: RecordStoreV8, vault: Vault, job: ErasureJob, now: datetime) -> bool:
    # an earlier attempt may have been cut off: settle its ledger entry by what is there
    adoption_id = uuid5(job.job_id, "adoption")
    landed = {str(i): _written(store, job, i) for i in (job.job_id, adoption_id)}
    for e in store.ledger(job.episode_id):
        if e.subject_id in landed and e.intent_id != job.job_id and e.concluded_at is None:
            _conclude(store, e, landed[e.subject_id] == e.post_state_hash, now)
    if landed[str(job.job_id)] is not None:
        return True
    status, _, root = store.episode(job.episode_id)
    t = job.tombstone
    record, record_hash = t.model_dump(mode="json"), compute_erasure_tombstone_hash_v2(t)
    who = dict(author_commitment=t.erased_by_commitment, author_salt_id=t.erased_by_salt_id)
    if store.author_salt(job.episode_id, job.eraser) != t.erased_by_salt_id:
        # the eraser was erased in the meantime: the tombstone keeps its commitment, the carrier names no one under it
        commitment, salt_id = author_commitment(store, vault, job.episode_id, job.eraser)
        who = dict(author_commitment=commitment, author_salt_id=salt_id)
    if status in SEGMENT_STATES and episode_seal_version(store, job.episode_id).version == 4:      # else it waits for the close
        rows = store.segment_rows(job.episode_id)
        last = rows[-1] if rows else None
        row = SegmentRow(node_id=job.job_id, episode_id=job.episode_id, node_type="erasure_tombstone", schema_version=SCHEMA_VERSION,
                         sequence_index=last.sequence_index + 1 if last else 0, content_hash=record_hash,
                         parent_node_id=last.parent_node_id if last else None, authored_by=job.eraser, **who)
        return _attempt(store, job, "SEGMENT_COMMIT", None, _leaf(row), lambda: store.add_segment(row), now)
    if status not in CODICIL_STATES:
        return False
    rows = store.chain(job.episode_id)
    older = store.older_codicils(job.episode_id)
    if not rows and older:
        adopted = [(c.codicil_id, c.content_hash, c.created_at) for c in older]
        first = _codicil(job, adoption_id, 1, None, root, "adoption", compute_codicil_adoption_hash_v1(adopted), who, now)
        listed = {"adopted": [str(c.codicil_id) for c in sorted(older, key=lambda c: (c.created_at, c.codicil_id.bytes))]}
        if not _attempt(store, job, "CODICIL_APPEND", None, first.codicil_hash,
                        lambda: store.append_codicil(CodicilRow(codicil=first, author=job.eraser, record=listed)), now, subject=first.codicil_id):
            return False
        rows = store.chain(job.episode_id)
    head = rows[-1].codicil.codicil_hash if rows else None
    c = _codicil(job, job.job_id, len(rows) + 1, head, root, "erasure_tombstone", record_hash, who, now)
    return _attempt(store, job, "CODICIL_APPEND", head, c.codicil_hash,
                    lambda: store.append_codicil(CodicilRow(codicil=c, author=job.eraser, record=record)), now)


def _codicil(job: ErasureJob, codicil_id: UUID, sequence: int, prior: Optional[str], root: Optional[str], kind: str, record_hash: str,
             who: dict, now: datetime) -> ChainedCodicil:
    c = ChainedCodicil(codicil_id=codicil_id, episode_id=job.episode_id, codicil_sequence=sequence, prior_codicil_hash=prior,
                       episode_root_hash=root, content_kind=kind, record_hash=record_hash, created_at=now, **who)
    return c.model_copy(update={"codicil_hash": compute_codicil_hash_v1(c)})


def _attempt(store: RecordStoreV8, job: ErasureJob, operation: str, pre: Optional[str], post: str, write: Callable[[], bool],
             now: datetime, subject: Optional[UUID] = None) -> bool:
    """One ledgered write. A refusal, such as a head that moved, is NOT_PERFORMED,
    and the next attempt is a new entry."""
    entry = LedgerEntry(intent_id=uuid4(), operation=operation, episode_id=job.episode_id, subject_id=str(subject or job.job_id),
                        stores_involved=["authoritative_structural"], pre_state_hash=pre, post_state_hash=post, initiated_at=now)
    store.add_intent(entry)
    landed = write()
    _conclude(store, entry, landed, now)
    return landed


# ── what a verifier finds (CM-006) ──────────────────────────────────────────

def erasure_witness(store: RecordStoreV8, episode_id: UUID, *, tombstone_id: Optional[UUID] = None,
                    older_codicil_id: Optional[UUID] = None) -> str:
    """``pass``, ``fail``, or ``unchained, before 8.0.0`` for one tombstone, or for
    one codicil written before 8.0.0."""
    chain = store.chain(episode_id)
    if chain and not verify_codicil_chain([r.codicil for r in chain], episode_id).ok:
        return "fail"
    if older_codicil_id is not None:
        if not chain:
            return "unchained, before 8.0.0"
        older = {c.codicil_id: (c.codicil_id, c.content_hash, c.created_at) for c in store.older_codicils(episode_id)}
        first = chain[0]
        listed = [UUID(i) for i in (first.record or {}).get("adopted", [])] if first.codicil.content_kind == "adoption" else []
        if older_codicil_id not in listed or any(i not in older for i in listed):
            return "fail"
        same = compute_codicil_adoption_hash_v1([older[i] for i in listed]) == first.codicil.record_hash
        return "pass" if same else "fail"
    if any(s.node_id == tombstone_id and s.node_type == "erasure_tombstone" and not s.ephemeral for s in store.segment_rows(episode_id)):
        return "pass"
    for r in chain:
        if r.codicil.codicil_id == tombstone_id and r.codicil.content_kind == "erasure_tombstone":
            return "pass" if compute_erasure_tombstone_hash_v2(ErasureTombstoneV2(**r.record)) == r.codicil.record_hash else "fail"
    return "fail"


def author_erasure_reach(s: SegmentRow) -> str:
    """What an erasure achieved for one Segment. A Segment that never had a salt,
    or whose content hash may contain its author, is not reported as fully erased."""
    if s.author_erasure_state != "tombstoned":
        return "not erased"
    if s.author_salt_id is None or s.content_hash_form is None:
        return "name removed, hash still open to guessing"
    return "erased"


def unwitnessed_erasures(segments: Iterable[SegmentRow], tombstones: Iterable[ErasureTombstoneV2]) -> List[UUID]:
    """Segments whose author is marked erased with no tombstone that says so."""
    named = {i for t in tombstones if t.target_kind == "author" for i in t.segment_ids}
    return [s.node_id for s in segments if s.author_erasure_state == "tombstoned" and s.node_id not in named]


def erasure_mismatches(segments: Iterable[SegmentRow], tombstones: Iterable[ErasureTombstoneV2], *, existing_salts: Iterable[str],
                       in_progress: bool = False) -> Dict[UUID, str]:
    """What a verifier reports where the mark, the salt and the tombstone disagree
    (SPEC §4.11.4). ``in_progress``: the ledger holds an open ``CONTENT_ERASE``."""
    named = {i for t in tombstones if t.target_kind == "author" for i in t.segment_ids}
    salts, out = set(existing_salts), {}
    for s in segments:
        marked, has_salt = s.author_erasure_state == "tombstoned", s.author_salt_id in salts
        if s.node_id in named:
            if s.author_salt_id is not None and has_salt:
                out[s.node_id] = "incomplete erasure"
        elif in_progress and (marked or s.author_salt_id is not None and not has_salt):
            out[s.node_id] = "erasure in progress"
        elif marked:
            out[s.node_id] = "unwitnessed erasure"
        elif s.author_salt_id is not None and not has_salt:
            out[s.node_id] = "unexplained"
    return out
