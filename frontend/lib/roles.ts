/**
 * Client-side role helpers.
 *
 * This mirrors backend/app/core/rbac.py so the UI can hide actions the user
 * cannot take. It is a UX affordance ONLY -- every one of these rules is
 * enforced again on the server, which is the actual security boundary.
 */
export type Role =
  | "admin"
  | "legal"
  | "manager"
  | "finance"
  | "compliance_security"
  | "contract_user"
  | "executive";

/** The six roles an Admin may assign from the User & Roles module. */
export const ASSIGNABLE_ROLES: Role[] = [
  "admin",
  "legal",
  "manager",
  "finance",
  "compliance_security",
  "contract_user",
];

/** Roles that hold a stage in the sequential approval chain. */
export const APPROVER_ROLES: Role[] = [
  "legal",
  "manager",
  "finance",
  "compliance_security",
];

export type Capability =
  | "contract:view_all"
  | "contract:view_own"
  | "contract:create"
  | "contract:submit"
  | "contract:archive"
  | "contract:delete"
  | "user:manage"
  | "analysis:view";

const ALL: Capability[] = [
  "contract:view_all",
  "contract:view_own",
  "contract:create",
  "contract:submit",
  "contract:archive",
  "contract:delete",
  "user:manage",
  "analysis:view",
];

const REVIEWER: Capability[] = ["contract:view_all", "analysis:view"];

export const ROLE_CAPABILITIES: Record<string, Capability[]> = {
  admin: ALL,
  legal: REVIEWER,
  manager: REVIEWER,
  finance: REVIEWER,
  compliance_security: REVIEWER,
  executive: REVIEWER,
  contract_user: [
    "contract:view_own",
    "contract:create",
    "contract:submit",
    "analysis:view",
  ],
};

export function hasCapability(
  role: string | undefined | null,
  capability: Capability
): boolean {
  if (!role) return false;
  return (ROLE_CAPABILITIES[role] ?? []).includes(capability);
}

/**
 * Mirrors can_decide_step in backend/app/core/rbac.py.
 */
export function canDecideStep(
  role: string | undefined | null,
  requiredRole: string
): boolean {
  if (!role) return false;
  if (role === "admin") return true;
  return role === requiredRole;
}

/**
 * Destination after a successful login.
 *
 * Customer accounts land in the customer portal; employee accounts land in
 * their existing modules. This is only a client-side convenience — the server
 * continues to enforce all access rules.
 */
export function dashboardForRole(
  role: string | undefined | null
): string {
  switch (role) {
    case "admin":
      return "/admin/users";
    case "legal":
    case "manager":
    case "finance":
    case "compliance_security":
      return `/reviews/${role}`;
    case "contract_user":
      return "/customer/dashboard";
    default:
      return "/contracts";
  }
}
