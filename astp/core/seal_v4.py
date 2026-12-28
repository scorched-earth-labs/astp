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
"""SPEC 8.0.0 constructions (DRAFT, not ratified): author commitment, reasoner
descriptor, statement record and the ``spine_algorithm_version`` 4 seal.

Drafts: ``docs/SPEC-8.0.0-DRAFT-author-and-reasoner.md`` and
``docs/SPEC-8.0.0-DRAFT-seal.md``. Nothing here replaces an earlier function:
seals made under versions 0 to 3 stay defined where they are.

A version 4 seal differs from version 3 in two inputs. Spine leaves are
``hash_version`` 3 leaf hashes, and the exclusion set holds leaf hashes instead
of content hashes. The tree, the manifests and the Episode root are unchanged.
"""

import unicodedata
from typing import Iterable, List, Mapping, Optional, Tuple
from uuid import UUID

from pydantic import BaseModel

from astp.protocol.canonical_json import canonical_json
from astp.protocol.encoding import BYTES, HASH, LIST, STRING, UUID_, hash_fields, hash_set
from astp.protocol.leaf_hash import compute_leaf_hash_v3
from astp.core.context_v1 import CAPTURE_POSTURES, G41Violation, compute_context_manifest_hash_v1, compute_episode_root_hash_v3
from astp.core.seal_v2 import compute_signal_manifest_hash_v2, compute_spine_root_sav2, compute_structural_manifest_hash

SPINE_ALGORITHM_VERSION_4 = 4

# ── domain prefixes ─────────────────────────────────────────────────────────
AUTHOR_COMMITMENT_V1 = b"AUTHOR_COMMITMENT:v1:"
AUTHOR_COMMITMENT_SALTED_V1 = b"AUTHOR_COMMITMENT_SALTED:v1:"
COMMITMENT_SALT_ID_V1 = b"COMMITMENT_SALT_ID:v1:"
REASONER_COMPONENT_V1 = b"REASONER_COMPONENT:v1:"
REASONER_COMPONENT_SALTED_V1 = b"REASONER_COMPONENT_SALTED:v1:"
REASONER_COMPONENT_ENTRY_V1 = b"REASONER_COMPONENT_ENTRY:v1:"
REASONER_DESCRIPTOR_V1 = b"REASONER_DESCRIPTOR:v1:"
REASONER_STATEMENT_V1 = b"REASONER_STATEMENT:v1:"
EXCLUSION_V3 = b"EXCLUSION:v3:"
EXECUTION_EVIDENCE_ENTRY_V1 = b"EXECUTION_EVIDENCE_ENTRY:v1:"
EXECUTION_EVIDENCE_V1 = b"EXECUTION_EVIDENCE:v1:"

SALT_LENGTH = 32
AUTHOR_KINDS = frozenset({"agent", "human", "system"})
COMPONENT_STATES = frozenset({"captured", "absent", "declared_incomplete"})
STRENGTHS = frozenset({"verifiable", "attested"})
DIGEST_COMPONENT_TYPES = frozenset({"base_weights", "adapter"})
CORE_COMPONENT_TYPES = frozenset({"model_identifier", "instructions", "tool_definitions", "sampling_parameters"}) | DIGEST_COMPONENT_TYPES


OPTIONAL_COMPONENT_TYPES = frozenset({"model_reported", "quantization", "inference_runtime"})
WEIGHTS_FILE_SET_V1 = b"WEIGHTS_FILE_SET:v1:"
FILE_SET_SHA3_256 = "file-set-sha3-256"


# ── salts and commitments ───────────────────────────────────────────────────

def _check_salt(salt: bytes) -> bytes:
    if len(salt) != SALT_LENGTH:
        raise ValueError(f"salt must be {SALT_LENGTH} bytes")
    return bytes(salt)


def compute_salt_id_v1(salt: bytes) -> str:
    """Names a salt without revealing it. Survives the salt's destruction."""
    return hash_fields(COMMITMENT_SALT_ID_V1, [(BYTES, _check_salt(salt))])


def compute_author_commitment_v1(authored_by: str, salt: Optional[bytes] = None) -> str:
    """Salted unless the author is known to be an agent or a system whose
    identifier is not personal data; the caller makes that choice."""
    if not authored_by:
        raise ValueError("an author commitment needs a stored authored_by")
    if salt is None:
        return hash_fields(AUTHOR_COMMITMENT_V1, [(STRING, authored_by)])
    return hash_fields(AUTHOR_COMMITMENT_SALTED_V1, [(BYTES, _check_salt(salt)), (STRING, authored_by)])


def compute_component_commitment_v1(component_type: str, value: bytes, *, digest_scheme: Optional[str] = None,
                                    salt: Optional[bytes] = None) -> str:
    if not value:
        raise ValueError("a captured component has a value; an empty one is 'absent'")
    if component_type in CORE_COMPONENT_TYPES and (component_type in DIGEST_COMPONENT_TYPES) != (digest_scheme is not None):
        raise ValueError("digest_scheme is given for base_weights and adapter, and for no other core component")
    if salt is None:
        return hash_fields(REASONER_COMPONENT_V1, [(STRING, component_type), (STRING, digest_scheme), (BYTES, bytes(value))])
    return hash_fields(REASONER_COMPONENT_SALTED_V1, [
        (STRING, component_type), (STRING, digest_scheme), (BYTES, _check_salt(salt)), (BYTES, bytes(value))])


# ── the descriptor ──────────────────────────────────────────────────────────

class ReasonerComponent(BaseModel):
    component_type: str
    capture_state: str
    digest_scheme: Optional[str] = None
    strength: Optional[str] = None
    commitment: Optional[str] = None
    salt_id: Optional[str] = None


def compute_component_entry_hash_v1(c: ReasonerComponent) -> str:
    if c.capture_state not in COMPONENT_STATES:
        raise ValueError(f"unknown capture_state {c.capture_state!r}")
    if c.capture_state == "captured":
        if c.commitment is None or c.strength not in STRENGTHS:
            raise ValueError("a captured component has a commitment and a strength")
    elif any(v is not None for v in (c.commitment, c.strength, c.salt_id, c.digest_scheme)):
        raise ValueError("a component that is not captured has no commitment, strength, salt_id or digest_scheme")
    return hash_fields(REASONER_COMPONENT_ENTRY_V1, [
        (STRING, c.component_type), (STRING, c.capture_state), (STRING, c.digest_scheme),
        (STRING, c.strength), (HASH, c.commitment), (HASH, c.salt_id)])


def compute_descriptor_hash_v1(author_kind: str, components: Iterable[ReasonerComponent] = ()) -> str:
    """The descriptor's own key. It holds no identifier, time or Episode, so
    one configuration under the same salts always gives one hash."""
    comps = sorted(components, key=lambda c: c.component_type.encode("utf-8"))
    types = [c.component_type for c in comps]
    if author_kind not in AUTHOR_KINDS:
        raise ValueError(f"unknown author_kind {author_kind!r}")
    if len(set(types)) != len(types):
        raise ValueError("a component type appears at most once")
    if author_kind == "agent":
        missing = CORE_COMPONENT_TYPES - set(types)
        if missing:
            raise ValueError(f"an agent descriptor lists every core component; missing {sorted(missing)}")
        unknown = [t for t in types if t not in CORE_COMPONENT_TYPES | OPTIONAL_COMPONENT_TYPES and "/" not in t]
        if unknown:
            raise ValueError(f"an added component type is written namespace/name: {unknown}")
    elif comps:
        raise ValueError(f"a {author_kind} descriptor lists no components")
    return hash_fields(REASONER_DESCRIPTOR_V1, [
        (STRING, author_kind), ((LIST, HASH), [compute_component_entry_hash_v1(c) for c in comps])])


def compare_component(a: Optional[ReasonerComponent], b: Optional[ReasonerComponent]) -> str:
    """How a verifier reads one component across two consecutive Segments by
    the same author. ``None`` means the descriptor does not list the type."""
    if a is None or b is None:
        return "not_comparable"
    states = {a.capture_state, b.capture_state}
    if "declared_incomplete" in states:
        return "unknown"
    if states == {"captured", "absent"}:
        return "changed"
    if states == {"absent"}:
        return "unchanged"
    if a.salt_id != b.salt_id or a.digest_scheme != b.digest_scheme:
        return "not_comparable"
    if a.commitment != b.commitment:
        return "changed"
    return "unchanged" if a.strength == b.strength else "evidence_changed"


def compare_descriptors(a: Optional[Iterable[ReasonerComponent]], b: Optional[Iterable[ReasonerComponent]]) -> dict:
    """Read every listed component. ``None`` is a NULL ``descriptor_hash``:
    nothing was recorded on that side, so nothing is comparable."""
    if a is None or b is None:
        return {"*": "not_comparable"}
    x, y = ({c.component_type: c for c in d} for d in (a, b))
    return {t: compare_component(x.get(t), y.get(t)) for t in sorted(set(x) | set(y))}


def model_reported_value(names: Iterable[str]) -> bytes:
    """The names the serving side returned: always a list, even of one."""
    distinct = sorted({unicodedata.normalize("NFC", n) for n in names})
    if not distinct:
        raise ValueError("no name was returned, so the component is not captured")
    return canonical_json(distinct)


def compute_weights_file_set_digest(files: Mapping[str, str]) -> str:
    """The ``file-set-sha3-256`` digest: ``{path: SHA3-256 of the file}`` for
    every file that holds weight tensors of the loaded model, and no other."""
    rows = {}
    for path, file_hash in files.items():
        name = unicodedata.normalize("NFC", path)
        if name in rows or any(part in ("", ".", "..") for part in name.split("/")):
            raise ValueError(f"path {path!r} is repeated, absolute, or has an empty, '.' or '..' part")
        rows[name] = file_hash
    if not rows:
        raise ValueError("a file set has at least one file")
    order = sorted(rows, key=lambda p: p.encode("utf-8"))
    return hash_fields(WEIGHTS_FILE_SET_V1, [((LIST, STRING), order), ((LIST, HASH), [rows[p] for p in order])])


def compute_evidence_hash_v1(entries: Iterable[Tuple[str, str, Optional[str]]]) -> str:
    """``(evidence_type, commitment, salt_id)`` for each piece of evidence about
    one run. ASTP does not vouch for any of it."""
    hashes = []
    for kind, commitment, salt_id in entries:
        if "/" not in kind or commitment is None:
            raise ValueError("evidence has a namespace/name type and a commitment")
        hashes.append(hash_fields(EXECUTION_EVIDENCE_ENTRY_V1, [(STRING, kind), (HASH, commitment), (HASH, salt_id)]))
    if not hashes:
        raise ValueError("no evidence is a NULL evidence_hash, not an empty list")
    return hash_fields(EXECUTION_EVIDENCE_V1, [((LIST, HASH), sorted(hashes))])


# ── a later claim about earlier Segments ────────────────────────────────────

def compute_reasoner_statement_hash_v1(
    first_segment_id: UUID, last_segment_id: UUID, subject_author_commitment: str, subject_author_salt_id: Optional[str],
    component_type: str, digest_scheme: Optional[str], strength: str, commitment: str, salt_id: Optional[str],
) -> str:
    """The ``content_hash`` of a statement Segment, or the ``record_hash`` of a
    statement codicil."""
    if strength not in STRENGTHS or commitment is None or subject_author_commitment is None:
        raise ValueError("a statement names its subject, a commitment and a strength")
    return hash_fields(REASONER_STATEMENT_V1, [
        (UUID_, first_segment_id), (UUID_, last_segment_id),
        (HASH, subject_author_commitment), (HASH, subject_author_salt_id),
        (STRING, component_type), (STRING, digest_scheme), (STRING, strength), (HASH, commitment), (HASH, salt_id)])


# ── the seal ────────────────────────────────────────────────────────────────

class SegmentSealInputV4(BaseModel):
    """The stored fields a version 4 seal reads, and nothing else. There is no
    author name here: the seal reproduces with or without one."""
    node_id: UUID
    node_type: str
    schema_version: str
    sequence_index: int
    content_hash: str
    parent_node_id: Optional[UUID] = None
    author_commitment: str
    author_salt_id: Optional[str] = None
    descriptor_hash: Optional[str] = None
    evidence_hash: Optional[str] = None


def segment_leaf_hash_v3(s: SegmentSealInputV4) -> str:
    return compute_leaf_hash_v3(s.node_id, s.node_type, s.schema_version, s.sequence_index, s.content_hash, s.parent_node_id,
                                author_commitment=s.author_commitment, author_salt_id=s.author_salt_id,
                                descriptor_hash=s.descriptor_hash, evidence_hash=s.evidence_hash)


def compute_exclusion_hash_v3(excluded_leaf_hashes: Iterable[str]) -> str:
    """The set of ``hash_version`` 3 leaf hashes of the EPHEMERAL Segments."""
    return hash_set(EXCLUSION_V3, excluded_leaf_hashes)


def compute_spine_root_sav4(segments: Iterable[SegmentSealInputV4]) -> str:
    """The version 2 tree over version 3 leaves in ``sequence_index`` order."""
    segs = sorted(segments, key=lambda s: s.sequence_index)
    if not segs:
        raise ValueError("an Episode with no non-ephemeral Segment has no spine root and cannot be sealed")
    if len({s.sequence_index for s in segs}) != len(segs):
        raise ValueError("duplicate sequence_index: the leaf order is not total")
    return compute_spine_root_sav2([segment_leaf_hash_v3(s) for s in segs])


class SealV4(BaseModel):
    episode_id: UUID
    spine_root: str
    signal_manifest_hash: str
    structural_manifest_hash: str
    exclusion_hash: str
    context_manifest_hash: str
    capture_posture: str
    context_entry_count: int
    episode_root_hash: str
    leaf_count: int
    spine_algorithm_version: int = SPINE_ALGORITHM_VERSION_4
    ordering_version: int = 2
    hash_version: int = 3


def compute_episode_seal_v4(
    episode_id: UUID, segments: Iterable[SegmentSealInputV4], *, capture_posture: str,
    context_entry_hashes: Iterable[str] = (), signal_content_hashes: Iterable[str] = (),
    ephemeral_segments: Iterable[SegmentSealInputV4] = (), structural_member_hashes: Iterable[str] = (),
) -> SealV4:
    """Seal an Episode under ``spine_algorithm_version`` 4 from stored fields.
    A caller holding context entries checks them first with
    ``context_v1.check_context_entries_sealable`` (G-41, G-42)."""
    if capture_posture not in CAPTURE_POSTURES:
        raise G41Violation("an Episode sealed under version 4 MUST carry a capture_posture")
    segs, entries = list(segments), list(context_entry_hashes)
    spine = compute_spine_root_sav4(segs)
    sig = compute_signal_manifest_hash_v2(signal_content_hashes)
    st = compute_structural_manifest_hash(structural_member_hashes)
    exc = compute_exclusion_hash_v3(segment_leaf_hash_v3(s) for s in ephemeral_segments)
    cm = compute_context_manifest_hash_v1(capture_posture, entries)
    return SealV4(
        episode_id=episode_id, spine_root=spine, signal_manifest_hash=sig, structural_manifest_hash=st, exclusion_hash=exc,
        context_manifest_hash=cm, capture_posture=capture_posture, context_entry_count=len(entries),
        episode_root_hash=compute_episode_root_hash_v3(episode_id, spine, sig, st, exc, cm), leaf_count=len(segs))
