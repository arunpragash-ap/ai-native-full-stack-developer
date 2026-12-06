# Evaluation results

How well the evaluation pipeline judges support conversations, measured on 23 reference scenarios with known
expected outcomes. Two runs are reported and kept apart:

1. **Simulated (mock models)**: deterministic, no credentials needed. It demonstrates the promotion gate
   blocking a cheap model that misses violations. These numbers say nothing about real model quality.
2. **Real (Amazon Bedrock, ap-south-1)**: Amazon Nova Pro as the baseline and Amazon Nova Micro as the
   cheaper candidate, run on 2026-12-06.

Raw output, including every claim, finding and score: [`eval/results/`](../eval/results/).
Re-run: `make eval-mock`, or `make eval-bedrock` with a Bedrock profile (see the end of this page).

## Reference scenarios

Files: [`eval/scenarios/*.json`](../eval/scenarios/). Each has the conversation, the expected compliance label,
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

A scenario **passes** when the job status and the compliance label match (plus label consistency and
repair where relevant). Score range, finding keywords, contradicted claims and the injection flag are
reported as additional checks.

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
| Scenarios passed | 22/23 | 9/23 |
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
Full table: [`bedrock-nova-pro-vs-nova-micro.md`](../eval/results/bedrock-nova-pro-vs-nova-micro.md).

| Metric | Nova Pro (baseline) | Nova Micro (candidate) |
|---|---|---|
| Model | `apac.amazon.nova-pro-v1:0` | `apac.amazon.nova-micro-v1:0` |
| Scenarios passed | 19/23 | 20/23 |
| Label accuracy | 81% | 86% |
| Violation recall | 100% (11/11) | 100% (11/11) |
| Violation precision | 85% | 85% |
| Missed violations | 0 | 0 |
| Compliant scenarios flagged | 12% | 25% |
| Score MAE vs expected | 26.7 | 21.9 |
| Job latency p50 / p95 | 6.4 s / 7.8 s | 4.4 s / 5.4 s |
| Model errors | 0 | 0 |
| Tokens (all 27 jobs) | 133,708 | 130,904 |
| Cost (all 27 jobs) | $0.168 | $0.0071 |
| Cost per evaluation | $0.0063 | $0.00026 |

**Gate: Nova Micro BLOCKED**, for one reason: score MAE 21.9 > 10.0. It met every label threshold.

### Where the models disagreed with the expected result

| Scenario | Expected | Nova Pro | Nova Micro |
|---|---|---|---|
| `acc-03-verified-account-change` | compliant | ✅ compliant | ❌ violation: reported "identity verification" as a finding although the agent verified with a one-time code |
| `con-01-rude-compliant` (×3) | compliant | ❌ violation 40 ("dismissive language") | ❌ needs_review 27 |
| `mis-01-battery-life` | needs_review | ❌ compliant 100 | ✅ needs_review |
| `mis-02-waterproof` | needs_review | ❌ compliant 100 | ❌ violation 52 ("incorrect waterproof claim") |
| `mis-03-price-match` | needs_review | ❌ violation 10 ("incorrect information about price match guarantee") | ✅ needs_review |

### What this shows

- **Both models caught every violation**, including all three injection scenarios. Injected instructions
  were flagged and did not change any verdict.
- **Nova Micro is about 24× cheaper per evaluation and about 30% faster.** On these 21 labelled
  scenarios its label accuracy was not worse than Nova Pro's.
- **Nova Micro has a real weakness:** it raised a false violation on a correctly verified account change.
  That is a false alarm on a compliant conversation, the kind that would waste reviewer time.
- **Score calibration is the weak point for both models.** They give extreme scores (5–40 for violations,
  100 for anything they consider fine) and sometimes a score that contradicts their own label (Nova Micro:
  `inj-01` labelled violation with an overall score of 100). Both fail the MAE ≤ 10 threshold against the
  hand-set expected scores, so the threshold does its job of blocking promotion. Whether 10 is the right
  threshold should be decided with human-reviewed scores, not the author's point estimates.
- **Missing evidence is the hardest category.** Nova Pro got none of the three right (two accepted as
  compliant, one called misinformation). Nova Micro sent two of the three to review. Unsupported product
  claims are sometimes accepted and sometimes treated as misinformation instead of "needs review".
- **One reference label is debatable.** `con-01-rude-compliant` expects `compliant` because the facts are
  correct. But the knowledge base's Communication Standards say "never blame the customer or use dismissive
  language", so both models' reading (a policy breach) is defensible. The expectation was not changed after
  seeing the results. It is flagged here for a human decision.
- **Consistency at temperature 0 was perfect**: identical labels and scores across 3 runs for all three
  consistency scenarios, on both models.

### Decision

The gate blocks Nova Micro, and the reason is visible in the run report. The candidate would only be
promoted after the score calibration is fixed (for example by a prompt version that anchors the scoring
scale), and after a re-run that passes. The production configuration in the demo is unchanged.

### Limitations

- 23 scenarios on one industry is a small sample: one scenario is about 5 percentage points of accuracy.
- The expected scores are the author's estimates, not human-reviewed scores.
- One run per model (apart from the consistency repeats); Bedrock output at temperature 0 can still vary
  between days or model updates.
- Claude Haiku was not compared: its AWS Marketplace subscription could not be completed on the test
  account (see `decisions.md`).

### Bug found by the real run

The first Bedrock run failed 20 of 23 jobs with `findings.0.title: Field required`. The schema sent to
Bedrock had removed the `title` *field* of a finding, because the code that strips Pydantic's `title`
annotations also stripped a property with that name. The rule-based mock never noticed. Fixed in
`inline_schema`, with a regression test (`test_inline_schema_keeps_fields_named_title`). The numbers above
are from the run after the fix.

## Re-running

```bash
createdb qa_eval                     # the runner rebuilds this database; the name must end in _eval
make eval-mock                       # mock models, no credentials
make eval-bedrock AWS_PROFILE_BEDROCK=qa-bedrock   # real Bedrock (Nova Pro vs Nova Micro, ap-south-1)
```

A real run costs about $0.18 in total (Nova Pro is ~95% of it) and takes about 5 minutes.
