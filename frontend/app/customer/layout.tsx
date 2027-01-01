"use client";

import { useEffect, useState } from "react";
import { useRouter, usePathname } from "next/navigation";
import { useAuth, fetchMe } from "@/lib/api";
import CustomerSidebar from "@/components/CustomerSidebar";
import toast from "react-hot-toast";
import { accessTokenExists } from "@/lib/auth";

export default function CustomerLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const router = useRouter();
  const pathname = usePathname();
  const { accessToken, user, setSession, logout } = useAuth();
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setMounted(true);
  }, []);

  useEffect(() => {
    if (!mounted) return;

    // Keep the customer portal on its own route tree.
    if (!pathname.startsWith("/customer")) {
      router.replace("/customer/login");
      return;
    }

    const token = accessToken ?? accessTokenExists();

    if (!token) {
      if (pathname !== "/customer/login") {
        router.replace("/customer/login");
      }
      return;
    }

    if (!user) {
      fetchMe()
        .then((u) =>
          setSession(u, token, useAuth.getState().refreshToken ?? "")
        )
        .catch((err) => {
          const status = err?.response?.status;
          if (status === 401 || status === 403) {
            import("@/lib/supabase")
              .then(({ supabase }) => {
                if (supabase) {
                  supabase.auth.signOut();
                }
              })
              .catch(() => {});
            logout();
            if (pathname !== "/customer/login") {
              router.replace("/customer/login");
            }
            toast.error(
              status === 403
                ? "Your customer account is not provisioned or has been deactivated."
                : "Your customer session expired. Please sign in again.",
              { duration: 6000 }
            );
          }
        });
      return;
    }

    // Ensure only customer accounts can enter the customer portal.
    if (user.role !== "contract_user") {
      // Send non-customer accounts back to their own dashboard.
      import("@/lib/roles").then(({ dashboardForRole }) => {
        router.replace(dashboardForRole(user.role));
      });
      return;
    }
  }, [mounted, accessToken, user, pathname, router, setSession, logout]);

  if (!mounted) {
    return (
      <div className="min-h-screen flex items-center justify-center text-slate-500">
        <div className="animate-spin rounded-full h-8 w-8 border-2 border-brand-600 border-t-transparent" />
      </div>
    );
  }

  const token = accessToken ?? accessTokenExists();
  if (!token && pathname !== "/customer/login") {
    return (
      <div className="min-h-screen flex items-center justify-center text-slate-500">
        <div className="animate-spin rounded-full h-8 w-8 border-2 border-brand-600 border-t-transparent" />
      </div>
    );
  }

  return (
    <div className="min-h-screen flex bg-slate-50">
      <CustomerSidebar />
      <main className="flex-1 min-w-0 overflow-x-hidden">{children}</main>
    </div>
  );
}
