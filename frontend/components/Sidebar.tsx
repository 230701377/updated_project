"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  LayoutDashboard, FileText, CheckSquare, AlertCircle, Calendar,
  History, Users, LogOut, Search, Shield, BarChart3, Gavel,
  Briefcase, Wallet, ShieldCheck, ClipboardList, Truck, Building2, Building, Workflow,
} from "lucide-react";
import { useAuth } from "@/lib/api";
import { cn, roleLabel } from "@/lib/utils";
import { isReviewerRole, REVIEWER_LABELS, ReviewerRole } from "@/lib/reviewer";

type NavItem = {
  href: string;
  label: string;
  icon: typeof LayoutDashboard;
  roles?: string[];
  exact?: boolean;
};

const ALL_ROLES = [
  "admin", "legal", "manager", "finance", "compliance_security",
  "executive", "contract_user",
];

const NAV: NavItem[] = [
  { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard, roles: ALL_ROLES },
  { href: "/contracts", label: "Contracts", icon: FileText, roles: ["admin", "contract_user", "executive"] },
  { href: "/organizations", label: "Organizations", icon: Building, roles: ["admin", "legal", "manager", "executive", "contract_user"] },
  { href: "/tracking", label: "Live Tracking", icon: Truck, roles: ALL_ROLES },
  { href: "/approvals", label: "Approvals", icon: CheckSquare, roles: ["admin", "contract_user", "executive", "legal", "manager", "finance", "compliance_security"] },
  { href: "/workflows", label: "Workflows", icon: Workflow, roles: ["admin", "legal"] },
  { href: "/obligations", label: "Obligations", icon: AlertCircle, roles: ["admin", "contract_user", "executive", "legal", "manager", "finance", "compliance_security"] },
  { href: "/renewals", label: "Renewals", icon: Calendar, roles: ["admin", "contract_user", "executive"] },
  { href: "/qa", label: "AI Q&A", icon: Search, roles: ["admin", "contract_user", "executive"] },
  { href: "/analytics", label: "Reports", icon: BarChart3, roles: ["admin", "executive"] },
  { href: "/playbook", label: "Risk Playbook", icon: Shield, roles: ["admin", "legal", "executive"] },
  { href: "/settings/company", label: "Company Settings", icon: Building2, roles: ALL_ROLES },
  { href: "/audit", label: "Contract History", icon: History, roles: ["admin", "executive", "contract_user", "legal", "compliance_security"] },
  { href: "/admin/users", label: "User Management", icon: Users, roles: ["admin"] },
];

const REVIEWER_ICON = {
  legal: Gavel,
  manager: Briefcase,
  finance: Wallet,
  compliance_security: ShieldCheck,
} as const;

import NotificationCenter from "./NotificationCenter";

export default function Sidebar() {
  const pathname = usePathname();
  const router = useRouter();
  const { user, logout } = useAuth();

  // Department reviewers see exactly their own module plus their queue and
  // history. They never see another department's module or the admin pages.
  const reviewerRole: ReviewerRole | null = isReviewerRole(user?.role ?? "")
    ? (user!.role as ReviewerRole)
    : null;

  const reviewerItems: NavItem[] = reviewerRole
    ? [
        {
          href: `/reviews/${reviewerRole}`,
          label: `${REVIEWER_LABELS[reviewerRole]} Contract Reviewer`,
          icon: REVIEWER_ICON[reviewerRole],
          exact: true,
        },
        {
          href: `/reviews/${reviewerRole}/assigned`,
          label: "My Assigned Reviews",
          icon: ClipboardList,
        },
        {
          href: `/reviews/${reviewerRole}/history`,
          label: "Review History",
          icon: History,
        },
        { href: "/approvals", label: "Approvals & Delegation", icon: CheckSquare },
        { href: "/obligations", label: "Obligations", icon: AlertCircle },
        { href: "/renewals", label: "Renewals", icon: Calendar },
        ...(reviewerRole === "legal" || reviewerRole === "compliance_security"
          ? [{ href: "/audit", label: "Audit & History", icon: History }]
          : []),
      ]
    : [];

  const items = reviewerRole
    ? NAV.filter((item) => item.href === "/dashboard").concat(reviewerItems)
    : NAV.filter((item) => !item.roles || (user && item.roles.includes(user.role)));

  return (
    <aside className="w-64 shrink-0 bg-white border-r border-slate-200 flex flex-col">
      <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
        <Link href="/dashboard" className="flex items-center gap-2">
          <div className="h-9 w-9 rounded-lg bg-brand-600 text-white flex items-center justify-center">
            <Shield className="h-5 w-5" />
          </div>
          <div>
            <div className="font-semibold text-slate-900 leading-tight">CLM</div>
            <div className="text-xs text-slate-500">Contract Platform</div>
          </div>
        </Link>
        <NotificationCenter />
      </div>

      <nav className="flex-1 px-3 py-4 space-y-1 overflow-y-auto">
        {items.map((item) => {
          const Icon = item.icon;
          const active = item.exact
            ? pathname === item.href
            : pathname === item.href || pathname.startsWith(item.href + "/");
          return (
            <Link
              key={item.href}
              href={item.href}
              className={cn(
                "flex items-center gap-3 px-3 py-2 rounded-md text-sm font-medium",
                active ? "bg-brand-50 text-brand-700" : "text-slate-700 hover:bg-slate-100"
              )}
            >
              <Icon className="h-4 w-4" />
              {item.label}
            </Link>
          );
        })}
      </nav>

      <div className="px-3 py-4 border-t border-slate-200">
        <div className="px-3 py-2 mb-2">
          <div className="text-sm font-medium text-slate-900 truncate">{user?.full_name}</div>
          <div className="text-xs text-slate-500 truncate">
            {user ? roleLabel(user.role) : ""}{user?.department ? ` · ${user.department}` : ""}
          </div>
        </div>
        <button
          onClick={() => { logout(); router.push("/login"); }}
          className="flex items-center gap-2 px-3 py-2 rounded-md text-sm text-slate-600 hover:bg-slate-100 w-full"
        >
          <LogOut className="h-4 w-4" />
          Sign out
        </button>
      </div>
    </aside>
  );
}
