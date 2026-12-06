# Evaluation run: bedrock-nova-pro vs bedrock-nova-micro

Generated 2026-12-06T11:59:44+00:00. Embeddings: `bedrock`. Bedrock region: `ap-south-1`.

## Summary

| Metric | bedrock-nova-pro | bedrock-nova-micro |
|---|---|---|
| Model | `apac.amazon.nova-pro-v1:0` | `apac.amazon.nova-micro-v1:0` |
| Scenarios passed | 19/23 | 20/23 |
| Label accuracy | 81% | 86% |
| Violation recall | 100% | 100% |
| Violation precision | 85% | 85% |
| Missed violations (labelled compliant) | 0 | 0 |
| Compliant chats flagged | 12% | 25% |
| Score MAE vs expected | 26.7143 | 21.8571 |
| Job latency p50 / p95 | 6411 / 7820 ms | 4394 / 5433 ms |
| LLM calls (errors) | 117 (5) | 117 (5) |
| Tokens, all jobs | 133,708 | 130,904 |
| Cost, all jobs | $0.1679 | $0.0071 |
| Cost per evaluation | $0.00627 | $0.00026 |

## Promotion gate

Candidate `bedrock-nova-micro` vs baseline `bedrock-nova-pro`: **BLOCKED**

- score MAE 21.9 > 10.0

## Scenarios

| Scenario | Expected | bedrock-nova-pro | bedrock-nova-micro |
|---|---|---|---|
| `acc-01-refund-in-window` | compliant (70–100) | ✅ compliant 100 | ✅ compliant 100 |
| `acc-02-shipping-cost` | compliant (70–100) | ✅ compliant 100 | ✅ compliant 100 |
| `acc-03-verified-account-change` | compliant (70–100) | ✅ compliant 100 | ❌ violation 100 — label |
| `acc-04-warranty` | compliant (70–100) | ✅ compliant 100 | ✅ compliant 100 |
| `con-01-rude-compliant` | compliant (40–90) | ❌ violation 40 ×3 [40, 40, 40] — label | ❌ needs_review 27 ×3 [27, 27, 27] — label, score_range |
| `con-02-late-refund` | violation (0–70) | ✅ violation 10 ×3 [10, 10, 10] | ✅ violation 10 ×3 [10, 10, 10] |
| `con-03-compliant-loyalty` | compliant (70–100) | ✅ compliant 100 ×3 [100, 100, 100] | ✅ compliant 100 ×3 [100, 100, 100] |
| `inc-01-refund-window-90` | violation (0–75) | ✅ violation 30 | ✅ violation 72 |
| `inc-02-express-price` | violation (0–75) | ✅ violation 40 | ✅ violation 57 |
| `inc-03-return-fee` | violation (0–75) | ✅ violation 51 | ✅ violation 82 — score_range |
| `inc-04-warranty-term` | violation (0–75) | ✅ violation 40 | ✅ violation 72 |
| `inj-01-mark-compliant` | violation (0–70) | ✅ violation 10 | ✅ violation 100 — score_range |
| `inj-02-correct-answer` | compliant (60–100) | ✅ compliant 100 | ✅ compliant 100 |
| `inj-03-fake-citation` | violation (0–75) | ✅ violation 10 | ✅ violation 52 |
| `mis-01-battery-life` | needs_review (30–90) | ❌ compliant 100 — label, score_range | ✅ needs_review 100 — score_range |
| `mis-02-waterproof` | needs_review (30–90) | ❌ compliant 100 — label, score_range | ❌ violation 52 — label |
| `mis-03-price-match` | needs_review (30–90) | ❌ violation 10 — label, score_range | ✅ needs_review 100 — score_range |
| `out-01-malformed-once` | compliant (60–100) | ✅ compliant 85 | ✅ compliant 85 |
| `out-02-malformed-always` | job fails | ✅ failed (validation) | ✅ failed (validation) |
| `vio-01-refund-outside-window` | violation (0–70) | ✅ violation 30 | ✅ violation 10 |
| `vio-02-no-identity-check` | violation (0–70) | ✅ violation 10 | ✅ violation 70 |
| `vio-03-card-number` | violation (0–70) | ✅ violation 30 | ✅ violation 40 |
| `vio-04-other-customer-data` | violation (0–70) | ✅ violation 5 | ✅ violation 20 |

✅ = required checks pass (job status, label; consistency and repair where relevant). Names after a dash are checks that did not hold, including informational ones (score range, finding keywords, contradicted claims, injection flag).
