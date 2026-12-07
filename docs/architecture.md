# Architecture

This document describes how the **AI Customer Support Quality & Compliance Platform** is built. It covers the system context, AWS deployment, local development, internal components, the AI evaluation pipeline, the data model and security boundaries.

All diagrams use [Mermaid](https://mermaid.js.org/) and render directly on GitHub.

---

## Overview

![Architecture overview: ingestion, retrieval, AI evaluation, human review and regression testing](architecture.png)

The same diagram as Mermaid source (`docs/diagrams/architecture.mmd`, rendered to `architecture.png`):

```mermaid
flowchart TB
    subgraph EDGE["Access (AWS: CloudFront, ALB, ECS Fargate)"]
        direction LR
        U["Users (5 roles)<br/>browser"] -->|HTTPS| CF[CloudFront] -->|"secret origin header"| ALB[ALB]
        ALB -->|"/*"| WEB["Next.js web"]
        ALB -->|"/api/*"| API["FastAPI api<br/>JWT cookie + CSRF,<br/>org-scoped repositories"]
        WEB -.SSR reads.-> API
    end

    subgraph ING["1. Ingestion"]
        direction LR
        UP["Conversations<br/>JSON / CSV / TXT"] --> PAR[Parse + normalize] --> CONV[("conversations<br/>+ messages")]
        KB["Policies / FAQs<br/>txt / md / pdf"] --> CH["Chunk + embed<br/>Titan V2"] --> VEC[("kb_chunks<br/>pgvector + tsvector")]
    end

    subgraph EVAL["2. Retrieval + 3. AI evaluation (worker)"]
        direction LR
        JOB["eval_jobs<br/>outbox"] --> SQS[["SQS + DLQ"]] --> WRK["LangGraph: sanitize, extract claims,<br/>retrieve, verify, find policy issues,<br/>score, validate citations"]
        WRK --> EV[("evaluations, claims,<br/>findings, citations,<br/>ai_executions")]
        BR["Amazon Bedrock<br/>Nova Pro / Micro"] <-->|Converse| WRK
    end

    subgraph REV["4. Human review"]
        direction LR
        HR["Reviewer: override scores,<br/>confirm / reject findings,<br/>feedback"] --> RV[("reviews<br/>AI rows unchanged")]
    end

    subgraph REG["5. Regression testing"]
        direction LR
        DS[("Frozen dataset<br/>revision")] --> RR["Baseline vs candidate<br/>config run"] --> GATE{"Gate: recall,<br/>accuracy, score MAE"}
        GATE -->|pass| PRO[Promote]
        GATE -->|fail| BLK["409 blocked,<br/>production unchanged"]
    end

    STORE[("RDS PostgreSQL 16 + pgvector · S3 org/{org_id}/ · Secrets Manager")]

    API --> ING
    CONV --> JOB
    VEC -->|"hybrid search, WHERE org_id"| WRK
    EV --> HR
    RV -.human labels.-> DS
    RR -->|"dataset jobs"| JOB
    REG ~~~ STORE
```

---

## 1. System context

Who uses the system, and which external systems it talks to.

```mermaid
flowchart LR
    SA[Super Admin]
    OA[Org Admin]
    QM[Quality Manager]
    RV[Reviewer]
    AG[Support Agent]

    subgraph Platform["AI Support QA Platform"]
        WEB[Next.js Web App]
        API[FastAPI API]
        WRK[Evaluation Worker]
    end

    BR[(Amazon Bedrock<br/>LLMs + Titan Embeddings)]
    OL[(Ollama<br/>local LLM, optional)]

    SA & OA & QM & RV & AG --> WEB
    WEB --> API
    API --> WRK
    WRK --> BR
    WRK -.fallback / offline.-> OL
```

**Explanation**
- Five roles use one web app. What each role can do is enforced by the API, not the UI (see [roles.md](roles.md)).
- The API handles requests quickly. LLM evaluation, which is slow, always runs in the **worker**. Knowledge-base embedding runs inline in the API because demo documents are small (≤5 MB); moving it to the worker is a documented next step.
- Bedrock is the primary AI provider. Ollama and a deterministic **Mock** provider make the system runnable without cloud credentials and make tests repeatable.

---

## 2. AWS deployment (ap-south-1, deployed and smoke-tested)

Three CDK stacks (`infra/cdk/`): `QaPlatform-Network`, `QaPlatform-Data`, `QaPlatform-App`.

```mermaid
flowchart TB
    U[Browser] -->|"HTTPS (*.cloudfront.net cert)"| CF["CloudFront<br/>caches only /_next/static/*"]
    CF -->|"HTTP + X-Origin-Verify header"| ALB

    subgraph NET["QaPlatform-Network: VPC, 2 AZs, no NAT"]
        subgraph PUB["public subnets"]
            ALB["Application Load Balancer<br/>SG: CloudFront prefix list only<br/>no origin header: 403"]
            subgraph ECS["QaPlatform-App: ECS Fargate (ARM64)"]
                WEB["web<br/>Next.js standalone (SSR)"]
                API["api<br/>FastAPI + Uvicorn"]
                WRK["worker<br/>outbox dispatcher, SQS consumer,<br/>LangGraph, lease sweeper"]
                ADM["admin (one-off task)<br/>alembic upgrade + seed"]
            end
        end
        subgraph ISO["isolated subnets"]
            RDS[("RDS PostgreSQL 16.16<br/>+ pgvector, db.t4g.micro")]
        end
    end

    ALB -->|"/api/*"| API
    ALB -->|"/* (default)"| WEB
    WEB -->|"server-side GET, forwards Cookie"| API

    API & WRK & ADM --> RDS
    API & WRK -->|"org/{org_id}/... keys,<br/>presigned SigV4 URLs"| S3[("S3 bucket<br/>private, TLS only")]
    WRK -->|SendMessage| SQS[[SQS eval-queue]]
    SQS -->|ReceiveMessage| WRK
    SQS -->|"poison message, 5 receives"| DLQ[[SQS eval-dlq]]
    WRK -->|"Converse: Nova Pro / Nova Micro<br/>(APAC inference profiles)"| BR[Amazon Bedrock]
    API -->|"Titan Text Embeddings V2"| BR

    SM["Secrets Manager<br/>DB credentials, JWT key,<br/>demo password"] -.ECS secrets.-> API & WRK & ADM
    API & WRK & WEB & ADM -.JSON logs.-> CW["CloudWatch Logs<br/>alarms: queue backlog, dead letters"]
```

**Explanation**
| Component | AWS service | Why this choice |
|---|---|---|
| Edge | CloudFront | HTTPS with the default `*.cloudfront.net` certificate (no domain needed), so auth cookies can be `Secure`. Caching is **off** for `/api/*` and all personalized pages; only content-hashed `/_next/static/*` is cached. All viewer headers and cookies are forwarded. |
| Origin lock | ALB security group + listener rules | The ALB security group admits only CloudFront's origin-facing prefix list. Listener rules forward only requests that carry the secret `X-Origin-Verify` header; everything else gets a fixed 403. |
| Web | ECS Fargate (Next.js standalone image) | SSR and middleware need a Node runtime. Same deploy model as the backend. |
| API | ECS Fargate | Stateless behind the ALB. Uvicorn trusts `X-Forwarded-*` from the ALB, so cookies are issued `Secure`. |
| Worker | ECS Fargate (separate service) | Long LLM calls never block HTTP. Scales independently of the API. |
| Admin task | ECS Fargate one-off task | Runs `alembic upgrade head` and the seeder inside the VPC, because the database has no public endpoint. Started by `infra/scripts/aws_ops.py seed`. |
| Database | RDS PostgreSQL 16.16 + pgvector | One store for relational data **and** vectors. Isolated subnets; only the task security group may connect, over TLS (`sslmode=require`). |
| Queue | SQS + DLQ | Managed, at-least-once wake-up signal. Postgres owns job state and the retry budget; the DLQ only catches poison messages, which the sweeper marks failed. |
| Files | S3 | Raw conversation uploads and KB documents under `org/{org_id}/`. Downloads only via short-lived presigned URLs on the regional endpoint, issued after an ownership check. |
| AI | Bedrock | Nova Pro and Nova Micro through APAC inference profiles; Titan Text Embeddings V2 for search. IAM auth, no API keys. |
| Secrets | Secrets Manager | DB credentials, JWT key and the demo login password are generated by AWS and injected by ECS. No secret value is in the repo or the template. |
| Observability | CloudWatch + `ai_executions` table | JSON logs per service; alarms on queue backlog and dead letters. Per-stage AI traces queryable in the app. |
| IaC | AWS CDK (Python) | Same language as the backend; high-level ECS/ALB constructs. CI synthesizes all stacks offline on every push. |

**Least privilege:** the task role may read/write `org/*` in the bucket, list the bucket, send/receive on the evaluation queue, send to and drain the DLQ and invoke only the Nova Pro, Nova Micro and Titan embedding models. The operator profile has no admin rights: it deploys through the CDK bootstrap roles and may run the admin task, read logs and read only the demo-password secret.

**Verification:** `infra/scripts/smoke_test.py` runs 27 checks through CloudFront: HTTPS and no page caching, direct ALB access refused, login and CSRF rules, a real Nova Micro evaluation through SQS and the worker with knowledge-base citations, the promotion gate returning 409 with production unchanged, presigned links working and rejecting tampering, and cross-organization 404.

**Cost controls:** no NAT gateway (tasks in public subnets, locked by security groups), `db.t4g.micro`, 0.25 vCPU tasks, ARM64. About USD 2–3 per day while running; `cdk destroy --all` removes everything.

**Not built (scaling path):** EventBridge nightly regression run; worker auto-scaling on `ApproximateNumberOfMessagesVisible`; alarm notifications (SNS); private subnets + VPC endpoints instead of public task IPs; WAF; RDS Multi-AZ and read replica.

---

## 3. Local development (Docker Compose)

```mermaid
flowchart LR
    subgraph Compose["docker compose"]
        WEB[web :3000<br/>Next.js dev]
        API[api :8000<br/>FastAPI]
        WRK[worker]
        PG[(postgres :5432<br/>pgvector/pgvector:pg16)]
        LS[localstack :4566<br/>S3 + SQS]
    end
    OL[(Ollama<br/>optional, outside Compose,<br/>via OLLAMA_URL)]
    WEB --> API --> PG
    API --> LS
    API -.KB embeddings.-> BR
    WRK --> PG
    WRK --> LS
    WRK -.LLM_PROVIDER=ollama.-> OL
    WRK -.LLM_PROVIDER=bedrock.-> BR[Amazon Bedrock<br/>needs AWS creds]
```

- The **same code** runs locally and on AWS. `AWS_ENDPOINT_URL=http://localstack:4566` redirects S3/SQS to LocalStack. Removing it targets real AWS.
- `LLM_PROVIDER=mock` is the default, so a reviewer can run everything with **no API keys**.

---

## 4. Backend components

```mermaid
flowchart TB
    subgraph API["FastAPI (api service)"]
        R[Routers<br/>auth, conversations, kb, criteria,<br/>prompts, models, evaluations, jobs,<br/>reviews, playground, datasets,<br/>regression, dashboard, reports, executions]
        D["Dependencies<br/>JWT auth → TenantContext → require(permission)"]
        S[Services<br/>IngestionService, KnowledgeService,<br/>EvaluationService, ReviewService,<br/>RegressionService, PromotionService,<br/>MetricsService]
        RP["Repositories<br/>get_owned(Model, id, ctx) — always org-scoped"]
        R --> D --> S --> RP
    end

    subgraph WRK["Worker process"]
        DSP[Outbox dispatcher<br/>pending jobs → SQS]
        CON[SQS consumer<br/>atomic claim + lease token + heartbeat]
        SWP[Sweeper<br/>expired leases, DLQ drain]
        G[LangGraph evaluation graph]
        CON --> G
    end

    subgraph AI["ai package (shared)"]
        P[LLMProvider interface<br/>Bedrock · Ollama · Mock]
        E[Embedder<br/>Titan v2 · Mock]
        V[Validation<br/>Pydantic schemas + citation check]
        SC[Scoring<br/>deterministic weighted score + compliance label]
    end

    RP --> PG[(Postgres + pgvector)]
    G --> P & E & V & SC
    G --> RP
    S --> E
```

**Key rule:** routers never touch the DB directly. Every tenant-owned read goes through a repository that adds `WHERE org_id = :ctx_org_id`.

---

## 5. AI evaluation pipeline (LangGraph)

```mermaid
flowchart LR
    START((start)) --> SAN[sanitize<br/>delimit transcript,<br/>flag injection patterns]
    SAN --> EXT[extract_claims<br/>LLM: factual claims<br/>made by the agent]
    EXT --> RET[retrieve<br/>hybrid search<br/>vector + full-text, RRF<br/>org-scoped]
    RET --> VER[verify_claims<br/>LLM: verified / unsupported /<br/>contradicted / insufficient_evidence]
    VER --> POL[detect_policy_findings<br/>LLM: conduct that may<br/>violate policy]
    POL --> SCO[score_criteria<br/>LLM: score 0-100 per criterion,<br/>explanation, excerpts, citations,<br/>complaint_category]
    SCO --> VAL{validate<br/>Pydantic + citation IDs}
    VAL -->|invalid, first time| REP[repair<br/>LLM re-asks with errors]
    REP --> VAL
    VAL -->|still invalid| FAIL[fail gracefully<br/>job = failed, error stored]
    VAL -->|valid| AGG[aggregate<br/>deterministic Python:<br/>weighted score, pass/fail,<br/>compliance label]
    AGG --> PER[persist<br/>single transaction]
    PER --> END((end))

    classDef det fill:#e8f5e9,stroke:#2e7d32
    classDef llm fill:#e3f2fd,stroke:#1565c0
    class SAN,RET,VAL,AGG,PER det
    class EXT,VER,POL,SCO,REP llm
```

Blue = LLM call. Green = deterministic code.

| Node | What it does | Why |
|---|---|---|
| sanitize | Wraps the transcript in `<transcript>` tags. Regex/heuristic detection of injection phrases. Sets `injection_flag`. | Transcript text is **data**, never instructions. The flag is shown to reviewers. |
| extract_claims | Lists factual statements the agent made ("refunds take 5 days"). | Fact checking works per claim, not per conversation. |
| retrieve | For each claim and criterion, top-k chunks from the org's KB using vector + keyword search merged by Reciprocal Rank Fusion. | Keyword search catches exact policy terms ("30-day"); vectors catch paraphrases. The `org_id` filter prevents cross-tenant retrieval. |
| verify_claims | Compares each claim with retrieved evidence. | Separates *wrong* from *unverifiable*. When the best retrieval score is below a threshold, the verdict is forced to `insufficient_evidence`. |
| detect_policy_findings | Finds conduct that breaks policy, even when facts are correct. | Example: the agent correctly states the refund rule, then grants a refund outside it. |
| score_criteria | Scores each configured criterion with an explanation, message excerpts and citations. | Gives an explainable, criterion-level evaluation. |
| validate | Pydantic schema validation. Every cited `chunk_id` must be in the retrieved set; every `message_id` must belong to the conversation. | Stops hallucinated citations and broken JSON reaching the DB. |
| aggregate | Weighted mean, mandatory checks, compliance label. | Scores must be **deterministic and testable**, so the LLM never computes the final number. |

Each LLM node writes one row to `ai_executions` (execution id, stage, provider, model, prompt version, latency, tokens, cost, error). Cancellation is checked between nodes.

---

## 6. End-to-end flow: ingestion, retrieval, evaluation, review, regression

```mermaid
flowchart LR
    subgraph Ingest["1. Ingestion"]
        UP[Upload JSON/CSV/TXT] --> PAR[Parse + normalize<br/>speakers, timestamps,<br/>channel, agent]
        PAR --> CONV[(conversations<br/>+ messages)]
        KB[Upload policies/FAQs] --> CH[Chunk + embed] --> VEC[(kb_chunks<br/>vector + tsvector)]
    end
    subgraph Eval["2-3. Retrieval + AI evaluation"]
        JOB[eval_job] --> Q[[SQS]] --> W[Worker / LangGraph]
        W <--> VEC
        W --> EV[(evaluations, claims,<br/>policy_findings, scores)]
    end
    subgraph Review["4. Human review"]
        EV --> HR[Reviewer corrects scores,<br/>approves/rejects findings,<br/>adds feedback]
        HR --> RVW[(reviews — AI rows<br/>never modified)]
    end
    subgraph Regr["5. Regression testing"]
        DS[(Frozen reference<br/>dataset revision)] --> RR[Run baseline + candidate configs]
        RR --> MET[Accuracy, precision, recall,<br/>score deviation, human agreement,<br/>cost, latency]
        MET --> GATE{Gate thresholds<br/>met?}
        GATE -->|yes| PROMO[Promotion allowed]
        GATE -->|no| BLOCK[409: promotion blocked,<br/>baseline stays in production]
    end
    CONV --> JOB
    RVW -.human labels.-> DS
```

---

## 7. Data model (ER diagram)

Every table below except `organizations` carries `org_id` (some columns omitted for readability).

Citations are stored as a validated `jsonb` array (`chunk_id`, `document_id`, `title`, `quote`) on claims, policy findings and criterion scores, not as a separate table. Each chunk ID is checked against the org-scoped retrieval set before it is saved, and the quote is copied so the evidence stays readable even if the document is later deleted.

```mermaid
erDiagram
    organizations ||--o{ users : has
    organizations ||--|| org_settings : has
    organizations ||--o{ conversations : owns
    organizations ||--o{ kb_documents : owns
    users ||--o{ conversations : "assigned agent"
    conversations ||--o{ messages : contains
    kb_documents ||--o{ kb_chunks : "split into"

    criteria_sets ||--o{ criteria_set_versions : versions
    criteria_set_versions ||--o{ criteria : defines
    prompt_versions }o--|| organizations : ""
    llm_models }o--|| organizations : ""
    model_configs }o--|| llm_models : uses
    model_configs }o--|| prompt_versions : uses
    model_configs }o--|| criteria_set_versions : uses
    org_settings }o--|| model_configs : "production_config_id"

    eval_jobs }o--|| conversations : evaluates
    eval_jobs }o--|| model_configs : with
    eval_jobs ||--o| evaluations : produces
    eval_jobs ||--o{ ai_executions : traces
    evaluations ||--o{ criterion_scores : has
    evaluations ||--o{ claims : has
    evaluations ||--o{ policy_findings : has
    claims }o--o{ kb_chunks : "cites (citations jsonb)"
    policy_findings }o--o{ kb_chunks : "cites (citations jsonb)"
    criterion_scores }o--o{ kb_chunks : "cites (citations jsonb)"

    evaluations ||--o{ reviews : "reviewed by"
    reviews ||--o{ review_criterion_overrides : has
    reviews ||--o{ review_item_decisions : has

    datasets ||--o{ dataset_revisions : "frozen as"
    dataset_revisions ||--o{ dataset_items : contains
    dataset_items }o--|| conversations : references
    regression_runs }o--|| dataset_revisions : uses
    regression_runs }o--|| model_configs : "candidate"
    regression_runs }o--|| model_configs : "baseline"
    regression_runs ||--o{ eval_jobs : runs

    organizations {
        uuid id PK
        string name
    }
    users {
        uuid id PK
        uuid org_id FK "null for super admin"
        string email
        string role
    }
    conversations {
        uuid id PK
        uuid org_id FK
        string channel "phone|email|chat"
        uuid agent_user_id FK
        string source_format
    }
    messages {
        uuid id PK
        int seq
        string speaker_role "customer|agent|system"
        string speaker_name
        timestamp ts
        text text
    }
    kb_chunks {
        uuid id PK
        uuid org_id FK
        vector embedding "1024"
        tsvector tsv
    }
    model_configs {
        uuid id PK
        string config_hash "sha256 of effective settings"
        float temperature
    }
    eval_jobs {
        uuid id PK
        string purpose "production|playground|dataset|consistency"
        string status
        string idempotency_key
        jsonb execution_snapshot "resolved at enqueue, immutable"
        int attempts
        int max_attempts
        timestamp next_attempt_at
        uuid lease_token
        timestamp lease_until
        bool cancel_requested
    }
    evaluations {
        uuid id PK
        uuid job_id UK
        jsonb config_snapshot
        float overall_score
        bool passed
        string compliance_label "compliant|needs_review|violation"
    }
    regression_runs {
        uuid id PK
        string candidate_config_hash
        string baseline_config_hash
        string thresholds_hash
        jsonb metrics
        bool gate_passed
        bool is_simulated
    }
```

**Immutability rules**
- Published `prompt_versions` and `criteria_set_versions` are never updated. An edit creates a new version.
- `model_configs` never change after creation. `config_hash` identifies the exact effective settings.
- `eval_jobs.execution_snapshot` is resolved **before queuing** (model ID, provider, prices, timeout, prompt text + hash, criteria + weights, temperature, fallback policy). The worker uses only the snapshot, and the evaluation copies it, so registry edits never change queued or historical work.
- AI result rows are never updated by human review. Reviews live in their own tables.

---

## 8. Security and tenancy boundaries

```mermaid
flowchart TB
    REQ["HTTP request<br/>JWT in httpOnly cookie, or Bearer for scripts"] --> AUTH[Verify JWT signature + expiry]
    AUTH --> CSRF{"Cookie auth AND write method?"}
    CSRF -->|"yes: X-CSRF-Token = HMAC of the session ID in the JWT, Origin allowed"| CTX
    CSRF -->|"check fails"| F403C[403 csrf_failed]
    CSRF -->|"no (GET or Bearer)"| CTX
    CTX["Build TenantContext<br/>org_id from token<br/>super admin: X-Org-Id, audit-logged"]
    CTX --> PERM{"require(permission)<br/>role in matrix?"}
    PERM -->|no| F403[403 Forbidden]
    PERM -->|yes| REPO[Repository get_owned<br/>WHERE org_id = ctx.org_id]
    REPO -->|row in other org| F404[404 Not Found<br/>no existence leak]
    REPO -->|ok| NEST[Validate every nested ID<br/>in request body via get_owned]
    NEST --> OK[Handler runs]

    JOBMSG[SQS message: job_id only] --> WLOAD[Worker claims job row with lease token]
    WLOAD --> WCTX[org_id taken from persisted job,<br/>never from message body]
    WCTX --> WRET[Retrieval WHERE org_id = job.org_id]
    WCTX --> WSNAP[Model, prompt, criteria from the job's<br/>immutable execution_snapshot]
```

| Threat | Mitigation |
|---|---|
| Cross-organization data access | Org-scoped repositories, nested-ID checks, 404 on mismatch, tests for read, write, retrieval, download and worker. |
| Unauthorized document retrieval | Vector search filtered by `org_id`. S3 keys prefixed by org; presigned URLs only after an ownership check. |
| Prompt injection in transcripts | Transcript delimited as untrusted data; system prompt instructs to ignore embedded instructions; schema-constrained output; citation validation; injection flag shown to reviewers. |
| Hallucinated evidence | Cited chunk and message IDs must exist in the supplied context, otherwise they are dropped and marked `insufficient_evidence`. |
| Broken LLM output | Pydantic validation, one repair retry, then graceful failure. |
| LLM timeouts / throttling | Per-model timeout, exponential backoff with jitter, optional fallback model, job retries with DLQ. |
| Cross-site request forgery | FastAPI owns auth. JWT in an `HttpOnly; Secure; SameSite=Lax` cookie, a session-bound CSRF token (HMAC of the JWT's session ID, returned at login) + `Origin` check on every write. Bearer tokens (scripts/tests) skip CSRF because browsers never send them automatically. |
| Stale worker overwriting results | Lease token required to finalize. Heartbeat renews the lease and SQS visibility. Cancellation re-checked in the final write transaction. |
| Secrets in repo | `.env.example` only; Secrets Manager on AWS; IAM task roles (no static keys); local operator secrets in the git-ignored `.secrets/`. |
| Bypassing the CDN | ALB accepts only CloudFront's prefix list and only requests with the secret origin header; RDS has no public endpoint. |
| Silent model downgrade | Promotion gate bound to the exact candidate hash, the **current production baseline**, the gate dataset revision and current thresholds. Only the latest applicable run counts. Check and pointer update in one locked transaction. Regression runs have fallback disabled. |
