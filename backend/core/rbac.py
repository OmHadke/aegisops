from enum import Enum


class Role(str, Enum):
    OPS_REPORTER = "ops_reporter"
    PRODUCT_MANAGER = "product_manager"
    ENGINEER = "engineer"
    COMPLIANCE_OFFICER = "compliance_officer"
    ADMIN = "admin"


ROLE_PERMISSIONS: dict[Role, set[str]] = {
    Role.OPS_REPORTER: {
        "case:create",
        "case:view",
        "case:message",
        "case:validate_delivery",
        "knowledge:view",
    },
    Role.PRODUCT_MANAGER: {
        "case:create",
        "case:view",
        "case:message",
        "case:validate_delivery",
        "prd:view",
        "prd:approve",
        "conflict:resolve",
        "ticket:create",
        "ticket:update",
        "followup:trigger",
        "knowledge:view",
        "knowledge:feedback",
    },
    Role.ENGINEER: {
        "case:create",
        "case:view",
        "case:message",
        "sandbox:read_logs",
        "sandbox:query_db",
        "sandbox:read_code",
        "sandbox:run_tests",
        "sandbox:propose_pr",
        "pr:view",
        "pr:approve_merge",
        "ticket:create",
        "ticket:update",
        "followup:trigger",
        "knowledge:view",
        "knowledge:feedback",
        "audit:view",
    },
    Role.COMPLIANCE_OFFICER: {
        "case:view",
        "case:message",
        "sandbox:read_logs",
        "compliance:override",
        "conflict:resolve",
        "knowledge:view",
        "knowledge:feedback",
        "audit:view",
    },
    Role.ADMIN: {"*"},
}

# Scoped permissions for the autonomous agent identity:
# The agent may read sandbox diagnostics and propose PR branches,
# but CANNOT merge PRs, mutate production DB, or override compliance policies.
AGENT_ALLOWED_TOOLS: set[str] = {
    "search_knowledge_base",
    "check_duplicate_cases",
    "inspect_sandbox_logs",
    "query_sandbox_db",
    "call_sandbox_api",
    "read_sandbox_code",
    "search_sandbox_code",
    "run_sandbox_tests",
    "propose_code_fix_and_pr",
    "update_classification",
    "upsert_prd",
    "create_ticket",
    "update_ticket_status",
    "schedule_followup",
    "request_human_approval",
    "escalate_case",
    "record_learning",
}


class RBACError(PermissionError):
    def __init__(self, role: str, permission: str):
        self.role = role
        self.permission = permission
        super().__init__(f"Role '{role}' is not authorized for permission '{permission}'.")


def parse_role(role_str: str | None) -> Role:
    if not role_str:
        return Role.OPS_REPORTER
    try:
        return Role(role_str.lower())
    except ValueError as exc:
        raise RBACError(role_str, "valid_role") from exc


def has_permission(role_str: str, permission: str) -> bool:
    role = parse_role(role_str)
    perms = ROLE_PERMISSIONS.get(role, set())
    return "*" in perms or permission in perms


def require_permission(role_str: str, permission: str) -> Role:
    role = parse_role(role_str)
    if not has_permission(role.value, permission):
        raise RBACError(role.value, permission)
    return role
