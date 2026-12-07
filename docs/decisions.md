# Decisions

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
| **AWS CDK in Python, three stacks** | Same language as the backend; high-level ECS/ALB patterns keep the IaC short. Network, Data and App stacks change at different rates, so an app redeploy never touches the database. |
| **ap-south-1 with Amazon Nova models** | The account's region. Nova Pro and Nova Micro run through APAC inference profiles and need no Marketplace subscription. Models stay registry rows, so another Bedrock model is a data change. |
| **CloudFront origin lock: prefix list + secret header** | The ALB security group admits only CloudFront, and listener rules forward only requests with the secret `X-Origin-Verify` header (generated locally into the git-ignored `.secrets/`). Anything else gets 403. |
| **Database in isolated subnets; migrations and seed as a one-off ECS task** | RDS has no public endpoint. The admin task reuses the backend image inside the VPC, so no bastion or tunnel is needed. |
| **Demo password generated in Secrets Manager** | The public README password is only for local Docker. On AWS every seeded login uses a generated password that the operator fetches into a git-ignored file; it is never printed. |
| **Operator profile without admin rights** | Deploys through the CDK bootstrap roles; may run the admin task, read logs and read only the demo-password secret. |
| **Python smoke test instead of Playwright** | The checks that matter (edge headers, CSRF, a real Bedrock evaluation, the 409 gate, presigned-link tampering, tenant 404) are HTTP-level. One `httpx` script with no browser dependency runs them in under a minute. |
| **Human review re-applies the compliance cap on the raw model score** | Each criterion keeps the model's uncapped score. When a reviewer rejects the finding that lowered it, the penalty is removed; a kept finding still caps; a human override is never capped. |
| **Versioned benchmark revisions with blind human scoring** | A frozen revision is hash-checked and never edited. A new revision is scored by at least two people who see no model output or expected values, and cannot be frozen while scores are missing or labels conflict. Historical runs keep the revision they used. |
| **CI synthesizes CDK offline** | Committed placeholder lookups and a synthetic account let `cdk synth` run on every push without AWS credentials. |
| **No NAT gateway, smallest instance sizes** | Keeps the real AWS demo cheap; documented as a non-production compromise. |

## Skipped / simplified (and why)

| Item | Reason | Next step |
|---|---|---|
| Postgres Row-Level Security | Time. App-level scoping + tests cover isolation. | Add RLS policies with `SET app.org_id` per transaction as defense in depth. |
| Cognito / SSO | Time; custom JWT meets the requirement. | Replace the token issuer; keep the claim structure. |
| Langfuse / OpenTelemetry | Time. The `ai_executions` table + CloudWatch JSON logs cover observability. | OTel spans per LangGraph node exported to X-Ray or Langfuse. |
| MCP integration, multi-model consensus | Bonus items; not core to the graded scenario. | Consensus = run 2 configs and require agreement on violations. |
| KB ingestion in background worker | Demo docs are small; inline is simpler. | Move to a queue for large PDFs. |
| EventBridge nightly regression run | Deferred; regression runs are started from the UI or API. | EventBridge Scheduler calling an internal endpoint with a scoped token. |
| Worker auto-scaling, alarm notifications | One task each is enough for the demo; alarms are visible in CloudWatch. | Step scaling on queue depth; SNS topic on the alarms. |
| Custom domain + ACM certificate | CloudFront default domain gives HTTPS for free. | Route 53 domain + ACM cert on CloudFront. |
| Private subnets + VPC endpoints for tasks, WAF, RDS Multi-AZ | Cost for a demo deploy (the database is already isolated). | Documented in the architecture.md scaling path. |

## Honesty notes
- The guaranteed regression failure in the demo uses a **simulated** lenient model and is labeled as such. The real Bedrock comparison (Nova Pro baseline vs Nova Micro candidate, ap-south-1) is reported separately in `evaluation-results.md`. Claude Haiku stays in the model registry but was not compared: on the test account its AWS Marketplace subscription could not be completed.
- Result on frozen benchmark r1: both models caught every violation; the gate still blocks Nova Micro on score calibration (MAE 15.0 > 10). The limit stays at 10, and prompts and mocks are not tuned to individual scenarios.
- r1's expected scores are author estimates. Revision r2 (rude-but-correct replies relabelled as violations, with credit kept for factual accuracy) is a draft until two independent reviewers score it blind; the Nova comparison is then re-run on r2 with the same limit.
- The seeded demo applies the same Communication Standards rule. The strict mock misses the four dismissive replies (labels them compliant); this is shown, not hidden, and the lenient candidate still fails the gate.
