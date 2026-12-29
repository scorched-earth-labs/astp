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
"""What a reader may conclude about when Layer 3 steps ran (SPEC 8.0.0 DRAFT, not ratified).

SPEC §21 §18. Every function
answers True or None. None is "unstated": the record does not show it. It never
means "no".
"""

from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Mapping, Optional, Tuple
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator

from astp.core.layer3_v4 import ExecutionNodeV4, ExecutionRecordedV4
from astp.core.workflow_execution import ExecutionStatus, PrecedesEdgeType


class ClockSources(BaseModel):
    """Each identifier names one clock. Two hosts that both say ``system`` would
    read as one, so a host's clock is named with its host."""
    model_config = ConfigDict(frozen=True)
    issue: str
    outcome: str
    start: Optional[str] = None
    finish: Optional[str] = None
    write: str


class ClockBound(BaseModel):
    model_config = ConfigDict(frozen=True)
    a: str
    b: str
    max_difference_ms: int


class ObservationDeclared(BaseModel):
    """The ``forward_delta`` of ``OBSERVATION_DECLARED``."""
    model_config = ConfigDict(frozen=True)
    cia_identifier: str
    node_types: Tuple[str, ...]
    issue_observed_before_start: bool
    clocks: ClockSources
    clock_bounds: Tuple[ClockBound, ...] = ()
    observers: Tuple[dict, ...] = ()

    @model_validator(mode="after")
    def _one_clock_for_duration(self):
        if self.clocks.issue != self.clocks.outcome:
            raise ValueError("issue and outcome share one clock source, because duration_ms is measured between them")
        return self

    def bound(self, a: Optional[str], b: Optional[str]) -> Optional[timedelta]:
        """The largest difference between two clocks. None if it was not declared."""
        if a is None or b is None:
            return None
        if a == b:
            return timedelta(0)
        found = [c.max_difference_ms for c in self.clock_bounds if {c.a, c.b} == {a, b}]
        return timedelta(milliseconds=max(found)) if found else None


class TimedStep(BaseModel):
    """A step, its ``EXECUTION_RECORDED`` event and the declaration that governs it, if a valid one does."""
    node: ExecutionNodeV4
    event: ExecutionRecordedV4
    declared: Optional[ObservationDeclared] = None


def governing_declaration(event: ExecutionRecordedV4, event_sequence: int,
                          declarations: Mapping[int, ObservationDeclared]) -> Tuple[Optional[ObservationDeclared], Optional[str]]:
    """``(declaration, problem)``. ``declarations`` is keyed by ``delta_sequence`` in
    the event's own chain. An invalid reference governs nothing."""
    ref = event.observation_declaration
    if ref is None:
        return None, None
    d = declarations.get(ref)
    if d is None or ref >= event_sequence:
        return None, "names no earlier declaration in its chain"
    if d.cia_identifier != event.cia_identifier or "ExecutionNode" not in d.node_types:
        return None, "names a declaration by another principal or for other nodes"
    return d, None


def _earlier(first: Optional[datetime], first_clock: str, a: TimedStep, second: Optional[datetime], second_clock: str, b: TimedStep) -> bool:
    """Whether ``first`` is earlier than ``second``, by more than any difference
    between their clocks. Equal times order nothing."""
    if first is None or second is None or a.declared is None or b.declared is None:
        return False
    x, y = getattr(a.declared.clocks, first_clock), getattr(b.declared.clocks, second_clock)
    if x is None or y is None:
        return False
    if x == y:
        return first < second
    bounds = (a.declared.bound(x, y), b.declared.bound(x, y))
    return None not in bounds and second - first > max(bounds)


def issue_before_start(s: TimedStep) -> Optional[str]:
    """What stands behind a declaration that the issue is observed before the
    start: ``tested`` against this step's own times, ``contradicted`` by them, or
    ``declared`` where they are missing or not comparable. None: not declared."""
    d = s.declared
    if d is None or not d.issue_observed_before_start:
        return None
    bound = d.bound(d.clocks.issue, d.clocks.start)
    if bound is None or s.node.issued_at is None or s.node.started_at is None:
        return "declared"
    return "contradicted" if s.node.issued_at - s.node.started_at > bound else "tested"


def finished_before(a: TimedStep, b: TimedStep) -> Optional[str]:
    """How the record shows that A finished before B started: ``execution`` times,
    or the writer's view, ``writer_tested`` or ``writer_declared``."""
    if _earlier(a.node.finished_at, "finish", a, b.node.started_at, "start", b):
        return "execution"
    behind = issue_before_start(b)
    if (a.node.status is not ExecutionStatus.INTERRUPTED and behind in ("tested", "declared")
            and _earlier(a.node.executed_at, "write", a, b.node.issued_at, "issue", b)):
        return f"writer_{behind}"
    return None


def overlapped(a: TimedStep, b: TimedStep) -> Optional[bool]:
    """Only from execution times. Overlapping issue-to-outcome intervals show nothing."""
    both = (_earlier(a.node.started_at, "start", a, b.node.finished_at, "finish", b)
            and _earlier(b.node.started_at, "start", b, a.node.finished_at, "finish", a))
    return True if both else None


def had_to_wait_for(a: TimedStep, b: TimedStep) -> Optional[bool]:
    """B was not allowed to start before A finished. A constraint, not a proof that it was obeyed."""
    waits = {p.node_id for p in b.event.preceded_by if p.edge_type in (PrecedesEdgeType.SEQUENTIAL, PrecedesEdgeType.CONDITIONAL)}
    return True if a.node.node_id in waits else None


def check_edges(events: Iterable[Tuple[int, ExecutionRecordedV4]],
                stored: Iterable[Tuple[UUID, UUID, Optional[PrecedesEdgeType]]]) -> List[str]:
    """The event's list is authoritative. ``events`` is one chain, with sequences;
    ``stored`` is ``(source, target, edge_type)`` as the graph holds it."""
    events = list(events)
    at: Dict[UUID, int] = {e.execution_node_id: n for n, e in events}
    listed = {(p.node_id, e.execution_node_id): p.edge_type for _, e in events for p in e.preceded_by}
    out = [f"{t} lists a source with no earlier event: {s}" for s, t in listed if s not in at or at[s] >= at[t]]
    held = {(s, t): kind for s, t, kind in stored if t in at}      # an older target is outside these rules
    for key in sorted(set(listed) | set(held), key=str):
        if key not in listed:
            out.append(f"stored edge {key[0]} to {key[1]} is not in the event")
        elif key not in held:
            out.append(f"listed edge {key[0]} to {key[1]} is not stored")
        elif listed[key] != held[key]:
            out.append(f"stored edge {key[0]} to {key[1]} has another type")
    return out


def observation_is_falsified(d: ObservationDeclared, issued_at: datetime, true_start: datetime) -> bool:
    """One issue later than the start the tool host logged, by more than the
    declared bound, disproves ``issue_observed_before_start``."""
    bound = d.bound(d.clocks.issue, d.clocks.start)
    return d.issue_observed_before_start and bound is not None and issued_at - true_start > bound


def bound_is_falsified(bound: ClockBound, a_reads: datetime, b_reads: datetime) -> bool:
    return abs(a_reads - b_reads) > timedelta(milliseconds=bound.max_difference_ms)
