# ASTP — Write Intent Ledger Conformance Test Vectors

**Version:** 1.0.0-draft
**Status:** Draft — follows SPEC 8.0.0-draft, not ratified
**Authors:** Scorched Earth Labs
**Date:** 2026-12-28
**Applies To:** SPEC.md 8.0.0-draft — §12.2, §12.4.2, §12.5–§12.9, G-37–G-39
**Companions:** [CONFORMANCE-AUTHOR.md](CONFORMANCE-AUTHOR.md) (ER-003 and ER-004, the ledger of an erasure).

---

## 1. Overview

A ledger entry is evidence about an attempt to write. These vectors test that it says what happened, including when the write did not happen or nobody knows. The entry has no hash, so they are behavioural: each states a stored situation and the one correct reading or action. The reference implementation is `astp/core/ledger_v2.py`, tested in `tests/unit/core/test_ledger_v2.py`. A conforming implementation MUST pass every vector marked **REQUIRED**.

`W` is the provisional window.

---

## 2. Vectors

**WL-001** — Entry Consistency
- **Class:** REQUIRED
- **Spec Reference:** §12.5
- **Expected Output:** `completed_at` is set with `COMPLETE` and with nothing else. `concluded_at` is set with `COMPLETE` and `NOT_PERFORMED` and with nothing else. `FAILED` and `NOT_PERFORMED` have a `reason`, which is a documented code. `subject_id` is NULL only for a namespaced extension. `group_id` and `group_size` are set together.
- **Failure Condition:** An entry that breaks one of these is written; an exception message, a person's name or content is stored in an entry.

**WL-002** — Hashes Are the Ones the Register Names
- **Class:** REQUIRED
- **Spec Reference:** §12.6
- **Expected Output:** For each operation, `pre_state_hash` and `post_state_hash` hold the hash the §12.6 table names, computed before the first store write, or NULL where it says NULL. Stop the writer after the intent: the hash is already there. Where the hash covers `sequence_index`, the index is the next one at that moment, and the store refuses the write if it no longer is. A fork of three alternatives writes three entries with one `group_id` and a `group_size` of 3.
- **Failure Condition:** A hash filled in after the write; an identifier or any other value stored in either field; a NULL where the table names a hash.

**WL-003** — Recovery Candidates
- **Class:** REQUIRED
- **Spec Reference:** §12.7 rules 4, 6 and 7
- **Expected Output:** A Tier 1 `PENDING` entry older than `W` is a candidate, as is a `FAILED` one older than `W` and not marked unresolved, and a `REPLAYING` one whose `recovery_started_at` is older than `W`. Nothing else is: not an entry inside `W`, a concluded entry, a running recovery, an entry marked unresolved, or a Tier 2 entry.
- **Failure Condition:** Any other selection.

**WL-004** — One Winner
- **Class:** REQUIRED
- **Spec Reference:** §12.7 rule 8
- **Inputs:** Two recoveries read one stalled entry. A recovery is superseded and then tries to conclude.
- **Expected Output:** One claims the entry and the other stops. The superseded recovery cannot change the status.
- **Failure Condition:** Both proceed; a change succeeds on the status alone, without comparing `recovery_started_at`.

**WL-005** — The Deadline
- **Class:** REQUIRED
- **Spec Reference:** §12.7 rule 9
- **Expected Output:** A writer makes no store write once `W` has passed since `initiated_at`, and a recovery none once `W` has passed since its own `recovery_started_at`.
- **Failure Condition:** A write lands after a recovery was allowed to start, or the conformance claim does not state a request timeout and clock allowance that together are shorter than `W`.

**WL-006** — What Recovery Does
- **Class:** REQUIRED
- **Spec Reference:** §12.7
- **Expected Output:**

  | Structural store | Action |
  |---|---|
  | Record present, hash equal | Finish the other stores, `COMPLETE` |
  | Record present, hash different | `FAILED`, unresolved; the record is not touched |
  | Absent, the exact record can be reproduced | Write it through the normal checks; refused by a check is `NOT_PERFORMED` |
  | Absent, it cannot | `NOT_PERFORMED` |

- **Failure Condition:** Content left behind by a write concluded as `NOT_PERFORMED`; a record replayed after its subject was erased; a different record overwritten or replayed; a record with another hash written in its place.

**WL-007** — Where There Is No Hash
- **Class:** REQUIRED
- **Spec Reference:** §12.7
- **Inputs:** `EPISODE_CLOSE` on an Episode still `ACTIVE`; two stalled `EPISODE_CLOSE` entries on an Episode that is `CLOSED`; a consultation with its node and two of three exchanges.
- **Expected Output:** The first close did not land. Of the two, the one whose `intent_id` the Episode stores is `COMPLETE` and the other `NOT_PERFORMED`. The consultation landed in part: the entry stays `FAILED` with a `reason` that says so, and is not replayed whole. Appending exactly the missing exchange and then concluding `COMPLETE` conforms.
- **Failure Condition:** The Episode's existence taken as proof that it was closed; a part-written consultation concluded either way or written again from the start.

**WL-008** — What an Entry Shows
- **Class:** REQUIRED for a verifier that reads the ledger
- **Spec Reference:** §12.4.2, §12.8, §12.9
- **Expected Output:** the §12.4.2 conclusion table. A missing entry inside a gap, or from before the implementation conformed, shows nothing. An unknown status reads as "outcome unknown". A record present under the hash of a `NOT_PERFORMED` entry, with no other entry to account for it, is a violation.
- **Failure Condition:** "It did not happen" concluded for a time a gap record covers; an entry without `schema_version` compared with a protocol hash.

**WL-009** — A Lost Coordinator Leaves a Gap
- **Class:** REQUIRED
- **Spec Reference:** §12.8
- **Expected Output:** The gap starts no later than the start of the last completed persistence scan minus `W`. While `ended_at` is NULL it covers everything since then.
- **Failure Condition:** The gap starts at the time of the loss or of the last scan, which leaves out entries that scan left behind.

**WL-010** — Not Performed Is Not Complete
- **Class:** REQUIRED
- **Spec Reference:** §12.7 rules 1 and 2, G-37
- **Inputs:** A writer declares an intent, the store refuses the write, and the writer returns without an error. A second writer loses its connection and cannot tell whether the write landed.
- **Expected Output:** `NOT_PERFORMED` for the first, `FAILED` for the second.
- **Failure Condition:** `COMPLETE` for either; `NOT_PERFORMED` for the second.

---

## 3. Requirement Matrix

| Requirement | Vectors |
|---|---|
| G-37, intent and outcome | WL-001, WL-010; ER-004 |
| G-38, Tier 2 | WL-003 |
| G-39, coverage | WL-008, WL-009 |
| §12.6 state hashes | WL-002, WL-006 |
| §12.7 recovery | WL-003 – WL-007 |

---

*ASTP Conformance Test Vectors are maintained by Scorched Earth Labs.*
