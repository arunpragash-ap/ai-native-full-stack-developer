"""AWS smoke test through CloudFront. Exits non-zero on the first failed check.

    uv run --project backend python infra/scripts/aws_ops.py password   # once, after seeding
    uv run --project backend python infra/scripts/smoke_test.py

Checks: HTTPS pages are served and never cached, the load balancer cannot be reached around CloudFront,
login and CSRF rules hold, an evaluation runs on Amazon Bedrock (Nova Micro) through SQS and the worker,
the promotion gate refuses the failing candidate with 409 and leaves production unchanged, presigned S3
links work and reject tampering, and another organization's document is not found.
"""

import sys
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from aws_ops import SECRETS, outputs, session  # noqa: E402

PASSED: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    if not ok:
        print(f"FAIL {name} {detail}")
        print(f"{len(PASSED)} checks passed before the failure")
        sys.exit(1)
    PASSED.append(name)
    print(f"ok   {name}{' - ' + detail if detail else ''}")


def login(base: str, email: str, password: str) -> httpx.Client:
    c = httpx.Client(base_url=base, timeout=30, headers={"Origin": base})
    r = c.post("/api/auth/login", json={"email": email, "password": password})
    check(f"login {email}", r.status_code == 200, f"HTTP {r.status_code}")
    c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return c


def main() -> None:
    out = outputs(session())
    base = out["Url"]
    pw_file = SECRETS / "aws-demo-password"
    if not pw_file.exists():
        sys.exit(f"{pw_file} missing: run `aws_ops.py password` first")
    password = pw_file.read_text().strip()
    print(f"smoke test against {base}")

    # 1. Edge: HTTPS, no caching of pages or API, origin not reachable directly.
    r = httpx.get(f"{base}/login", timeout=30)
    check("login page over HTTPS", r.status_code == 200 and r.url.scheme == "https", f"HTTP {r.status_code}")
    check("pages are not cached", "no-store" in r.headers.get("cache-control", "")
          and "Hit" not in r.headers.get("x-cache", ""), f"{r.headers.get('cache-control')}, {r.headers.get('x-cache')}")
    r = httpx.get(f"http://{urlsplit(base).netloc}/login", timeout=30)
    check("HTTP redirects to HTTPS", r.status_code in (301, 302, 307, 308)
          and r.headers.get("location", "").startswith("https://"), f"HTTP {r.status_code}")
    r = httpx.get(f"{base}/api/health", timeout=30)
    check("API health through CloudFront", r.status_code == 200, f"HTTP {r.status_code}")
    try:
        direct = httpx.get(f"http://{out['AlbDns']}/api/health", timeout=8).status_code
    except httpx.HTTPError as exc:
        direct = type(exc).__name__
    check("load balancer refuses direct access", direct != 200, f"direct request: {direct}")

    # 2. Login and CSRF.
    r = httpx.post(f"{base}/api/auth/login", json={"email": "admin@acme.example", "password": password},
                   headers={"Origin": "https://evil.example"}, timeout=30)
    check("login from another origin refused", r.status_code == 403, f"HTTP {r.status_code}")
    r = httpx.post(f"{base}/api/auth/login", json={"email": "admin@acme.example", "password": "wrong"},
                   headers={"Origin": base}, timeout=30)
    check("wrong password refused", r.status_code == 401, f"HTTP {r.status_code}")
    c = login(base, "admin@acme.example", password)
    cookie = next((ck for ck in c.cookies.jar if ck.name == "access_token"), None)
    check("session cookie is Secure and HttpOnly", cookie is not None and cookie.secure
          and cookie.has_nonstandard_attr("HttpOnly"))

    conv = c.get("/api/conversations", params={"q": "scn-refund_window_violation"}).json()["items"][0]
    cfgs = c.get("/api/model-configs").json()
    nova = [x for x in cfgs["items"] if x.get("model", {}).get("key") == "bedrock-nova-micro"]
    check("Nova Micro config present", bool(nova))
    body = {"conversation_id": conv["id"], "config_id": nova[-1]["id"]}
    r = c.post("/api/evaluations", json=body, headers={"X-CSRF-Token": ""})
    check("write without CSRF token refused", r.status_code == 403, f"HTTP {r.status_code}")

    # 3. A real evaluation: API -> outbox -> SQS -> worker -> Bedrock -> Postgres.
    r = c.post("/api/evaluations", json=body)
    check("evaluation accepted with CSRF token", r.status_code in (200, 202), f"HTTP {r.status_code}")
    job_id, t0, job = r.json()["id"], time.time(), {}
    while time.time() - t0 < 240:
        job = c.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("succeeded", "failed", "cancelled"):
            break
        time.sleep(3)
    check("evaluation job succeeded on Bedrock", job.get("status") == "succeeded",
          f"{job.get('status')} in {time.time() - t0:.0f}s {job.get('last_error') or ''}")
    ev = c.get(f"/api/evaluations/{job['evaluation_id']}").json()
    trace = c.get(f"/api/executions/{job_id}").json()
    providers = {s["provider"] for s in trace["stages"]}
    check("pipeline stages ran on Bedrock", providers == {"bedrock"},
          f"{len(trace['stages'])} stage calls, model {trace['snapshot']['model']['model_id']}")
    cited = sum(len(x.get("citations", [])) for x in ev["claims"] + ev["findings"] + ev["criterion_scores"])
    check("evaluation cites knowledge-base evidence", cited > 0,
          f"label {ev['compliance_label']}, score {ev['overall_score']}, {cited} citations, "
          f"${ev['cost_usd']:.5f}")

    # 4. Promotion gate.
    prod_before = cfgs["production_config_id"]
    runs = c.get("/api/regression-runs").json()["items"]
    blocked = next((x for x in runs if x.get("gate_passed") is False), None)
    check("a blocked regression run exists", blocked is not None)
    r = c.post(f"/api/model-configs/{blocked['candidate_config_id']}/promote")
    check("promoting the failing candidate returns 409", r.status_code == 409, f"HTTP {r.status_code}")
    check("production config unchanged", c.get("/api/model-configs").json()["production_config_id"] == prod_before)

    # 5. Presigned S3 downloads.
    docs = c.get("/api/kb/documents").json()["items"]
    url = None
    for d in docs:
        r = c.get(f"/api/kb/documents/{d['id']}/download")
        if r.status_code == 200:
            url, doc_id = r.json()["url"], d["id"]
            break
    check("presigned download link issued", url is not None)
    check("presigned link is HTTPS on the regional endpoint", url.startswith("https://")
          and ".s3.ap-south-1.amazonaws.com/" in url)
    r = httpx.get(url, timeout=30)
    check("presigned link downloads the file", r.status_code == 200 and len(r.content) > 0, f"HTTP {r.status_code}")
    parts = urlsplit(url)
    q = dict(parse_qsl(parts.query))
    sig = q["X-Amz-Signature"]
    bad_sig = urlunsplit(parts._replace(query=urlencode({**q, "X-Amz-Signature": sig[:-1] + ("0" if sig[-1] != "0" else "1")})))
    other_key = urlunsplit(parts._replace(path=parts.path.rsplit("/", 1)[0] + "/other.txt"))
    no_token = urlunsplit(parts._replace(query=urlencode({k: v for k, v in q.items() if k != "X-Amz-Security-Token"})))
    plain_http = urlunsplit(parts._replace(scheme="http"))
    for name, u in [("altered signature", bad_sig), ("different object key", other_key),
                    ("missing session token", no_token), ("plain HTTP", plain_http)]:
        code = httpx.get(u, timeout=30).status_code
        check(f"presigned link with {name} refused", code in (400, 403), f"HTTP {code}")

    # 6. Tenant isolation through the deployed stack.
    b = login(base, "admin@bolt.example", password)
    r = b.get(f"/api/kb/documents/{doc_id}/download")
    check("another organization's document is not found", r.status_code == 404, f"HTTP {r.status_code}")
    for client in (c, b):
        client.post("/api/auth/logout")

    print(f"\nall {len(PASSED)} checks passed")


if __name__ == "__main__":
    main()
