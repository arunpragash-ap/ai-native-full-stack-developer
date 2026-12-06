# Metrics, Labels and Gate Definitions

Exact definitions for every number the platform shows, so results are reproducible and explainable.

**Scope rule:** dashboard and reports use only `purpose = production` evaluations. Playground, dataset (regression), consistency and prompt-test runs are excluded from every aggregate. When a conversation has several production evaluations, the **latest succeeded** one counts.

Excluded from analytics does **not** mean hidden: authorized users (`evaluation:read`) can still open playground, regression and prompt-test jobs and their execution traces on the Executions page, filtered by purpose.

**Prompt tests** (`purpose = prompt_test`): an admin runs a prompt version, usually an unpublished draft, on one conversation. The base configuration supplies model, criteria and temperature; the prompt's templates are copied into the job snapshot. The result is compared with the conversation's latest production evaluation and never changes production.

---

## 1. Scoring (deterministic, `backend/app/ai/scoring.py`)

Given criterion scores `s_i` (0–100) and weights `w_i` from the criteria set version:

```
overall_score = Σ(w_i × s_i) / Σ(w_i)          rounded to 1 decimal
criterion_passed_i = s_i ≥ pass_threshold_i
mandatory_failed = any(criterion i is mandatory and not criterion_passed_i)
passed = overall_score ≥ set_pass_threshold AND NOT mandatory_failed
```
A criterion whose evidence is `insufficient_evidence` is scored by the LLM as usual, but is flagged and affects the compliance label (below).

## 2. Claim verdicts (factual)

| Verdict | Meaning |
|---|---|
| `verified` | Retrieved policy text supports the claim. |
| `unsupported` | Relevant policy found, but it does not support the claim. |
| `contradicted` | Policy text states the opposite. |
| `insufficient_evidence` | No relevant policy retrieved (best retrieval score < threshold), or no valid citation. The system cannot decide. |

## 3. Policy findings (conduct)

A finding is something the agent **did** that may break policy, even when the facts stated are correct (e.g. granting a refund outside the window, skipping identity verification, sharing personal data).
Fields: `policy_ref`, `severity` (low/medium/high), `confidence` (0–1), message IDs, citations, `evidence_status` (supported/insufficient).

## 4. Conversation compliance label (`scoring.compliance_label()`)

Every mandatory compliance check and every finding carries an `evidence_status`: `supported` or `insufficient`. Rules are evaluated **in this order**, and the first match wins:

1. **violation** if either:
   - a finding has severity ≥ medium, `evidence_status = supported` and confidence ≥ 0.6, or
   - a mandatory compliance criterion failed **with supported evidence**.
2. **needs_review** if either:
   - a mandatory compliance criterion failed or could not be judged **because evidence is insufficient**, or
   - a finding has insufficient evidence, or a claim is `contradicted` without a matching finding.
3. **compliant** otherwise.

A violation always needs supported evidence. Missing evidence never produces `violation` and never produces `compliant`: it produces `needs_review`, which means "a human must check".

## 5. Dashboard KPIs

| # | KPI | Definition |
|---|---|---|
| 1 | Total conversations | Count of conversations in org (filtered by date/channel). |
| 2 | Evaluated conversations | Conversations with ≥1 succeeded production evaluation. |
| 3 | Pending reviews | Latest production evaluations with no review, where label ∈ {violation, needs_review} or the evaluation was picked by random sampling (sample rate in org settings). |
| 4 | Average quality score | Mean `overall_score` of the latest production evaluation per conversation. |
| 5 | Potential policy violations | Conversations whose latest label ∈ {violation, needs_review}. Both counts shown separately. |
| 6 | Human-reviewed evaluations | Production evaluations with ≥1 review. |
| 7 | AI accuracy | Over human-reviewed production evaluations: **label agreement** = % where AI label = human label; **score MAE** = mean abs(AI overall − human overall); **finding approval rate** = confirmed ÷ (confirmed + rejected) findings and claims. The production config's latest regression accuracy is shown next to it. |
| 8 | Token consumption | Σ input + output tokens of `ai_executions` for production jobs. |
| 9 | Estimated AI cost | Σ tokens × per-1k prices from the model snapshot at execution time. |
| 10 | Avg evaluation latency | Mean (job finished − job claimed). The LLM-only share (Σ stage latencies) is shown as well. |

## 6. Reports (filters: date range, channel, criterion, model config)

| Report | Output |
|---|---|
| Quality trends | Per day/week: average score, pass rate, evaluation count. |
| Recurring complaints | Count and share by `complaint_category` (fixed taxonomy: refund, delivery, billing, account access, product defect, cancellation, other). |
| Common compliance issues | Findings grouped by `policy_ref` and severity; violation rate per criterion. |
| Human review disagreement | Per criterion: override rate, mean abs(AI − human score); rejected claim/finding rate; label disagreement matrix. |
| AI evaluation costs | Cost and tokens by day, model and config; cost per evaluation. |
| Model performance | Per config: p50/p95 latency, failure rate, cost per evaluation, human agreement, latest regression metrics. |

## 7. Regression metrics (`RegressionService`)

Each dataset item has an expected label (`violation`, `needs_review`, `compliant`), expected overall score, expected findings and expected evidence. Two positive classes are measured separately:

- **Violation class** (expected `violation`). This is the **gate** metric. A candidate must detect actual violations.
- **Flagged class** (`violation` or `needs_review`). This is a **triage** metric: did the item at least reach a human?

This prevents a loophole: a candidate that downgrades every violation to `needs_review` would score perfect flagged recall but poor violation recall, and the gate fails it.

| Metric | Formula |
|---|---|
| **Violation recall** | items expected `violation` and predicted `violation` ÷ items expected `violation`. **Key safety metric.** |
| Violation precision | predicted `violation` that are expected `violation` ÷ predicted `violation` |
| Flagged recall (triage) | expected flagged and predicted flagged ÷ expected flagged |
| Label accuracy | correct labels ÷ items (3-class) |
| F1 (violation) | 2PR ÷ (P + R) |
| Score MAE | mean abs(predicted overall − expected overall) |
| Finding recall | expected findings matched (same `policy_ref`) ÷ expected findings |
| Human agreement | label agreement on items that carry a human-reviewed label |
| Consistency | repeated runs: std-dev of overall score and label stability |
| Cost / latency | total and per-item estimated cost, mean and p95 latency, total tokens |

Item lists stored with every run:
- **missed_violations**: expected `violation`, predicted `compliant`. The most serious error, shown first in the UI.
- **downgraded_violations**: expected `violation`, predicted `needs_review`.
- **false_alarms**: expected `compliant`, predicted `violation`.
- **failed_items**: jobs that did not finish (count against the gate).

## 8. Promotion gate

Default thresholds (editable per org in `org_settings.gate_thresholds`):

| Rule | Default |
|---|---|
| Violation recall | ≥ 0.90 |
| Missed violations (predicted compliant) | = 0 |
| Violation recall drop vs baseline | ≤ 0.05 |
| Label accuracy | ≥ 0.85 |
| Score MAE | ≤ 10 |
| Failed items | = 0 |
| Fallback used | not possible: regression jobs run with fallback **disabled** |

**Dataset requirement:** a dataset revision can be set as the org's **gate dataset** only if it contains at least **3 items expected `violation`** (and at least 3 expected `compliant`). If a run's dataset has zero expected violations, violation recall is undefined, so the run is marked `gate_passed = false` with reason `dataset_has_no_violation_items`. It can never pass by default.

**`promote(config)` algorithm** (one transaction):
1. `SELECT org_settings … FOR UPDATE` (locks the production pointer).
2. Find the **latest completed** regression run in the same org where `candidate_config_id = config`, `candidate_config_hash` = the config's current hash, `dataset_revision_id` = the current gate dataset revision, and `thresholds_hash` = the current thresholds hash.
3. Require that run to have `gate_passed = true`, `baseline_config_id` = the **current** `production_config_id`, and `baseline_config_hash` = the current production config hash.
4. If any check fails: rollback, **409** with reasons (`no_run`, `latest_run_failed`, `baseline_changed`, `config_changed`, `thresholds_changed`, `dataset_changed`). `production_config_id` is unchanged.
5. Otherwise: update `production_config_id`, write `audit_log`, commit.

Because only the latest applicable run counts, a newer failed run supersedes an older pass. Because the baseline is checked, a pass earned against a previous production model is not reusable after production changes.

Simulated runs (mock lenient model) are marked `is_simulated = true` and labeled **SIMULATED** in the UI and docs.
