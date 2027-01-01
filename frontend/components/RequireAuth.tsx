"use client";

import { useEffect, useState } from "react";
import { useRouter, usePathname } from "next/navigation";
import { useAuth, fetchMe } from "@/lib/api";
import toast from "react-hot-toast";

/**
 * Statuses that mean "this session cannot be used, ever":
 * 401 invalid/expired token, 403 not provisioned or deactivated.
 *
 * The 403 case matters: previously only 401 was handled, so a user whose
 * token the backend rejected stayed signed-in with every page failing and no
 * route back to the login screen.
 */
function isFatalSessionError(status?: number) {
  return status === 401 || status === 403;
}

function sessionErrorMessage(status?: number) {
  if (status === 403) {
    return "Your account is not provisioned or has been deactivated. Contact an administrator.";
  }
  return "Your session expired. Please sign in again.";
}

export default function RequireAuth({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const { accessToken, user, setSession, logout } = useAuth();
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setMounted(true);
  }, []);

  useEffect(() => {
    if (!mounted) return;
    if (pathname === "/login") return;

    const token =
      accessToken ||
      (typeof window !== "undefined" ? localStorage.getItem("access_token") : null);

    if (!token) {
      router.replace("/login");
      return;
    }

    if (!user) {
      fetchMe()
        .then((u) => setSession(u, token, useAuth.getState().refreshToken || ""))
        .catch((err) => {
          const status = err?.response?.status;
          if (isFatalSessionError(status)) {
            // Clear both the app session and any stale Supabase session so the
            // login screen starts clean instead of looping on a dead token.
            import("@/lib/supabase")
              .then(({ supabase }) => {
                if (supabase) {
                  supabase.auth.signOut();
                }
              })
              .catch(() => {});
            logout();
            router.replace("/login");
            toast.error(sessionErrorMessage(status), { duration: 6000 });
          }
        });
    }
  }, [mounted, accessToken, user, pathname, router, setSession, logout]);

  if (!mounted) {
    return (
      <div className="min-h-screen flex items-center justify-center text-slate-500">
        <div className="animate-spin rounded-full h-8 w-8 border-2 border-brand-600 border-t-transparent" />
      </div>
    );
  }

  const hasToken =
    accessToken ||
    (typeof window !== "undefined" ? localStorage.getItem("access_token") : null);

  if (!hasToken && pathname !== "/login") {
    return (
      <div className="min-h-screen flex items-center justify-center text-slate-500">
        <div className="animate-spin rounded-full h-8 w-8 border-2 border-brand-600 border-t-transparent" />
      </div>
    );
  }

  return <>{children}</>;
}