# Sequence Diagrams

Each diagram shows one key flow step by step, followed by a short explanation of **why** it works this way. See [architecture.md](architecture.md) for the component overview.

> Mermaid note: message text must not contain semicolons (`;`). They split the message. Use commas instead.

---

## 1. Login and an authenticated, tenant-scoped request

One auth owner: **FastAPI**. The browser always calls `/api/*` on the same origin (CloudFront → ALB → FastAPI). Next.js never issues or stores tokens.

```mermaid
sequenceDiagram
    autonumber
    actor U as Browser
    participant CF as CloudFront (HTTPS)
    participant N as Next.js (web)
    participant A as FastAPI (api)
    participant DB as Postgres

    U->>CF: POST /api/auth/login {email, password}
    CF->>A: forward (path /api/*, no caching)
    A->>DB: SELECT user WHERE email
    A->>A: bcrypt.verify(password)
    A-->>U: 200 + Set-Cookie access_token=JWT (HttpOnly, Secure, SameSite=Lax)<br/>+ Set-Cookie csrf_token=random (readable by JS)

    U->>CF: GET /conversations/123 (page)
    CF->>N: forward (default behavior)
    N->>A: server-side GET /api/conversations/123, forwards Cookie header (internal URL)
    A->>A: JWT from cookie → TenantContext(org_id, role)
    A->>A: require("conversation:read")
    A->>DB: SELECT ... WHERE id=123 AND org_id=ctx.org_id
    alt other org or missing
        A-->>N: 404
    else found
        A-->>N: 200 conversation
    end
    N-->>U: rendered page

    U->>CF: POST /api/evaluations, Cookie + header X-CSRF-Token
    CF->>A: forward
    A->>A: CSRF check: header == HMAC(session ID in JWT) AND Origin is allowed
    alt CSRF check fails
        A-->>U: 403 csrf_failed
    else ok
        A->>A: require("evaluation:run"), then handler
        A-->>U: 202
    end
```

**Why:**
- The JWT lives in an **httpOnly** cookie, so page scripts can never read it (XSS cannot steal it).
- Because cookies are sent automatically, every state-changing request (POST/PUT/PATCH/DELETE) needs a **CSRF token** (an HMAC of the session ID, returned at login and bound to that session, plus an `Origin` check). `SameSite=Lax` is a second layer.
- The API also accepts `Authorization: Bearer` for tests and scripts. Bearer requests skip the CSRF check because the browser never sends them automatically.
- The org comes from the signed token, never from the URL or body. A row from another org returns **404, not 403**, so the ID's existence is not leaked. Next.js middleware only redirects signed-out users. The API is the security boundary.

---

## 2. Conversation upload and ingestion

```mermaid
sequenceDiagram
    autonumber
    actor QM as Quality Manager
    participant A as FastAPI
    participant S3 as S3
    participant P as Parser (JSON/CSV/TXT)
    participant DB as Postgres

    QM->>A: POST /api/conversations/import (file, format) + CSRF
    A->>A: require("conversation:write"), size/type check
    A->>S3: PUT org/{org_id}/raw/{uuid}.{ext}
    A->>P: parse(file, format)
    P-->>A: list of NormalizedConversation {channel, agent_email, external_id, messages}
    loop each conversation
        A->>DB: resolve agent_email to a user in the SAME org (else null + warning)
        A->>DB: INSERT conversation + messages (one transaction)
    end
    A-->>QM: 201 {imported, skipped, warnings}
    opt auto_evaluate=true
        A->>A: create eval_jobs (see flow 4)
    end
```

**Why:** all three formats are converted into one normalized shape, so the rest of the system never cares about the input format. The raw file is kept in S3 for audit. Agents are matched only inside the uploader's org, which prevents assigning a conversation to another tenant's user.

---

## 3. Knowledge base upload: chunk and embed (inline in the API)

```mermaid
sequenceDiagram
    autonumber
    actor OA as Org Admin
    participant A as FastAPI
    participant S3 as S3
    participant DB as Postgres
    participant E as Embedder (Titan v2 / Mock)

    OA->>A: POST /api/kb/documents (file, category) + CSRF
    A->>A: require("kb:write"), size limit 5 MB
    A->>S3: PUT org/{org_id}/kb/{doc_id}
    A->>DB: INSERT kb_documents status=processing
    A->>A: extract text (txt/md/pdf), chunk (~500 tokens, 50 overlap, keep headings)
    A->>E: embed(chunks) in batches
    E-->>A: vectors (1024-d)
    A->>DB: INSERT kb_chunks(org_id, embedding, tsv)
    A->>DB: UPDATE kb_documents status=ready
    A-->>OA: 201 document (ready)

    Note over A,DB: Search = vector top-k merged with full-text top-k (RRF),<br/>always WHERE org_id = ctx.org_id AND document status = ready
```

**Why:** KB embedding runs **inline in the API** because demo documents are small (size-limited to 5 MB). This is a deliberate simplification, recorded in [decisions.md](decisions.md). LLM evaluation, which is slow, always runs in the worker. Chunks keep their heading and document ID so citations can point to the exact policy section.

---

## 4. Evaluation job: snapshot, outbox, SQS, leased worker

Ownership rule: **Postgres owns the job state and the retry budget.** SQS is only a wake-up signal. Every message carries only `job_id`.

```mermaid
sequenceDiagram
    autonumber
    actor QM as Quality Manager
    participant A as FastAPI
    participant DB as Postgres
    participant D as Dispatcher (worker)
    participant Q as SQS
    participant W as Consumer (worker)
    participant G as LangGraph
    participant L as LLM (Bedrock/Mock)

    QM->>A: POST /api/evaluations {conversation_id, config_id?} + Idempotency-Key + CSRF
    A->>DB: get_owned(conversation), get_owned(config), default = production config
    A->>A: resolve execution_snapshot (model_id, provider, prices, timeout,<br/>prompt text + hash, criteria + weights, temperature, fallback policy)
    A->>DB: INSERT eval_jobs status=pending, execution_snapshot (immutable)
    alt same Idempotency-Key already used
        A-->>QM: 200 existing job
    else same conversation + config + purpose already pending/queued/running
        A-->>QM: 409 duplicate active job
    else new
        A-->>QM: 202 {job_id}
    end

    loop every 2s
        D->>DB: SELECT pending jobs WHERE next_attempt_at <= now() FOR UPDATE SKIP LOCKED
        D->>Q: SendMessage {job_id}
        D->>DB: UPDATE status=queued WHERE id=job_id AND status=pending
    end

    Q->>W: ReceiveMessage {job_id}
    W->>DB: UPDATE eval_jobs SET status=running, lease_token=new uuid, lease_until=now()+2m<br/>WHERE id=job_id AND (status IN (pending, queued) OR (status=running AND lease_until < now()))<br/>AND cancel_requested=false RETURNING *
    alt 0 rows
        W->>DB: read job status
        alt succeeded, failed or cancelled (terminal)
            W->>Q: DeleteMessage
        else running with a live lease (another worker owns it)
            W->>Q: DeleteMessage (owner holds the job, sweeper covers owner crash)
        end
    else claimed with lease_token T
        par heartbeat every 30s
            W->>DB: UPDATE lease_until=now()+2m WHERE id AND lease_token=T
            W->>Q: ChangeMessageVisibility(+2m)
        and run graph
            W->>G: run(state from execution_snapshot, scoped by job.org_id)
            loop each node
                G->>DB: read cancel_requested
                G->>L: structured call (snapshot model only)
                L-->>G: JSON + usage
                G->>DB: INSERT ai_executions (stage, latency, tokens, cost, model actually used)
            end
            G->>G: validate, then aggregate (deterministic)
        end
        W->>DB: BEGIN, UPDATE eval_jobs SET status=succeeded<br/>WHERE id AND lease_token=T AND cancel_requested=false RETURNING
        alt 1 row
            W->>DB: INSERT evaluation (job_id UNIQUE), scores, claims, findings, citations, COMMIT
        else 0 rows (lease lost or cancelled)
            W->>DB: ROLLBACK, results discarded
        end
        W->>Q: DeleteMessage
    end
```

**Why:**
- **Execution snapshot at enqueue:** the model ID, prices, timeout, prompt, criteria and fallback policy are resolved into the job **before** it is queued. Later edits to the model registry cannot change what a queued or historical job does.
- **Outbox:** the job is committed to Postgres before SQS hears about it, so nothing is lost if the API crashes or SQS is briefly down.
- **No early-delivery race:** the claim accepts `pending` as well as `queued`. If SQS delivers before the dispatcher marks the job `queued`, the worker still claims it, and the dispatcher's later `UPDATE … WHERE status=pending` becomes a no-op.
- **Lease token:** only the worker holding the current token can finalize. A slow worker whose lease expired (and was re-claimed by another) cannot overwrite results. A heartbeat renews the DB lease and the SQS visibility during long runs.
- **Cancellation in the final transaction:** the success update requires `cancel_requested=false`, so a cancel that arrives during the last LLM call still wins.
- **Idempotency key vs rerun:** the key protects against double clicks and HTTP retries. A deliberate rerun (new key, earlier job finished) is allowed, which consistency testing needs.

---

## 5. Failure handling: retry budget, DLQ, lease recovery, cancellation

```mermaid
sequenceDiagram
    autonumber
    participant Q as SQS
    participant W as Worker
    participant L as LLM
    participant DB as Postgres
    participant DLQ as DLQ
    participant SW as Sweeper
    actor U as User

    rect rgb(255,243,224)
    Note over W,L: Transient error (throttling, timeout, 5xx)
    W->>L: call
    L--xW: ThrottlingException
    W->>W: in-call backoff 1s, 2s, 4s with jitter (fallback only if snapshot allows it)
    alt still failing and attempts < max_attempts (3)
        W->>DB: status=pending, next_attempt_at=now()+30s×attempts, last_error WHERE lease_token=T
    else attempts exhausted
        W->>DB: status=failed (terminal), last_error WHERE lease_token=T
    end
    W->>Q: DeleteMessage (DB decides retries, the dispatcher sends a new message when due)
    end

    rect rgb(232,245,233)
    Note over W,L: Permanent error (invalid output after one repair)
    W->>DB: status=failed, error=validation, no retry
    W->>Q: DeleteMessage
    end

    rect rgb(227,242,253)
    Note over SW,DB: Worker crashed mid-job (no heartbeat)
    SW->>DB: every 60s, UPDATE status=pending, lease_token=null WHERE status=running AND lease_until < now() AND attempts < max
    SW->>DB: same rows with attempts >= max become failed (terminal)
    end

    rect rgb(243,229,245)
    Note over Q,DLQ: Poison message (worker crashes before touching the DB)
    Q->>DLQ: after maxReceiveCount=5
    SW->>DLQ: drain DLQ every 60s
    SW->>DB: mark job failed, error=dlq (if not already terminal)
    end

    rect rgb(252,228,236)
    Note over U,DB: Cancellation
    U->>DB: POST /api/jobs/{id}/cancel
    alt pending or queued
        DB-->>U: status=cancelled immediately (claim requires cancel_requested=false)
    else running
        DB-->>U: cancel_requested=true
        W->>DB: next node boundary OR final write sees the flag, status=cancelled, results discarded
    end
    end

    U->>DB: POST /api/jobs/recover, failed jobs reset to pending with attempts=0 (manual, audited)
```

**Why:**
- **One owner for retries:** the DB counts attempts and decides when a job is terminal. Republishing creates a new SQS message with a fresh receive count, so SQS cannot be the budget. The DLQ only catches messages that crash the worker before it can update the DB, and the sweeper turns those into a `failed` job, so no job is left in an unresolved state.
- Transient and permanent errors are handled differently: retrying a model that returned broken JSON twice will not help, retrying a throttled call will.

---

## 6. Human review

```mermaid
sequenceDiagram
    autonumber
    actor R as Reviewer
    participant A as FastAPI
    participant DB as Postgres
    participant SC as Scoring (deterministic)

    R->>A: GET /api/evaluations/{id}
    A-->>R: AI scores, explanations, excerpts, claims, findings, citations
    R->>A: POST /api/evaluations/{id}/reviews + CSRF<br/>{decision, feedback, overrides, item_decisions}
    A->>DB: get_owned(evaluation), every criterion, claim and finding id must belong to it
    A->>SC: recompute human overall score + label with the SAME functions as the AI path
    A->>DB: INSERT reviews, overrides, item_decisions (AI rows untouched)
    A-->>R: 201 {ai_result, human_result, diff}
```

**Why:** the original AI result is never overwritten. Keeping both versions is what makes human-vs-AI disagreement and AI accuracy measurable. Using the same scoring functions means any difference comes only from the human's corrections.

---

## 7. Model comparison playground

```mermaid
sequenceDiagram
    autonumber
    actor R as Reviewer
    participant A as FastAPI
    participant DB as Postgres
    participant W as Worker

    R->>A: POST /api/playground/runs {conversation_id, config_ids (2 or more)} + CSRF
    A->>DB: get_owned for the conversation and every config
    A->>DB: INSERT playground_run + one eval_job per config (purpose=playground, own snapshot)
    A-->>R: 202 {run_id}
    par config A
        W->>W: evaluate with config A
    and config B
        W->>W: evaluate with config B
    end
    R->>A: GET /api/playground/runs/{run_id} (poll)
    A-->>R: side by side: overall score, label, per-criterion scores,<br/>claim verdict diffs, latency, tokens, estimated cost
```

**Why:** playground jobs use `purpose=playground`. They never count in production dashboards or reports, and never collide with the production duplicate guard. Their traces remain viewable on the Executions page by authorized users.

---

## 8. Dataset freeze, regression run and promotion gate (graded scenario)

```mermaid
sequenceDiagram
    autonumber
    actor R as Reviewer
    actor OA as Org Admin
    participant A as FastAPI
    participant DB as Postgres
    participant W as Worker
    participant RS as RegressionService
    participant PS as PromotionService

    R->>A: POST /api/datasets/{id}/freeze
    A->>DB: INSERT dataset_revision (immutable copy of items, expected labels, scores, findings)

    R->>A: POST /api/regression-runs {dataset_revision_id, candidate_config_id}
    A->>DB: baseline = CURRENT production config, store both config hashes,<br/>thresholds snapshot + thresholds_hash
    A->>DB: eval_jobs for every item x both configs (purpose=dataset, fallback disabled in snapshot)
    W->>W: evaluate all items
    W->>RS: all jobs terminal
    RS->>RS: per config: violation recall, flagged recall, accuracy, precision, F1,<br/>score MAE, human agreement, latency, tokens, cost
    RS->>DB: metrics, missed_violations, downgraded_violations,<br/>gate_passed=false, gate_reasons=["violation recall 0.50 < 0.90", ...]

    OA->>A: POST /api/model-configs/{Cheap}/promote + CSRF
    A->>PS: promote(Cheap)
    PS->>DB: BEGIN, SELECT org_settings FOR UPDATE (locks production pointer)
    PS->>DB: latest completed run for (candidate=Cheap, current hash,<br/>gate dataset revision, current thresholds_hash)
    PS->>PS: check: that latest run passed, AND run.baseline_config_id = current production,<br/>AND run.baseline_config_hash = current production hash
    alt any check fails (failed, superseded by newer failed run, stale, baseline changed)
        PS->>DB: ROLLBACK
        A-->>OA: 409 Conflict {reasons, regression_run_id}
        Note over DB: production_config_id unchanged, baseline stays live
    else all checks pass
        PS->>DB: UPDATE org_settings.production_config_id = Cheap, INSERT audit_log, COMMIT
        A-->>OA: 200 promoted
    end
```

**Why:** this is the engineering scenario from the requirements. A cheaper model marks real violations as compliant. The regression run shows this as low **violation recall** and lists every missed violation, and promotion is refused.

The gate is bound to:
- the **exact candidate** (config hash),
- the **current production baseline**, so a pass earned against an older baseline is not reusable,
- the **gate dataset revision**,
- the **current thresholds**.

Only the **latest** applicable run counts, so a newer failed run supersedes an older pass. The check and the pointer update happen in **one transaction** with the settings row locked, so two promotions cannot race. Regression jobs run with **fallback disabled**, so a candidate can only qualify on its own model's answers, and a failed item fails the gate.

---

## 9. Support Agent: own data only

```mermaid
sequenceDiagram
    autonumber
    actor AG as Support Agent
    participant A as FastAPI
    participant DB as Postgres

    AG->>A: GET /api/me/conversations
    A->>DB: WHERE org_id = ctx.org_id AND agent_user_id = ctx.user_id
    A-->>AG: own conversations
    AG->>A: GET /api/me/evaluations/{id}
    A->>DB: evaluation must belong to own conversation AND have a finalized review
    alt not own or not reviewed
        A-->>AG: 404
    else
        A-->>AG: final (human-reviewed) scores + reviewer feedback
    end
    AG->>A: GET /api/kb/search or /api/dashboard
    A-->>AG: 403 Forbidden
```

**Why:** agents get coaching feedback on their own work, but only after a human has reviewed it. Unreviewed AI output is never shown to them, and they cannot see colleagues' conversations or company-wide metrics.
