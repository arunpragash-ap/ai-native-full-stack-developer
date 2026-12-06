"""Single source of truth for role permissions (mirrored in docs/roles.md)."""

from app.models.org import Role

SA, OA, QM, RV, AG = Role.SUPER_ADMIN, Role.ORG_ADMIN, Role.QUALITY_MANAGER, Role.REVIEWER, Role.AGENT

PERMISSIONS: dict[str, set[Role]] = {
    "org:manage": {SA},
    "user:manage": {SA, OA},
    "kb:write": {SA, OA, QM},
    "kb:read": {SA, OA, QM, RV},
    "config:write": {SA, OA},
    "config:read": {SA, OA, QM, RV},
    "conversation:write": {SA, OA, QM},
    "conversation:read": {SA, OA, QM, RV},
    "evaluation:run": {SA, OA, QM},
    "evaluation:read": {SA, OA, QM, RV},
    "review:write": {SA, OA, QM, RV},
    "playground:run": {SA, OA, QM, RV},
    "dataset:write": {SA, OA, QM, RV},
    "regression:run": {SA, OA, QM, RV},
    "config:promote": {SA, OA},
    "analytics:read": {SA, OA, QM, RV},
    "self:read": {AG},
}


def has_permission(role: str, permission: str) -> bool:
    if permission not in PERMISSIONS:
        raise KeyError(f"unknown permission {permission}")
    return Role(role) in PERMISSIONS[permission]
