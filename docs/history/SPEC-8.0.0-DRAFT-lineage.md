> **HISTORICAL — retained for provenance.** One of the amendment drafts reviewed in Episode `18839395-c21c-4168-9af7-ad57be578e9c` and folded into [`SPEC.md`](../../SPEC.md) 8.0.0-draft at commit `af43eeb`. Where the two differ, `SPEC.md` is later and governs. Do not implement from this document.

# ASTP 8.0.0 — Layer 3 Lineage (Draft)

**Version:** 8.0.0-draft.5
**Status:** Draft for review — **not ratified, not normative.**
**Authors:** Scorched Earth Labs
**Date:** 2026-12-28
**Written against:** `SPEC.md` 7.0.1 (`a37409a`), the 8.0.0 version plan (draft.4), and parts A to G of the Layer 3 lineage proposal v0.8
**Applies To:** §21 §5, §6, §7, §8, §11; EX-001, SK-001, L3-008, CIA-003, CIA-004, Appendix 21-B

## 1. Execution times (parts A, D, F, G)

`ExecutionNode` gains three fields. All are optional, immutable and hashed.

| Field | Meaning | NULL when |
|---|---|---|
| `issued_at` | When the writer observed the call being issued | Not observed |
| `started_at` | When the call started, observed where it ran | Not observed |
| `finished_at` | When the call finished, observed where it ran | Not observed |

Two existing fields get definitions:

| Field | Meaning | NULL when |
|---|---|---|
| `executed_at` | The writer's wall-clock time when it wrote the node. It MUST NOT be earlier than its observation of the final outcome. | Never |
| `duration_ms` | From observing the issue to observing the final outcome, including any time spent queued. It says nothing about how long the call itself ran. | The call was interrupted, or its issue was not observed |

1. NULL means "not observed". It never means "did not happen".
2. No time is derived from another field. In particular, `executed_at` minus `duration_ms` is not a start time: the two may come from different clocks.
3. A call whose issue was not observed is still recorded, with the outcome the writer did observe.
4. An interrupted call may have `started_at` and no `finished_at`. Its interval is open, so whether it overlaps a later call is unstated. From `4.0.0`, `FAILED` means the writer observed the call end. A timeout reported from where the call ran is an observed end, so `FAILED` is allowed. A writer that stops waiting first records `INTERRUPTED`. `error_type` `TIMEOUT` pairs with either status. §21 §5 is amended to say this.
5. A `duration_ms` that is not NULL requires an `issued_at` that is not NULL. Both ends of `duration_ms` come from one clock source.
6. Every timestamp on a node with the new `schema_version` MUST carry a UTC offset.

**Schema version.** `WorkflowDeclaration`, `ExecutionNode` and `SkillInvocation` written under 8.0.0 have `schema_version` `4.0.0`. The shape draft adds further fields to each and gives the full order (§8.1 there). For `ExecutionNode`, EX-001 becomes two field lists: the new one applies from `4.0.0`. In the new list, `issued_at`, `started_at` and `finished_at` follow `duration_ms`. Existing nodes keep their list and their hashes, and gain no times and no definitions after the fact.

## 2. Why `issued_at` is needed

Proposal v0.8 lets a reader conclude that A finished before B started when A's outcome was observed before B's issue. No 7.0.1 field records when an issue was observed, and rule 2 forbids deriving it, so a reader could never apply the rule. `issued_at` stores it. It is not a start time and MUST NOT be read as one.

## 3. Precedence edges (part B)

| `edge_type` | Meaning |
|---|---|
| `SEQUENTIAL` | The target was not allowed to start until the source finished |
| `PARALLEL` | The two were allowed to run at the same time. It does not say that they did. |
| `CONDITIONAL` | Whether the target could run depended on the source's outcome. The target therefore also had to wait for the source to finish, as in `SEQUENTIAL`. |
| Absent | No constraint is stated, the same as having no edge |

- **No default.** L3-008 today records `SEQUENTIAL` by default. That would now claim a constraint nobody applied, so the default is removed.
- **Committed in the audit chain.** Edges are in no hash today, so a label could be changed without trace. `EXECUTION_RECORDED` gains a required field, `preceded_by`: a list of source node identifiers with their `edge_type`, stored in `forward_delta`, which §8.1 hashes. An empty list states nothing; it does not mean "first step".
- **The list is authoritative.** A stored edge that the target's event does not list is not evidence, and a verifier reports the mismatch. `sequence_gap` is not listed, is not evidence, and is ignored by that check.
- **Sources come first.** Each source already has an earlier `EXECUTION_RECORDED` in the same chain. For a `PARALLEL` pair the node written later carries the edge, so its direction shows only the order of writing.
- **Older edges.** The definitions apply only to an edge whose target node has the new `schema_version`.

## 4. Declared observation (part E)

A new audit event, `OBSERVATION_DECLARED`, is written by the principal it describes. Its fields are in `forward_delta`:

| Field | Content |
|---|---|
| `cia_identifier` | The principal |
| `node_types` | The Layer 3 node types it covers |
| `issue_observed_before_start` | Boolean: whether the principal observes every issue no later than the call starts |
| `clocks` | The clock source for each of issue, outcome, start, finish and write. Issue and outcome MUST share one, as `duration_ms` requires. |
| `clock_bounds` | Pairs of clock sources, with the largest difference between them in milliseconds |
| `observers` | Any component that observes for the principal, what it observes, and its clock |

1. **`true` must be testable.** A `true` declaration names the same clock source for issue and start, or declares the bound between them. Otherwise a reader treats it as `false`.
2. `EXECUTION_RECORDED` gains a field, `observation_declaration`: the `delta_sequence` of the governing declaration in the same chain, or NULL. It too is in `forward_delta`. A declaration governs the events that name it. Each chain needs its own declaration.
3. **A valid reference** names an `OBSERVATION_DECLARED` record that is earlier in the same chain, has the event's `cia_identifier` and covers `ExecutionNode`. A verifier reports an invalid one, and treats it as none.
4. An event that names no declaration licenses no conclusion from timing. If the declaration says `false`, only the first row of §5 is unavailable.
5. For a call in flight when a declaration changes, the event names the declaration under which the call was observed.
6. It changes no node and no node hash.

## 5. What a reader may conclude

| Conclusion | Needs |
|---|---|
| A finished before B started, from the writer's view | A's `status` is not `INTERRUPTED`, A's `executed_at` is no later than B's `issued_at`, and B's writer declares `issue_observed_before_start` |
| A finished before B started, from execution times | A's `finished_at` is no later than B's `started_at` |
| A and B overlapped | Each one's `started_at` is earlier than the other's `finished_at` |
| B was not allowed to start before A finished | A `SEQUENTIAL` or `CONDITIONAL` edge from A to B, listed in B's event. It shows B did not start early only if the executor obeyed it. |

Every comparison needs both times to come from one declared clock source, or from two with a declared bound. With a bound, the gap must exceed it. If A and B name different declarations, both must use the same clock source identifier, or both must declare the bound. Without a match, the result is "unstated", not "no". Overlapping issue-to-outcome intervals never show that two calls ran at the same time.

## 6. Conformance tests

- **Observation lag.** Compare each `issued_at` with the true start logged by the tool host. One issue later than its true start, by more than the declared bound between the two clocks, falsifies a `true` declaration.
- **Clock bound.** Compare the two sources. One difference above the declared bound falsifies it.
- **Vectors.** Both EX-001 lists; NULL for each time; an interrupted call; a writer that gives up on a call still running; a timestamp with no offset, refused; an edge with no type; a stored edge the event does not list; a declaration change with a call in flight. CIA-004 covers five event types.

## 7. Skill invocations

`SkillInvocation` takes `schema_version` `4.0.0` so that these definitions never reach older nodes. The shape draft adds failure fields, so SK-001 also becomes two field lists.

- `invoked_at` is when the writer observed the invocation being issued. It becomes nullable, and NULL means "not observed". `SKILL_INVOKED` and CIA-004 change to match.
- `duration_ms` has the definition and NULL rules of §1, with `invoked_at` in place of `issued_at`.
- A skill records no outcome time and no write time, so §5 licenses no ordering between skills. `SKILL_PRECEDES` is in no hash and is not evidence in 8.0.0.
- `SKILL_INVOKED` names no declaration, so one that lists `SkillInvocation` governs nothing in 8.0.0.
- **Appendix 21-B.** It compares `invoked_at` with the time the Episode froze. That field is now an issue time and may be NULL. For a `4.0.0` skill the check uses the `wall_clock_time` of its `SKILL_INVOKED` record.
