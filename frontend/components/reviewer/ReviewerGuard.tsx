"use client";

import Link from "next/link";
import { ShieldAlert } from "lucide-react";
import { useAuth } from "@/lib/api";
import { dashboardForRole } from "@/lib/roles";
import { isReviewerRole, REVIEWER_LABELS } from "@/lib/reviewer";

/**
 * Client-side gate for a department reviewer module.
 *
 * The real boundary is FastAPI: every reviewer endpoint derives the department
 * from the authenticated user and returns 403 otherwise. This guard keeps a
 * user from ever landing on another department's dashboard and shows the same
 * denial instead of rendering an empty module.
 */
export default function ReviewerGuard({
  role,
  children,
}: {
  role: string;
  children: React.ReactNode;
}) {
  const { user } = useAuth();

  if (!user) {
    return (
      <div className="flex items-center justify-center py-24 text-sm text-slate-500">
        <div className="mr-2 h-4 w-4 animate-spin rounded-full border-2 border-brand-600 border-t-transparent" />
        Checking your access…
      </div>
    );
  }

  const allowed = isReviewerRole(role) && user.role === role;

  if (!allowed) {
    return (
      <div className="mx-auto max-w-xl px-6 py-20">
        <div className="card border-rose-200 bg-rose-50/60 p-8 text-center">
          <ShieldAlert className="mx-auto h-10 w-10 text-rose-500" />
          <h1 className="mt-3 text-lg font-semibold text-slate-900">Access denied</h1>
          <p className="mt-1 text-sm text-slate-600">
            {isReviewerRole(role)
              ? `The ${REVIEWER_LABELS[role]} Contract Reviewer module is restricted to ${REVIEWER_LABELS[role]} reviewers.`
              : "This reviewer module does not exist."}
          </p>
          <p className="mt-1 text-xs text-slate-500">
            Your account role is <span className="font-medium">{user.role.replace(/_/g, " ")}</span>.
            This attempt was rejected; no other department&apos;s data is visible.
          </p>
          <Link href={dashboardForRole(user.role)} className="btn btn-primary mt-5 inline-flex text-xs">
            Go to my dashboard
          </Link>
        </div>
      </div>
    );
  }

  return <>{children}</>;
}
