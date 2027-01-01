"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import toast from "react-hot-toast";
import { login, useAuth, getErrorMessage, api } from "@/lib/api";
import { getSessionInvalidatedMessage, clearSessionInvalidatedMessage } from "@/lib/api";
import { Shield } from "lucide-react";
import { supabase } from "@/lib/supabase";

export default function CustomerLoginPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [sessionNotice, setSessionNotice] = useState<string | null>(null);
  const router = useRouter();
  const { setSession } = useAuth();

  useEffect(() => {
    const reason = getSessionInvalidatedMessage();
    if (reason) {
      setSessionNotice(reason);
      clearSessionInvalidatedMessage();
    }
  }, []);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);

    try {
      // 1. Primary authentication via Backend API
      try {
        const data = await login(email.trim(), password);
        setSession(data.user, data.access_token, data.refresh_token);

        // 2. Confirm the authenticated user is a customer account.
        if (data.user.role !== "contract_user") {
          toast.error("This portal is only available to customer accounts.");
          router.push("/login");
          return;
        }

        toast.success(`Welcome, ${data.user.full_name || data.user.email}`);
        router.push("/customer/dashboard");
        return;
      } catch (backendErr: any) {
        // If backend returned 401/403 or network issue, try Supabase fallback if available
        if (supabase) {
          try {
            const { data: authData, error: authError } = await supabase.auth.signInWithPassword({
              email: email.trim(),
              password,
            });
            if (!authError && authData?.session) {
              const session = authData.session;
              const res = await api.get("/auth/me", {
                headers: { Authorization: `Bearer ${session.access_token}` },
              });
              const userProfile = res.data;

              if (userProfile.role !== "contract_user") {
                toast.error("This portal is only available to customer accounts.");
                router.push("/login");
                return;
              }

              setSession(userProfile, session.access_token, session.refresh_token);
              toast.success(`Welcome, ${userProfile.full_name || userProfile.email}`);
              router.push("/customer/dashboard");
              return;
            }
          } catch {
            // Supabase fallback failed or unreachable, proceed with backend error
          }
        }
        throw backendErr;
      }
    } catch (err: any) {
      if (err?.response?.status === 500) {
        toast.error(
          "Internal Server Error: Unable to connect to backend service. Please ensure the backend server and database are running."
        );
      } else {
        toast.error(getErrorMessage(err, "Login failed"));
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-gradient-to-br from-slate-50 to-brand-50 px-4 py-8">
      <div className="w-full max-w-md">
        <div className="text-center mb-6">
          <div className="inline-flex h-12 w-12 items-center justify-center rounded-xl bg-brand-600 text-white mb-3">
            <Shield className="h-6 w-6" />
          </div>
          <h1 className="text-2xl font-bold text-slate-900">Customer Portal</h1>
          <p className="text-slate-500 text-sm mt-1">
            Sign in to track your contracts
          </p>
        </div>
        <div className="card p-6">
          {sessionNotice && (
            <div className="mb-4 p-3 rounded-lg bg-amber-50 border border-amber-200 text-amber-900 text-xs">
              <div className="font-semibold mb-0.5">You were signed out</div>
              {sessionNotice}
            </div>
          )}
          <form onSubmit={submit} className="space-y-4">
            <div>
              <label className="label">Email</label>
              <input
                type="email"
                required
                placeholder="name@company.com"
                className="input"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
            <div>
              <label className="label">Password</label>
              <input
                type="password"
                required
                placeholder="••••••••"
                className="input"
                value={password}
                minLength={4}
                onChange={(e) => setPassword(e.target.value)}
              />
            </div>
            <button
              type="submit"
              className="btn btn-primary w-full justify-center"
              disabled={busy}
            >
              {busy ? "Signing in..." : "Sign in"}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
