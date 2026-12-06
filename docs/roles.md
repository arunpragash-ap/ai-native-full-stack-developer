# Roles and Permissions

Permissions are enforced **at the API** by `require(permission)` (`backend/app/core/permissions.py`). The web UI hides what a role cannot use, but that is for convenience only.

## Roles

| Role | Scope | Purpose |
|---|---|---|
| **Super Admin** | Platform-wide | Manages organizations. Can act inside any org by sending `X-Org-Id`; each such action is written to `audit_log`. |
| **Org Admin** | One org | Owns the org's configuration: users, knowledge base, criteria, prompts, models, thresholds, promotion. |
| **Quality Manager** | One org | Runs QA operations: imports conversations, triggers evaluations, reviews, datasets, regression. |
| **Reviewer** | One org | Reviews AI evaluations, uses the playground, builds reference datasets, runs regression tests. |
| **Support Agent** | Own conversations only | Sees their own conversations and **human-reviewed** feedback. Nothing else. |

## Permission matrix

| Permission key | Capability | Super Admin | Org Admin | Quality Mgr | Reviewer | Agent |
|---|---|:-:|:-:|:-:|:-:|:-:|
| `org:manage` | Create/list organizations | ✔ | | | | |
| `user:manage` | Create/disable users in org | ✔ | ✔ | | | |
| `kb:write` | Upload/delete KB documents | ✔ | ✔ | ✔ | | |
| `kb:read` | Search KB, download documents | ✔ | ✔ | ✔ | ✔ | |
| `config:write` | Criteria, prompts, model registry, model configs, gate thresholds | ✔ | ✔ | | | |
| `config:read` | View criteria, prompts, models, configs | ✔ | ✔ | ✔ | ✔ | |
| `conversation:write` | Import conversations | ✔ | ✔ | ✔ | | |
| `conversation:read` | View all org conversations | ✔ | ✔ | ✔ | ✔ | |
| `evaluation:run` | Trigger, batch, cancel, retry, recover jobs | ✔ | ✔ | ✔ | | |
| `evaluation:read` | View evaluations and execution traces | ✔ | ✔ | ✔ | ✔ | |
| `review:write` | Override scores, approve/reject findings, feedback | ✔ | ✔ | ✔ | ✔ | |
| `playground:run` | Compare configurations | ✔ | ✔ | ✔ | ✔ | |
| `dataset:write` | Create/edit/freeze reference datasets | ✔ | ✔ | ✔ | ✔ | |
| `regression:run` | Run regression tests | ✔ | ✔ | ✔ | ✔ | |
| `config:promote` | Promote a config to production (gate-checked) | ✔ | ✔ | | | |
| `analytics:read` | Dashboard and reports | ✔ | ✔ | ✔ | ✔ | |
| `self:read` | Own conversations + finalized reviewed evaluations | | | | | ✔ |

## Data isolation rules (all roles)

1. `org_id` comes from the signed JWT. Only Super Admin may switch org, via `X-Org-Id`, and it is audit-logged.
2. Every tenant-owned row is loaded through `get_owned(Model, id, ctx)`, which returns **404** if the row belongs to another org.
3. Every ID inside a request body (conversation, config, criterion, claim, finding, dataset item) is checked the same way.
4. Background jobs take `org_id` from the persisted job row, never from the queue message.
5. Vector/keyword retrieval always filters by `org_id`.
6. S3 keys are prefixed `org/{org_id}/`; downloads are presigned only after an ownership check.
7. Support Agent queries add `agent_user_id = ctx.user_id`, and only evaluations with a finalized review are visible.

## Tests that prove it
- `test_permissions.py`: every permission × every role, parametrized (allowed → 2xx, denied → 403).
- `test_isolation.py`: org A user reading, updating or referencing org B objects gets 404/422; KB search never returns org B chunks; presigned download refused; a worker job for org A cannot read org B data; agent cannot see a colleague's conversation.
