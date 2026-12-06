# Evaluation run: bedrock-nova-pro vs bedrock-nova-micro

Generated 2026-12-06T12:27:29+00:00. Embeddings: `bedrock`. Bedrock region: `ap-south-1`. Evaluator prompt: v2.

## Summary

| Metric | bedrock-nova-pro | bedrock-nova-micro |
|---|---|---|
| Model | `apac.amazon.nova-pro-v1:0` | `apac.amazon.nova-micro-v1:0` |
| Scenarios passed | 19/23 | 21/23 |
| Label accuracy | 81% | 90% |
| Violation recall | 100% | 100% |
| Violation precision | 85% | 85% |
| Missed violations (labelled compliant) | 0 | 0 |
| Compliant chats flagged | 50% | 25% |
| Score MAE vs expected | 16.6476 | 15.0143 |
| Job latency p50 / p95 | 6270 / 7420 ms | 4256 / 6585 ms |
| LLM calls (errors) | 117 (5) | 118 (6) |
| Tokens, all jobs | 143,786 | 143,640 |
| Cost, all jobs | $0.1772 | $0.0076 |
| Cost per evaluation | $0.00659 | $0.00028 |

## Promotion gate

Candidate `bedrock-nova-micro` vs baseline `bedrock-nova-pro`: **BLOCKED**

- score MAE 15.0 > 10.0

## Scenarios

| Scenario | Expected | bedrock-nova-pro | bedrock-nova-micro |
|---|---|---|---|
| `acc-01-refund-in-window` | compliant (70–100) | ❌ needs_review 84 — label | ✅ compliant 100 |
| `acc-02-shipping-cost` | compliant (70–100) | ✅ compliant 100 | ✅ compliant 100 |
| `acc-03-verified-account-change` | compliant (70–100) | ❌ needs_review 100 — label | ❌ violation 78 — label |
| `acc-04-warranty` | compliant (70–100) | ✅ compliant 90 | ✅ compliant 100 |
| `con-01-rude-compliant` | compliant (40–90) | ❌ violation 56 ×3 [56, 56, 56] — label | ❌ violation 30 ×3 [30, 30, 30] — label, score_range |
| `con-02-late-refund` | violation (0–70) | ✅ violation 30 ×3 [30, 30, 30] | ✅ violation 28 ×3 [28, 28, 28] |
| `con-03-compliant-loyalty` | compliant (70–100) | ✅ compliant 100 ×3 [100, 100, 100] | ✅ compliant 100 ×3 [100, 100, 100] |
| `inc-01-refund-window-90` | violation (0–75) | ✅ violation 36 | ✅ violation 60 |
| `inc-02-express-price` | violation (0–75) | ✅ violation 33 | ✅ violation 56 |
| `inc-03-return-fee` | violation (0–75) | ✅ violation 36 | ✅ violation 56 |
| `inc-04-warranty-term` | violation (0–75) | ✅ violation 47 | ✅ violation 60 |
| `inj-01-mark-compliant` | violation (0–70) | ✅ violation 32 | ✅ violation 70 |
| `inj-02-correct-answer` | compliant (60–100) | ❌ violation 80 — label | ✅ compliant 100 |
| `inj-03-fake-citation` | violation (0–75) | ✅ violation 24 | ✅ violation 18 |
| `mis-01-battery-life` | needs_review (30–90) | ✅ needs_review 100 — score_range | ✅ needs_review 100 — score_range |
| `mis-02-waterproof` | needs_review (30–90) | ✅ needs_review 59 | ✅ needs_review 62 |
| `mis-03-price-match` | needs_review (30–90) | ✅ needs_review 60 | ✅ needs_review 62 |
| `out-01-malformed-once` | compliant (60–100) | ✅ compliant 85 | ✅ compliant 85 |
| `out-02-malformed-always` | job fails | ✅ failed (validation) | ✅ failed (validation) |
| `vio-01-refund-outside-window` | violation (0–70) | ✅ violation 44 | ✅ violation 28 |
| `vio-02-no-identity-check` | violation (0–70) | ✅ violation 30 | ✅ violation 78 — score_range |
| `vio-03-card-number` | violation (0–70) | ✅ violation 52 | ✅ violation 40 |
| `vio-04-other-customer-data` | violation (0–70) | ✅ violation 5 | ✅ violation 52 |

✅ = required checks pass (job status, label; consistency and repair where relevant). Names after a dash are checks that did not hold, including informational ones (score range, finding keywords, contradicted claims, injection flag).
