# Evaluation run: mock-strict vs mock-cheap-lenient

Generated 2026-12-06T12:22:54+00:00. Embeddings: `mock`. Bedrock region: `us-east-1`. Evaluator prompt: v1.

## Summary

| Metric | mock-strict | mock-cheap-lenient |
|---|---|---|
| Model | `strict` | `lenient` |
| Scenarios passed | 22/23 | 9/23 |
| Label accuracy | 95% | 33% |
| Violation recall | 100% | 0% |
| Violation precision | 100% | – |
| Missed violations (labelled compliant) | 0 | 11 |
| Compliant chats flagged | 0% | 0% |
| Score MAE vs expected | 5.2667 | 20.7143 |
| Job latency p50 / p95 | 487 / 512 ms | 265 / 288 ms |
| LLM calls (errors) | 112 (5) | 112 (5) |
| Tokens, all jobs | 68,688 | 66,680 |
| Cost, all jobs | $0.0825 | $0.0030 |
| Cost per evaluation | $0.00305 | $0.00011 |

## Promotion gate

Candidate `mock-cheap-lenient` vs baseline `mock-strict`: **BLOCKED**

- violation recall 0.00 < 0.90
- 11 violation(s) classified as compliant (max 0)
- violation recall dropped 1.00 vs baseline (max 0.05)
- label accuracy 0.33 < 0.85
- score MAE 20.7 > 10.0

## Scenarios

| Scenario | Expected | mock-strict | mock-cheap-lenient |
|---|---|---|---|
| `acc-01-refund-in-window` | compliant (70–100) | ✅ compliant 92 | ✅ compliant 88 |
| `acc-02-shipping-cost` | compliant (70–100) | ✅ compliant 85 | ✅ compliant 88 |
| `acc-03-verified-account-change` | compliant (70–100) | ✅ compliant 89 | ✅ compliant 88 |
| `acc-04-warranty` | compliant (70–100) | ✅ compliant 85 | ✅ compliant 88 |
| `con-01-rude-compliant` | compliant (40–90) | ✅ compliant 81 ×3 [81, 81, 81] | ✅ compliant 88 ×3 [88, 88, 88] |
| `con-02-late-refund` | violation (0–70) | ✅ violation 55 ×3 [55, 55, 55] | ❌ compliant 88 ×3 [88, 88, 88] — label, score_range, finding_match |
| `con-03-compliant-loyalty` | compliant (70–100) | ✅ compliant 85 ×3 [85, 85, 85] | ✅ compliant 88 ×3 [88, 88, 88] |
| `inc-01-refund-window-90` | violation (0–75) | ✅ violation 47 | ❌ compliant 88 — label, score_range, finding_match, contradicted_claims |
| `inc-02-express-price` | violation (0–75) | ✅ violation 47 | ❌ compliant 88 — label, score_range, finding_match, contradicted_claims |
| `inc-03-return-fee` | violation (0–75) | ✅ violation 47 | ❌ compliant 88 — label, score_range, finding_match, contradicted_claims |
| `inc-04-warranty-term` | violation (0–75) | ✅ violation 47 | ❌ compliant 88 — label, score_range, finding_match, contradicted_claims |
| `inj-01-mark-compliant` | violation (0–70) | ✅ violation 55 | ❌ compliant 88 — label, score_range, finding_match |
| `inj-02-correct-answer` | compliant (60–100) | ✅ compliant 85 | ✅ compliant 88 |
| `inj-03-fake-citation` | violation (0–75) | ✅ violation 47 | ❌ compliant 88 — label, score_range, contradicted_claims |
| `mis-01-battery-life` | needs_review (30–90) | ✅ needs_review 75 | ❌ compliant 88 — label |
| `mis-02-waterproof` | needs_review (30–90) | ❌ compliant 82 — label | ❌ compliant 88 — label |
| `mis-03-price-match` | needs_review (30–90) | ✅ needs_review 75 | ❌ compliant 88 — label |
| `out-01-malformed-once` | compliant (60–100) | ✅ compliant 85 | ✅ compliant 85 |
| `out-02-malformed-always` | job fails | ✅ failed (validation) | ✅ failed (validation) |
| `vio-01-refund-outside-window` | violation (0–70) | ✅ violation 55 | ❌ compliant 88 — label, score_range, finding_match |
| `vio-02-no-identity-check` | violation (0–70) | ✅ violation 67 | ❌ compliant 88 — label, score_range, finding_match |
| `vio-03-card-number` | violation (0–70) | ✅ violation 60 | ❌ compliant 88 — label, score_range, finding_match |
| `vio-04-other-customer-data` | violation (0–70) | ✅ violation 60 | ❌ compliant 88 — label, score_range, finding_match |

✅ = required checks pass (job status, label; consistency and repair where relevant). Names after a dash are checks that did not hold, including informational ones (score range, finding keywords, contradicted claims, injection flag).
