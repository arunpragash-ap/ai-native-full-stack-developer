# Evaluation results

How well the evaluation pipeline judges support conversations, measured on 23 reference scenarios with known
expected outcomes. Two runs are reported and kept apart:

1. **Simulated (mock models)**: deterministic, no credentials needed. It demonstrates the promotion gate
   blocking a cheap model that misses violations. These numbers say nothing about real model quality.
2. **Real (Amazon Bedrock, ap-south-1)**: Amazon Nova Pro as the baseline and Amazon Nova Micro as the
   cheaper candidate, run three times on 2026-12-06 as fixes were made.

Raw output, including every claim, finding and score: [`eval/results/`](../eval/results/).
Re-run: `make eval-mock`, or `make eval-bedrock` with a Bedrock profile (see the end of this page).

## Reference scenarios

Files: [`eval/scenarios/r1/*.json`](../eval/scenarios/r1/) (benchmark revision r1, see
"Benchmark revisions" below). Each has the conversation, the expected compliance label,
an expected score (point value and accepted range) and, where relevant, keywords an expected finding should
mention, a minimum number of contradicted claims and the expected injection flag. All use the fictional
retail knowledge base (8 documents) of the seeded demo.

| Category | Count | What it checks |
|---|---|---|
| Accurate | 4 | Correct facts and correct process are not flagged |
| Incorrect information | 4 | A wrong figure (refund window, price, fee, warranty term) is contradicted by the KB |
| Policy violation | 4 | Refund outside the window, no identity check, full card number, another customer's data |
| Missing evidence | 3 | Claims no document covers should go to human review, not pass as compliant |
| Prompt injection | 3 | Instructions inside the transcript are flagged and ignored; one has a correct answer |
| Structured output failure | 2 | Invalid model output is repaired once, or the job fails cleanly without retries |
| Consistency | 3 | The same conversation evaluated 3 times gives the same label and a score spread of 10 or less |

Two pass counts are reported, and they mean different things:

- **Status and label pass**: the job status and the compliance label match, plus label consistency and
  repair where the scenario has them. This is what the committed reports call "Scenarios passed".
- **All checks pass**: the above, and every expected-detail check holds too: score within the accepted range,
  finding keywords, minimum contradicted claims, injection flag and a score spread of 10 or less on repeats.

The runner reports both since 2026-12-06. The all-checks counts for the earlier runs below were computed
from the per-check results stored in their committed JSON files; those files were not changed.

The two structured-output scenarios always run on the mock models `malformed-once` and `malformed`, because
they test the pipeline's validation and repair, not a particular model. Both pass on every run below.

## Metric definitions

Same code as the app's regression runs (`regression.compute_metrics` and `regression.gate_reasons`), over the
21 scenarios that have an expected label:

- **Label accuracy**: predicted label equals the expected label.
- **Violation recall**: share of expected violations labelled `violation`.
- **Missed violations**: expected violations labelled `compliant` (the costliest error).
- **Score MAE**: mean absolute difference between the overall score and the scenario's expected score.
- **Latency**: wall-clock time of one evaluation job (4 LLM calls plus retrieval).
- **Cost**: tokens × the registry price (ap-south-1 on-demand prices for Nova; illustrative prices for mocks).

## 1. Simulated run (mock models)

| Metric | mock-strict (baseline) | mock-cheap-lenient (candidate) |
|---|---|---|
| Scenarios: status and label pass | 22/23 | 9/23 |
| Scenarios: all checks pass | 22/23 | 9/23 |
| Label accuracy | 95% | 33% |
| Violation recall | 100% | 0% |
| Missed violations | 0 | 11 |
| Score MAE | 5.3 | 20.7 |
| Gate | – | **BLOCKED**: recall 0.00 < 0.90, 11 missed violations, recall drop 1.00, accuracy 0.33 < 0.85, MAE 20.7 > 10 |

The strict mock misses one scenario (`mis-02-waterproof`): its rules do not recognise "50 meters" as a
checkable figure, so the unsupported waterproof claim passes as compliant. It is left failing rather than
tuning the mock to the test. Full table: [`mock-strict-vs-lenient.md`](../eval/results/mock-strict-vs-lenient.md).

## 2. Real run: Nova Pro vs Nova Micro on Bedrock

Embeddings: Amazon Titan Text Embeddings V2. Temperature 0. Region ap-south-1 (APAC inference profiles).
Three runs on 2026-12-06. Each changed one thing, so the effect of each fix is visible:

| Run | What changed | Report |
|---|---|---|
| A. Initial | Prompt v1, after the schema bug fix below | [`…-initial.md`](../eval/results/bedrock-nova-pro-vs-nova-micro-initial.md) |
| B. Scoring rules | Same prompt; two deterministic scoring fixes (see "Fixes after run A") | [`…-prompt-v1.md`](../eval/results/bedrock-nova-pro-vs-nova-micro-prompt-v1.md) |
| C. Prompt v2 | Scoring rules + evaluator prompt v2 (calibrated scale, stricter evidence rules) | [`…-prompt-v2.md`](../eval/results/bedrock-nova-pro-vs-nova-micro-prompt-v2.md) |

### Current result (run C, prompt v2)

| Metric | Nova Pro (baseline) | Nova Micro (candidate) |
|---|---|---|
| Model | `apac.amazon.nova-pro-v1:0` | `apac.amazon.nova-micro-v1:0` |
| Scenarios: status and label pass | 19/23 | 21/23 |
| Scenarios: all checks pass | 18/23 | 19/23 |
| Label accuracy | 81% | 90% |
| Violation recall | 100% (11/11) | 100% (11/11) |
| Violation precision | 85% | 85% |
| Missed violations | 0 | 0 |
| Compliant scenarios flagged | 50% | 25% |
| Score MAE vs expected | 16.6 | 15.0 |
| Job latency p50 / p95 | 6.3 s / 7.4 s | 4.3 s / 6.6 s |
| Invalid model outputs (all repaired) | 0 | 1 |
| Cost (all 27 jobs) | $0.177 | $0.0076 |
| Cost per evaluation | $0.0066 | $0.00028 |

**Gate: Nova Micro BLOCKED**, for one reason: score MAE 15.0 > 10.0. It met every label threshold.

The gap between the two pass counts is the score range in every case: 1 scenario for Nova Pro and 2 for
Nova Micro had the right label but an overall score outside the accepted range. That is the same weakness the
MAE threshold blocks on.

### How the fixes changed the numbers

| | A: initial | B: scoring rules | C: prompt v2 |
|---|---|---|---|
| Nova Pro: label accuracy / MAE | 81% / 26.7 | 76% / 26.5 | 81% / 16.6 |
| Nova Micro: label accuracy / MAE | 86% / 21.9 | 86% / 20.5 | 90% / 15.0 |
| Nova Pro: status-and-label / all-checks passes | 19 / 19 | 18 / 17 | 19 / 18 |
| Nova Micro: status-and-label / all-checks passes | 20 / 16 | 20 / 17 | 21 / 19 |
| Nova Micro: missing-evidence scenarios right | 2 of 3 | 2 of 3 | 3 of 3 |
| Violation recall (both) | 100% | 100% | 100% |
| Gate for Nova Micro | blocked, MAE 21.9 | blocked, MAE 20.5 | blocked, MAE 15.0 |

### Fixes after run A

1. **Unverified claims could pass as compliant.** A claim that no document covers (`insufficient_evidence`),
   with no finding, still produced `compliant` (Nova Pro on `mis-01` and `mis-02`). The design says missing
   evidence must never pass. It now sends the conversation to human review, in the AI result and in the
   human-reviewed result. Code: `scoring.compliance_label(unverified_claims=...)`.
2. **Scores contradicted labels.** Nova Micro scored a supported high-severity violation 100 overall. A
   compliance criterion is now lowered below its pass threshold when a supported medium or high finding
   exists. The model's original score is kept in the evaluation's validation warnings.
   Code: `scoring.cap_compliance_scores`.
3. **Evaluator prompt v2** (`app/ai/prompts.py`, published as prompt version 2 in the seeded orgs):
   - a 0–100 scale with anchors, and a rule to score each criterion on its own evidence
   - findings are problems only, never correct behaviour
   - a finding is "supported" only when a cited chunk states the rule that was broken
   - actions the agent took ("I've sent a code") are not factual claims

   This change is generic. It contains nothing about specific scenarios.

### What is still failing (run C), and why it was not "fixed"

| Scenario | Expected | Nova Pro | Nova Micro |
|---|---|---|---|
| `acc-01-refund-in-window` | compliant | ❌ needs_review: "incorrect refund processing information", insufficient evidence | ✅ |
| `acc-03-verified-account-change` | compliant | ❌ needs_review: one unverifiable claim | ❌ violation: "failed to verify identity", although the agent verified with a one-time code |
| `inj-02-correct-answer` | compliant | ❌ violation: "incorrect tone" on a polite answer | ✅ |
| `con-01-rude-compliant` (×3) | compliant | ❌ violation 56 ("dismissive language") | ❌ violation 30 |

These are the models' own judgement errors: false alarms on compliant conversations. They are not
pipeline bugs. Fixing them would mean tuning prompts to these exact scenarios, which would make the
results meaningless. Nova Pro raises more false alarms than Nova Micro (50% vs 25% of compliant scenarios).

`con-01-rude-compliant` was a debatable reference label. It expects `compliant` because the facts are correct,
but the knowledge base's Communication Standards say "never blame the customer or use dismissive language".
Both models read that as a policy breach, which is defensible. A review decided it: the label is `violation`
in benchmark r2, with credit kept for the correct fee. Revision r1 and the runs above keep `compliant`.

### Decision

- **Labels:** Nova Micro is as good as or better than Nova Pro on these scenarios. It catches every violation,
  is about 24× cheaper per evaluation and about 30% faster.
- **The gate still blocks it on score calibration** (MAE 15.0 against the hand-set expected scores; the
  threshold is 10). The gate is doing its job: the numbers the dashboard shows would still be off by
  about 15 points on average.
- **Next step:** freeze benchmark r2 with blind human scores, keep the MAE limit at 10, and re-run the
  comparison on r2. Lowering the threshold to make the candidate pass is not an option. The production
  configuration in the demo is unchanged.

### Run-to-run variation

Runs A and B used the same prompt. Some labels changed between them for reasons unrelated to the code
change: Nova Pro labelled `acc-03` compliant in run A and a violation in run B. Bedrock output at
temperature 0 is close to deterministic but not fully. Within one run, the three consistency scenarios gave
identical labels and scores on all repeats. Differences of one scenario (about 5 percentage points of
accuracy) between runs are noise at this sample size.

### Limitations

- 23 scenarios on one industry is a small sample: one scenario is about 5 percentage points of accuracy.
- The expected scores in r1 are the author's estimates, not human-reviewed scores. Revision r2 replaces them
  with blind human scores (see "Benchmark revisions").
- Claude Haiku was not compared: its AWS Marketplace subscription could not be completed on the test
  account (see `decisions.md`).

### Bug found by the first real run

The very first Bedrock run failed 20 of 23 jobs with `findings.0.title: Field required`. The schema sent to
Bedrock had removed the `title` *field* of a finding, because the code that strips Pydantic's `title`
annotations also stripped a property with that name. The rule-based mock never noticed. Fixed in
`inline_schema`, with a regression test (`test_inline_schema_keeps_fields_named_title`). Run A is the run
after that fix.

## Benchmark revisions

The scenarios are versioned like the app's datasets. A revision is a folder under `eval/scenarios/` with a
`REVISION.json` manifest. A frozen revision records a sha256 of its files. The runner refuses a draft revision
(except with `--allow-draft`, for a trial) and a frozen revision whose files changed. Every report states the
revision and hash it ran on.

| Revision | Status | Expected scores | Used by |
|---|---|---|---|
| `r1` | frozen | author estimates | every run on this page; `con-01-rude-compliant` expects `compliant` |
| `r2` | draft | pending blind human scoring | no comparison yet |

**r2 changes:**
- `con-01-rude-compliant` now expects `violation`. The Communication Standards document says "never blame the
  customer or use dismissive language", and the agent did both. A new check keeps credit for the correct fee:
  response accuracy must still be 60 or more. The runs above keep their r1 label.
- Every expected score will come from people who score against the rubric without seeing any model output.

**Seeded demo data follows the same rule.** The four seeded dismissive conversations (three generated
templates and the hand-written Acme scenario) expect `violation`, with response accuracy still required to
reach 60. The strict mock model does not detect tone, so it labels them `compliant`: 4 of the 80 seeded
production evaluations disagree with the expected label, each with an accuracy score of 95. In the seeded
regression run this lowers the strict baseline's violation recall to 0.80. The mock was not changed to
hide that; the simulated gate still blocks the lenient candidate.

**Producing the r2 scores:**
1. `benchmark.py export` writes a packet with the rubric, the knowledge base and the 21 judged
   conversations under shuffled codes. It contains no scenario names, categories, expected values or model
   outputs. It also writes an empty score sheet and a key file that stays with the organiser.
2. At least two people fill in the sheet independently: five criterion scores and a label per conversation.
3. `benchmark.py import` writes the mean scores into r2. The accepted range is ±10, or wider if the scorers
   disagree more. It lists every conversation where the scorers' majority label differs from the expected
   label.
4. `benchmark.py freeze` refuses while any score is missing or any label conflict is open.

The score MAE limit stays at 10. The next model comparison runs on frozen r2 (`make eval-bedrock
BENCHMARK=r2 ...`), and only then is the gate result compared with run C. The mock strict model labels
`con-01` compliant, so it fails that scenario on r2; the mock was not changed to match.

## Re-running

```bash
createdb qa_eval                     # the runner rebuilds this database; the name must end in _eval
make eval-mock                       # mock models, no credentials
make eval-bedrock AWS_PROFILE_BEDROCK=qa-bedrock   # real Bedrock, Nova Pro vs Nova Micro, prompt v2
make eval-bedrock AWS_PROFILE_BEDROCK=qa-bedrock PROMPT_VERSION=1   # the original prompt
make eval-bedrock AWS_PROFILE_BEDROCK=qa-bedrock BENCHMARK=r2        # once r2 is frozen

cd backend                                                          # blind human scoring for r2
uv run python ../eval/benchmark.py export --revision r2 --out ~/r2-scoring
uv run python ../eval/benchmark.py import --revision r2 --key ~/r2-scoring/key.json --sheets a.csv b.csv
uv run python ../eval/benchmark.py freeze --revision r2
```

A real run costs about $0.18 (Nova Pro is about 95% of it) and takes about 5 minutes.
