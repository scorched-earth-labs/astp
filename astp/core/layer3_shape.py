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
"""What a verifier can conclude from Layer 3 shape (SPEC 8.0.0 DRAFT, not ratified).

SPEC §21 §15 to §17. Everything
here is derived from stored nodes and from the order of their audit events.
Nothing is stored, and nothing is assumed: where the record cannot show
something, the answer is None or a named finding, never a guess.
"""

from dataclasses import dataclass, field
from itertools import combinations
from typing import Dict, List, NamedTuple, Optional, Set, Tuple
from uuid import UUID

from astp.core.layer3_v4 import (
    BranchCondition, BranchOrigin, BranchOutcome, DependencyKind, ExecutionBranch, ExecutionFork, ExecutionGoal, ExecutionMerge,
    ExecutionNodeV4, ForkKind, Layer3Node, MergeResolution, OutcomeState, ShapeCapture, Sufficiency, WorkflowDeclarationV4,
    compute_layer3_content_hash_v4, same_content)
from astp.core.workflow_execution import ExecutionStatus, Layer3GovernanceError, WorkflowStatus


class Finding(NamedTuple):
    code: str
    subject: UUID
    detail: str = ""


class Position(NamedTuple):
    """Where a node's creation event sits. Two positions compare only within one chain."""
    chain: str
    sequence: int


@dataclass
class ShapeRecord:
    """Every stored node a verifier could reach. ``stored_hashes`` and ``audit``
    are keyed by node id; a node missing from ``audit`` has no known position."""
    nodes: List[Layer3Node]
    stored_hashes: Dict[UUID, str] = field(default_factory=dict)
    audit: Dict[UUID, Position] = field(default_factory=dict)
    gates: Optional[Dict[UUID, str]] = None                # each gate's status; None: out of reach, so none is judged
    unrecorded_calls: Dict[UUID, Optional[int]] = field(default_factory=dict)     # from WORKFLOW_CLOSED, by workflow
    unreachable: Set[UUID] = field(default_factory=set)    # Episodes whose steps the verifier could not read

    def __post_init__(self) -> None:
        def of(kind):
            return {n.node_id: n for n in self.nodes if isinstance(n, kind)}
        self.workflows: Dict[UUID, WorkflowDeclarationV4] = of(WorkflowDeclarationV4)
        self.steps: Dict[UUID, ExecutionNodeV4] = of(ExecutionNodeV4)
        self.goals: Dict[UUID, ExecutionGoal] = of(ExecutionGoal)
        self.branches: Dict[UUID, ExecutionBranch] = of(ExecutionBranch)
        self.forks: Dict[UUID, ExecutionFork] = of(ExecutionFork)
        self.outcomes: Dict[UUID, BranchOutcome] = of(BranchOutcome)
        self.merges: Dict[UUID, ExecutionMerge] = of(ExecutionMerge)

    def before(self, a: UUID, b: UUID) -> Optional[bool]:
        x, y = self.audit.get(a), self.audit.get(b)
        return None if x is None or y is None or x.chain != y.chain else x.sequence < y.sequence

    def outcome_of(self, branch_id: UUID) -> Optional[BranchOutcome]:
        return next((o for o in self.outcomes.values() if o.branch_id == branch_id), None)

    def goal_branches(self, goal_id: UUID) -> List[ExecutionBranch]:
        return [b for b in self.branches.values() if b.goal_id == goal_id]


# ── membership and order ────────────────────────────────────────────────────

def _workflows_of(r: ShapeRecord, b: ExecutionBranch) -> Dict[UUID, str]:
    out = {w.node_id: "serves" for w in r.workflows.values() if w.serves_branch and w.serves_branch.branch_id == b.node_id}
    out.update({w.workflow_id: "covers" for w in b.covers_workflows})
    return out


def branch_steps(r: ShapeRecord, branch_id: UUID, _seen: Optional[Set[UUID]] = None) -> Dict[UUID, str]:
    """Each step of a branch, with how it belongs: ``direct``, ``retroactive``
    (claimed after it was written), ``served`` or ``nested``."""
    seen = _seen if _seen is not None else set()
    if branch_id in seen or branch_id not in r.branches:
        return {}
    seen.add(branch_id)
    b, out = r.branches[branch_id], {}
    for goal in r.goals.values():
        if goal.parent_branch_id == branch_id:
            for inner in r.goal_branches(goal.node_id):
                out.update({s: "nested" for s in branch_steps(r, inner.node_id, seen)})
    for w, how in _workflows_of(r, b).items():
        out.update({s.node_id: "served" if how == "serves" else "retroactive" for s in r.steps.values() if s.workflow_id == w})
    out.update({s: "retroactive" for s in b.covers_steps})
    out.update({s.node_id: "direct" for s in r.steps.values() if s.branch_id == branch_id})
    return out


def declared_before_it_ran(r: ShapeRecord, branch_id: UUID) -> Optional[bool]:
    """None where the record cannot show it. A workflow that names the branch by
    its hash shows it without audit order, which does not exist between chains."""
    answers = []
    for step, how in branch_steps(r, branch_id).items():
        if how == "retroactive":
            return False
        if how == "served":
            s = r.workflows[r.steps[step].workflow_id].serves_branch
            answers.append(True if s.content_hash == compute_layer3_content_hash_v4(r.branches[branch_id]) else None)
        else:
            answers.append(r.before(branch_id, step))
    return False if False in answers else None if None in answers else True


def condition_was_planned(r: ShapeRecord, branch_id: UUID) -> Optional[bool]:
    """A condition is a plan only if it was declared before the work it waits on."""
    b = r.branches[branch_id]
    own = declared_before_it_ran(r, branch_id)
    if b.condition is BranchCondition.ALWAYS:
        return own
    answers = [own] + [r.before(branch_id, s) for s in branch_steps(r, b.condition_branch)]
    return False if False in answers else None if None in answers else True


# ── conclusions ─────────────────────────────────────────────────────────────

def accounted_for(r: ShapeRecord, goal_id: UUID) -> Tuple[bool, List[str]]:
    """Whether every declared approach to one goal is accounted for, and if not,
    why. It never shows that nothing else was tried: an attempt that nobody
    declared or wrote leaves no trace."""
    goal, why = r.goals[goal_id], []
    branches = r.goal_branches(goal_id)
    if not branches:
        why.append("the goal has no declared branch")
    if not any(m.goal_id == goal_id for m in r.merges.values()):
        why.append("the goal has no merge, so a branch can still be added")
    involved = {goal.workflow_id} | {b.workflow_id for b in branches}
    for b in branches:
        involved |= set(_workflows_of(r, b)) | {r.steps[s].workflow_id for s in branch_steps(r, b.node_id) if s in r.steps}
        if declared_before_it_ran(r, b.node_id) is not True:
            why.append(f"branch {b.node_id} is not shown to have been declared before it ran")
        if r.outcome_of(b.node_id) is None:
            why.append(f"branch {b.node_id} has no outcome")
    for w in sorted(involved, key=str):
        if w not in r.workflows or r.workflows[w].shape_capture is not ShapeCapture.RECORDED:
            why.append(f"workflow {w} does not declare RECORDED")
        elif r.workflows[w].status in (WorkflowStatus.DECLARED, WorkflowStatus.IN_PROGRESS):
            why.append(f"workflow {w} is still open")
        elif r.unrecorded_calls.get(w) != 0:
            why.append(f"workflow {w} does not state that every call it issued has a step")
    claimed = {s for b in r.branches.values() for s in branch_steps(r, b.node_id)}
    for s in r.steps.values():
        if s.workflow_id in involved and s.node_id not in claimed:
            why.append(f"step {s.node_id} belongs to no declared branch")
    return not why, why


def _on(r: ShapeRecord, s: ExecutionNodeV4) -> Optional[UUID]:
    """The branch a step is on, directly or because one claimed it afterwards."""
    return s.branch_id or next((b.node_id for b in r.branches.values() if s.node_id in b.covers_steps), None)


def succeeded_on_retry(r: ShapeRecord) -> List[Tuple[UUID, UUID]]:
    """(step, retry) where the same input succeeded on retry, on the same branch.
    It names no cause: a retry on another branch may have used another method."""
    return [(s.retry_of, s.node_id) for s in r.steps.values()
            if s.status is ExecutionStatus.COMPLETED and s.retry_of in r.steps
            and r.steps[s.retry_of].status is not ExecutionStatus.COMPLETED
            and _on(r, s) is not None and _on(r, s) == _on(r, r.steps[s.retry_of])
            and same_content(s.input_state, r.steps[s.retry_of].input_state)]


def refuse_out_of_place(r: ShapeRecord, node: Layer3Node) -> None:
    """What a writer refuses because of what is already stored: a second outcome,
    a step or workflow claimed twice, a branch on a merged goal, a second merge
    that settles nothing, a second late result for one call, and a retry of a step
    on another branch. A verifier that finds one in a record reports it."""
    if isinstance(node, BranchOutcome) and r.outcome_of(node.branch_id) is not None:
        raise Layer3GovernanceError("a branch has one outcome")
    if isinstance(node, ExecutionMerge) and any(m.goal_id == node.goal_id for m in r.merges.values()):
        first = r.merges.get(node.resolves) if node.resolves is not None else None
        if (first is None or first.goal_id != node.goal_id or first.resolution is not MergeResolution.UNRESOLVED
                or any(m.resolves == first.node_id for m in r.merges.values())):
            raise Layer3GovernanceError("a goal has one merge, and one more may settle an UNRESOLVED one")
    if isinstance(node, ExecutionNodeV4) and node.late_result_of is not None:
        if any(s.late_result_of == node.late_result_of for s in r.steps.values()):
            raise Layer3GovernanceError("a call has one late result")
    if isinstance(node, ExecutionNodeV4) and node.retry_of in r.steps:
        if None not in (_on(r, node), _on(r, r.steps[node.retry_of])) and _on(r, node) != _on(r, r.steps[node.retry_of]):
            raise Layer3GovernanceError("a retry is on the branch of the step it repeats")
    if isinstance(node, ExecutionBranch):
        if any(m.goal_id == node.goal_id for m in r.merges.values()):
            raise Layer3GovernanceError("the goal already has a merge")
        after = ShapeRecord([*r.nodes, node])
        if _membership_findings(after) != _membership_findings(r):
            raise Layer3GovernanceError("a step or workflow belongs to one branch")


def _shared_sources(r: ShapeRecord, m: ExecutionMerge) -> List[Tuple[UUID, UUID]]:
    needs = {}
    for i in m.branches:
        o = r.outcomes.get(i.outcome_id)                    # what the merge judged, not what was written after it
        if o is not None and o.state in (OutcomeState.USED, OutcomeState.DISCARDED):
            found, todo = set(), list(branch_steps(r, i.branch_id))
            while todo:                                     # through every step a source itself depends on
                s = r.steps.get(todo.pop())
                new = {d.node_id for d in (s.depends_on or () if s else ()) if d.kind is DependencyKind.DATA} - found
                found |= new
                todo += new
            needs[i.branch_id] = found
    return [(a, b) for a, b in combinations(needs, 2) if needs[a] & needs[b]]


def _outcome_findings(r: ShapeRecord, b: ExecutionBranch) -> List[Finding]:
    made = [o for o in r.outcomes.values() if o.branch_id == b.node_id]
    if not made:
        return [Finding("BRANCH_UNACCOUNTED", b.node_id)]
    out = [Finding("OUTCOME_REPEATED", b.node_id)] if len(made) > 1 else []
    listed = branch_steps(r, b.node_id)
    steps = [r.steps[s] for s in listed if s in r.steps]
    if len(steps) < len(listed):
        return out + [Finding("STEP_NOT_FOUND", b.node_id)]
    # work in another Episode may be out of reach; its absence contradicts nothing
    for w in _workflows_of(r, b):
        if w not in r.workflows or r.workflows[w].episode_id in r.unreachable:
            return out + [Finding("OUTCOME_NOT_DETERMINABLE", b.node_id, str(w))]
    for o in made:
        if o.hitl_event_id is not None and r.gates is not None and r.gates.get(o.hitl_event_id) != "RESOLVED":
            out.append(Finding("NO_HUMAN_DECISION", o.node_id, r.gates.get(o.hitl_event_id, "no such gate")))
        no_output = not any(s.output_state for s in steps)
        wrong = {OutcomeState.USED: no_output, OutcomeState.DISCARDED: no_output, OutcomeState.REJECTED: no_output,
                 OutcomeState.FAILED: not steps, OutcomeState.NOT_RUN: bool(steps)}
        if wrong.get(o.state, False):
            out.append(Finding("OUTCOME_CONTRADICTS_STEPS", o.node_id, o.state.value))
        elif o.state is OutcomeState.FAILED and all(s.status is ExecutionStatus.COMPLETED for s in steps):
            out.append(Finding("FAILED_WITH_EVERY_STEP_COMPLETED", o.node_id))      # as when a search finds nothing
    return out


def _did_not_arise(b: ExecutionBranch, states: Dict[UUID, Optional[OutcomeState]]) -> bool:
    """Whether the condition of a branch is shown not to have come about."""
    first = states.get(b.condition_branch)
    if first is None:
        return False
    if b.condition is BranchCondition.ON_FAILURE_OF:
        return first is not OutcomeState.FAILED
    return first not in (OutcomeState.USED, OutcomeState.DISCARDED, OutcomeState.REJECTED)


def _merge_findings(r: ShapeRecord, m: ExecutionMerge) -> List[Finding]:
    out = []
    listed = {i.branch_id: i for i in m.branches}
    for b in r.goal_branches(m.goal_id):
        if b.node_id not in listed:
            late = r.before(m.node_id, b.node_id)
            out.append(Finding("BRANCH_AFTER_MERGE" if late else "MERGE_OMITS_BRANCH", m.node_id, str(b.node_id)))
    states: Dict[UUID, Optional[OutcomeState]] = {}
    for i in m.branches:
        b = r.branches.get(i.branch_id)
        if b is None or b.goal_id != m.goal_id:
            out.append(Finding("MERGE_LISTS_FOREIGN_BRANCH", m.node_id, str(i.branch_id)))
            continue
        o = r.outcomes.get(i.outcome_id) if i.outcome_id else None
        if i.outcome_id and (o is None or o.branch_id != b.node_id):
            out.append(Finding("MERGE_NAMES_WRONG_OUTCOME", m.node_id, str(b.node_id)))
        states[b.node_id] = o.state if o else None
        written = r.outcome_of(b.node_id)
        if i.outcome_id is None and written is not None:
            earlier = r.before(written.node_id, m.node_id)
            out.append(Finding("MERGE_OMITS_OUTCOME" if earlier else "DECIDED_AFTER_THE_MERGE", m.node_id, str(b.node_id)))
        elsewhere = {w.workflow_id for w in b.covers_workflows if w.episode_id != m.episode_id} | {
            w for w in _workflows_of(r, b) if w in r.workflows and r.workflows[w].episode_id != m.episode_id}
        unmatched = 0
        for source in i.sources:
            n = r.steps.get(source.node_id) or r.workflows.get(source.node_id)
            if n is None or n.episode_id != source.episode_id or compute_layer3_content_hash_v4(n) != source.content_hash:
                out.append(Finding("SOURCE_UNVERIFIABLE", m.node_id, str(source.node_id)))
            workflow = getattr(n, "workflow_id", source.node_id)
            unmatched += n is None and workflow not in elsewhere
            elsewhere.discard(workflow)
        if len(elsewhere) > unmatched:                      # a source out of reach may be the one for any of them
            out.append(Finding("SOURCE_MISSING", m.node_id, str(b.node_id)))
    if m.resolution in (MergeResolution.SELECTED, MergeResolution.COMBINED):
        for b_id, state in states.items():
            b = r.branches[b_id]
            fork = r.forks.get(b.fork_id) if b.fork_id else None
            if (fork is not None and fork.sufficiency is Sufficiency.ALL_OF and state is not OutcomeState.USED
                    and not (b.condition is not BranchCondition.ALWAYS and _did_not_arise(b, states))):
                out.append(Finding("NEEDED_BRANCH_NOT_USED", m.node_id, str(b_id)))
    used = list(states.values()).count(OutcomeState.USED)
    agrees = {MergeResolution.SELECTED: used == 1, MergeResolution.COMBINED: used >= 2, MergeResolution.NONE: used == 0,
              MergeResolution.UNRESOLVED: True}
    if not agrees[m.resolution]:
        out.append(Finding("MERGE_DISAGREES_WITH_OUTCOMES", m.node_id, f"{m.resolution.value} with {used} used"))
    if m.reason_code == "agreement":
        out += [Finding("AGREEMENT_MAY_NOT_BE_INDEPENDENT", m.node_id, f"{a} {b}") for a, b in _shared_sources(r, m)]
    return out


def _goal_findings(r: ShapeRecord, goal_id: UUID) -> List[Finding]:
    merges = [m for m in r.merges.values() if m.goal_id == goal_id]
    first = [m for m in merges if m.resolves is None]
    out = [Finding("GOAL_MERGED_TWICE", goal_id)] if len(first) > 1 or len(merges) - len(first) > 1 else []
    for m in merges:
        if m.resolves is not None:
            earlier = r.merges.get(m.resolves)
            if earlier is None or earlier.goal_id != goal_id or earlier.resolution is not MergeResolution.UNRESOLVED:
                out.append(Finding("RESOLVES_NOTHING_OPEN", m.node_id))
            elif [c.between for c in m.conflicts[:len(earlier.conflicts)]] != [c.between for c in earlier.conflicts]:
                out.append(Finding("CONFLICT_NOT_CARRIED_OVER", m.node_id))
    # One method is one branch, so a second branch by the same method is odd in
    # itself, and worse where it calls a fallback what was planned to run always.
    branches = r.goal_branches(goal_id)
    for a, b in combinations(branches, 2):
        fork = r.forks.get(a.fork_id) if a.fork_id is not None and a.fork_id == b.fork_id else None
        if fork is not None and fork.fork_kind is ForkKind.DIVISION:
            continue                                        # parts of one job may share a tool and settings
        same = same_content(a.method_key, b.method_key)
        if same is False:
            continue
        order = r.before(a.node_id, b.node_id)
        if order is False:
            a, b = b, a
        conditions = {a.condition is BranchCondition.ALWAYS, b.condition is BranchCondition.ALWAYS}
        if same is None:
            if conditions == {True, False}:
                out.append(Finding("CONDITION_NOT_COMPARABLE", b.node_id, str(a.node_id)))
        elif conditions == {True, False} and order is None:
            out.append(Finding("CONDITION_NOT_DETERMINABLE", b.node_id, str(a.node_id)))
        elif (a.condition is BranchCondition.ALWAYS and b.condition is not BranchCondition.ALWAYS
              and declared_before_it_ran(r, a.node_id) is True):
            out.append(Finding("CONDITION_CONTRADICTS_PLAN", b.node_id, str(a.node_id)))
        else:
            out.append(Finding("METHOD_DECLARED_TWICE", b.node_id, str(a.node_id)))
    return out


def _membership_findings(r: ShapeRecord) -> List[Finding]:
    steps: Dict[UUID, Set[UUID]] = {}
    routes: Dict[UUID, int] = {}
    for s in r.steps.values():
        if s.branch_id:
            steps.setdefault(s.node_id, set()).add(s.branch_id)
    for b in r.branches.values():
        for s in b.covers_steps:
            steps.setdefault(s, set()).add(b.node_id)
        for w in b.covers_workflows:
            routes[w.workflow_id] = routes.get(w.workflow_id, 0) + 1
    for w in r.workflows.values():
        if w.serves_branch:
            routes[w.node_id] = routes.get(w.node_id, 0) + 1
    return ([Finding("STEP_ON_TWO_BRANCHES", s) for s, bs in steps.items() if len(bs) > 1]
            + [Finding("WORKFLOW_ON_TWO_BRANCHES", w) for w, n in routes.items() if n > 1])


def _reference_findings(r: ShapeRecord) -> List[Finding]:
    out = []
    for f in r.forks.values():
        for i, b_id in enumerate(f.initial_branches):
            b = r.branches.get(b_id)
            if b is None or b.fork_id != f.node_id or b.origin is not BranchOrigin.INITIAL or b.branch_index != i:
                out.append(Finding("FORK_INCOMPLETE", f.node_id, str(b_id)))
        if len({b.goal_id for b in r.branches.values() if b.fork_id == f.node_id}) > 1:
            out.append(Finding("FORK_SPANS_GOALS", f.node_id))
    for s in r.steps.values():
        if s.retry_of is not None:
            first = r.steps.get(s.retry_of)
            if (first is None or first.workflow_id != s.workflow_id or first.status is ExecutionStatus.COMPLETED
                    or None not in (_on(r, s), _on(r, first)) and _on(r, s) != _on(r, first)):
                out.append(Finding("RETRY_INVALID", s.node_id))
            elif same_content(s.input_state, first.input_state) is False:
                out.append(Finding("RETRY_WITH_DIFFERENT_INPUT", s.node_id))
        if s.late_result_of is not None:
            first = r.steps.get(s.late_result_of)
            if (first is None or (first.workflow_id, first.branch_id) != (s.workflow_id, s.branch_id)
                    or first.status is not ExecutionStatus.INTERRUPTED):
                out.append(Finding("LATE_RESULT_INVALID", s.node_id))
            elif any(o.late_result_of == s.late_result_of and o.node_id != s.node_id for o in r.steps.values()):
                out.append(Finding("LATE_RESULT_TWICE", s.node_id))
    for b in r.branches.values():
        if b.origin is BranchOrigin.ADDED and b.trigger is None:
            out.append(Finding("ADDED_WITH_NO_TRIGGER", b.node_id))
        for w in b.covers_workflows:
            n = r.workflows.get(w.workflow_id)
            if n is not None and (n.episode_id != w.episode_id or compute_layer3_content_hash_v4(n) != w.content_hash):
                out.append(Finding("COVERED_WORKFLOW_MISMATCH", b.node_id, str(w.workflow_id)))
    for w in r.workflows.values():
        if w.serves_branch is not None:
            b = r.branches.get(w.serves_branch.branch_id)
            if b is not None and (b.episode_id != w.serves_branch.episode_id
                                  or compute_layer3_content_hash_v4(b) != w.serves_branch.content_hash):
                out.append(Finding("SERVED_BRANCH_MISMATCH", w.node_id))
    for n in [*r.branches.values(), *r.outcomes.values(), *r.merges.values()]:
        subject = r.steps.get(n.trigger.subject) if n.trigger else None
        if subject is not None and subject.status is not n.trigger.status:
            out.append(Finding("TRIGGER_MISMATCH", n.node_id))
    return out


def verify_shape(r: ShapeRecord) -> List[Finding]:
    """Everything the record contradicts or leaves open. An empty list means it is
    consistent, not that it is complete: see ``accounted_for``."""
    out = []
    for n in r.nodes:
        try:
            computed = compute_layer3_content_hash_v4(n)
        except Layer3GovernanceError as e:
            return [Finding("NODE_INVALID", n.node_id, str(e))]
        if r.stored_hashes.get(n.node_id, computed) != computed:
            out.append(Finding("HASH_MISMATCH", n.node_id))
    out += _reference_findings(r) + _membership_findings(r)
    for b in r.branches.values():
        out += _outcome_findings(r, b)
    for g in r.goals:
        out += _goal_findings(r, g)
    for m in r.merges.values():
        out += _merge_findings(r, m)
    return out
