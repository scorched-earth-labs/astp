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
"""What may be concluded about when steps ran, SPEC 8.0.0 draft (lineage sections 3 to 6)."""

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

from astp.core import layer3_timing as M
from astp.core.layer3_v4 import ExecutionNodeV4, creation_event
from astp.core.workflow_execution import PrecedesEdgeType as P

T = datetime(2027, 1, 1, tzinfo=timezone.utc)


def at(ms): return None if ms is None else T + timedelta(milliseconds=ms)


def declared(before=True, bounds=(), **clocks):
    c = {**dict(issue="writer", outcome="writer", write="writer", start="writer", finish="host"), **clocks}
    return M.ObservationDeclared(cia_identifier="cia", node_types=("ExecutionNode",), issue_observed_before_start=before, clocks=c,
                                 clock_bounds=[dict(a=a, b=b, max_difference_ms=n) for a, b, n in bounds])


def step(i, d, issued=None, started=None, finished=None, written=0, status="COMPLETED", after=()):
    fail = {} if status == "COMPLETED" else dict(error_type="TIMEOUT", failure_reason="NOT_CAPTURED")
    n = ExecutionNodeV4(node_id=UUID(int=i), workflow_id=UUID(int=90), episode_id=UUID(int=91), sequence_index=i, step_name="s", agent_id="a",
                        executed_at=at(written), issued_at=at(issued), started_at=at(started), finished_at=at(finished), status=status, **fail)
    _, e = creation_event(n, "cia", preceded_by=[dict(node_id=UUID(int=s), edge_type=k) for s, k in after])
    return M.TimedStep(node=n, event=e, declared=d)


SAME = declared()
HOST = declared(start="host")


def test_finished_before_from_the_writer_s_view():
    def ask(d=SAME, written=10, issued=10, status="COMPLETED", db=None):
        return M.finished_before(step(1, d, written=written, status=status), step(2, db or d, issued=issued))
    assert ask() is None and ask(written=9) == "writer_declared"      # equal times order nothing
    assert ask(written=11) is None and ask(written=9, status="INTERRUPTED") is None and ask(written=9, status="FAILED") == "writer_declared"
    assert ask(d=declared(before=False), written=9) is None and ask(issued=None, written=9) is None
    assert ask(d=HOST, written=9) == "writer_declared"               # not testable: it stands, and is labelled
    assert M.finished_before(step(1, None, written=1), step(2, SAME, issued=9)) is None
    assert M.finished_before(step(1, SAME, written=1), step(2, None, issued=9)) is None


def test_a_declaration_is_tested_where_the_step_has_both_times():
    a = step(1, SAME, written=9)
    assert M.finished_before(a, step(2, SAME, issued=10, started=12)) == "writer_tested"
    wrong = step(2, SAME, issued=10, started=8)
    assert M.issue_before_start(wrong) == "contradicted" and M.finished_before(a, wrong) is None
    assert M.issue_before_start(step(2, HOST, issued=10, started=8)) == "declared"        # two clocks and no bound
    assert M.issue_before_start(step(2, None, issued=10, started=8)) is None


def test_finished_before_from_execution_times():
    def ask(d, finished, started):
        return M.finished_before(step(1, d, finished=finished, written=99), step(2, d, started=started, issued=0))
    assert ask(HOST, 9, 10) == "execution" and ask(HOST, 10, 10) is None and ask(HOST, None, 10) is None
    assert ask(SAME, 10, 20) is None                                 # two clocks and no bound
    bounded = declared(bounds=[("host", "writer", 5)])
    assert ask(bounded, 10, 16) == "execution" and ask(bounded, 10, 15) is None


def test_two_declarations_need_one_clock_or_a_bound_in_both():
    a, b = declared(start="h1", finish="h1"), declared(start="h2", finish="h2")
    ask = lambda x, y, gap: M.finished_before(step(1, x, finished=0, written=99), step(2, y, started=gap, issued=0))
    assert ask(a, b, 100) is None
    ba, bb = (declared(start=h, finish=h, bounds=[("h1", "h2", n)]) for h, n in (("h1", 5), ("h2", 20)))
    assert ask(ba, b, 100) is None and ask(ba, bb, 21) == "execution" and ask(ba, bb, 20) is None     # the larger bound decides


def test_overlap_needs_execution_times():
    def ask(a, b, d=HOST):
        return M.overlapped(step(1, d, started=a[0], finished=a[1]), step(2, d, started=b[0], finished=b[1]))
    assert ask((0, 10), (5, 15)) is True and ask((0, 10), (0, 10)) is True
    assert ask((0, 10), (10, 20)) is None and ask((0, None), (5, 15)) is None and ask((0, 10), (5, 15), SAME) is None
    assert M.overlapped(step(1, HOST, issued=0, written=10), step(2, HOST, issued=5, written=15)) is None


def test_only_a_listed_edge_shows_a_constraint():
    a = step(1, SAME)
    for kind, want in ((P.SEQUENTIAL, True), (P.CONDITIONAL, True), (P.PARALLEL, None), (None, None)):
        assert M.had_to_wait_for(a, step(2, SAME, after=[(1, kind)])) is want
    assert M.had_to_wait_for(a, step(2, SAME)) is None


def test_edges_against_events():
    one, two = step(1, SAME).event, step(2, SAME, after=[(1, P.SEQUENTIAL)]).event
    a, b, older = UUID(int=1), UUID(int=2), UUID(int=3)
    chain = [(1, one), (2, two)]
    assert M.check_edges(chain, [(a, b, P.SEQUENTIAL)]) == []
    assert M.check_edges(chain, [(a, b, P.SEQUENTIAL), (a, older, P.PARALLEL)]) == []                 # target written before 8.0.0
    assert "another type" in M.check_edges(chain, [(a, b, P.PARALLEL)])[0]
    assert "not stored" in M.check_edges(chain, [])[0]
    assert "not in the event" in M.check_edges(chain, [(a, b, P.SEQUENTIAL), (b, a, P.SEQUENTIAL)])[0]
    assert "no earlier event" in M.check_edges([(1, two), (2, one)], [(a, b, P.SEQUENTIAL)])[0]
    assert "no earlier event" in M.check_edges([(2, two)], [(a, b, P.SEQUENTIAL)])[0]


def test_a_declaration_governs_only_events_that_validly_name_it():
    e = step(1, SAME).event
    named = lambda n: e.model_copy(update={"observation_declaration": n})
    assert M.governing_declaration(e, 9, {3: SAME}) == (None, None)
    assert M.governing_declaration(named(3), 9, {3: SAME}) == (SAME, None)
    for event, seq, d in ((named(4), 9, SAME), (named(3), 3, SAME), (named(3), 9, SAME.model_copy(update={"cia_identifier": "x"})),
                          (named(3), 9, SAME.model_copy(update={"node_types": ("SkillInvocation",)}))):
        found, problem = M.governing_declaration(event, seq, {3: d})
        assert found is None and problem


def test_a_declaration_can_be_disproved():
    d = declared(start="host", bounds=[("writer", "host", 5)])
    assert not M.observation_is_falsified(d, at(5), at(0)) and M.observation_is_falsified(d, at(6), at(0))
    assert not M.observation_is_falsified(HOST, at(99), at(0))       # it claims nothing
    assert M.bound_is_falsified(d.clock_bounds[0], at(0), at(6)) and not M.bound_is_falsified(d.clock_bounds[0], at(5), at(0))
    with pytest.raises(ValueError):
        declared(outcome="host")
