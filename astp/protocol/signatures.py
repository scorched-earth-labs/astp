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
"""Registered signature schemes and signature entries (SPEC 8.0.0 DRAFT, not ratified).

Draft: ``docs/SPEC-8.0.0-DRAFT-signatures.md``. A signature is always over the
32 raw bytes of a commitment, whatever the scheme. A check has three answers:
``valid``, ``invalid`` and ``not_checked`` for a registered scheme that this
package does not implement. ``not_checked`` is never read as either of the others.
"""

from typing import NamedTuple, Optional, Sequence

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey, MLDSA65PublicKey
from pydantic import BaseModel, ConfigDict

from astp.protocol.encoding import BYTES, HASH, STRING, UINT, hash_fields

SIGNATURE_ENTRY_V1 = b"SIGNATURE_ENTRY:v1:"
VALID, INVALID, NOT_CHECKED = "valid", "invalid", "not_checked"


class Scheme(NamedTuple):
    public_key_length: int
    signature_length: int
    post_quantum: bool
    public_key: Optional[type]
    private_key: Optional[type]


SCHEMES = {
    "ed25519": Scheme(32, 64, False, Ed25519PublicKey, Ed25519PrivateKey),
    "ml-dsa-65": Scheme(1952, 3309, True, MLDSA65PublicKey, MLDSA65PrivateKey),
    "slh-dsa-shake-192s": Scheme(48, 16224, True, None, None),
}
DEFAULT_SCHEME = "ml-dsa-65"


def is_post_quantum(scheme: str) -> bool:
    return scheme in SCHEMES and SCHEMES[scheme].post_quantum


def verify_signature(scheme: str, public_key: bytes, signature: bytes, signed_hash: str) -> str:
    s = SCHEMES.get(scheme)
    if s is None or (len(public_key), len(signature)) != (s.public_key_length, s.signature_length):
        return INVALID
    if s.public_key is None:
        return NOT_CHECKED
    try:
        key = s.public_key.from_public_bytes(public_key)
        key.verify(signature, bytes.fromhex(signed_hash))
    except (InvalidSignature, ValueError):
        return INVALID
    return VALID


class SignatureEntry(BaseModel):
    """``public_key`` is None only where a renewal excludes a signature whose key was not found."""
    model_config = ConfigDict(frozen=True)
    signature_scheme: str
    public_key: Optional[bytes]
    signature: bytes
    key_derivation_version: Optional[int] = None


def private_key_from_seed(scheme: str, seed: bytes):
    kind = SCHEMES[scheme].private_key
    if kind is None:
        raise NotImplementedError(f"{scheme} is specified and not implemented by this package")
    return kind.from_seed_bytes(seed) if scheme == "ml-dsa-65" else kind.from_private_bytes(seed)


def scheme_of(private_key) -> str:
    for name, s in SCHEMES.items():
        if s.private_key is not None and isinstance(private_key, s.private_key):
            return name
    raise TypeError(f"{type(private_key).__name__} is not a key of a registered scheme")


def sign_entry(private_key, signed_hash: str, key_derivation_version: Optional[int] = None) -> SignatureEntry:
    return SignatureEntry(signature_scheme=scheme_of(private_key), public_key=private_key.public_key().public_bytes_raw(),
                          signature=private_key.sign(bytes.fromhex(signed_hash)), key_derivation_version=key_derivation_version)


def compute_signature_entry_hash_v1(signed_hash: str, e: SignatureEntry) -> str:
    return hash_fields(SIGNATURE_ENTRY_V1, [
        (HASH, signed_hash), (STRING, e.signature_scheme), (BYTES, e.public_key), (BYTES, e.signature),
        (UINT, e.key_derivation_version)])


def check_entry(signed_hash: str, e: SignatureEntry) -> str:
    return INVALID if e.public_key is None else verify_signature(e.signature_scheme, e.public_key, e.signature, signed_hash)


def check_signed_phase(signed_hash: str, entries: Sequence[SignatureEntry]) -> str:
    """One result for all the signatures on one hash. An empty list is
    ``unsigned``. Every entry must verify, and one must be post-quantum. That all
    the keys belong to one signer is for the key registry to say."""
    if not entries:
        return "unsigned"
    results = {check_entry(signed_hash, e) for e in entries}
    if INVALID in results or not any(is_post_quantum(e.signature_scheme) for e in entries):
        return INVALID
    return NOT_CHECKED if NOT_CHECKED in results else VALID
