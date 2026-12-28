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
"""SPEC 8.0.0 codicil chain and erasure tombstone, version 2 (DRAFT, not ratified).

Draft: ``docs/SPEC-8.0.0-DRAFT-codicil.md``. One chain per Episode. Each
codicil binds the one before it, so removing, reordering or altering any but
the last is detected by walking the chain. Removing the last is detected only
against heads anchored outside the store (:func:`check_anchored_heads`).
"""

from datetime import datetime
from typing import Iterable, List, Optional, Sequence, Tuple
from uuid import UUID

from pydantic import BaseModel, Field

from astp.protocol.encoding import HASH, LIST, STRING, TIMESTAMP, UINT, UUID_, hash_fields

CODICIL_V1 = b"CODICIL:v1:"
CODICIL_ADOPTION_V1 = b"CODICIL_ADOPTION:v1:"
ERASURE_TOMBSTONE_V2 = b"ERASURE_TOMBSTONE:v2:"

CONTENT_KINDS = frozenset({"text", "erasure_tombstone", "reasoner_statement", "adoption", "signature_renewal"})
TARGET_KINDS = frozenset({"context_entry", "author", "component", "segment_content", "gate_text"})


class ChainedCodicil(BaseModel):
    """The stored fields of a codicil's preimage, and its hash."""
    codicil_id: UUID
    episode_id: UUID
    codicil_sequence: int
    prior_codicil_hash: Optional[str] = None
    episode_root_hash: Optional[str] = None
    content_kind: str
    record_hash: str
    author_commitment: str
    author_salt_id: Optional[str] = None
    created_at: datetime
    schema_version: str = "8.0.0"
    codicil_hash: Optional[str] = None


def compute_codicil_hash_v1(c: ChainedCodicil) -> str:
    if c.content_kind not in CONTENT_KINDS:
        raise ValueError(f"unknown content_kind {c.content_kind!r}")
    if c.codicil_sequence < 1 or (c.codicil_sequence == 1) != (c.prior_codicil_hash is None):
        raise ValueError("the first codicil has sequence 1 and no prior; every later one names its prior")
    return hash_fields(CODICIL_V1, [
        (UUID_, c.codicil_id), (UUID_, c.episode_id), (UINT, c.codicil_sequence), (HASH, c.prior_codicil_hash),
        (HASH, c.episode_root_hash), (STRING, c.content_kind), (HASH, c.record_hash),
        (HASH, c.author_commitment), (HASH, c.author_salt_id), (TIMESTAMP, c.created_at), (STRING, c.schema_version)])


def compute_codicil_adoption_hash_v1(codicils: Iterable[Tuple[UUID, str, datetime]]) -> str:
    """``(codicil_id, content_hash, created_at)`` of every codicil the Episode
    held before its chain began, ordered here by time and then identifier."""
    rows = sorted(codicils, key=lambda r: (r[2], r[0].bytes))
    if not rows:
        raise ValueError("an Episode with no earlier codicil has nothing to adopt")
    return hash_fields(CODICIL_ADOPTION_V1, [
        ((LIST, UUID_), [r[0] for r in rows]), ((LIST, HASH), [r[1] for r in rows]), ((LIST, TIMESTAMP), [r[2] for r in rows])])


class ErasureTombstoneV2(BaseModel):
    tombstone_id: UUID
    episode_id: UUID
    target_kind: str
    entry_id: Optional[UUID] = None
    target_hash: Optional[str] = None
    segment_ids: List[UUID] = Field(default_factory=list)
    erased_at: datetime
    erasure_authority: str
    erasure_request_id: str
    erased_by_commitment: str
    erased_by_salt_id: Optional[str] = None


def compute_erasure_tombstone_hash_v2(t: ErasureTombstoneV2) -> str:
    kind, n = t.target_kind, len(t.segment_ids)
    if kind not in TARGET_KINDS:
        raise ValueError(f"unknown target_kind {kind!r}")
    if (kind in ("context_entry", "gate_text")) != (t.entry_id is not None):
        raise ValueError("entry_id is given for a context_entry or a gate_text, and for nothing else")
    if t.target_hash is None and kind != "author":
        raise ValueError("only an author erased where no salt exists has no target_hash")
    if (kind in ("context_entry", "component", "gate_text") and n) or (kind == "segment_content" and n != 1):
        raise ValueError(f"wrong number of segment_ids for {kind}")
    if kind == "author" and t.target_hash is not None and t.target_hash == t.erased_by_salt_id:
        raise ValueError("the eraser's commitment uses the salt being destroyed; draw a new one first")
    return hash_fields(ERASURE_TOMBSTONE_V2, [
        (UUID_, t.tombstone_id), (UUID_, t.episode_id), (STRING, kind), (UUID_, t.entry_id), (HASH, t.target_hash),
        ((LIST, UUID_), sorted(t.segment_ids, key=lambda u: u.bytes)), (TIMESTAMP, t.erased_at),
        (STRING, t.erasure_authority), (STRING, t.erasure_request_id),
        (HASH, t.erased_by_commitment), (HASH, t.erased_by_salt_id)])


class ChainResult(BaseModel):
    ok: bool
    length: int
    head: Optional[str] = None
    failed_at: Optional[int] = None      # position in the chain, from 1
    reason: Optional[str] = None


def verify_codicil_chain(codicils: Sequence[ChainedCodicil], episode_id: UUID) -> ChainResult:
    """Walk the stored chain in the order given and report the first codicil
    that fails. An empty chain verifies."""
    prior: Optional[str] = None
    for i, c in enumerate(codicils, 1):
        reason = None
        if c.episode_id != episode_id:
            reason = "names another Episode"
        elif c.codicil_sequence != i:
            reason = f"sequence is {c.codicil_sequence}"
        elif c.prior_codicil_hash != prior:
            reason = "does not name the codicil before it"
        elif c.content_kind == "adoption" and i != 1:
            reason = "adoption happens once, at sequence 1"
        else:
            try:
                if compute_codicil_hash_v1(c) != c.codicil_hash:
                    reason = "hash does not recompute"
            except ValueError as e:
                reason = str(e)
        if reason:
            return ChainResult(ok=False, length=len(codicils), failed_at=i, reason=reason)
        prior = c.codicil_hash
    return ChainResult(ok=True, length=len(codicils), head=prior)


def check_anchored_heads(chain: Sequence[ChainedCodicil], anchored_heads: Iterable[str], *,
                         submitters_authenticated: bool) -> str:
    """Compare every head the outside log holds for this chain with the stored
    chain, which has already verified. Checking only the latest would miss a
    codicil replaced before a newer anchored head."""
    stored, heads = [c.codicil_hash for c in chain], set(anchored_heads)
    if heads - set(stored):
        return "failure" if submitters_authenticated else "unexplained_receipt"
    return "anchored" if stored and stored[-1] in heads else "unanchored_tail" if stored else "empty"
