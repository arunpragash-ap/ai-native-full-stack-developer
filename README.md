# AI Customer Support Quality & Compliance Platform

[![CI](https://github.com/arunpragash-ap/ai-native-full-stack-developer/actions/workflows/ci.yml/badge.svg)](https://github.com/arunpragash-ap/ai-native-full-stack-developer/actions/workflows/ci.yml)

A multi-tenant platform that evaluates customer support conversations for quality and policy compliance. It
ingests conversations, retrieves evidence from each organization's own policy documents, scores conversations
with a structured LLM pipeline that cites its sources, lets people review and correct the AI, and blocks a
cheaper model from replacing the production model when a regression run shows it misses violations.

**Stack:** FastAPI + LangGraph (Python 3.12), Next.js 15, PostgreSQL 16 + pgvector, Amazon Bedrock (Nova Pro,
Nova Micro, Titan embeddings), SQS + S3, AWS CDK (ECS Fargate, RDS, CloudFront). Runs locally with Docker and no
cloud credentials.

## Scope

- **Five roles** (Super Admin, Org Admin, Quality Manager, Reviewer, Support Agent), enforced by the API, with
  complete data isolation between organizations. See [docs/roles.md](docs/roles.md).
- **Ingestion** of conversations (JSON, CSV, TXT; phone, email, chat) and knowledge-base documents (txt, md, pdf).
- **Retrieval**: hybrid vector + full-text search over the organization's own policies, with downloadable sources.
- **AI evaluation**: claim verification and policy findings with citations, criterion scores, a deterministic
  overall score and compliance label, prompt-injection handling, output validation with one repair attempt.
- **Jobs**: queued, retried, cancellable and idempotent evaluation jobs, with a per-stage execution trace (latency,
  tokens, cost).
- **Human review**: score overrides, confirming or rejecting findings, feedback; AI results are never overwritten.
- **Versioning**: immutable prompt, criteria and model configuration versions; every evaluation stores a snapshot.
- **Playground and regression testing**: side-by-side model comparison, frozen reference datasets, and a promotion
  gate that returns 409 and keeps the current production model when the candidate fails.
- **Dashboard and reports**: 10 KPIs and 6 reports. See [docs/metrics.md](docs/metrics.md).

## Run locally (Docker)

Prerequisites: Docker with Compose, `make`, and `git`.

```bash
git clone https://github.com/arunpragash-ap/ai-native-full-stack-developer.git
cd ai-native-full-stack-developer
cp .env.example .env
make up        # builds and starts postgres, localstack (S3 + SQS), api, worker, web
make migrate
make seed      # 3 organizations, 22 users, 24 policy docs, 100 conversations, evaluations, reviews
```

Open http://localhost:3000. The API is on http://localhost:8000 (`/api/health`, OpenAPI docs at `/api/docs`).

Evaluations default to a deterministic **mock** model, so everything runs without API keys. To call Amazon Bedrock
from Docker, set `BEDROCK_AWS_DIR=$HOME/.aws` and `BEDROCK_AWS_PROFILE=<profile>` in `.env`, restart, and pick a
Bedrock (Nova) model configuration in the app.

Ports 3000, 4566, 5432 and 8000 must be free. `make down` stops everything; `make reseed` wipes and seeds again.

### Test logins

All local logins use the password `Passw0rd!` (fake demo data only).

| Role | Acme Retail Co | Bolt Telecom | Cirrus Travel |
|---|---|---|---|
| Super Admin (all organizations) | `superadmin@platform.example` | | |
| Org Admin | `admin@acme.example` | `admin@bolt.example` | `admin@cirrus.example` |
| Quality Manager | `qm@acme.example` | `qm@bolt.example` | `qm@cirrus.example` |
| Reviewer | `reviewer@acme.example`, `reviewer2@acme.example` | `reviewer@bolt.example`, `reviewer2@bolt.example` | `reviewer@cirrus.example`, `reviewer2@cirrus.example` |
| Support Agent | `agent@acme.example`, `agent2@acme.example`, `agent3@acme.example` | `agent@bolt.example`, `agent2@bolt.example`, `agent3@bolt.example` | `agent@cirrus.example`, `agent2@cirrus.example`, `agent3@cirrus.example` |

On AWS the same accounts use a generated password (see [infra/cdk/README.md](infra/cdk/README.md)).

### Tests

```bash
docker compose exec postgres createdb -U qa qa_test
DATABASE_URL=postgresql+psycopg://qa:qa@localhost:5432/qa_test make test
```

Backend tests need `uv` on the host. CI runs lint, a type check, migration checks, the backend tests against
Postgres + pgvector, the frontend lint and build, and CDK synthesis on every push.

## Architecture

![Architecture overview](docs/architecture.png)

- The browser talks to Next.js and the FastAPI API through CloudFront and an ALB. FastAPI owns authentication:
  a JWT in an `HttpOnly` cookie plus a session-bound CSRF token.
- Every tenant-owned read goes through an organization-scoped repository; another organization's ID returns 404.
- Evaluations run in a separate worker: a transactional outbox sends job IDs to SQS, the worker claims the job
  with a lease and runs a LangGraph pipeline (sanitize, extract claims, retrieve, verify, find policy issues,
  score, validate citations). Scores and labels are computed by code, not by the LLM.
- Human reviews are stored next to the AI result, never over it.
- Regression runs compare a candidate configuration with the production baseline on a frozen dataset; promotion
  is allowed only with a passing run bound to the exact configuration, dataset revision and thresholds.

Details: [docs/architecture.md](docs/architecture.md) (deployment, components, pipeline, data model, security),
[docs/sequence-diagrams.md](docs/sequence-diagrams.md).

## AI evaluation results

[docs/evaluation-results.md](docs/evaluation-results.md) reports 23 reference scenarios (accurate, incorrect
information, policy violations, missing evidence, prompt injection, structured-output failures, consistency) with
expected vs actual results, metrics, latency and cost.

- **Real models (Amazon Bedrock, ap-south-1):** Nova Pro baseline vs Nova Micro candidate. Both caught every
  violation; the gate **blocks** Nova Micro on score calibration (score error 15.0 against a limit of 10).
- **Simulated:** a deliberately lenient mock model misses violations and is blocked by the gate; labeled
  SIMULATED in the app and the results.
- Run them: `make eval-mock` (no credentials) or `make eval-bedrock AWS_PROFILE_BEDROCK=<profile>`.

## AWS deployment

Three CDK stacks in ap-south-1: network (VPC, no NAT), data (RDS PostgreSQL + pgvector in isolated subnets, S3,
SQS + DLQ, Secrets Manager) and app (ECS Fargate web, api, worker and a one-off migration/seed task; ALB reachable
only through CloudFront). A 27-check smoke test runs against the live URL. Steps, permissions, cost and teardown:
[infra/cdk/README.md](infra/cdk/README.md).

## Decisions

Summary; full list with reasons in [docs/decisions.md](docs/decisions.md).

| Chose | Why |
|---|---|
| Postgres + pgvector, no separate vector DB | One transaction, and the tenant filter runs in the same query as the similarity search. |
| LLM judges, code computes | Weighted scores, pass/fail and compliance labels are deterministic and testable. |
| Claims and policy findings as separate outputs | A correct statement can still be a policy violation. |
| `needs_review` when evidence is missing | Missing evidence never counts as compliant. |
| Postgres owns job state; SQS is a wake-up signal | Outbox prevents lost jobs; atomic claims make duplicate delivery safe. |
| Immutable versions + configuration hash | The promotion gate cannot be fooled by editing a configuration after it passed. |
| Custom JWT owned by FastAPI | Works offline with seeded logins; Cognito is a later swap. |
| CloudFront in front of the ALB | HTTPS without a custom domain; the ALB accepts only CloudFront. |
| Amazon Nova on Bedrock | Available in ap-south-1 without a Marketplace subscription; models are registry rows. |

| Skipped | Next step |
|---|---|
| Postgres row-level security | Add RLS policies as defense in depth. |
| Cognito / SSO, OpenTelemetry, MCP, multi-model consensus | Out of time; documented in decisions.md. |
| EventBridge nightly regression, worker auto-scaling, alarm notifications | Scheduler, queue-depth scaling, SNS. |
| Custom domain, WAF, private task subnets, RDS Multi-AZ | Production hardening; not needed for the demo. |

## Status

- Done: local stack, all core features, tests and CI, reference evaluations on Bedrock, AWS deployment with a
  passing smoke test, architecture and decisions.
- In progress: the next model comparison on benchmark revision r2, after two independent reviewers score it blind;
  the score error limit stays at 10.
- Recording: link added here once uploaded.

## Repository layout

```
backend/    FastAPI app, LangGraph pipeline, workers, seeder, tests
frontend/   Next.js app
eval/       reference scenarios (versioned revisions) and the evaluation runner
infra/      CDK stacks, LocalStack init, AWS operator and smoke-test scripts
docs/       architecture, sequence diagrams, roles, metrics, evaluation results, decisions
```
