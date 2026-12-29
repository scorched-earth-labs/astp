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

SPEC §16.4 and G-11. The record and its
commitment are those of ``witness_v2``; only the scheme registry and the count
change. Thresholds met by earlier seals are not judged again.
"""

from typing import Dict, Iterable, Mapping, Optional, Sequence, Tuple

from astp.protocol.errors import GovernanceViolation
from astp.protocol.hashing import sha3_256
from astp.protocol.signatures import INVALID, NOT_CHECKED, VALID, is_post_quantum, scheme_of, verify_signature
from astp.protocol.witness_v2 import WitnessRecordV2, compute_witness_commitment_v2, max_name_key_matching

AUTHOR_NOT_CHECKABLE = "author_not_checkable"
SELF, NOT_SELF, NOT_POSSIBLE = "self", "not_self", "not_possible"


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


def author_checks(records: Iterable[WitnessRecordV2], node_author: str) -> Dict[str, str]:
    """What an erasure records before the author's name is gone. A record written
    after that is stored with ``not_possible``."""
    return {r.commitment_hash: SELF if r.witness_id == node_author else NOT_SELF for r in records}


def clear_self_witness(record: WitnessRecordV2) -> WitnessRecordV2:
    """A self-witness names the author, so an erasure clears it like any other copy
    of the name. The commitment stays. It no longer recomputes, and the record was
    never valid."""
    return record.model_copy(update=dict(witness_id=None, public_key=None, public_key_fingerprint=None, signature=None))


def check_witness_record(record: WitnessRecordV2, node_author: Optional[str], recorded: Mapping[str, str] = {}) -> str:
    """G-12. ``node_author=None`` means the author was erased. Whether the witness
    is the author is then read from what the erasure ``recorded``; with nothing
    recorded it can no longer be checked, and that is not invalidity."""
    if record.witness_id is None:                           # cleared: see clear_self_witness
        return INVALID
    if (record.commitment_hash != compute_witness_commitment_v2(**record.commitment_fields())
            or record.public_key_fingerprint != sha3_256(record.public_key) or record.witness_id == node_author
            or (node_author is None and recorded.get(record.commitment_hash) == SELF)):
        return INVALID
    result = verify_signature(record.signature_scheme, record.public_key, record.signature, record.commitment_hash)
    unknown = node_author is None and recorded.get(record.commitment_hash) != NOT_SELF
    return AUTHOR_NOT_CHECKABLE if result == VALID and unknown else result


def witness_threshold(records: Sequence[WitnessRecordV2], node_author: Optional[str], minimum: int, recorded: Mapping[str, str] = {}) -> str:
    """G-11 over post-quantum records: ``met``, ``not_met``, ``not_determinable``,
    or ``not_re_established`` where only an erased author stands in the way. It is
    ``met`` or ``not_met`` when counting every doubtful record, and none, agree."""
    sure: dict = {}
    but_for_author: dict = {}
    possible: dict = {}
    for r in records:
        result = check_witness_record(r, node_author, recorded) if is_post_quantum(r.signature_scheme) else INVALID
        if result == VALID:
            sure.setdefault(r.witness_id, set()).add(r.public_key_fingerprint)
        if result in (VALID, AUTHOR_NOT_CHECKABLE):
            but_for_author.setdefault(r.witness_id, set()).add(r.public_key_fingerprint)
        if result != INVALID:
            possible.setdefault(r.witness_id, set()).add(r.public_key_fingerprint)
    if max_name_key_matching(sure) >= minimum:
        return "met"
    if max_name_key_matching(possible) < minimum:
        return "not_met"
    return "not_re_established" if max_name_key_matching(but_for_author) >= minimum else "not_determinable"


def enforce_witness_threshold(records: Sequence[WitnessRecordV2], node_author: Optional[str], minimum: int,
                              recorded: Mapping[str, str] = {}) -> Tuple[str, ...]:
    """A seal proceeds on ``met``, with one exception: where it is short only
    because of records written after the author was erased, which nobody can ever
    check. Otherwise an erasure could make an Episode unsealable. Returns the
    commitments that were not counted, for ``witness_threshold_exceptions``."""
    result = witness_threshold(records, node_author, minimum, recorded)
    if result == "met":
        return ()
    late = [r for r in records if is_post_quantum(r.signature_scheme) and recorded.get(r.commitment_hash) == NOT_POSSIBLE
            and check_witness_record(r, node_author, recorded) == AUTHOR_NOT_CHECKABLE]
    sure = [r for r in records if check_witness_record(r, node_author, recorded) == VALID]
    if node_author is None and witness_threshold(sure + late, None, minimum, recorded) == "not_re_established":
        return tuple(r.commitment_hash for r in late)
    raise GovernanceViolation(f"Witness threshold of {minimum} is {result.replace('_', ' ')} (G-11).")
