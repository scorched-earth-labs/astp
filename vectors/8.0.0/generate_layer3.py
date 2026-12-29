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
"""Regenerate layer3.json from the 8.0.0 draft Layer 3 constructions.

    python vectors/8.0.0/generate_layer3.py            # rewrite the file
    python vectors/8.0.0/generate_layer3.py --check    # exit 1 if the file is stale

The values were generated while 8.0.0 was a draft and are unchanged by ratification.

``commitments`` and ``method_key`` are fixed constructions. A node's own byte
form is the implementation's choice (SPEC 21, section 8); ``nodes`` shows the
reference one. Salts are fixed here for reproducibility.
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel

from astp.core import layer3_v4 as L
from astp.core.hash_canonical import canonical_value

OUT = Path(__file__).with_name("layer3.json")
T = datetime(2027, 1, 1, 9, 0, 0, 123000, tzinfo=timezone.utc)
CONTENT_SALT, RETRY_SALT, METHOD_SALT = bytes(range(32)), bytes(range(32, 64)), bytes(range(64, 96))
VALUE_SALTS = bytes(range(96, 128)), bytes(range(128, 160))


def nid(i: int) -> UUID:
    return UUID(f"00000000-0000-4000-8000-{i:012x}")


def shown(v):
    """A node as the reference form writes it, with each ``ref`` kept."""
    if isinstance(v, L.Committed):
        return {"hash": v.hash, "salt_id": v.salt_id, "ref": v.ref}
    if isinstance(v, BaseModel):
        return {f: shown(getattr(v, f)) for f in type(v).model_fields}
    return [shown(x) for x in v] if isinstance(v, (list, tuple)) else canonical_value(v)


def build() -> dict:
    commitments = []

    def c(kind, field, content, salt=CONTENT_SALT):
        made = L.commit_content(kind, field, content, salt=salt, ref=f"content/{len(commitments)}")
        commitments.append({"node_type": kind, "field": field, "content": content, "salt_hex": salt.hex() if salt else None,
                            "committed": json.loads(made.model_dump_json())})
        return made

    key = L.compute_method_key("search the archive", METHOD_SALT)
    where = dict(episode_id=nid(1), workflow_id=nid(2))
    said = dict(**where, declared_by="agent-α", declared_at=T)
    query = {"query": "é", "limit": 5}
    fork, first, second = nid(4), nid(5), nid(6)
    failed = L.ExecutionNodeV4(
        node_id=nid(7), **where, sequence_index=0, step_name="search", agent_id="agent-α", executed_at=T + timedelta(seconds=9),
        issued_at=T, started_at=T + timedelta(seconds=1), duration_ms=8000, finished_at=T + timedelta(seconds=8),
        input_state=c("ExecutionNode", "input_state", query, RETRY_SALT), status="FAILED", error_type="DEPENDENCY_FAILURE",
        error_detail=c("ExecutionNode", "error_detail", "host did not answer"), branch_id=first, batch_id=nid(20), issue_index=0,
        failure_reason="CAPTURED", failure_scope="ENVIRONMENT",
        conditions=[L.Condition(name="host_unreachable", value=c("ExecutionNode", "conditions[0].value", "archive"), observed_at=T)])
    nodes = [
        L.WorkflowDeclarationV4(node_id=nid(2), episode_id=nid(1), workflow_name="lookup", declared_by="agent-α", declared_at=T,
                                input_context=c("WorkflowDeclaration", "input_context", {"for": "person-1"}), shape_capture="RECORDED"),
        L.ExecutionGoal(node_id=nid(3), **said, statement=c("ExecutionGoal", "statement", "find the 2019 figure"), required=True),
        L.ExecutionBranch(node_id=first, **said, goal_id=nid(3), fork_id=fork, branch_index=0, origin="INITIAL",
                          method=c("ExecutionBranch", "method", "search the archive"), method_key=key, delivers=True),
        L.ExecutionBranch(node_id=second, **said, goal_id=nid(3), fork_id=fork, branch_index=1, origin="INITIAL",
                          method=c("ExecutionBranch", "method", "ask the registry", None),
                          method_key=L.compute_method_key("ask the registry", METHOD_SALT), delivers=True,
                          condition="ON_FAILURE_OF", condition_branch=first),
        L.ExecutionFork(node_id=fork, **said, fork_kind="ALTERNATIVES", sufficiency="ANY_OF", initial_branches=[first, second],
                        reason_code="hedge"),
        failed,
        L.ExecutionNodeV4(
            node_id=nid(8), **where, sequence_index=1, step_name="search", agent_id="agent-α", executed_at=T + timedelta(seconds=12),
            issued_at=T + timedelta(seconds=10), duration_ms=1500, input_state=c("ExecutionNode", "input_state", query, RETRY_SALT),
            output_state=c("ExecutionNode", "output_state", {"figure": 41.5}), status="COMPLETED", branch_id=first, retry_of=nid(7),
            depends_on=[L.Dependency(node_id=nid(7), kind="CONTROL")], depends_on_complete=True, descriptor_hash="ab" * 32),
        L.SkillInvocationV4(node_id=nid(9), **where, execution_node_id=nid(8), skill_id="archive-search", skill_source="local",
                            invoked_by="agent-α", input_parameters=c("SkillInvocation", "input_parameters", query), status="COMPLETED"),
        L.BranchOutcome(node_id=nid(10), **said, branch_id=first, state="USED", decided_by_kind="AGENT",
                        reason_code="result_sufficient", evidence=[nid(8)]),
        L.BranchOutcome(node_id=nid(11), **said, branch_id=second, state="NOT_RUN", decided_by_kind="AGENT", reason_code="not_required",
                        reason_text=c("BranchOutcome", "reason_text", "the archive answered"),
                        trigger=L.Trigger(subject=nid(8), status="COMPLETED")),
        L.ExecutionMerge(node_id=nid(12), **said, goal_id=nid(3), resolution="SELECTED", reason_code="result_sufficient",
                         branches=[L.MergeInput(branch_id=first, outcome_id=nid(10)), L.MergeInput(branch_id=second, outcome_id=nid(11))]),
        # the first branch split into a goal of its own, whose two results disagree
        L.ExecutionGoal(node_id=nid(13), **said, statement=c("ExecutionGoal", "statement", "read the scan"), required=True,
                        parent_branch_id=first),
        L.ExecutionMerge(node_id=nid(16), **said, goal_id=nid(13), resolution="UNRESOLVED",
                         trigger=L.Trigger(subject=nid(8), status="COMPLETED"),
                         branches=[L.MergeInput(branch_id=nid(14), outcome_id=nid(17)),
                                   L.MergeInput(branch_id=nid(15), outcome_id=nid(18), sources=[
                                       L.Source(episode_id=nid(30), node_id=nid(31), content_hash="cd" * 32, audit_head="ef" * 32)])],
                         conflicts=[L.Conflict(between=[nid(14), nid(15)], subject=c("ExecutionMerge", "conflicts[0].subject", "the figure"),
                                               values=[c("ExecutionMerge", "conflicts[0].values[0]", "41.5", VALUE_SALTS[0]),
                                                       c("ExecutionMerge", "conflicts[0].values[1]", "47.5", VALUE_SALTS[1])])]),
        L.ExecutionNodeV4(
            node_id=nid(19), **where, sequence_index=3, step_name="read", agent_id="agent-α", executed_at=T + timedelta(seconds=40),
            finished_at=T + timedelta(seconds=30), output_state=c("ExecutionNode", "output_state", "41.5"), status="COMPLETED",
            late_result_of=nid(21)),
    ]
    # a workflow of another Episode that carries out the first branch
    nodes.append(L.WorkflowDeclarationV4(
        node_id=nid(22), episode_id=nid(30), workflow_name="archive lookup", declared_by="agent-β", declared_at=T, shape_capture="RECORDED",
        input_context=c("WorkflowDeclaration", "input_context", {}, b"\x2a" * 32),
        serves_branch=L.ServesBranch(episode_id=nid(1), branch_id=first, content_hash=L.compute_layer3_content_hash_v4(nodes[2]))))
    assert key != L.compute_method_key("ask the registry", METHOD_SALT)
    return {
        "status": "Ratified with SPEC 8.0.0 (Episode of Record 26626abd-8932-4a29-b60b-281bcb99be57). Every value is fixed: a construction never changes in place, so a different value is a new versioned construction.",
        "commitments": commitments,
        "method_key": {"method": "search the archive", "salt_hex": METHOD_SALT.hex(), "key": json.loads(key.model_dump_json())},
        "field_lists": {t: list(L.hashed_fields(t)) for t in L.NODE_TYPES},
        "nodes": [{"node": shown(n), "content_hash": L.compute_layer3_content_hash_v4(n)} for n in nodes],
    }


if __name__ == "__main__":
    text = json.dumps(build(), indent=1, ensure_ascii=False) + "\n"
    if "--check" in sys.argv:
        sys.exit(0 if OUT.exists() and OUT.read_text(encoding="utf-8") == text else 1)
    OUT.write_text(text, encoding="utf-8")
    print("wrote", OUT)
