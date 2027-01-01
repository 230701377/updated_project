from enum import Enum
from typing import Dict

from app.models.models import Approval


class Role(str, Enum):
    # Canonical role values. These must stay in sync with User.role in the DB,
    # the Role type in frontend/lib/types.ts, and the seeded users in main.py.
    CONTRACT_USER = "contract_user"
    LEGAL = "legal"
    FINANCE = "finance"
    MANAGER = "manager"
    COMPLIANCE_SECURITY = "compliance_security"
    EXECUTIVE = "executive"
    ADMIN = "admin"


ALL_ROLES = [r.value for r in Role]

# The closed set of roles an Admin may assign from the User & Roles module.
# EXECUTIVE is retained for existing data but is not offered for new accounts,
# so the assignable set matches the six roles in the specification.
ASSIGNABLE_ROLES = frozenset({
    Role.ADMIN.value,
    Role.LEGAL.value,
    Role.MANAGER.value,
    Role.FINANCE.value,
    Role.COMPLIANCE_SECURITY.value,
    Role.CONTRACT_USER.value,
})


ROLE_SCOPES = {
    Role.CONTRACT_USER: ["contract:create", "contract:read:own", "contract:update:own",
                         "approval:read:own", "obligation:read:own"],
    Role.LEGAL: ["contract:read:all", "contract:review", "clause:write",
                 "risk:write", "approval:act:legal", "approval:read:all",
                 "obligation:read:all", "audit:read"],
    Role.FINANCE: ["contract:read:all", "approval:act:finance",
                   "approval:read:all", "obligation:read:all", "audit:read"],
    Role.MANAGER: ["contract:read:all", "approval:act:manager",
                   "approval:read:all", "obligation:read:all"],
    Role.COMPLIANCE_SECURITY: ["contract:read:all", "approval:act:compliance_security",
                               "approval:read:all", "obligation:read:all",
                               "audit:read", "clause:validate"],
    Role.EXECUTIVE: ["contract:read:all", "approval:read:all", "obligation:read:all",
                     "audit:read", "analytics:read"],
    Role.ADMIN: ["*"],
}


def has_scope(role: Role, scope: str) -> bool:
    scopes = ROLE_SCOPES.get(role, [])
    if "*" in scopes:
        return True
    if scope in scopes:
        return True
    for s in scopes:
        if s.endswith(":*") and scope.startswith(s[:-1]):
            return True
    return False


# Roles that hold repository-wide read authority over every contract.
READER_ROLES = frozenset({
    Role.LEGAL.value,
    Role.FINANCE.value,
    Role.MANAGER.value,
    Role.COMPLIANCE_SECURITY.value,
    Role.EXECUTIVE.value,
})

ADMIN_ROLE = Role.ADMIN.value


def can_view_contract(user, contract) -> bool:
    """Single source of truth for contract read access.

    Admins and reviewer roles see the whole book; a requester (contract_user)
    sees only contracts they own. Previously duplicated in contracts.py and
    ai.py, where both copies omitted the executive role entirely.
    """
    role = getattr(user, "role", None)
    if role == ADMIN_ROLE:
        return True
    if role == Role.CONTRACT_USER.value:
        user_id = getattr(user, "id", None)
        if getattr(contract, "owner_id", None) == user_id:
            return True
        # A contract provisioned by an Admin is also visible through the
        # explicit assignment column. Both identifiers are server-side values
        # resolved from the authenticated session, never client input.
        return getattr(contract, "assigned_user_id", None) == user_id
    return role in READER_ROLES


def can_view_role_review(user, role: str) -> bool:
    """Whether `user` may read a role-specific review packet or AI report.

    Admin may monitor every department. Reviewers may read only the report
    that matches their assigned role. Direct URL/API access to another
    department's findings must be rejected even if the caller can view the
    underlying contract.
    """
    user_role = getattr(user, "role", None)
    if user_role == ADMIN_ROLE:
        return True
    return bool(user_role) and user_role == role


def can_decide_step(user, required_role: str) -> bool:
    """Whether `user` may record a decision on a step requiring `required_role`.

    Admins may decide any step. Everyone else may decide only steps whose
    required_role matches their own role exactly, which is what makes the
    multi-level chain meaningful: a legal reviewer cannot approve the manager
    or finance step that follows theirs.
    """
    role = getattr(user, "role", None)
    if role == ADMIN_ROLE:
        return True
    return bool(role) and role == required_role


# Roles that may read every department's AI review report / packet.
# Reviewers themselves are deliberately excluded: a legal user must not be
# able to open the finance report by calling the API directly.
CROSS_ROLE_REPORT_READERS = frozenset({
    Role.ADMIN.value,
    Role.EXECUTIVE.value,
})

REVIEW_REPORT_ROLES = frozenset({
    Role.LEGAL.value,
    Role.MANAGER.value,
    Role.FINANCE.value,
    Role.COMPLIANCE_SECURITY.value,
})


def can_view_role_report(user, reviewer_role: str) -> bool:
    """Whether `user` may read the AI review report / packet for `reviewer_role`.

    Admin and executive may monitor every department. Each reviewer may read
    only the report that matches their assigned role. Contract requesters
    never receive another department's findings.
    """
    role = getattr(user, "role", None)
    if not role or reviewer_role not in REVIEW_REPORT_ROLES:
        return False
    if role in CROSS_ROLE_REPORT_READERS:
        return True
    return role == reviewer_role


def visible_approvals_query(query, user):
    """Restrict an Approval query to what this user is allowed to act on."""
    role = getattr(user, "role", None)
    if role == ADMIN_ROLE:
        return query
    return query.filter(Approval.required_role == role)


# ---------------------------------------------------------------------------
# Capability matrix
# ---------------------------------------------------------------------------
# The six supported roles, in the order they appear in the spec. Admin is the
# only role that may manage users; only ADMIN and CONTRACT_USER may create
# contracts; every reviewer may read but none may upload, submit, archive or
# delete. Approval authority is handled separately by can_decide_step().
CAPABILITIES = frozenset({
    "contract:view_all",
    "contract:view_own",
    "contract:create",
    "contract:update",
    "contract:submit",
    "contract:archive",
    "contract:delete",
    "contract:duplicate_cleanup",
    "user:manage",
    "analysis:view",
    "obligation:view",
    "obligation:view_own",
    "audit:view",
    "analytics:view",
})

ROLE_CAPABILITIES: Dict[str, frozenset] = {
    Role.ADMIN.value: CAPABILITIES,
    Role.LEGAL.value: frozenset({
        "contract:view_all", "contract:update", "analysis:view",
        "obligation:view", "audit:view", "analytics:view",
    }),
    Role.FINANCE.value: frozenset({
        "contract:view_all", "analysis:view", "obligation:view",
        "audit:view", "analytics:view",
    }),
    Role.MANAGER.value: frozenset({
        "contract:view_all", "analysis:view", "obligation:view",
        "audit:view", "analytics:view",
    }),
    Role.COMPLIANCE_SECURITY.value: frozenset({
        "contract:view_all", "analysis:view", "obligation:view",
        "audit:view", "analytics:view",
    }),
    Role.EXECUTIVE.value: frozenset({
        "contract:view_all", "analysis:view", "obligation:view",
        "audit:view", "analytics:view",
    }),
    Role.CONTRACT_USER.value: frozenset({
        "contract:view_own", "contract:create", "contract:submit",
        "contract:update", "analysis:view", "obligation:view_own",
    }),
}


def has_capability(user, capability: str) -> bool:
    """Whether this user holds a capability under the role matrix."""
    role = getattr(user, "role", None)
    return capability in ROLE_CAPABILITIES.get(role, frozenset())


def can_create_contract(user) -> bool:
    return has_capability(user, "contract:create")


def can_manage_users(user) -> bool:
    return has_capability(user, "user:manage")


# Roles that may own a contract. Reviewers read the whole book but do not
# personally own contracts, so they are not valid owners.
CONTRACT_OWNER_ROLES = frozenset({
    Role.ADMIN.value,
    Role.CONTRACT_USER.value,
})


def can_own_contracts(role: str) -> bool:
    return role in CONTRACT_OWNER_ROLES
