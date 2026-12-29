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
"""Human gates raised under SPEC 8.0.0 (DRAFT, not ratified).

SPEC §4.6. The node hash binds
both phases' signatures, so the Episode root commits them. The context and the
rationale enter as salted commitments, so either can be erased and the gate
still seals and verifies. A gate raised earlier keeps ``HITL_NODE:v2:``.
"""

from datetime import datetime
from typing import Dict, Optional, Tuple
from uuid import UUID

from pydantic import BaseModel

from astp.core.seal_v2 import compute_hitl_context_hash_v2, compute_hitl_node_hash_v2, compute_hitl_resolution_hash_v2
from astp.core.seal_v4 import _check_salt
from astp.protocol.encoding import BYTES, HASH, LIST, STRING, TIMESTAMP, UUID_, hash_fields
from astp.protocol.errors import GovernanceViolation
from astp.protocol.signatures import SignatureEntry, check_signed_phase, compute_signature_entry_hash_v1

HITL_TEXT_V1 = b"HITL_TEXT:v1:"
HITL_CONTEXT_V3 = b"HITL_CONTEXT:v3:"
HITL_RESOLUTION_V3 = b"HITL_RESOLUTION:v3:"
HITL_NODE_V3 = b"HITL_NODE:v3:"
TERMINAL = frozenset({"RESOLVED", "TIMED_OUT", "ESCALATED"})


def compute_hitl_text_commitment(hitl_event_id: UUID, field: str, salt: bytes, content: str) -> str:
    if field not in ("context_json", "rationale"):
        raise ValueError(f"{field!r} is not a gate text")
    return hash_fields(HITL_TEXT_V1, [(UUID_, hitl_event_id), (STRING, field), (BYTES, _check_salt(salt)), (STRING, content)])


class GateV3(BaseModel):
    """The stored fields a version 3 gate's hashes read, and the two texts with
    their salts, which are in no hash and are None once erased."""
    hitl_event_id: UUID
    hitl_request_id: str
    episode_id: UUID
    gate_type: str
    requesting_agent: str
    invoked_at: datetime
    context_commitment: str
    status: str = "INVOKED"
    decision: Optional[str] = None
    resolved_by: Optional[str] = None
    resolved_at: Optional[datetime] = None
    rationale_commitment: Optional[str] = None
    invocation_signatures: Tuple[SignatureEntry, ...] = ()
    resolution_signatures: Tuple[SignatureEntry, ...] = ()
    context_json: Optional[str] = None
    context_salt: Optional[bytes] = None
    rationale: Optional[str] = None
    rationale_salt: Optional[bytes] = None


def raise_gate(*, context_json: str, context_salt: bytes, **fields) -> GateV3:
    commitment = compute_hitl_text_commitment(fields["hitl_event_id"], "context_json", context_salt, context_json)
    return GateV3(**fields, context_commitment=commitment, context_json=context_json, context_salt=context_salt)


def resolve_gate(gate: GateV3, *, status: str, decision: str, resolved_by: str, resolved_at: datetime,
                 rationale: Optional[str] = None, rationale_salt: Optional[bytes] = None) -> GateV3:
    """The one transition (G-17). An empty rationale is no rationale. Resolution
    signatures are made over the result and stored with it in the same write."""
    if gate.status != "INVOKED" or status not in TERMINAL:
        raise GovernanceViolation(f"a gate goes once from INVOKED to a terminal state, not from {gate.status} to {status} (G-17)")
    if rationale and rationale_salt is None:
        raise ValueError("a rationale is always salted")
    if rationale and rationale_salt == gate.context_salt:
        raise ValueError("the two texts of a gate have a salt each")
    update = dict(status=status, decision=decision, resolved_by=resolved_by, resolved_at=resolved_at)
    if rationale:
        update.update(rationale=rationale, rationale_salt=rationale_salt, rationale_commitment=compute_hitl_text_commitment(
            gate.hitl_event_id, "rationale", rationale_salt, rationale))
    return gate.model_copy(update=update)


def compute_hitl_context_hash_v3(g: GateV3) -> str:
    return hash_fields(HITL_CONTEXT_V3, [
        (UUID_, g.hitl_event_id), (STRING, g.hitl_request_id), (UUID_, g.episode_id), (STRING, g.gate_type),
        (STRING, g.requesting_agent), (TIMESTAMP, g.invoked_at), (HASH, g.context_commitment)])


def compute_hitl_resolution_hash_v3(g: GateV3) -> str:
    if g.status not in TERMINAL or None in (g.decision, g.resolved_by, g.resolved_at):
        raise ValueError("a gate that is not concluded has no resolution hash")
    return hash_fields(HITL_RESOLUTION_V3, [
        (UUID_, g.hitl_event_id), (STRING, g.decision), (STRING, g.resolved_by), (TIMESTAMP, g.resolved_at),
        (HASH, g.rationale_commitment)])


def check_gate_texts(g: GateV3, tombstoned: frozenset = frozenset()) -> Dict[str, str]:
    """What can be said of each text. ``tombstoned`` holds the commitments named
    by ``gate_text`` tombstones. Nothing here is a failure of the gate's hashes."""
    out = {}
    for field, commitment, text, salt in (("context_json", g.context_commitment, g.context_json, g.context_salt),
                                          ("rationale", g.rationale_commitment, g.rationale, g.rationale_salt)):
        if commitment is None:
            out[field] = "none given" if text is None else "text does not match its commitment"
        elif text is None or salt is None:
            out[field] = "content no longer available" if commitment in tombstoned else "content missing, no erasure recorded"
        else:
            same = compute_hitl_text_commitment(g.hitl_event_id, field, salt, text) == commitment
            out[field] = "matches" if same else "text does not match its commitment"
    return out


def check_gate_signatures(g: GateV3) -> Dict[str, str]:
    out = {"invocation": check_signed_phase(compute_hitl_context_hash_v3(g), g.invocation_signatures)}
    if g.status in TERMINAL:
        out["resolution"] = check_signed_phase(compute_hitl_resolution_hash_v3(g), g.resolution_signatures)
    return out


def compute_hitl_node_hash_v3(g: GateV3) -> str:
    context, resolution = compute_hitl_context_hash_v3(g), compute_hitl_resolution_hash_v3(g)
    return hash_fields(HITL_NODE_V3, [
        (HASH, context), (HASH, resolution),
        ((LIST, HASH), sorted(compute_signature_entry_hash_v1(context, e) for e in g.invocation_signatures)),
        ((LIST, HASH), sorted(compute_signature_entry_hash_v1(resolution, e) for e in g.resolution_signatures))])


def gate_member_hash(g: GateV3) -> str:
    """The structural manifest member for the seal. It never needs a text, and
    refuses one that is present and does not match."""
    if "text does not match its commitment" in check_gate_texts(g).values():
        raise GovernanceViolation("a gate text does not match its commitment; the Episode cannot be sealed")
    if "invalid" in check_gate_signatures(g).values():
        raise GovernanceViolation("a gate carries a signature that does not verify; the Episode cannot be sealed")
    return compute_hitl_node_hash_v3(g)


def erase_gate_text(g: GateV3, field: str) -> GateV3:
    """Clear one text and its salt. No hash moves. The caller destroys the salt
    first, then the text, in every copy, and then writes the tombstone."""
    if g.status not in TERMINAL:
        raise GovernanceViolation("a pending gate must be concluded before its text is erased (G-17)")
    names = {"context_json": ("context_json", "context_salt"), "rationale": ("rationale", "rationale_salt")}[field]
    return g.model_copy(update=dict.fromkeys(names))


# ── gates raised before 8.0.0 ───────────────────────────────────────────────

RECOMPUTED, NOT_RECOMPUTABLE = "recomputed", "not recomputable, text erased"


class OlderGate(BaseModel):
    """The stored fields of a gate raised before 8.0.0. Its texts and its
    resolver's name enter its hashes as they are, so clearing one means that the
    hash can no longer be computed. ``context_hash_v2`` and ``resolution_hash_v2``
    are written by the erasure, before anything is cleared."""
    hitl_event_id: UUID
    hitl_request_id: str
    episode_id: UUID
    gate_type: str
    requesting_agent: str
    invoked_at: datetime
    status: str
    decision: Optional[str] = None
    resolved_by: Optional[str] = None
    resolved_at: Optional[datetime] = None
    context_json: Optional[str] = None
    rationale: Optional[str] = None
    context_hash_v2: Optional[str] = None
    resolution_hash_v2: Optional[str] = None


def _older_context_hash(g: OlderGate) -> str:
    if g.context_json is None:
        raise GovernanceViolation("this gate has no stored context, so it cannot be sealed under version 2 or later")
    return compute_hitl_context_hash_v2(g.hitl_request_id, g.episode_id, g.gate_type, g.requesting_agent, g.invoked_at, g.context_json)


def _older_resolution_hash(g: OlderGate) -> str:
    if None in (g.decision, g.resolved_by, g.resolved_at):
        raise GovernanceViolation("this gate has no complete resolution, so it cannot be sealed under version 2 or later")
    return compute_hitl_resolution_hash_v2(g.hitl_event_id, g.decision, g.resolved_by, g.resolved_at, g.rationale)


def erase_older_gate_field(g: OlderGate, field: str) -> Tuple[OlderGate, str]:
    """Clear one field, and return the ``target_hash`` of its tombstone. The hash
    of its phase is stored in the same write, because it cannot be computed later."""
    if g.status not in TERMINAL:
        raise GovernanceViolation("a pending gate must be concluded before its text is erased (G-17)")
    stored, compute = {"context_json": ("context_hash_v2", _older_context_hash), "rationale": ("resolution_hash_v2", _older_resolution_hash),
                       "resolved_by": ("resolution_hash_v2", _older_resolution_hash)}[field]
    target = getattr(g, stored) or compute(g)
    return g.model_copy(update={stored: target, field: None}), target


def older_gate_member(g: OlderGate, erased: frozenset = frozenset()) -> Tuple[str, str]:
    """The ``HITL_NODE:v2:`` member and how it was found. ``erased`` holds the
    ``target_hash`` of every ``gate_text`` erasure that has started for this gate.
    A stored hash is used for those phases and for no other."""
    phases, report = [], RECOMPUTED
    for stored, compute in ((g.context_hash_v2, _older_context_hash), (g.resolution_hash_v2, _older_resolution_hash)):
        if stored is not None and stored in erased:
            phases.append(stored)
            report = NOT_RECOMPUTABLE
        else:
            phases.append(compute(g))
    return compute_hitl_node_hash_v2(*phases), report
