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
"""Renewal of existing signatures (SPEC 8.0.0 DRAFT, not ratified).

Draft: ``docs/SPEC-8.0.0-DRAFT-signatures.md``, section 5. A renewal shows that
a signature existed, and verified, while its scheme was still trusted. Hashes
and outside evidence of time carry that proof, not the old scheme.
"""

from datetime import datetime
from typing import Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple
from uuid import UUID

from pydantic import BaseModel

from astp.protocol.encoding import HASH, LIST, STRING, TIMESTAMP, UINT, UUID_, hash_fields
from astp.protocol.merkle import InclusionProofV2, compute_merkle_root_v2, generate_inclusion_proof_v2, verify_inclusion_proof_v2
from astp.protocol.signatures import INVALID, NOT_CHECKED, VALID, SignatureEntry, check_entry, compute_signature_entry_hash_v1

SIGNATURE_RENEWAL_V1 = b"SIGNATURE_RENEWAL:v1:"
SIGNATURE_RENEWAL_BATCH_V1 = b"SIGNATURE_RENEWAL_BATCH:v1:"
EXCLUSION_REASONS = frozenset({"invalid", "key_not_found", "scheme_not_implemented"})


class CarriedSignature(BaseModel):
    """One signature in full. ``public_key_fingerprint`` is the stored one, and is
    all there is of a key that was not found."""
    signed_hash: str
    entry: SignatureEntry
    excluded: Optional[str] = None
    public_key_fingerprint: Optional[str] = None

    def entry_hash(self) -> str:
        return compute_signature_entry_hash_v1(self.signed_hash, self.entry)


class SignatureRenewal(BaseModel):
    renewal_id: UUID
    node_id: UUID
    node_type: str
    root: str
    root_version: int
    signatures: List[CarriedSignature]
    renewed_at: datetime


def carry(signed_hash: str, entry: SignatureEntry, public_key_fingerprint: Optional[str] = None) -> CarriedSignature:
    """Check a signature and carry it, excluded with a reason if it does not verify here."""
    result = check_entry(signed_hash, entry)
    reason = "key_not_found" if entry.public_key is None else {INVALID: "invalid", NOT_CHECKED: "scheme_not_implemented"}.get(result)
    return CarriedSignature(signed_hash=signed_hash, entry=entry, excluded=reason, public_key_fingerprint=public_key_fingerprint)


def compute_signature_renewal_hash_v1(r: SignatureRenewal) -> str:
    rows = {}
    for s in r.signatures:
        if s.excluded is not None and s.excluded not in EXCLUSION_REASONS:
            raise ValueError(f"unknown exclusion reason {s.excluded!r}")
        if (s.entry.public_key is None) != (s.excluded == "key_not_found"):
            raise ValueError("public_key is missing exactly when the key was not found")
        if s.excluded == "key_not_found" and s.public_key_fingerprint is None:
            raise ValueError("a signature whose key was not found carries the stored fingerprint")
        h = s.entry_hash()
        if h in rows:
            raise ValueError("a renewal carries each signature once")
        rows[h] = s.excluded
    if not rows:
        raise ValueError("a renewal carries at least one signature")
    out = sorted(h for h, why in rows.items() if why)
    return hash_fields(SIGNATURE_RENEWAL_V1, [
        (UUID_, r.renewal_id), (UUID_, r.node_id), (STRING, r.node_type), (HASH, r.root), (UINT, r.root_version),
        ((LIST, HASH), sorted(h for h, why in rows.items() if not why)),
        ((LIST, HASH), out), ((LIST, STRING), [rows[h] for h in out]), (TIMESTAMP, r.renewed_at)])


def check_covered(r: SignatureRenewal) -> Dict[str, str]:
    """Verify every covered signature again. A renewal's claim that a signature
    was good is not taken on trust while the scheme can still be checked."""
    return {s.entry_hash(): check_entry(s.signed_hash, s.entry) for s in r.signatures if s.excluded is None}


# ── many nodes at once ──────────────────────────────────────────────────────

def compute_renewal_batch_root_v1(batch_id: UUID, renewal_hashes: Sequence[str]) -> str:
    return _batch_root(batch_id, len(renewal_hashes), compute_merkle_root_v2(list(renewal_hashes)))


def _batch_root(batch_id: UUID, count: int, tree_root: str) -> str:
    return hash_fields(SIGNATURE_RENEWAL_BATCH_V1, [(UUID_, batch_id), (UINT, count), (HASH, tree_root)])


def prove_in_batch(renewal_hashes: Sequence[str], index: int) -> InclusionProofV2:
    return generate_inclusion_proof_v2(list(renewal_hashes), index)


def verify_in_batch(renewal_hash: str, proof: InclusionProofV2, batch_id: UUID, batch_root: str) -> bool:
    return (proof.leaf_hash == renewal_hash and verify_inclusion_proof_v2(proof)
            and _batch_root(batch_id, proof.leaf_count, proof.spine_root) == batch_root)


# ── what a verifier reports ─────────────────────────────────────────────────

class RenewalEvidence(NamedTuple):
    """A renewal whose hash, chain and evidence the caller has already verified.
    ``anchored`` is ``(log time, log, the log's signature scheme or None)`` for a
    receipt on the chain head or the batch root. ``attested_by`` is a
    post-quantum witness of either."""
    renewal: SignatureRenewal
    anchored: Optional[Tuple[datetime, str, Optional[str]]] = None
    attested_by: Optional[str] = None


def renewal_report(signature_entry_hash: str, renewals: Iterable[RenewalEvidence]) -> Tuple[str, Optional[tuple]]:
    """The best evidence for **one** signature: only renewals that cover it count,
    and the earliest anchor wins. The report states times and never a verdict on
    whether the scheme was still trusted then; that is the verifier's policy."""
    mine = [e for e in renewals if check_covered(e.renewal).get(signature_entry_hash) in (VALID, NOT_CHECKED)]
    anchors = [e.anchored for e in mine if e.anchored is not None]
    if anchors:
        return "renewed, anchored", min(anchors, key=lambda a: a[0])
    names = tuple(sorted({e.attested_by for e in mine if e.attested_by}))
    if names:
        return "renewed, attested", names
    return ("renewed, no evidence of time" if mine else "none found"), None
