> **HISTORICAL — retained for provenance.** One of the amendment drafts reviewed in Episode `18839395-c21c-4168-9af7-ad57be578e9c` and folded into [`SPEC.md`](../../SPEC.md) 8.0.0-draft at commit `af43eeb`. Where the two differ, `SPEC.md` is later and governs. Do not implement from this document.

# ASTP 8.0.0 — Layer 3 Shape and Failed Work (Draft)

**Version:** 8.0.0-draft.7
**Status:** Draft for review — **not ratified, not normative.**
**Authors:** Scorched Earth Labs
**Date:** 2026-12-28
**Written against:** `SPEC.md` 7.0.1 (`a37409a`), the 8.0.0 lineage draft (draft.4), the Layer 3 Expansion Research Proposal v0.8, and the process-lineage catalogue and pilot results in Episode `18839395`
**Applies To:** §21 §4 to §13 and Appendix 21-B; `CONFORMANCE-LAYER3.md`: WF-001, EX-001, EX-003, SK-001, CIA-004, L3-004, L3-005, L3-006, L3-007

## 1. What this adds

Layer 3 records steps in a line. It cannot say that work split, which approaches were tried for one goal, how the results were brought together, or why an approach was dropped. This draft adds that shape, and makes failed work say what failed and whether the reason was captured.

| Question | Answered by |
|---|---|
| What was the work trying to achieve? | `ExecutionGoal` |
| Which approaches were planned or tried? | `ExecutionBranch` |
| Where did the work split? | `ExecutionFork` |
| Was this a retry or a different approach? | `retry_of`, or a different branch |
| What happened to each approach, and why? | `BranchOutcome` |
| How did the goal end, and what disagreed? | `ExecutionMerge` |
| What failed, and do we know why? | §7 |

**These are not the §19 primitives.** An execution fork creates no Episode, and an execution merge joins no cognitive record. All five types are Layer 3 nodes. L3-I1 and L3-I2 apply to them as written. L3-I6, W-L3-2 and Appendix 21-B name the three existing types, so each is amended to name all eight. L3-I3 (terminal on write) is amended to name seven: `ExecutionNode`, `SkillInvocation` and the five new types. `WorkflowDeclaration` stays under L3-I4.

## 2. Erasable content

Free text and JSON never enter a Layer 3 preimage or audit record directly. A field marked `Committed` is stored as `{ hash, salt_id, ref }`:

```
plain   = SHA3-256( "LAYER3_CONTENT:v1:"        ‖ STRING(node_type) ‖ STRING(field) ‖ BYTES(content) )
salted  = SHA3-256( "LAYER3_CONTENT_SALTED:v1:" ‖ STRING(node_type) ‖ STRING(field) ‖ BYTES(salt) ‖ BYTES(content) )
```

These constructions and `method_key` are fixed SHA3-256. They are the one exception to §21 §8, which leaves a node's own byte form and hash function to the implementation.

1. The stored bytes are the hashed bytes; nothing is normalized. `content` is UTF-8 text, or canonical JSON (§5.1.2). `hash` and `salt_id` are in the node's preimage. `ref`, the pointer to the content and any salt, is not. The §8 table and W-L3-2 list it as excluded.
2. **Salted is the default.** The plain form is allowed only where the implementation knows that the content holds no personal data. Low-entropy personal data MUST be salted, as in G-42.
3. Each field draws its own salt. The one exception is a retry, whose `input_state` MAY reuse the salt of the `input_state` it retries, so that a verifier can tell whether the input was the same. Two commitments are comparable when both are plain, or when their `salt_id`s are equal, and otherwise not.
4. **Erasure** destroys the content and its salt and clears `ref`. Fields that share a salt are erased together. The node's hash does not move. Identifiers, codes, states and times are never erased, so the shape survives.
5. The erasure is witnessed by a Layer 3 audit event, `LAYER3_CONTENT_ERASED`, naming the node, the field and the unchanged `hash`. It is not an Episode codicil: L3-I1 forbids a Layer 1 or 2 hash from naming a Layer 3 node.
6. Erasure is allowed on a frozen Episode. It creates no node, so L3-I6 does not refuse it, as it does not refuse `close_workflow`. L3-I3 is amended to permit clearing `ref` and nothing else. L3-I4 is amended to permit clearing `ref` in the three committed fields of a `WorkflowDeclaration`, and §10 to permit it after a terminal status. W-L3-4 is amended to cover the erasure event.

**Existing content fields take the same form from `4.0.0`** (Devin, 2026-12-28):

| Node | Fields |
|---|---|
| `WorkflowDeclaration` | `input_context`, `expected_outputs`, `error_detail` |
| `ExecutionNode` | `input_state`, `output_state`, `error_detail` |
| `SkillInvocation` | `input_parameters`, `output_result`, `error_detail` |

- A workflow's `error_detail` stays outside the node's hash, but `WORKFLOW_CLOSED` copies it into the audit chain, which is hashed. From `4.0.0` that event carries the commitment and never the content.
- NULL still means what it meant. A verifier can see that a result or a reason existed after its content is erased.
- Nodes written before `4.0.0`, and their events, keep their content in their hashes. It cannot be erased, and the specification says so.
- `agent_id`, `declared_by`, `invoked_by` and similar fields stay as they are. The identifier rule (author and reasoner draft §3.1) applies to them.
- `workflow_name`, `step_name`, `skill_id` and `skill_version` are identifiers or codes, as are `trigger_context` and `explicit_reason` on a Layer 3 audit event (§8.1). From `4.0.0` they MUST NOT carry content or name a person.

## 3. Goal, branch and fork

Every type also has `node_id`, `node_type`, `schema_version`, `workflow_id`, `episode_id`, `declared_by` and `declared_at`. All fields are immutable and hashed, except the `ref` inside a `Committed` field.

```
ExecutionGoal {
  statement          Committed
  required           Boolean
  constraints        Committed?
}
ExecutionBranch {
  goal_id            UUID        (→ ExecutionGoal)
  fork_id            UUID?       (→ ExecutionFork; NULL if nothing split)
  branch_index       Integer?    (INITIAL on a fork only; else NULL)
  origin             INITIAL | ADDED
  method             Committed   (tool, settings, assumptions)
  method_key         { hash, salt_id }   (equal for equal methods under one salt)
  delivers           Boolean     (expected to produce the goal's deliverable)
  condition          ALWAYS | ON_FAILURE_OF | ON_SUCCESS_OF
  condition_branch   UUID?       (REQUIRED unless ALWAYS)
  trigger            Trigger?    (REQUIRED when ADDED)
  covers_steps       UUID[]      (steps already written, same workflow)
  covers_workflows   WorkflowRef[]
}
ExecutionFork {
  fork_kind          ALTERNATIVES | DIVISION
  sufficiency        ANY_OF | ALL_OF | FIRST_WINS
  forked_from        UUID[]      (the steps it follows; empty at the start)
  parent_branch_id   UUID?       (set when a branch itself splits)
  initial_branches   UUID[]      (at least two)
  reason_code        String?
  reason_text        Committed?
}
Trigger     { subject: UUID, status: COMPLETED | FAILED | INTERRUPTED }
WorkflowRef { episode_id, workflow_id, content_hash }
```

1. **A branch is one planned approach to one goal.** It needs no fork. A workflow with a single approach may still declare it, which is the only way to say beforehand which call `delivers`.
2. `ALTERNATIVES` means different approaches, and `DIVISION` different parts of one job, with `sufficiency` `ALL_OF`. Under either, the branches share one `goal_id`. A part that is reconciled separately declares its own goal and fork beneath its branch.
   - `ANY_OF`: any one result is enough, and the others may still finish.
   - `FIRST_WINS`: the first result is taken, and the others are stopped.
   - `ALL_OF`: every branch is needed.
3. A fork commits together with every branch in `initial_branches`, which has no duplicates, or not at all. A verifier checks that each exists, names the fork, is `INITIAL`, and has as `branch_index` its position in the list. The index is a position, not a priority. An `ADDED` branch has none; the audit chain orders it.
4. A branch thought of later is `ADDED`. Its `trigger` names the step and status that led to it. A `condition` is a plan; a `trigger` is a reason given afterwards. Neither is read as the other.
5. **Work that was already done.** Steps already written carry a NULL `branch_id` and cannot change. A later branch lists them in `covers_steps`. A step belongs directly to at most one branch, and a workflow to at most one, by one route. A verifier labels membership through `covers_steps` or `covers_workflows` retroactive.
6. **Declared before it ran.** This is judged for each branch, not each fork, and only where both events are in one audit chain. Under `shape_capture` `RECORDED` (§4), the chain key MUST put all of a workflow's events in one chain. The branch's audit event precedes the `EXECUTION_RECORDED` of all its steps. A `condition` counts as plan-time only if the branch's event also precedes every step of `condition_branch`. A later branch of the same goal with an equal `method_key` and a `condition` that is not `ALWAYS`, where the earlier branch was a plan-time `ALWAYS`, is reported as contradicting the plan. It is "not comparable" where the keys have different salts, and "not determinable" where the two events are not in one chain. Any other second branch by an equal method is reported as "method declared twice for one goal", because one method is one branch (§4). These are reports; both branches stay valid.
7. `method_key.hash` = `SHA3-256( "LAYER3_METHOD_KEY:v1:" ‖ BYTES(salt) ‖ BYTES(canonical method) )`. It is always salted, with one salt for the whole Episode used for nothing else. Erasing any `method` also destroys that salt. Keys already written still compare, and none can be tested against a guess. A branch declared afterwards uses a new salt. `hash` and `salt_id` are both in the preimage, and keys with different `salt_id`s are reported as "not comparable", never as different methods.
8. **The steps of a branch** are the steps that name it, those in its `covers_steps`, every step of a workflow that serves it or is covered by it, and the steps of every branch of a fork whose `parent_branch_id` names it.
9. No branch is added to a goal that already has a merge.

## 4. Fields on existing nodes

From `schema_version` `4.0.0`, `ExecutionNode` gains these immutable, hashed fields after those of the lineage draft:

| Field | Meaning | NULL means |
|---|---|---|
| `branch_id` | The branch the step belongs to | On no branch declared at that time |
| `batch_id`, `issue_index` | Calls issued together, and their order in that issue | Not observed |
| `retry_of` | The step this one repeats by the same method | Not declared a retry |
| `depends_on` | Steps it depended on, each `DATA` (used its result) or `CONTROL` (exists because of its outcome) | Not stated |
| `depends_on_complete` | Whether that list is everything it depended on | Not stated |
| `descriptor_hash` | The reasoner behind `agent_id`, which carried out the step | None recorded |
| `evidence_hash` | Evidence about that run (reasoner additions, item 4) | None recorded |

1. L3-I5 linked a retry to its original only by a shared `step_name`. `retry_of` states it. The earlier step is in the same workflow and is not `COMPLETED`.
2. The same method with a different input is a new attempt on the same branch, not a retry. Another method is another branch.
3. An empty `depends_on` with `depends_on_complete` true states that the step depended on nothing. Without that flag a missing dependency means "unknown", never "independent".
4. Dependencies are optional. In the pilot they did not help a reader of one trace; goals, branches, outcomes and reasons did.
5. `PRECEDES` keeps its meaning: a scheduling constraint, not a cause.
6. A reasoner descriptor is a record keyed by its own hash, not a Layer 1 or 2 node, so naming it by hash does not touch L3-I1.

`WorkflowDeclaration` also takes `4.0.0`, which the lineage draft did not foresee. It gains two immutable, hashed fields:

- **`serves_branch`**: `{ branch_id, content_hash }`, nullable, for a branch carried out by its own workflow. Audit order does not exist between chains, so the hash is what shows that the branch existed first.
- **`shape_capture`**: `RECORDED` or `NOT_RECORDED`. Under `RECORDED`, every split MUST be recorded, and only then does the absence of a fork mean that nothing split. This follows G-41.

## 5. Outcome and merge

```
BranchOutcome {
  branch_id          UUID        (at most one outcome per branch)
  state              USED | DISCARDED | REJECTED | ABANDONED | FAILED | NOT_RUN
  decided_by_kind    AGENT | HUMAN | RUNNER   (declared_by names the writer)
  hitl_event_id      UUID?       (the gate at which a human decided)
  trigger            Trigger?
  reason_code        String
  reason_text        Committed?
  evidence           UUID[]      (the steps relied on)
}
ExecutionMerge {
  goal_id            UUID
  resolves           UUID?       (→ an UNRESOLVED merge of the same goal)
  branches           MergeInput[]   (every branch of the goal)
  resolution         SELECTED | COMBINED | NONE | UNRESOLVED
  conflicts          Conflict[]
  trigger            Trigger?
  reason_code        String
  reason_text        Committed?
}
MergeInput { branch_id, outcome_id?, source? }
Source     { episode_id, node_id, content_hash, audit_head }   (an ExecutionNode or WorkflowDeclaration)
Conflict   { between: UUID[], subject: Committed, values: Committed[], resolution: Committed? }
```

| State | Meaning |
|---|---|
| `USED` | Its result was used |
| `DISCARDED` | It gave a valid result that was not needed |
| `REJECTED` | It gave a result that was judged wrong or weaker |
| `ABANDONED` | It was stopped before it gave a result |
| `FAILED` | It was tried, and no attempt gave a result |
| `NOT_RUN` | It was declared and deliberately never started |

1. An outcome is written when the decision is made and never changed. The reason lives here, not in a workflow's mutable `error_detail`.
2. **A merge closes a goal.** `NONE` closes one with nothing used, for example a goal dropped as `not_required`. That needs no fork.
3. **The two agree.** `SELECTED` has exactly one `USED` branch, `COMBINED` two or more, `NONE` none. A verifier reports any other combination. `UNRESOLVED` is not constrained: what was used is read from the outcomes. Where the fork is `ALL_OF`, a `SELECTED` or `COMBINED` merge with a branch that is not `USED` is reported.
4. A branch with no outcome is listed with a NULL `outcome_id`.
5. **A merge never hides a disagreement.** Each conflict keeps one value for each branch in `between`, in that order. `between` holds at least two different branches of the merge; one that gave no value on the subject is left out. An erased value keeps its place, and loses only its `ref`. Each value has its own salt, so the commitments do not show which branches agreed. One with a NULL `resolution` was left open, and the merge is then `UNRESOLVED`. This follows G-23's principle and not its mechanism: G-23 refuses such a merge, and this one records it.
6. A `RUNNER` outcome is never read as the agent's decision. A `HUMAN` one names the person only through the gate. With no gate, it says that a person decided and not who.
7. **A goal has one merge,** with one exception: a single further merge may settle an `UNRESOLVED` one by naming it in `resolves`. The first is unchanged.
8. An outcome or merge may be written after its workflow closes, until the Episode freezes.

**Across Episodes.** The merge lives in the reconciling Episode and points outward only, because the others may be frozen.

- For a branch carried out elsewhere, `source` is REQUIRED. It fixes what was judged, and at which point in that Episode's chain.
- **Nobody planned it together.** Where separate Episodes reached conflicting results with no shared declaration, the reconciling Episode declares the goal and branches afterwards, with `covers_workflows`. The disagreement is recorded, and no completeness is claimed.
- A source that cannot be reached, or does not match, is reported as unverifiable. An `EpisodeLink` of type `REFERENCES` is RECOMMENDED. Linking is an optional profile, and Layer 3 does not depend on it.

## 6. What a verifier can conclude

State is derived, never stored. A branch cannot have given a result unless one of its steps has a non-NULL `output_state`. The reverse does not hold: a partial output may not be a result, and the outcome says which it was.

| Finding | Shown by |
|---|---|
| **Branch unaccounted for** | It has no outcome. Always reported. |
| Outcome contradicts the steps | `USED`, `DISCARDED` or `REJECTED` where no step has an output; `FAILED` where every step is `COMPLETED`, or there is none; `NOT_RUN` with a step |
| Every declared approach is accounted for | Judged for one goal: every workflow involved declares `RECORDED`, every branch was declared before it ran, and each has an outcome |
| The fault was transient | A `COMPLETED` step whose `retry_of` names one that is not `COMPLETED`, where the two `input_state` commitments are comparable and equal. Derived only, never declared. |
| Agreement may not be independent | A merge whose reason is `agreement`, where two agreeing branches share a `DATA` dependency |

A workflow may close with branches unaccounted for: a stopped runner cannot record them, and refusing the close would hide that. No record can show an attempt that nobody declared or wrote. That limit is stated wherever completeness is claimed.

## 7. Failed work

1. **Every issued call has a step,** even if it was refused, cancelled or lost. The one exception is a call still in flight when the Episode froze, whose step L3-I6 refuses.
2. **More precise causes.** From `4.0.0`, `ErrorType` gains four values. The existing five keep their meaning.

| Value | Meaning | Pairs with |
|---|---|---|
| `AUTHORIZATION_DENIED` | Refused for lack of permission | `FAILED` |
| `INVALID_INPUT` | Refused because the input was unacceptable | `FAILED` |
| `CANCELLED` | Stopped by a decision | `INTERRUPTED` |
| `OUTCOME_UNKNOWN` | The writer does not know how the call ended | `INTERRUPTED` |

   `UNKNOWN` differs: the call is known to have failed, and the cause is not known.

3. **A missing reason is stated.** A step that is not `COMPLETED` carries `failure_reason`: `CAPTURED` or `NOT_CAPTURED`. `CAPTURED` requires `error_detail`.
4. **Where the fault lay.** `failure_scope`: `METHOD`, `ENVIRONMENT` or `UNKNOWN`. It is a judgement made when the step was written.
5. **What was observed.** `conditions`, optional: a list of `{ name, value: Committed, observed_at }` describing the environment, such as a rate limit or an unreachable host. `name` is from a registered vocabulary: `rate_limited`, `host_unreachable`, `service_error`, `resource_exhausted`, `credential_expired`, or `namespace/name`. It is an observation, kept apart from the judgement.
6. **Partial results.** `output_state` may be set on a step that is not `COMPLETED`.
7. `SkillInvocation` `4.0.0` gains `error_type`, `failure_reason`, `failure_scope` and `conditions` with the same rules.
8. An L3-I6 refusal still writes no node. The refusal is not a step.

## 8. Edges, events and codes

New edges, each derived from a hashed field: `TOWARD_GOAL`, `BRANCH_OF`, `FORKS_FROM`, `ON_BRANCH`, `COVERS`, `RETRIES`, `DEPENDS_ON`, `OUTCOME_OF`, `MERGES`, `SERVES_BRANCH`.

New audit events, with `cia_identifier` and the node's `content_hash`: `GOAL_DECLARED`, `EXECUTION_BRANCH_DECLARED`, `EXECUTION_FORK_DECLARED`, `BRANCH_OUTCOME_RECORDED`, `EXECUTION_MERGED`, and `LAYER3_CONTENT_ERASED`. W-L3-4 applies to each. G-36 names a CIA for each new node type.

| Event | Also carries |
|---|---|
| `GOAL_DECLARED` | `goal_id`, `workflow_id`, `episode_id`, `required` |
| `EXECUTION_BRANCH_DECLARED` | `branch_id`, `goal_id`, `fork_id`, `workflow_id`, `episode_id`, `origin`, `condition_branch`, `covers_steps`, `covers_workflows` |
| `EXECUTION_FORK_DECLARED` | `fork_id`, `workflow_id`, `episode_id`, `parent_branch_id`, `initial_branches` |
| `BRANCH_OUTCOME_RECORDED` | `outcome_id`, `branch_id`, `workflow_id`, `episode_id`, `state`, `decided_by_kind`, `reason_code` |
| `EXECUTION_MERGED` | `merge_id`, `goal_id`, `workflow_id`, `episode_id`, `resolution`, `resolves`, `reason_code` |
| `LAYER3_CONTENT_ERASED` | `node_id`, `field`, `hash`, `erased_at`, `erasure_authority`, `erasure_request_id` |

`EXECUTION_RECORDED` also carries `branch_id`.

`reason_code` is a registered vocabulary, extensible as `namespace/name`: `first_returned`, `fresher`, `more_authoritative`, `agreement`, `goal_required`, `not_required`, `result_sufficient`, `stream_ended`, `operator_decision`, `other`; and for forks `hedge`, `compare`, `divide_work`. A failure that led to a decision is a `trigger`, not a reason code.

### 8.1 Field order

In the reference byte form, fields are hashed in this order. `ref` is never included.

| Node | Fields |
|---|---|
| All | `node_id`, `node_type`, `schema_version`, then: |
| `WorkflowDeclaration` | As in 3.0.0, then `serves_branch`, `shape_capture` |
| `ExecutionNode` | As in 3.0.0 with the three times after `duration_ms`, then the fields of §4 in order, then `failure_reason`, `failure_scope`, `conditions` |
| `SkillInvocation` | As in 3.0.0, then `error_type`, `failure_reason`, `failure_scope`, `conditions` |
| The five new types | `workflow_id`, `episode_id`, `declared_by`, `declared_at`, then the fields of §3 or §5 in order |

## 9. Compatibility

Nodes written before `4.0.0` keep their field lists and hashes, and gain no shape after the fact. An implementation that declares `NOT_RECORDED` writes none of the five new types and still conforms.

## 10. Vectors

Two alternatives with one used; a retry then success; the same method with another input; a retry then a second approach; a fallback added after a failure; a single approach marked `delivers`; a goal dropped; a divided job; a nested fork; a conflict resolved and one left open; a branch abandoned by the runner; a human decision naming its gate; a branch unaccounted for; steps claimed by `covers_steps`, and one claimed twice; a late `condition` that contradicts a plan; a merge that omits a branch; a merge that disagrees with its outcomes; a merge across two Episodes, one frozen, and one with no shared plan; a changed source; a partial result used; a failure with no captured reason; each new `ErrorType`; an erased reason; an erased input on a frozen Episode; a closed workflow whose error detail is erased; a delegated step with its own descriptor; equal methods in one Episode; a nested fork whose outer outcome rests on inner steps; a workflow claimed by two branches; an `UNRESOLVED` merge settled later; an `ALL_OF` division with one part failed; an erased `input_context` on a closed workflow; a branch declared after the key salt was destroyed; a call in flight when the Episode froze; an `ADDED` branch on a fork; a conflict with one value erased; a late condition under a different key salt.
