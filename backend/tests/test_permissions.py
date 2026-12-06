"""Role matrix enforced at the API (docs/roles.md), plus cookie + CSRF behaviour."""

import pytest

from app.core.permissions import PERMISSIONS
from app.models.org import Role

USERS = {Role.ORG_ADMIN: "admin@acme.example", Role.QUALITY_MANAGER: "qm@acme.example",
         Role.REVIEWER: "reviewer@acme.example", Role.AGENT: "agent@acme.example"}

# (method, path builder, permission, json body)
ENDPOINTS = [
    ("GET", lambda o: "/api/conversations", "conversation:read", None),
    ("GET", lambda o: "/api/kb/documents", "kb:read", None),
    ("GET", lambda o: "/api/kb/search?q=refund", "kb:read", None),
    ("GET", lambda o: "/api/model-configs", "config:read", None),
    ("GET", lambda o: "/api/prompts", "config:read", None),
    ("GET", lambda o: "/api/evaluations", "evaluation:read", None),
    ("GET", lambda o: "/api/executions", "evaluation:read", None),
    ("GET", lambda o: "/api/me/conversations", "self:read", None),
    ("POST", lambda o: "/api/datasets", "dataset:write", {"name": "d"}),
    ("POST", lambda o: "/api/jobs/recover", "evaluation:run", None),
    ("POST", lambda o: "/api/prompts", "config:write", {"name": "p", "templates": {}}),
    ("POST", lambda o: f"/api/model-configs/{o['configs']['lenient'].id}/promote", "config:promote", None),
    ("PUT", lambda o: "/api/settings/gate", "config:write", {}),
]


@pytest.mark.parametrize("role", list(USERS))
@pytest.mark.parametrize("method,path,perm,body", ENDPOINTS, ids=[e[0] + " " + e[1]({"configs": {
    "lenient": type("x", (), {"id": "ID"})}}) for e in ENDPOINTS])
def test_role_matrix(orgs, client, auth, role, method, path, perm, body):
    r = client.request(method, path(orgs["a"]), headers=auth(USERS[role]), json=body)
    allowed = role in PERMISSIONS[perm]
    if allowed:
        assert r.status_code != 403, (role, perm, r.text)
    else:
        assert r.status_code == 403, (role, perm, r.status_code)


def test_unauthenticated_is_401(client):
    assert client.get("/api/conversations").status_code == 401


def test_permission_matrix_matches_docs():
    assert PERMISSIONS["config:promote"] == {Role.SUPER_ADMIN, Role.ORG_ADMIN}
    assert PERMISSIONS["self:read"] == {Role.AGENT}
    assert all(Role.AGENT not in roles for p, roles in PERMISSIONS.items() if p != "self:read")


def test_cookie_write_requires_session_bound_csrf(orgs, client):
    r = client.post("/api/auth/login", json={"email": "qm@acme.example", "password": "Passw0rd!"})
    csrf = r.json()["csrf_token"]
    assert "access_token" in r.cookies
    # Cookie-authenticated read works without CSRF
    assert client.get("/api/conversations").status_code == 200
    # Write without CSRF header -> 403
    r = client.post("/api/datasets", json={"name": "x"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
    # CSRF from a different session -> 403
    other = client.post("/api/auth/login", json={"email": "reviewer@acme.example", "password": "Passw0rd!"})
    other_csrf = other.json()["csrf_token"]
    assert other_csrf != csrf
    # (client now holds the reviewer cookie; the qm token's csrf no longer matches)
    r = client.post("/api/datasets", json={"name": "x"}, headers={"X-CSRF-Token": csrf})
    assert r.status_code == 403
    # Correct token for the current session + allowed origin -> ok
    r = client.post("/api/datasets", json={"name": "x"},
                    headers={"X-CSRF-Token": other_csrf, "Origin": "http://localhost:3000"})
    assert r.status_code == 201
    # Wrong origin -> 403
    r = client.post("/api/datasets", json={"name": "x"},
                    headers={"X-CSRF-Token": other_csrf, "Origin": "https://evil.example"})
    assert r.status_code == 403


def test_invalid_login(orgs, client):
    r = client.post("/api/auth/login", json={"email": "admin@acme.example", "password": "wrong"})
    assert r.status_code == 401


@pytest.mark.parametrize("path", ["/api/auth/login", "/api/auth/logout"])
def test_auth_routes_reject_foreign_origin(orgs, client, path):
    body = {"email": "qm@acme.example", "password": "Passw0rd!"}
    r = client.post(path, json=body, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
    assert "access_token" not in r.cookies
    r = client.post(path, json=body, headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    r = client.post(path, json=body, headers={"Origin": "http://localhost:3000", "Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 200


def test_login_without_origin_still_works_for_scripts(orgs, client):
    r = client.post("/api/auth/login", json={"email": "qm@acme.example", "password": "Passw0rd!"})
    assert r.status_code == 200
