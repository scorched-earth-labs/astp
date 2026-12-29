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
"""
SPEC 8.0.0 draft, Layer 3 at ``schema_version`` 4.0.0: content that can be
erased, failed work, and shape. The hashes are checked against
``vectors/8.0.0/layer3.json`` and against ``hashlib`` code that imports nothing
from ``astp``.
"""

import hashlib
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import pytest

from astp.core import layer3_v4 as L
from astp.core import workflow_execution as W
from astp.core.layer3_shape import (
    Position, ShapeRecord, accounted_for, branch_steps, condition_was_planned, declared_before_it_ran, refuse_out_of_place, succeeded_on_retry,
    verify_shape)
from astp.core.workflow_execution import ExecutionStatus as S
from astp.core.workflow_execution import Layer3GovernanceError

ROOT = Path(__file__).resolve().parents[2]
J = json.loads((ROOT / "vectors" / "8.0.0" / "layer3.json").read_text(encoding="utf-8"))
T0 = datetime(2027, 1, 1, tzinfo=timezone.utc)
SALT, KEY, KEY2 = b"\x01" * 32, b"\x02" * 32, b"\x03" * 32
EP, EP2 = UUID(int=900), UUID(int=901)


# ── vectors ─────────────────────────────────────────────────────────────────

def field(tag, b): return tag + len(b).to_bytes(4, "big") + b
def sha(b): return hashlib.sha3_256(b).hexdigest()


def test_commitments_match_an_independent_implementation():
    for c in J["commitments"]:
        body = c["content"].encode() if isinstance(c["content"], str) else json.dumps(
            c["content"], sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        head = field(b"\x02", c["node_type"].encode()) + field(b"\x02", c["field"].encode())
        salt = bytes.fromhex(c["salt_hex"]) if c["salt_hex"] else None
        want = sha(b"LAYER3_CONTENT_SALTED:v1:" + head + field(b"\x01", salt) + field(b"\x01", body)) if salt else \
            sha(b"LAYER3_CONTENT:v1:" + head + field(b"\x01", body))
        assert c["committed"]["hash"] == want
        assert c["committed"]["salt_id"] == (sha(b"COMMITMENT_SALT_ID:v1:" + field(b"\x01", salt)) if salt else None)
        assert L.opens(L.Committed(**c["committed"]), c["node_type"], c["field"], c["content"], salt)
    m = J["method_key"]
    assert m["key"]["hash"] == sha(b"LAYER3_METHOD_KEY:v1:" + field(b"\x01", bytes.fromhex(m["salt_hex"])) + field(b"\x01", m["method"].encode()))


def strip_refs(v):
    if isinstance(v, dict):
        return {k: strip_refs(x) for k, x in v.items() if k != "ref"}
    return [strip_refs(x) for x in v] if isinstance(v, list) else v


@pytest.mark.parametrize("n", J["nodes"], ids=lambda n: n["node"]["node_type"])
def test_node_hashes_match_an_independent_implementation(n):
    fields = J["field_lists"][n["node"]["node_type"]]
    doc = strip_refs({f: n["node"][f] for f in fields})
    assert n["content_hash"] == sha(json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode())
    node = L.NODE_TYPES[n["node"]["node_type"]](**n["node"])
    assert L.compute_layer3_content_hash_v4(node) == n["content_hash"]
    assert tuple(fields) == L.hashed_fields(node.node_type)


def test_the_file_is_current():
    assert subprocess.run([sys.executable, str(ROOT / "vectors/8.0.0/generate_layer3.py"), "--check"]).returncode == 0


# ── a small builder: one chain per Episode, events in the order written ─────

class Build:
    def __init__(self):
        self.nodes, self.audit, self.n = [], {}, 0
        self.w = self.workflow()
        self.g = self.goal()

    def add(self, cls, logged=True, **kw):
        self.n += 1
        kw = {"node_id": UUID(int=self.n), "episode_id": EP, **kw}
        if issubclass(cls, L._ShapeNode):
            kw = {"declared_by": "agent", "declared_at": T0, "workflow_id": self.w, **kw}
        node = cls(**kw)
        L.check_node(node)
        self.nodes.append(node)
        if logged:
            self.audit[node.node_id] = Position(str(node.episode_id), self.n)
        return node.node_id

    def workflow(self, **kw):
        return self.add(L.WorkflowDeclarationV4, **{**dict(workflow_name="w", declared_by="agent", declared_at=T0,
                                                          shape_capture="RECORDED", status="COMPLETED"), **kw})

    def goal(self, **kw):
        return self.add(L.ExecutionGoal, **{**dict(statement=text("goal"), required=True), **kw})

    def branch(self, method="m", key=KEY, **kw):
        return self.add(L.ExecutionBranch, **{**dict(goal_id=self.g, origin="INITIAL", method=text(method), delivers=True,
                                                     method_key=L.compute_method_key(method, key)), **kw})

    def fork(self, count=2, parent=None, goal=None, **kw):
        """A fork is stored with its branches, in one write. ``parent`` declares a goal beneath that branch."""
        goal = self.goal(parent_branch_id=parent) if parent else goal
        fork_id = UUID(int=self.n + count + 1)
        bs = [self.branch(f"m{i}", fork_id=fork_id, branch_index=i, goal_id=goal or self.g) for i in range(count)]
        f = self.add(L.ExecutionFork, **{**dict(fork_kind="ALTERNATIVES", sufficiency="ANY_OF", initial_branches=bs), **kw})
        L.check_fork_commit(self.get(f), [self.get(b) for b in bs])
        return f, bs

    def step(self, branch=None, ok=True, out=None, **kw):
        base = dict(workflow_id=self.w, sequence_index=self.n, step_name="s", agent_id="agent", executed_at=T0, branch_id=branch,
                    input_state=text("in"), status="COMPLETED" if ok else "FAILED")
        base.update(dict(output_state=text("out")) if ok else dict(error_type="TIMEOUT", failure_reason="NOT_CAPTURED", output_state=out))
        return self.add(L.ExecutionNodeV4, **{**base, **kw})

    def outcome(self, branch, state, reason="other", **kw):
        return self.add(L.BranchOutcome, **{**dict(branch_id=branch, state=state, decided_by_kind="AGENT", reason_code=reason), **kw})

    def merge(self, resolution, pairs, reason="other", **kw):
        inputs = [dict(branch_id=p[0], outcome_id=p[1], sources=p[2:]) for p in pairs]
        return self.add(L.ExecutionMerge, **{**dict(goal_id=self.g, branches=inputs, resolution=resolution, reason_code=reason), **kw})

    def get(self, i): return next(n for n in self.nodes if n.node_id == i)
    def hash(self, i): return L.compute_layer3_content_hash_v4(self.get(i))
    def record(self):
        return ShapeRecord(self.nodes, {n.node_id: self.hash(n.node_id) for n in self.nodes}, self.audit,
                           unrecorded_calls={n.node_id: 0 for n in self.nodes if n.node_type == "WorkflowDeclaration"})
    def codes(self): return sorted({f.code for f in verify_shape(self.record())})


def text(s, salt=SALT, ref="store/1"):
    return L.commit_content("T", "f", s, salt=salt, ref=ref)


# ── shape ───────────────────────────────────────────────────────────────────

def test_two_alternatives_and_one_used():
    b = Build()
    _, (x, y) = b.fork()
    b.step(x), b.step(y)
    b.merge("SELECTED", [(x, b.outcome(x, "USED")), (y, b.outcome(y, "DISCARDED"))], "fresher")
    assert b.codes() == []
    assert accounted_for(b.record(), b.g) == (True, [])
    stray = b.step()                                              # work that left a trace and belongs to nothing declared
    assert accounted_for(b.record(), b.g) == (False, [f"step {stray} belongs to no declared branch"])
    b.nodes.pop()
    b.nodes[0] = b.nodes[0].model_copy(update={"status": W.WorkflowStatus.IN_PROGRESS})
    assert "still open" in accounted_for(b.record(), b.g)[1][0]


def test_success_on_retry_needs_the_same_input_and_the_same_branch():
    for salt, content, expect in ((SALT, "in", True), (SALT, "other", False), (KEY, "in", False)):
        b = Build()
        x = b.branch()
        first = b.step(x, ok=False)
        again = b.step(x, retry_of=first, input_state=text(content, salt))
        b.outcome(x, "USED")
        assert b.codes() == (["RETRY_WITH_DIFFERENT_INPUT"] if content == "other" else [])     # another salt: not comparable
        assert succeeded_on_retry(b.record()) == ([(first, again)] if expect else [])
    b = Build()
    x, y = b.branch("one"), b.branch("two")
    b.step(y, retry_of=b.step(x, ok=False))                       # another branch is another method
    assert succeeded_on_retry(b.record()) == [] and "RETRY_INVALID" in b.codes()
    retry = b.nodes.pop()
    with pytest.raises(Layer3GovernanceError):
        refuse_out_of_place(b.record(), retry)
    refuse_out_of_place(b.record(), retry.model_copy(update={"branch_id": x}))


def test_a_fallback_added_after_a_failure():
    b = Build()
    x = b.branch("first")
    failed = b.step(x, ok=False)
    y = b.branch("second", origin="ADDED", trigger=dict(subject=failed, status="FAILED"))
    b.step(y)
    b.merge("SELECTED", [(x, b.outcome(x, "FAILED")), (y, b.outcome(y, "USED"))], "result_sufficient")
    r = b.record()
    assert b.codes() == [] and accounted_for(r, b.g)[0]
    assert declared_before_it_ran(r, y) is True
    b.nodes[-1] = b.nodes[-1].model_copy(update={"trigger": L.Trigger(subject=failed, status="COMPLETED")})
    assert b.codes() == ["TRIGGER_MISMATCH"]


def test_a_goal_dropped_and_a_branch_never_started():
    b = Build()
    x = b.branch()
    b.merge("NONE", [(x, b.outcome(x, "NOT_RUN", "not_required"))], "not_required")
    assert b.codes() == [] and accounted_for(b.record(), b.g)[0]


def test_a_branch_unaccounted_for_is_always_reported():
    b = Build()
    x = b.branch()
    b.step(x)
    assert b.codes() == ["BRANCH_UNACCOUNTED"]
    b.merge("NONE", [(x, None)], "stream_ended")
    assert b.codes() == ["BRANCH_UNACCOUNTED"]
    assert not accounted_for(b.record(), b.g)[0]


@pytest.mark.parametrize("state,steps,bad", [
    ("USED", [], True), ("DISCARDED", [False], True), ("REJECTED", [True], False), ("FAILED", [], True),
    ("FAILED", [False], False), ("NOT_RUN", [True], True), ("NOT_RUN", [], False), ("ABANDONED", [], False), ("ABANDONED", [False], False)])
def test_outcomes_against_steps(state, steps, bad):
    b = Build()
    x = b.branch()
    for ok in steps:
        b.step(x, ok=ok)
    b.outcome(x, state)
    assert b.codes() == (["OUTCOME_CONTRADICTS_STEPS"] if bad else [])


def test_a_partial_result_may_be_used_or_not():
    for state in ("USED", "FAILED", "ABANDONED"):
        b = Build()
        x = b.branch()
        b.step(x, ok=False, out=text("part"))
        b.outcome(x, state)
        assert b.codes() == []


def test_a_division_with_one_part_failed():
    b = Build()
    _, (x, y) = b.fork(fork_kind="DIVISION", sufficiency="ALL_OF")
    b.step(x), b.step(y, ok=False)
    b.merge("SELECTED", [(x, b.outcome(x, "USED")), (y, b.outcome(y, "FAILED"))])
    assert b.codes() == ["NEEDED_BRANCH_NOT_USED"]


def test_a_nested_fork_gives_its_steps_to_the_outer_branch():
    b = Build()
    outer = b.branch()
    _, (x, y) = b.fork(parent=outer)
    s = b.step(x)
    b.outcome(x, "USED"), b.outcome(y, "NOT_RUN"), b.outcome(outer, "USED")
    assert branch_steps(b.record(), outer) == {s: "nested"}
    assert b.codes() == []


def test_a_merge_that_omits_a_branch_or_disagrees():
    b = Build()
    _, (x, y) = b.fork()
    b.step(x), b.step(y)
    ox, oy = b.outcome(x, "USED"), b.outcome(y, "USED")
    b.merge("SELECTED", [(x, ox)])
    assert b.codes() == ["MERGE_OMITS_BRANCH"]
    b.nodes.pop()
    b.merge("SELECTED", [(x, ox), (y, oy)])
    assert b.codes() == ["MERGE_DISAGREES_WITH_OUTCOMES"]
    b.nodes.pop()
    b.merge("COMBINED", [(x, oy), (y, oy)])
    assert b.codes() == ["MERGE_NAMES_WRONG_OUTCOME"]


@pytest.mark.parametrize("resolution,used,ok", [
    ("COMBINED", 2, True), ("COMBINED", 1, False), ("SELECTED", 1, True), ("SELECTED", 2, False), ("SELECTED", 0, False),
    ("NONE", 0, True), ("NONE", 1, False), ("UNRESOLVED", 0, True), ("UNRESOLVED", 2, True)])
def test_a_resolution_against_what_was_used(resolution, used, ok):
    b = Build()
    _, bs = b.fork()
    pairs = []
    for i, x in enumerate(bs):
        b.step(x)
        pairs.append((x, b.outcome(x, "USED" if i < used else "REJECTED")))
    b.merge(resolution, pairs)
    assert b.codes() == ([] if ok else ["MERGE_DISAGREES_WITH_OUTCOMES"])


def test_a_branch_nested_in_itself_does_not_hang():
    b = Build()
    x = b.branch()
    _, (y, _) = b.fork(parent=x)
    s = b.step(y)
    inner = b.get(y).goal_id
    b.nodes = [n.model_copy(update={"parent_branch_id": y}) if n.node_id == inner else n for n in b.nodes]
    assert branch_steps(b.record(), y) == {s: "direct"}


def test_no_branch_joins_a_merged_goal():
    b = Build()
    x = b.branch()
    b.step(x)
    b.merge("SELECTED", [(x, b.outcome(x, "USED"))])
    y = b.branch("late")
    b.outcome(y, "NOT_RUN")
    assert b.codes() == ["BRANCH_AFTER_MERGE"]


def conflict(x, y, settled):
    return dict(between=[x, y], subject=text("total"), values=[text("1", KEY), text("2", KEY2)], resolution=text("1") if settled else None)


def test_a_conflict_left_open_and_settled_later():
    b = Build()
    _, (x, y) = b.fork()
    b.step(x), b.step(y)
    pairs = [(x, b.outcome(x, "USED")), (y, b.outcome(y, "REJECTED"))]
    with pytest.raises(Layer3GovernanceError):
        b.merge("SELECTED", pairs, conflicts=[conflict(x, y, False)])
    first = b.merge("UNRESOLVED", pairs, conflicts=[conflict(x, y, False)])
    assert b.codes() == []
    b.merge("SELECTED", pairs, conflicts=[conflict(x, y, True)], resolves=first)
    assert b.codes() == []
    b.nodes.pop()
    b.merge("SELECTED", pairs, resolves=first)
    assert b.codes() == ["CONFLICT_NOT_CARRIED_OVER"]             # entry i settles the first merge's conflict i
    b.merge("SELECTED", pairs, conflicts=[conflict(x, y, True)], resolves=first)
    assert "GOAL_MERGED_TWICE" in b.codes()
    with pytest.raises(Layer3GovernanceError):
        b.merge("UNRESOLVED", pairs, resolves=first)


def test_agreement_that_rests_on_one_source():
    b = Build()
    shared = b.step()
    _, (x, y) = b.fork()
    for i in (x, y):
        b.step(i, depends_on=[dict(node_id=shared, kind="DATA")], depends_on_complete=True)
    b.merge("SELECTED", [(x, b.outcome(x, "USED")), (y, b.outcome(y, "DISCARDED"))], "agreement")
    assert b.codes() == ["AGREEMENT_MAY_NOT_BE_INDEPENDENT"]


def test_work_claimed_afterwards_is_labelled_and_claimed_once():
    b = Build()
    s = b.step()
    x = b.branch(covers_steps=[s])
    b.outcome(x, "USED")
    r = b.record()
    assert branch_steps(r, x) == {s: "retroactive"} and declared_before_it_ran(r, x) is False
    assert b.codes() == [] and not accounted_for(r, b.g)[0]
    r.audit.clear()                                               # known to be late even with no audit order
    assert declared_before_it_ran(r, x) is False
    b.outcome(b.branch("again", covers_steps=[s]), "USED")
    assert b.codes() == ["STEP_ON_TWO_BRANCHES"]


def test_a_workflow_serves_one_branch_and_names_it_by_hash():
    b = Build()
    x = b.branch()
    w = b.workflow(episode_id=EP2, serves_branch=dict(episode_id=EP, branch_id=x, content_hash=b.hash(x)))
    s = b.step(workflow_id=w, episode_id=EP2)
    o = b.outcome(x, "USED")
    source = dict(episode_id=EP2, node_id=s, content_hash=b.hash(s), audit_head="aa" * 32)
    b.merge("SELECTED", [(x, o, source)])
    assert b.codes() == [] and accounted_for(b.record(), b.g)[0]
    b.nodes.pop()
    b.merge("SELECTED", [(x, o)])
    assert b.codes() == ["SOURCE_MISSING"]
    b.nodes.pop()
    b.merge("SELECTED", [(x, o, {**source, "content_hash": "00" * 32})])
    assert b.codes() == ["SOURCE_UNVERIFIABLE"]
    b.nodes.pop()
    b.merge("SELECTED", [(x, o, {**source, "node_id": UUID(int=555)})])
    assert b.codes() == ["SOURCE_UNVERIFIABLE"]                    # out of reach, and not also called missing
    b.nodes.pop()
    b.outcome(b.branch("other", covers_workflows=[dict(episode_id=EP2, workflow_id=w, content_hash=b.hash(w))]), "USED")
    assert b.codes() == ["WORKFLOW_ON_TWO_BRANCHES"]


def test_a_served_workflow_that_names_the_wrong_hash_or_is_out_of_reach():
    b = Build()
    x = b.branch()
    w = b.workflow(serves_branch=dict(episode_id=EP, branch_id=x, content_hash="00" * 32))
    b.step(workflow_id=w)
    b.outcome(x, "USED")
    assert b.codes() == ["SERVED_BRANCH_MISMATCH"]
    b = Build()                                                     # the right hash under the wrong Episode
    x = b.branch()
    b.step(workflow_id=b.workflow(serves_branch=dict(episode_id=EP2, branch_id=x, content_hash=b.hash(x))))
    b.outcome(x, "USED")
    assert b.codes() == ["SERVED_BRANCH_MISMATCH"]
    b = Build()
    b.outcome(b.branch(covers_workflows=[dict(episode_id=EP2, workflow_id=UUID(int=77), content_hash="00" * 32)]), "USED")
    assert b.codes() == ["OUTCOME_NOT_DETERMINABLE"]


def test_a_late_condition_that_contradicts_the_plan():
    b = Build()
    x = b.branch("first")
    y = b.branch("second")                                          # planned to run whatever happened
    failed = b.step(x, ok=False)
    b.step(y)
    z = b.branch("second", origin="ADDED", trigger=dict(subject=failed, status="FAILED"), condition="ON_FAILURE_OF", condition_branch=x)
    b.outcome(x, "FAILED"), b.outcome(y, "USED"), b.outcome(z, "NOT_RUN")
    assert condition_was_planned(b.record(), z) is False
    assert b.codes() == ["CONDITION_CONTRADICTS_PLAN"]
    b.audit[z] = Position("another chain", 1)
    assert b.codes() == ["CONDITION_NOT_DETERMINABLE"]
    key = L.compute_method_key("second", KEY2)
    b.nodes = [n.model_copy(update={"method_key": key}) if n.node_id == z else n for n in b.nodes]
    assert b.codes() == ["CONDITION_NOT_COMPARABLE"]


def test_one_method_is_one_branch():
    b = Build()
    for x in (b.branch(), b.branch()):
        b.outcome(x, "NOT_RUN")
    assert b.codes() == ["METHOD_DECLARED_TWICE"]


def test_an_added_branch_on_a_fork_has_no_index():
    b = Build()
    f, bs = b.fork()
    failed = b.step(bs[0], ok=False)
    added = dict(origin="ADDED", trigger=dict(subject=failed, status="FAILED"), fork_id=f)
    late = b.branch("late", **added)
    for i in (*bs, late):
        b.outcome(i, "ABANDONED")
    assert b.codes() == []
    with pytest.raises(Layer3GovernanceError):
        b.branch("later", branch_index=2, **added)


def test_erasing_one_side_of_a_conflict_keeps_its_place():
    b = Build()
    _, (x, y) = b.fork()
    c = dict(between=[x, y], subject=text("total"), values=[text("1", KEY), text("2", KEY2)], resolution=None)
    m = b.merge("UNRESOLVED", [(x, None), (y, None)], conflicts=[c])
    before = b.hash(m)
    b.nodes, events = L.erase_content(b.nodes, b.get(m).conflicts[0].values[0])
    assert [e[1] for e in events] == ["conflicts[0].values[0]"] and b.hash(m) == before
    left, right = b.get(m).conflicts[0].values
    assert left.ref is None and left.hash and right.ref
    with pytest.raises(Layer3GovernanceError):
        b.merge("UNRESOLVED", [(x, None), (y, None)], conflicts=[{**c, "between": [x, y, x], "values": [text("1")] * 3}])


def test_order_is_unknown_without_audit_events_in_one_chain():
    b = Build()
    x = b.branch()
    s = b.step(x)
    b.outcome(x, "USED")
    b.audit[s] = Position("another chain", 99)
    assert declared_before_it_ran(b.record(), x) is None
    assert not accounted_for(b.record(), b.g)[0]


def test_a_workflow_that_does_not_record_shape_claims_no_completeness():
    b = Build()
    b.nodes[0] = b.nodes[0].model_copy(update={"shape_capture": L.ShapeCapture.NOT_RECORDED})
    x = b.branch()
    b.step(x), b.outcome(x, "USED")
    assert b.codes() == [] and not accounted_for(b.record(), b.g)[0]


def test_missing_branches_changed_nodes_and_bad_retries():
    b = Build()
    f, (x, y) = b.fork()
    b.outcome(x, "NOT_RUN"), b.outcome(y, "NOT_RUN")
    r = b.record()
    r.stored_hashes[f] = "00" * 32
    assert [c.code for c in verify_shape(r)] == ["HASH_MISMATCH"]
    b.nodes = [n for n in b.nodes if n.node_id != y]
    assert b.codes() == ["FORK_INCOMPLETE"]
    b = Build()
    done = b.step()
    b.step(retry_of=done)
    assert b.codes() == ["RETRY_INVALID"]


def test_method_keys_after_the_salt_was_destroyed_are_not_comparable():
    a, same, later = (L.compute_method_key("search", k) for k in (KEY, KEY, KEY2))
    assert L.same_content(a, same) is True
    assert L.same_content(a, L.compute_method_key("browse", KEY)) is False
    assert L.same_content(a, later) is None


# ── failed work and refusals ────────────────────────────────────────────────

FAILED = dict(status="FAILED", error_type="TIMEOUT", failure_reason="NOT_CAPTURED")


@pytest.mark.parametrize("kw", [
    dict(status="FAILED"), dict(status="FAILED", error_type="TIMEOUT"), {**FAILED, "failure_reason": "CAPTURED"},
    dict(status="COMPLETED", late_result_of=UUID(int=3), retry_of=UUID(int=4)), {**FAILED, "error_type": "OUTCOME_UNKNOWN"},
    {**FAILED, "status": "INTERRUPTED", "error_type": "AUTHORIZATION_DENIED"},
    {**FAILED, "status": "INTERRUPTED", "issued_at": T0, "duration_ms": 1},
    dict(status="COMPLETED", failure_scope="METHOD"), dict(status="COMPLETED", duration_ms=5), dict(status="COMPLETED", issue_index=0),
    dict(status="COMPLETED", depends_on_complete=True), dict(status="COMPLETED", started_at=datetime(2027, 1, 1)),
    dict(status="COMPLETED", node_id=UUID(int=5), retry_of=UUID(int=5)),
    {**FAILED, "conditions": [dict(name="unlisted", value=text("x"), observed_at=T0)]}])
def test_steps_that_are_refused(kw):
    base = dict(node_id=UUID(int=2), workflow_id=UUID(int=1), episode_id=EP, sequence_index=0, step_name="s", agent_id="a", executed_at=T0)
    with pytest.raises(Layer3GovernanceError):
        L.compute_layer3_content_hash_v4(L.ExecutionNodeV4(**{**base, **kw}))


@pytest.mark.parametrize("kind", [e.value for e in L.ErrorTypeV4])
def test_every_error_type_can_be_recorded(kind):
    b = Build()
    b.step(ok=False, error_type=kind, status=L._ERROR_STATUS.get(kind, "FAILED"), failure_reason="CAPTURED", error_detail=text("why"),
           failure_scope="ENVIRONMENT", conditions=[dict(name="rate_limited", value=text("60s"), observed_at=T0)])
    assert b.codes() == []


@pytest.mark.parametrize("make", [
    lambda b: b.branch(condition="ON_FAILURE_OF"),
    lambda b: b.branch(condition_branch=UUID(int=9)),
    lambda b: b.branch(branch_index=0),
    lambda b: b.fork(1),
    lambda b: b.fork(fork_kind="DIVISION"),
    lambda b: b.fork(reason_code="because"),
    lambda b: b.outcome(b.branch(), "USED", hitl_event_id=UUID(int=9)),
    lambda b: b.outcome(b.branch(), "USED", "because"),
    lambda b: b.outcome(b.branch(), "USED", None),
    lambda b: b.merge("NONE", [(UUID(int=9), None)] * 2),
    lambda b: b.merge("UNRESOLVED", [(UUID(int=8), None), (UUID(int=9), None)], conflicts=[
        dict(between=[UUID(int=8), UUID(int=9)], subject=text("s"), values=[text("1"), text("1")])]),
    lambda b: b.merge("UNRESOLVED", [(UUID(int=8), None), (UUID(int=9), None)], conflicts=[
        dict(between=[UUID(int=8), UUID(int=9)], subject=text("s", None), values=[text("1", KEY), text("2", KEY2)])])])
def test_shape_that_is_refused(make):
    with pytest.raises(Layer3GovernanceError):
        make(Build())


def test_a_fork_is_written_whole():
    b = Build()
    f, bs = b.fork()
    for wrong in (bs[:1], bs[::-1]):
        with pytest.raises(Layer3GovernanceError):
            L.check_fork_commit(b.get(f), [b.get(x) for x in wrong])
    moved = [b.get(x).model_copy(update={"branch_index": 1 - i}) for i, x in enumerate(bs)]
    with pytest.raises(Layer3GovernanceError):
        L.check_fork_commit(b.get(f), moved)


def test_the_two_schemas_do_not_hash_each_other():
    old = W.ExecutionNode(workflow_id=UUID(int=1), episode_id=EP, sequence_index=0, step_name="s", agent_id="a", status=S.COMPLETED,
                          schema_version="4.0.0")
    with pytest.raises(ValueError):
        W.compute_execution_node_content_hash(old)
    assert W.LAYER_3_SCHEMA_VERSION == "3.0.0"                      # names the 3.0.0 models; 4.0.0 has its own


# ── erasure ─────────────────────────────────────────────────────────────────

def test_erasure_clears_the_reference_and_moves_no_hash():
    b = Build()
    x = b.branch(method_key=L.compute_method_key("m", KEY))
    other = text("kept", KEY2)
    s = b.step(x, ok=False, error_detail=text("name"), failure_reason="CAPTURED", output_state=other,
               conditions=[dict(name="rate_limited", value=text("60s"), observed_at=T0)])
    w = b.workflow(input_context=text("ctx"), error_detail=text("why"), status="FAILED")
    b.outcome(x, "FAILED")
    before = b.record()
    after, events = L.erase_content(b.nodes, b.get(s).error_detail)
    paths = {(i, f) for i, f, _ in events}
    assert {(s, "error_detail"), (s, "input_state"), (s, "conditions[0].value"), (w, "input_context"), (w, "error_detail")} <= paths
    b.nodes = after
    assert b.get(s).error_detail.ref is None and b.get(s).output_state.ref == "store/1"
    assert b.record().stored_hashes == before.stored_hashes and b.codes() == []
    assert L.erase_content(after, b.get(s).error_detail)[1] == []   # a second erasure has nothing to do


def test_a_plain_commitment_is_erased_alone():
    b = Build()
    s = b.step(input_state=text("a", None), output_state=text("b", None))
    _, events = L.erase_content(b.nodes, text("a", None))
    assert [(i, f) for i, f, _ in events] == [(s, "input_state")]


def test_audit_events_carry_no_content_reference():
    b = Build()
    f, (x, y) = b.fork()
    s = b.step(x)
    m = b.merge("SELECTED", [(x, b.outcome(x, "USED")), (y, b.outcome(y, "NOT_RUN"))])
    for i in (b.g, x, f, s, b.nodes[-2].node_id, m):
        name, event = L.creation_event(b.get(i), "cia", **({"preceded_by": ()} if i == s else {}))
        assert event.content_hash == b.hash(i) and "store/1" not in event.model_dump_json(), name
    closed = L.WorkflowClosedV4(cia_identifier="cia", workflow_id=b.w, episode_id=EP, final_status="FAILED", status_updated_at=T0,
                                error_detail=L.for_audit(text("why")), unrecorded_calls=None)
    assert set(closed.error_detail.model_dump()) == {"hash", "salt_id"}


def test_closing_a_workflow_does_not_move_its_hash():
    b = Build()
    before = b.hash(b.w)
    b.nodes[0] = b.nodes[0].model_copy(update={"status": W.WorkflowStatus.FAILED, "error_detail": text("why"),
                                               "status_updated_at": T0 + timedelta(1)})
    assert b.hash(b.w) == before


def test_agreement_is_followed_through_the_steps_a_source_depends_on():
    b = Build()
    data = lambda i: dict(depends_on=[dict(node_id=i, kind="DATA")], depends_on_complete=True)
    root = b.step()
    left, right = b.step(**data(root)), b.step(**data(root))
    _, (x, y) = b.fork()
    b.step(x, **data(left)), b.step(y, **data(right))
    b.merge("SELECTED", [(x, b.outcome(x, "USED")), (y, b.outcome(y, "DISCARDED"))], "agreement")
    assert b.codes() == ["AGREEMENT_MAY_NOT_BE_INDEPENDENT"]


def test_null_and_an_empty_list_hash_differently():
    b = Build()
    s = b.get(b.step())
    assert L.compute_layer3_content_hash_v4(s) != L.compute_layer3_content_hash_v4(s.model_copy(update={"depends_on": []}))


@pytest.mark.parametrize("error,failed,interrupted", [
    ("AUTHORIZATION_DENIED", True, False), ("INVALID_INPUT", True, False), ("UNKNOWN", True, False), ("CANCELLED", True, True),
    ("OUTCOME_UNKNOWN", False, True), ("TIMEOUT", True, True), ("AGENT_ERROR", True, True), ("DEPENDENCY_FAILURE", True, True),
    ("SKILL_ERROR", True, True)])
def test_every_error_type_has_its_statuses(error, failed, interrupted):
    for status, allowed in (("FAILED", failed), ("INTERRUPTED", interrupted)):
        b = Build()
        if allowed:
            b.step(ok=False, error_type=error, status=status)
        else:
            with pytest.raises(Layer3GovernanceError):
                b.step(ok=False, error_type=error, status=status)


def test_a_human_decision_names_a_gate_that_concluded():
    b = Build()
    x, gate = b.branch(), UUID(int=900)
    b.step(x)
    b.merge("SELECTED", [(x, b.outcome(x, "USED", "operator_decision", decided_by_kind="HUMAN", hitl_event_id=gate))])
    r = b.record()
    assert verify_shape(r) == []                                  # the gates are out of reach, so nothing is claimed
    for status in ("TIMED_OUT", "ESCALATED", "INVOKED"):              # a gate that timed out means nobody decided
        r.gates = {gate: status}
        assert [(f.code, f.detail) for f in verify_shape(r)] == [("NO_HUMAN_DECISION", status)]
    r.gates = {}
    assert [f.detail for f in verify_shape(r)] == ["no such gate"]
    r.gates = {gate: "RESOLVED"}
    assert verify_shape(r) == []


# ── rulings on the second reading ───────────────────────────────────────────

def test_a_fallback_that_was_never_needed_is_not_reported():
    b = Build()
    f = UUID(int=b.n + 3)
    x = b.branch("part", fork_id=f, branch_index=0)
    y = b.branch("spare", fork_id=f, branch_index=1, condition="ON_FAILURE_OF", condition_branch=x)
    b.add(L.ExecutionFork, fork_kind="ALTERNATIVES", sufficiency="ALL_OF", initial_branches=[x, y])
    b.step(x)
    ox, oy = b.outcome(x, "USED"), b.outcome(y, "NOT_RUN", "not_required")
    b.merge("SELECTED", [(x, ox), (y, oy)])
    assert b.codes() == []
    b.nodes.pop()
    b.nodes = [n.model_copy(update={"condition": L.BranchCondition.ON_SUCCESS_OF}) if n.node_id == y else n for n in b.nodes]
    b.merge("SELECTED", [(x, ox), (y, oy)])
    assert b.codes() == ["NEEDED_BRANCH_NOT_USED"]                    # its condition did arise


def test_parts_of_one_job_may_share_a_method():
    for kind, want in (("DIVISION", []), ("ALTERNATIVES", ["METHOD_DECLARED_TWICE"])):
        b = Build()
        f = UUID(int=b.n + 3)
        bs = [b.branch("same tool", fork_id=f, branch_index=i) for i in range(2)]
        b.add(L.ExecutionFork, fork_kind=kind, sufficiency="ALL_OF", initial_branches=bs)
        for x in bs:
            b.outcome(x, "NOT_RUN")
        assert b.codes() == want


def test_a_branch_added_on_request_names_no_trigger_and_a_failure_needs_no_code():
    b = Build()
    x = b.branch(origin="ADDED")
    failed = b.step(x, ok=False)
    b.outcome(x, "FAILED", None, trigger=dict(subject=failed, status="FAILED"))
    assert b.codes() == ["ADDED_WITH_NO_TRIGGER"]


def test_a_single_approach_can_hang_beneath_a_branch():
    b = Build()
    outer = b.branch("outer")
    x = b.branch("inner", goal_id=b.goal(parent_branch_id=outer))
    s = b.step(x)
    assert branch_steps(b.record(), outer) == {s: "nested"}


def test_a_fork_serves_one_goal():
    b = Build()
    f, bs = b.fork()
    for x in (*bs, b.branch("late", origin="ADDED", trigger=dict(subject=UUID(int=700), status="FAILED"), fork_id=f, goal_id=b.goal())):
        b.outcome(x, "NOT_RUN")
    assert b.codes() == ["FORK_SPANS_GOALS"]


def test_an_outcome_written_after_the_merge_is_reported_and_not_judged():
    b = Build()
    x = b.branch()
    b.step(x)
    b.merge("NONE", [(x, None)], "stream_ended")
    b.outcome(x, "USED")
    assert b.codes() == ["DECIDED_AFTER_THE_MERGE"]
    b.audit[b.nodes[-1].node_id], b.audit[b.nodes[-2].node_id] = b.audit[b.nodes[-2].node_id], b.audit[b.nodes[-1].node_id]
    assert b.codes() == ["MERGE_OMITS_OUTCOME"]


def test_completeness_needs_a_merge_and_no_unrecorded_call():
    b = Build()
    x = b.branch()
    b.step(x)
    o = b.outcome(x, "USED")
    assert "no merge" in accounted_for(b.record(), b.g)[1][0]
    b.merge("SELECTED", [(x, o)])
    r = b.record()
    assert accounted_for(r, b.g) == (True, [])
    for count in (2, None):
        r.unrecorded_calls[b.w] = count
        assert not accounted_for(r, b.g)[0]
    r.unrecorded_calls.clear()                                      # never stated
    assert not accounted_for(r, b.g)[0]


def test_a_search_that_completes_and_finds_nothing_is_a_lesser_finding():
    b = Build()
    x = b.branch()
    b.step(x)
    b.outcome(x, "FAILED")
    assert b.codes() == ["FAILED_WITH_EVERY_STEP_COMPLETED"]


def test_steps_out_of_reach_contradict_nothing():
    b = Build()
    x = b.branch()
    b.workflow(episode_id=EP2, serves_branch=dict(episode_id=EP, branch_id=x, content_hash=b.hash(x)))
    b.outcome(x, "USED")
    r = b.record()
    assert [f.code for f in verify_shape(r)] == ["OUTCOME_CONTRADICTS_STEPS"]
    r.unreachable = {EP2}
    assert [f.code for f in verify_shape(r)] == ["OUTCOME_NOT_DETERMINABLE"]


def test_each_workflow_elsewhere_has_a_source():
    b = Build()
    ws = [b.workflow(episode_id=EP2) for _ in range(2)]
    steps = [b.step(workflow_id=w, episode_id=EP2) for w in ws]
    x = b.branch(covers_workflows=[dict(episode_id=EP2, workflow_id=w, content_hash=b.hash(w)) for w in ws])
    o = b.outcome(x, "USED")
    of = lambda i: dict(episode_id=EP2, node_id=i, content_hash=b.hash(i), audit_head="aa" * 32)
    b.merge("SELECTED", [(x, o, of(steps[0]))])
    assert b.codes() == ["SOURCE_MISSING"]
    b.nodes.pop()
    b.merge("SELECTED", [(x, o, of(steps[0]), of(ws[1]))])
    assert b.codes() == []


def test_a_late_result_names_the_step_that_was_given_up():
    b = Build()
    x = b.branch()
    first = b.step(x, ok=False, status="INTERRUPTED")
    b.step(x, late_result_of=first)
    b.outcome(x, "USED")
    assert b.codes() == []
    b.step(x, late_result_of=b.step(x, ok=False))                   # FAILED: that call was seen to end
    assert b.codes() == ["LATE_RESULT_INVALID"]


def test_what_a_writer_refuses_a_verifier_reports():
    b = Build()
    x = b.branch()
    s = b.step(x)
    o = b.outcome(x, "USED")
    second = b.get(o).model_copy(update={"node_id": UUID(int=800)})
    claims = b.get(x).model_copy(update={"node_id": UUID(int=801), "covers_steps": (s,)})
    for node in (second, claims):
        with pytest.raises(Layer3GovernanceError):
            refuse_out_of_place(b.record(), node)
    late = b.get(x).model_copy(update={"node_id": UUID(int=802)})
    refuse_out_of_place(b.record(), late)
    b.merge("SELECTED", [(x, o)])
    with pytest.raises(Layer3GovernanceError):
        refuse_out_of_place(b.record(), late)


def test_a_second_merge_is_refused_unless_it_settles_an_open_one():
    def merges(first):
        b = Build()
        x, y = b.branch("one"), b.branch("two")
        for z in (x, y):
            b.step(z)
        pairs = [(x, b.outcome(x, "USED")), (y, b.outcome(y, "DISCARDED"))]
        return b, pairs, b.merge(first, pairs)

    def refused(b, i):
        node = b.nodes.pop()
        assert node.node_id == i
        with pytest.raises(Layer3GovernanceError):
            refuse_out_of_place(b.record(), node)
        b.nodes.append(node)
        return True

    b, pairs, _ = merges("SELECTED")
    assert refused(b, b.merge("SELECTED", pairs)) and "GOAL_MERGED_TWICE" in b.codes()
    b, pairs, first = merges("SELECTED")
    assert refused(b, b.merge("SELECTED", pairs, resolves=first))            # it was not open
    b, pairs, first = merges("UNRESOLVED")
    settling = b.merge("SELECTED", pairs, resolves=first)
    node = b.nodes.pop()
    refuse_out_of_place(b.record(), node)                                    # the one that is allowed
    b.nodes.append(node)
    assert settling == node.node_id and "GOAL_MERGED_TWICE" not in b.codes()
    assert refused(b, b.merge("SELECTED", pairs, resolves=first)) and "GOAL_MERGED_TWICE" in b.codes()


def test_a_call_has_one_late_result():
    b = Build()
    x = b.branch()
    first = b.step(x, ok=False, status="INTERRUPTED")
    b.step(x, late_result_of=first)
    b.outcome(x, "USED")
    second = b.get(b.step(x, late_result_of=first))
    assert b.codes() == ["LATE_RESULT_TWICE"]
    b.nodes.remove(second)
    with pytest.raises(Layer3GovernanceError):
        refuse_out_of_place(b.record(), second)


def test_an_interrupted_erasure_can_be_told_from_lost_content():
    b = Build()
    s = b.step(input_state=text("a"), output_state=text("b"))
    _, fields = L.erase_content(b.nodes, b.get(s).input_state)
    how = dict(cia_identifier="cia", erasure_id=UUID(int=70), erasure_authority="GDPR-Art17", erasure_request_id="r")
    started = L.Layer3ErasureStarted(**how, started_at=T0, targets=[dict(node_id=i, field=f, hash=h) for i, f, h in fields])
    assert len(started.targets) > 1 and L.unfinished_erasure(started, []) == started.targets
    done = [L.Layer3ContentErased(**how, erased_at=T0, **t.model_dump()) for t in started.targets]
    assert L.unfinished_erasure(started, done[:1]) == started.targets[1:] and L.unfinished_erasure(started, done) == ()
    assert "store/1" not in started.model_dump_json()
