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
"""Layer 3 nodes at ``schema_version`` 4.0.0 (SPEC 8.0.0 DRAFT, not ratified).

SPEC §21 Part V. The 3.0.0 nodes stay defined in
``astp.core.workflow_execution``.

Two things change. Content is committed to and not hashed directly, so it can be
erased without moving a node's hash. And Layer 3 gains shape: goals, branches,
forks, outcomes and merges. What a verifier concludes from them is in
``astp.core.layer3_shape``.
"""

import json
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Iterable, List, Optional, Tuple
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from astp.core.hash_canonical import canonical_value
from astp.core.schema import sha3_256
from astp.core.seal_v4 import _check_salt, compute_salt_id_v1
from astp.core.workflow_execution import ExecutionStatus, Layer3GovernanceError, PrecedesEdgeType, SkillStatus, WorkflowStatus
from astp.protocol.canonical_json import canonical_json
from astp.protocol.encoding import BYTES, STRING, hash_fields

LAYER_3_SCHEMA_VERSION_4 = "4.0.0"
LAYER3_CONTENT_V1 = b"LAYER3_CONTENT:v1:"
LAYER3_CONTENT_SALTED_V1 = b"LAYER3_CONTENT_SALTED:v1:"
LAYER3_METHOD_KEY_V1 = b"LAYER3_METHOD_KEY:v1:"

REASON_CODES = frozenset({
    "first_returned", "fresher", "more_authoritative", "agreement", "goal_required", "not_required", "result_sufficient",
    "stream_ended", "operator_decision", "other", "hedge", "compare", "divide_work"})
CONDITION_NAMES = frozenset({"rate_limited", "host_unreachable", "service_error", "resource_exhausted", "credential_expired"})


def _refuse(message: str) -> None:
    raise Layer3GovernanceError(message)


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# ── content that can be erased ──────────────────────────────────────────────

class Committed(_Record):
    """A commitment to content. ``ref`` points to the content and any salt; it
    is in no hash, and erasure clears it."""
    hash: str
    salt_id: Optional[str] = None
    ref: Optional[str] = None


def content_bytes(content: Any) -> bytes:
    """Text as UTF-8, anything else as canonical JSON (SPEC 5.1.2)."""
    return content.encode("utf-8") if isinstance(content, str) else canonical_json(content)


def commit_content(node_type: str, field: str, content: Any, *, salt: Optional[bytes], ref: Optional[str] = None) -> Committed:
    """``field`` is the path that an erasure event names: ``input_state``, or for a
    nested one ``conditions[0].value``. ``salt=None`` is the plain form. It is only
    for content the caller knows holds no personal data, so there is no default."""
    head, body = [(STRING, node_type), (STRING, field)], (BYTES, content_bytes(content))
    if salt is None:
        return Committed(hash=hash_fields(LAYER3_CONTENT_V1, head + [body]), ref=ref)
    return Committed(hash=hash_fields(LAYER3_CONTENT_SALTED_V1, head + [(BYTES, _check_salt(salt)), body]),
                     salt_id=compute_salt_id_v1(salt), ref=ref)


def opens(c: Committed, node_type: str, field: str, content: Any, salt: Optional[bytes]) -> bool:
    made = commit_content(node_type, field, content, salt=salt)
    return (made.hash, made.salt_id) == (c.hash, c.salt_id)


class MethodKey(_Record):
    """Equal for equal methods under one salt, and always salted."""
    hash: str
    salt_id: str


def compute_method_key(method: Any, episode_salt: bytes) -> MethodKey:
    return MethodKey(hash=hash_fields(LAYER3_METHOD_KEY_V1, [(BYTES, _check_salt(episode_salt)), (BYTES, content_bytes(method))]),
                     salt_id=compute_salt_id_v1(episode_salt))


def same_content(a, b) -> Optional[bool]:
    """Compare two commitments, or two method keys. None is "not comparable"."""
    return None if a is None or b is None or a.salt_id != b.salt_id else a.hash == b.hash


# ── vocabulary ──────────────────────────────────────────────────────────────

def _enum(name: str, values: str):
    return Enum(name, {v: v for v in values.split()}, type=str, module=__name__)


ErrorTypeV4 = _enum("ErrorTypeV4", "AGENT_ERROR TIMEOUT DEPENDENCY_FAILURE SKILL_ERROR UNKNOWN "
                                   "AUTHORIZATION_DENIED INVALID_INPUT CANCELLED OUTCOME_UNKNOWN")
FailureReason = _enum("FailureReason", "CAPTURED NOT_CAPTURED")
FailureScope = _enum("FailureScope", "METHOD ENVIRONMENT UNKNOWN")
DependencyKind = _enum("DependencyKind", "DATA CONTROL")
ShapeCapture = _enum("ShapeCapture", "RECORDED NOT_RECORDED")
BranchOrigin = _enum("BranchOrigin", "INITIAL ADDED")
BranchCondition = _enum("BranchCondition", "ALWAYS ON_FAILURE_OF ON_SUCCESS_OF")
ForkKind = _enum("ForkKind", "ALTERNATIVES DIVISION")
Sufficiency = _enum("Sufficiency", "ANY_OF ALL_OF FIRST_WINS")
OutcomeState = _enum("OutcomeState", "USED DISCARDED REJECTED ABANDONED FAILED NOT_RUN")
DecidedBy = _enum("DecidedBy", "AGENT HUMAN RUNNER")
MergeResolution = _enum("MergeResolution", "SELECTED COMBINED NONE UNRESOLVED")

# any other error_type goes with either status
_ERROR_STATUS = {"UNKNOWN": "FAILED", "AUTHORIZATION_DENIED": "FAILED", "INVALID_INPUT": "FAILED",
                 "OUTCOME_UNKNOWN": "INTERRUPTED"}


# ── parts of a node ─────────────────────────────────────────────────────────

class Trigger(_Record):
    subject: UUID
    status: ExecutionStatus


class WorkflowRef(_Record):
    episode_id: UUID
    workflow_id: UUID
    content_hash: str


class ServesBranch(_Record):
    """``episode_id`` is the branch's Episode, which may not be the workflow's."""
    episode_id: UUID
    branch_id: UUID
    content_hash: str


class Dependency(_Record):
    node_id: UUID
    kind: DependencyKind


class Condition(_Record):
    """Something observed about the environment. Not a judgement of cause."""
    name: str
    value: Committed
    observed_at: datetime


class Source(_Record):
    """Fixes which record in another Episode was judged, and at which point in its chain."""
    episode_id: UUID
    node_id: UUID
    content_hash: str
    audit_head: str


class MergeInput(_Record):
    branch_id: UUID
    outcome_id: Optional[UUID] = None
    sources: Tuple[Source, ...] = ()           # one for each of the branch's workflows in another Episode


class Conflict(_Record):
    """``values`` holds one value for each branch in ``between``, in that order.
    Every commitment here is salted, and each value under a salt of its own: equal
    ones would show which branches agreed. A NULL ``resolution`` was left open."""
    between: Tuple[UUID, ...]
    subject: Committed
    values: Tuple[Committed, ...]
    resolution: Optional[Committed] = None


# ── nodes ───────────────────────────────────────────────────────────────────
# Declaration order is preimage order. NOT_HASHED names what is left out.

class Layer3Node(_Record):
    node_id: UUID
    node_type: str
    schema_version: str = LAYER_3_SCHEMA_VERSION_4


class WorkflowDeclarationV4(Layer3Node):
    node_type: str = "WorkflowDeclaration"
    episode_id: UUID
    intention_id: Optional[UUID] = None
    mandate_id: Optional[UUID] = None
    workflow_name: str
    workflow_version: str = "1.0.0"
    declared_by: str
    declared_at: datetime
    input_context: Optional[Committed] = None
    expected_outputs: Optional[Committed] = None
    timeout_ms: Optional[int] = None
    serves_branch: Optional[ServesBranch] = None
    shape_capture: ShapeCapture
    status: WorkflowStatus = WorkflowStatus.DECLARED
    status_updated_at: Optional[datetime] = None
    error_detail: Optional[Committed] = None


class ExecutionNodeV4(Layer3Node):
    node_type: str = "ExecutionNode"
    workflow_id: UUID
    episode_id: UUID
    sequence_index: int
    step_name: str
    agent_id: str
    executed_at: datetime
    duration_ms: Optional[int] = None
    issued_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    input_state: Optional[Committed] = None
    output_state: Optional[Committed] = None
    status: ExecutionStatus
    error_detail: Optional[Committed] = None
    error_type: Optional[ErrorTypeV4] = None
    branch_id: Optional[UUID] = None
    batch_id: Optional[UUID] = None
    issue_index: Optional[int] = None
    retry_of: Optional[UUID] = None
    late_result_of: Optional[UUID] = None      # the INTERRUPTED step whose call this result belongs to
    depends_on: Optional[Tuple[Dependency, ...]] = None
    depends_on_complete: Optional[bool] = None
    descriptor_hash: Optional[str] = None
    evidence_hash: Optional[str] = None
    failure_reason: Optional[FailureReason] = None
    failure_scope: Optional[FailureScope] = None
    conditions: Optional[Tuple[Condition, ...]] = None


class SkillInvocationV4(Layer3Node):
    node_type: str = "SkillInvocation"
    execution_node_id: UUID
    workflow_id: UUID
    episode_id: UUID
    skill_id: str
    skill_source: str
    skill_version: Optional[str] = None
    invoked_by: str
    invoked_at: Optional[datetime] = None
    duration_ms: Optional[int] = None
    input_parameters: Optional[Committed] = None
    output_result: Optional[Committed] = None
    status: SkillStatus
    error_detail: Optional[Committed] = None
    error_type: Optional[ErrorTypeV4] = None
    failure_reason: Optional[FailureReason] = None
    failure_scope: Optional[FailureScope] = None
    conditions: Optional[Tuple[Condition, ...]] = None
    registry_id: Optional[UUID] = None


class _ShapeNode(Layer3Node):
    workflow_id: UUID
    episode_id: UUID
    declared_by: str
    declared_at: datetime


class ExecutionGoal(_ShapeNode):
    node_type: str = "ExecutionGoal"
    statement: Committed
    required: bool
    constraints: Optional[Committed] = None
    parent_branch_id: Optional[UUID] = None    # the branch that split into this goal


class ExecutionBranch(_ShapeNode):
    """One planned approach to one goal. It needs no fork."""
    node_type: str = "ExecutionBranch"
    goal_id: UUID
    fork_id: Optional[UUID] = None
    branch_index: Optional[int] = None
    origin: BranchOrigin
    method: Committed
    method_key: MethodKey
    delivers: bool
    condition: BranchCondition = BranchCondition.ALWAYS
    condition_branch: Optional[UUID] = None
    trigger: Optional[Trigger] = None
    covers_steps: Tuple[UUID, ...] = ()
    covers_workflows: Tuple[WorkflowRef, ...] = ()


class ExecutionFork(_ShapeNode):
    node_type: str = "ExecutionFork"
    fork_kind: ForkKind
    sufficiency: Sufficiency
    forked_from: Tuple[UUID, ...] = ()
    initial_branches: Tuple[UUID, ...]
    reason_code: Optional[str] = None
    reason_text: Optional[Committed] = None


class BranchOutcome(_ShapeNode):
    node_type: str = "BranchOutcome"
    branch_id: UUID
    state: OutcomeState
    decided_by_kind: DecidedBy
    hitl_event_id: Optional[UUID] = None
    trigger: Optional[Trigger] = None
    reason_code: Optional[str] = None          # required unless a trigger is given
    reason_text: Optional[Committed] = None
    evidence: Tuple[UUID, ...] = ()


class ExecutionMerge(_ShapeNode):
    node_type: str = "ExecutionMerge"
    goal_id: UUID
    resolves: Optional[UUID] = None
    branches: Tuple[MergeInput, ...]
    resolution: MergeResolution
    conflicts: Tuple[Conflict, ...] = ()
    trigger: Optional[Trigger] = None
    reason_code: Optional[str] = None          # required unless a trigger is given
    reason_text: Optional[Committed] = None


NODE_TYPES = {c.model_fields["node_type"].default: c for c in (
    WorkflowDeclarationV4, ExecutionNodeV4, SkillInvocationV4, ExecutionGoal, ExecutionBranch, ExecutionFork, BranchOutcome,
    ExecutionMerge)}
NOT_HASHED = {"WorkflowDeclaration": ("status", "status_updated_at", "error_detail"), "SkillInvocation": ("registry_id",)}


# ── what may be written ─────────────────────────────────────────────────────

def _check_code(code: Optional[str], registered: frozenset, what: str) -> None:
    if code is not None and code not in registered and not all(code.partition("/")):
        _refuse(f"{what} {code!r} is neither registered nor namespace/name")


def _check_failure(n) -> None:
    """The same rules for a step and a skill (SPEC §21 §19)."""
    if n.status.value == "COMPLETED":
        if any(v is not None for v in (n.error_type, n.error_detail, n.failure_reason, n.failure_scope)):
            _refuse("a COMPLETED record carries no error and no failure field")
        return
    if n.error_type is None or n.failure_reason is None:
        _refuse("a record that is not COMPLETED needs error_type, and failure_reason to say whether the reason was captured")
    if n.failure_reason is FailureReason.CAPTURED and n.error_detail is None:
        _refuse("failure_reason CAPTURED needs error_detail")
    if _ERROR_STATUS.get(n.error_type.value, n.status.value) != n.status.value:
        _refuse(f"error_type {n.error_type.value} does not go with status {n.status.value}")


def _check_duration(n, issued: Optional[datetime]) -> None:
    if n.duration_ms is not None and issued is None:
        _refuse("duration_ms is measured from an issue that was not observed")
    if n.duration_ms is not None and n.status.value == "INTERRUPTED":
        _refuse("an interrupted call has no observed outcome, so no duration_ms")


def _check_step(n: ExecutionNodeV4) -> None:
    _check_failure(n)
    _check_duration(n, n.issued_at)
    if n.issue_index is not None and n.batch_id is None:
        _refuse("issue_index is a position in a batch")
    if n.retry_of == n.node_id:
        _refuse("a step cannot retry itself")
    if n.late_result_of is not None and (n.late_result_of == n.node_id or n.retry_of is not None):
        _refuse("a late result belongs to an earlier step, and is not a retry of it")
    if n.depends_on is None and n.depends_on_complete is not None:
        _refuse("depends_on_complete describes a depends_on list, which is not stated")


def _check_skill(n: SkillInvocationV4) -> None:
    _check_failure(n)
    _check_duration(n, n.invoked_at)


def _check_branch(n: ExecutionBranch) -> None:
    if (n.condition is BranchCondition.ALWAYS) != (n.condition_branch is None) or n.condition_branch == n.node_id:
        _refuse("condition_branch names another branch, and is given unless the condition is ALWAYS")
    if (n.origin is BranchOrigin.INITIAL and n.fork_id is not None) != (n.branch_index is not None):
        _refuse("branch_index is the position of an INITIAL branch on a fork; any other branch has none")
    if len(set(n.covers_steps)) != len(n.covers_steps) or len({w.workflow_id for w in n.covers_workflows}) != len(n.covers_workflows):
        _refuse("a branch covers the same work twice")


def _check_fork(n: ExecutionFork) -> None:
    if len(set(n.initial_branches)) < 2 or len(set(n.initial_branches)) != len(n.initial_branches):
        _refuse("a fork has at least two different initial branches")
    if n.fork_kind is ForkKind.DIVISION and n.sufficiency is not Sufficiency.ALL_OF:
        _refuse("a DIVISION needs every part")
    _check_code(n.reason_code, REASON_CODES, "reason_code")


def _check_reason(n) -> None:
    if n.reason_code is None and n.trigger is None:
        _refuse("a decision gives a reason_code, a trigger or both")
    _check_code(n.reason_code, REASON_CODES, "reason_code")


def _check_outcome(n: BranchOutcome) -> None:
    if n.hitl_event_id is not None and n.decided_by_kind is not DecidedBy.HUMAN:
        _refuse("a gate is named only where a human decided")
    _check_reason(n)


def _check_merge(n: ExecutionMerge) -> None:
    ids = [b.branch_id for b in n.branches]
    if len(set(ids)) != len(ids) or n.resolves == n.node_id:
        _refuse("a merge lists each branch once and does not resolve itself")
    if n.resolves is not None and n.resolution is MergeResolution.UNRESOLVED:
        _refuse("a merge that settles another is not itself UNRESOLVED")
    for c in n.conflicts:
        if len(c.between) < 2 or len(set(c.between)) != len(c.between) or len(c.values) != len(c.between) or not set(c.between) <= set(ids):
            _refuse("a conflict keeps one value for each of at least two of the merge's branches")
        if c.resolution is None and n.resolution is not MergeResolution.UNRESOLVED:
            _refuse("a conflict left open makes the merge UNRESOLVED")
        salts = [v.salt_id for v in c.values]
        if None in (c.subject.salt_id, *salts, c.resolution.salt_id if c.resolution else "") or len(set(salts)) != len(salts):
            _refuse("the commitments of a conflict are salted, and each value under a salt of its own")
    _check_reason(n)


_CHECKS: "dict[str, Callable]" = {
    "ExecutionNode": _check_step, "SkillInvocation": _check_skill, "ExecutionBranch": _check_branch, "ExecutionFork": _check_fork,
    "BranchOutcome": _check_outcome, "ExecutionMerge": _check_merge}


def check_node(node: Layer3Node) -> None:
    """Refuse a node that contradicts itself. Raises ``Layer3GovernanceError``."""
    if type(node) is not NODE_TYPES.get(node.node_type) or node.schema_version != LAYER_3_SCHEMA_VERSION_4:
        _refuse(f"{node.node_type} {node.schema_version} is not a {type(node).__name__}")
    for c in getattr(node, "conditions", None) or ():
        _check_code(c.name, CONDITION_NAMES, "condition")
    _CHECKS.get(node.node_type, lambda n: None)(node)


def check_fork_commit(fork: ExecutionFork, branches: List[ExecutionBranch]) -> None:
    """A fork is written together with all its initial branches, or not at all."""
    check_node(fork)
    if [b.node_id for b in branches] != list(fork.initial_branches):
        _refuse("a fork is committed with exactly its initial branches, in order")
    for i, b in enumerate(branches):
        check_node(b)
        if b.fork_id != fork.node_id or b.origin is not BranchOrigin.INITIAL or b.branch_index != i:
            _refuse("an initial branch names its fork, is INITIAL and carries its position")
        if (b.goal_id, b.workflow_id, b.episode_id) != (branches[0].goal_id, fork.workflow_id, fork.episode_id):
            _refuse("the branches of a fork share its workflow, its Episode and one goal")


# ── content hash ────────────────────────────────────────────────────────────

def _canon(value: Any) -> Any:
    if isinstance(value, Committed):
        return {"hash": value.hash, "salt_id": value.salt_id}
    if isinstance(value, BaseModel):
        return {f: _canon(getattr(value, f)) for f in type(value).model_fields}
    if isinstance(value, (list, tuple)):
        return [_canon(v) for v in value]
    if isinstance(value, datetime) and value.tzinfo is None:
        _refuse("every time on a 4.0.0 node carries a UTC offset")
    return canonical_value(value)


def hashed_fields(node_type: str) -> Tuple[str, ...]:
    return tuple(f for f in NODE_TYPES[node_type].model_fields if f not in NOT_HASHED.get(node_type, ()))


def compute_layer3_content_hash_v4(node: Layer3Node) -> str:
    """The reference byte form: compact JSON in field order (SPEC 21, section 8).
    A ``ref`` is never in it, so erasure does not move the hash."""
    check_node(node)
    doc = {f: _canon(getattr(node, f)) for f in hashed_fields(node.node_type)}
    return sha3_256(json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


# ── erasure ─────────────────────────────────────────────────────────────────

def _clear(value: Any, hit: Callable[[Committed], bool], path: str, found: List[Tuple[str, str]]) -> Any:
    if isinstance(value, Committed):
        if value.ref is None or not hit(value):
            return value
        found.append((path, value.hash))
        return value.model_copy(update={"ref": None})
    if isinstance(value, BaseModel):
        return value.model_copy(update={f: _clear(getattr(value, f), hit, f"{path}.{f}" if path else f, found)
                                        for f in type(value).model_fields})
    if isinstance(value, tuple):
        return tuple(_clear(v, hit, f"{path}[{i}]", found) for i, v in enumerate(value))
    return value


def erase_content(nodes: List[Layer3Node], target: Committed) -> Tuple[List[Layer3Node], List[Tuple[UUID, str, str]]]:
    """Clear every ``ref`` that depends on the target's salt, or on its hash if it
    is plain. Returns the nodes, and ``(node_id, field, hash)`` for each field.

    The order is that of SPEC §21 §14: write ``LAYER3_ERASURE_STARTED`` with these
    fields, destroy the salt, destroy the content, store the nodes returned here,
    then write one ``LAYER3_CONTENT_ERASED`` for each field."""
    def hit(c: Committed) -> bool:
        return c.salt_id == target.salt_id and (target.salt_id is not None or c.hash == target.hash)
    out, events = [], []
    for n in nodes:
        found: List[Tuple[str, str]] = []
        out.append(_clear(n, hit, "", found))
        events += [(n.node_id, path, h) for path, h in found]
    return out, events


# ── audit deltas ────────────────────────────────────────────────────────────
# These go into the audit chain, which is hashed and never erased. They carry
# commitments, never content and never a ``ref``.

class ContentCommitment(_Record):
    hash: str
    salt_id: Optional[str] = None


def for_audit(c: Optional[Committed]) -> Optional[ContentCommitment]:
    return None if c is None else ContentCommitment(hash=c.hash, salt_id=c.salt_id)


class PrecededBy(_Record):
    node_id: UUID
    edge_type: Optional[PrecedesEdgeType] = None


class _Event(_Record):
    cia_identifier: str
    workflow_id: UUID
    episode_id: UUID


class _Created(_Event):
    content_hash: str


class GoalDeclared(_Created):
    goal_id: UUID
    required: bool
    parent_branch_id: Optional[UUID] = None


class ExecutionBranchDeclared(_Created):
    branch_id: UUID
    goal_id: UUID
    fork_id: Optional[UUID] = None
    origin: BranchOrigin
    condition_branch: Optional[UUID] = None
    covers_steps: Tuple[UUID, ...] = ()
    covers_workflows: Tuple[WorkflowRef, ...] = ()


class ExecutionForkDeclared(_Created):
    fork_id: UUID
    initial_branches: Tuple[UUID, ...]


class BranchOutcomeRecorded(_Created):
    outcome_id: UUID
    branch_id: UUID
    state: OutcomeState
    decided_by_kind: DecidedBy
    reason_code: Optional[str] = None


class ExecutionMerged(_Created):
    merge_id: UUID
    goal_id: UUID
    resolution: MergeResolution
    resolves: Optional[UUID] = None
    reason_code: Optional[str] = None


class ExecutionRecordedV4(_Created):
    execution_node_id: UUID
    sequence_index: int
    agent_id: str
    status: ExecutionStatus
    executed_at: datetime
    branch_id: Optional[UUID] = None
    preceded_by: Tuple[PrecededBy, ...]
    observation_declaration: Optional[int] = None


class WorkflowClosedV4(_Event):
    final_status: WorkflowStatus
    status_updated_at: datetime
    error_detail: Optional[ContentCommitment] = None
    unrecorded_calls: Optional[int]            # issued calls with no step; None is "not known", and is said, not defaulted


class ErasureTarget(_Record):
    node_id: UUID
    field: str
    hash: str


class Layer3ErasureStarted(_Record):
    """Written before anything is destroyed. It is what tells an interrupted
    erasure from lost content, and what a repeat works from."""
    cia_identifier: str
    erasure_id: UUID
    targets: Tuple[ErasureTarget, ...]
    started_at: datetime
    erasure_authority: str
    erasure_request_id: str


class Layer3ContentErased(_Record):
    cia_identifier: str
    erasure_id: UUID
    node_id: UUID
    field: str
    hash: str
    erased_at: datetime
    erasure_authority: str
    erasure_request_id: str


_EVENTS = {"ExecutionGoal": ("GOAL_DECLARED", GoalDeclared, "goal_id"),
           "ExecutionBranch": ("EXECUTION_BRANCH_DECLARED", ExecutionBranchDeclared, "branch_id"),
           "ExecutionFork": ("EXECUTION_FORK_DECLARED", ExecutionForkDeclared, "fork_id"),
           "BranchOutcome": ("BRANCH_OUTCOME_RECORDED", BranchOutcomeRecorded, "outcome_id"),
           "ExecutionMerge": ("EXECUTION_MERGED", ExecutionMerged, "merge_id"),
           "ExecutionNode": ("EXECUTION_RECORDED", ExecutionRecordedV4, "execution_node_id")}


def creation_event(node: Layer3Node, cia_identifier: str, **extra) -> Tuple[str, _Created]:
    """The audit event for a new node, filled from the node itself."""
    name, model, own_id = _EVENTS[node.node_type]
    values = {f: getattr(node, f) for f in model.model_fields if hasattr(node, f)}
    return name, model(**{**values, own_id: node.node_id, "content_hash": compute_layer3_content_hash_v4(node),
                          "cia_identifier": cia_identifier, **extra})


def unfinished_erasure(started: Layer3ErasureStarted, erased: Iterable[Layer3ContentErased]) -> Tuple[ErasureTarget, ...]:
    """The fields of a started erasure that have no ``LAYER3_CONTENT_ERASED`` yet."""
    done = {(e.node_id, e.field) for e in erased if e.erasure_id == started.erasure_id}
    return tuple(t for t in started.targets if (t.node_id, t.field) not in done)
