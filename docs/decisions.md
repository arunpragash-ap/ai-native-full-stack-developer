# Decisions (draft)

What was chosen, what was skipped, and why. The README carries a short summary of this file.

## Chosen

| Decision | Why |
|---|---|
| **FastAPI + LangGraph (Python)** | The strongest AI ecosystem. LangGraph gives an explicit, inspectable pipeline with per-node tracing and cancellation points. Pydantic doubles as the structured-output schema. |
| **Next.js (App Router, TS) on Fargate** | Requirement-compliant frontend. SSR + middleware for auth redirects; same container deploy model as the backend. |
| **PostgreSQL + pgvector (no separate vector DB)** | One database, one transaction, one backup. The tenant filter and similarity search run in the same SQL query, which is the simplest way to guarantee no cross-org retrieval. |
| **Hybrid retrieval (vector + full-text, RRF)** | Policy text has exact terms ("30 days", "Gold tier") that pure embeddings can miss. Cheap to add with Postgres `tsvector`. |
| **Amazon Bedrock via the Converse API** | One code path for every Bedrock model (Claude, Nova, Llama). IAM auth, no API keys. Models are rows in a registry, so adding one needs no code change. |
| **Mock provider as default locally** | Reviewers can run everything without credentials; tests are deterministic. Mock behaviors (strict, lenient, malformed, slow) reproduce failure modes on demand. |
| **LLM does judgement; code does math** | Weighted scores, pass/fail and compliance labels are deterministic Python, so they are testable and stable across models. |
| **Claims and policy findings are separate outputs** | A statement can be true and the behavior still violate policy. Mixing them would hide violations. |
| **`needs_review` label for insufficient evidence** | The system must say when it does not know. Missing evidence never counts as compliant. |
| **SQS + transactional outbox + atomic DB claim** | SQS gives managed at-least-once delivery and a DLQ for poison messages. The outbox guarantees no lost jobs. The DB claim makes duplicate delivery safe. |
| **Immutable versions + config hash + evaluation snapshot** | History stays explainable. The promotion gate cannot be fooled by editing a config after it passed. |
| **Custom JWT auth, owned by FastAPI** | Fast to build, works offline, easy seeded test logins. FastAPI is the only auth owner: it sets an `HttpOnly; Secure; SameSite=Lax` cookie and enforces a **signed, session-bound** CSRF token (HMAC of the session ID, checked against the JWT's `sid` claim) + `Origin` check on writes. The browser calls `/api/*` on the same origin; Next.js server components forward the cookie for reads. Cognito is a straightforward swap later. |
| **CloudFront in front of the ALB** | HTTPS with the default `*.cloudfront.net` certificate, no domain purchase needed, so cookies can be `Secure`. The ALB accepts only CloudFront traffic. |
| **Postgres owns job state and retry budget; SQS is a wake-up signal** | Republishing a retry creates a new SQS message with a fresh receive count, so SQS cannot count attempts. The DB decides retry vs terminal failure. The DLQ only catches poison messages, which the sweeper marks failed. |
| **Execution snapshot at enqueue + lease tokens** | Registry edits cannot change queued or historical jobs. Only the worker holding the current lease can write results, and cancellation is re-checked in the final transaction. |
| **Gate bound to the current production baseline; latest run wins** | A pass earned against an old baseline, or superseded by a newer failed run, cannot promote. Check and pointer update happen in one locked transaction. |
| **Fallback disabled in regression runs** | A candidate must qualify on its own model's answers. A failed item counts against the gate. |
| **Violation recall as the gate metric, flagged recall as triage** | Prevents a model from "passing" by downgrading every violation to needs_review. |
| **KB embedding inline in the API (≤5 MB files)** | Demo documents are small; inline keeps the flow simple. LLM evaluation always runs in the worker. |
| **AWS CDK in Python** | Same language as the backend; high-level ECS/ALB patterns keep the IaC short. |
| **No NAT gateway, smallest instance sizes** | Keeps the real AWS demo cheap; documented as a non-production compromise. |

## Skipped / simplified (and why)

| Item | Reason | Next step |
|---|---|---|
| Postgres Row-Level Security | Time. App-level scoping + tests cover isolation. | Add RLS policies with `SET app.org_id` per transaction as defense in depth. |
| Cognito / SSO | Time; custom JWT meets the requirement. | Replace the token issuer; keep the claim structure. |
| Langfuse / OpenTelemetry | Time. The `ai_executions` table + CloudWatch JSON logs cover observability. | OTel spans per LangGraph node exported to X-Ray or Langfuse. |
| MCP integration, multi-model consensus | Bonus items; not core to the graded scenario. | Consensus = run 2 configs and require agreement on violations. |
| KB ingestion in background worker | Demo docs are small; inline is simpler. | Move to a queue for large PDFs. |
| Custom domain + ACM certificate | CloudFront default domain gives HTTPS for free. | Route 53 domain + ACM cert on CloudFront. |
| Private subnets + VPC endpoints, WAF, autoscaling | Cost and time for a demo deploy. | Documented in architecture.md scaling path. |

## Honesty notes
- The guaranteed regression failure in the demo uses a **simulated** lenient model and is labeled as such. The real Bedrock comparison (Nova Pro baseline vs Nova Micro candidate, ap-south-1) is reported separately with whatever result it produced. Claude Haiku stays in the model registry but was not compared: on the test account its AWS Marketplace subscription could not be completed, and Amazon's own Nova models need no Marketplace subscription. Result: both models caught every violation; after two scoring fixes and prompt v2 the gate still blocks Nova Micro on score calibration (MAE 15.0 > 10), see `evaluation-results.md`. The limit stays at 10. The expected scores were author estimates, so the next comparison runs on benchmark revision r2, frozen only after people score the conversations blind (without seeing model output).
