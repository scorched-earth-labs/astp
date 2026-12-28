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
"""Witness validity and threshold for nodes sealed under ``root_version`` 4
(SPEC 8.0.0 DRAFT, not ratified).

Draft: ``docs/SPEC-8.0.0-DRAFT-signatures.md``, section 3. The record and its
commitment are those of ``witness_v2``; only the scheme registry and the count
change. Thresholds met by earlier seals are not judged again.
"""

from typing import Optional, Sequence

from astp.protocol.errors import GovernanceViolation
from astp.protocol.hashing import sha3_256
from astp.protocol.signatures import INVALID, NOT_CHECKED, VALID, is_post_quantum, scheme_of, verify_signature
from astp.protocol.witness_v2 import WitnessRecordV2, compute_witness_commitment_v2, max_name_key_matching

AUTHOR_NOT_CHECKABLE = "author_not_checkable"


def sign_witness_record(private_key, **fields) -> WitnessRecordV2:
    """``fields`` are the commitment fields. The scheme is the key's own."""
    fields.setdefault("role_detail", None)
    ts = fields["witnessed_at"]
    fields["witnessed_at"] = ts.replace(microsecond=ts.microsecond // 1000 * 1000)
    commitment = compute_witness_commitment_v2(**fields)
    public_key = private_key.public_key().public_bytes_raw()
    return WitnessRecordV2(**fields, commitment_hash=commitment, signature_scheme=scheme_of(private_key),
                           signature=private_key.sign(bytes.fromhex(commitment)), public_key=public_key,
                           public_key_fingerprint=sha3_256(public_key))


def check_witness_record(record: WitnessRecordV2, node_author: Optional[str]) -> str:
    """G-12. ``node_author=None`` means the author was erased, so whether the
    witness is the author can no longer be checked; that is not invalidity."""
    if (record.commitment_hash != compute_witness_commitment_v2(**record.commitment_fields())
            or record.public_key_fingerprint != sha3_256(record.public_key) or record.witness_id == node_author):
        return INVALID
    result = verify_signature(record.signature_scheme, record.public_key, record.signature, record.commitment_hash)
    return AUTHOR_NOT_CHECKABLE if result == VALID and node_author is None else result


def witness_threshold(records: Sequence[WitnessRecordV2], node_author: Optional[str], minimum: int) -> str:
    """G-11 over post-quantum records: ``met``, ``not_met`` or ``not_determinable``."""
    sure: dict = {}
    possible: dict = {}
    for r in records:
        result = check_witness_record(r, node_author) if is_post_quantum(r.signature_scheme) else INVALID
        if result == VALID:
            sure.setdefault(r.witness_id, set()).add(r.public_key_fingerprint)
        if result != INVALID:
            possible.setdefault(r.witness_id, set()).add(r.public_key_fingerprint)
    if max_name_key_matching(sure) >= minimum:
        return "met"
    return "not_met" if max_name_key_matching(possible) < minimum else "not_determinable"


def enforce_witness_threshold(records: Sequence[WitnessRecordV2], node_author: str, minimum: int) -> None:
    """A seal proceeds on ``met`` and on nothing else."""
    result = witness_threshold(records, node_author, minimum)
    if result != "met":
        raise GovernanceViolation(f"Witness threshold of {minimum} is {result.replace('_', ' ')} (G-11).")
