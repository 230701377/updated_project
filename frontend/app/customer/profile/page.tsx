"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  fetchCustomerProfile,
  customerUserFromProfile,
  type CustomerProfile,
} from "@/lib/customer";
import { useAuth } from "@/lib/api";
import { formatDate } from "@/lib/utils";
import { User, Mail, Building, Shield, Calendar, Phone, CheckCircle, XCircle } from "lucide-react";

export default function CustomerProfilePage() {
  const router = useRouter();
  const { user } = useAuth();

  const [profile, setProfile] = useState<CustomerProfile | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      try {
        setLoading(true);
        setError(null);
        const data = await fetchCustomerProfile();
        if (!cancelled) setProfile(data);
      } catch (err: any) {
        if (!cancelled) setError(getErrorMessage(err, "Unable to load profile"));
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    load();
    return () => { cancelled = true; };
  }, []);

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center text-slate-500">
        <div className="animate-spin rounded-full h-8 w-8 border-2 border-brand-600 border-t-transparent" />
      </div>
    );
  }

  if (error && !profile) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <div className="text-center">
          <div className="text-slate-500 mb-2">{error}</div>
          <button onClick={() => router.refresh()} className="btn btn-primary mt-4">
            Retry
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="px-6 py-8 max-w-3xl">
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-slate-900">My Profile</h1>
        <p className="text-slate-500 mt-1">
          Your customer portal account details.
        </p>
      </div>

      <div className="card">
        <div className="card-head">
          <h2 className="card-title">Account</h2>
        </div>
        <div className="card-body">
          <div className="flex items-start gap-4">
            <div className="inline-flex h-14 w-14 items-center justify-center rounded-full bg-brand-100 text-brand-700 shrink-0">
              <User className="h-7 w-7" />
            </div>
            <div className="flex-1 min-w-0">
              <div className="text-lg font-semibold text-slate-900">
                {profile?.full_name ?? user?.full_name ?? "--"}
              </div>
              <div className="text-sm text-slate-500">
                {profile?.email ?? user?.email ?? "--"}
              </div>
            </div>
            <AccountStatusBadge status={profile?.account_status ?? "active"} />
          </div>
        </div>
      </div>

      <div className="grid gap-6 mt-6">
        <div className="card">
          <div className="card-head">
            <h2 className="card-title">Account Details</h2>
          </div>
          <div className="card-body space-y-4 text-sm">
            <InfoRow
              icon={User}
              label="Display Name"
              value={profile?.full_name ?? "--"}
            />
            <InfoRow
              icon={Mail}
              label="Email"
              value={profile?.email ?? "--"}
            />
            <InfoRow
              icon={Shield}
              label="Role"
              value={roleLabel(profile?.role ?? user?.role ?? "")}
            />
            <InfoRow
              icon={Building}
              label="Organization"
              value={profile?.organization?.name ?? "Not assigned"}
            />
            {profile?.organization?.email_domain && (
              <InfoRow
                icon={Mail}
                label="Organization Domain"
                value={profile.organization.email_domain}
              />
            )}
            <InfoRow
              icon={Calendar}
              label="Member Since"
              value={profile?.created_at ? formatDate(profile.created_at) : "--"}
            />
          </div>
        </div>

        <div className="card">
          <div className="card-head">
            <h2 className="card-title">Portal Access</h2>
          </div>
          <div className="card-body text-sm text-slate-600 space-y-2">
            <div className="flex items-center gap-2">
              <CheckCircle className="h-4 w-4 text-green-600 shrink-0" />
              <span>
                You can view and track contracts assigned to your account.
              </span>
            </div>
            <div className="flex items-center gap-2">
              <CheckCircle className="h-4 w-4 text-green-600 shrink-0" />
              <span>
                Each customer account sees only its own assigned contracts.
              </span>
            </div>
            <div className="flex items-center gap-2">
              <XCircle className="h-4 w-4 text-slate-300 shrink-0" />
              <span>
                You cannot view internal review comments or other customers' contracts.
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

function AccountStatusBadge({ status }: { status: string }) {
  const cls =
    status === "active"
      ? "bg-green-100 text-green-800"
      : "bg-amber-100 text-amber-800";

  return (
    <span className={`inline-flex items-center px-2.5 py-1 rounded-full text-xs font-medium ${cls}`}>
      {status === "active" ? "Active" : status}
    </span>
  );
}

function InfoRow({
  icon: Icon,
  label,
  value,
}: {
  icon: React.ComponentType<{ className?: string }>;
  label: string;
  value: string;
}) {
  return (
    <div className="flex items-center gap-3">
      <Icon className="h-4 w-4 text-slate-400 shrink-0" />
      <div>
        <div className="text-slate-500 text-xs">{label}</div>
        <div className="font-medium text-slate-900">{value}</div>
      </div>
    </div>
  );
}

function roleLabel(role: string): string {
  return (
    {
      admin: "Administrator",
      legal: "Legal Reviewer",
      manager: "Contract Manager",
      finance: "Finance Reviewer",
      compliance_security: "Compliance Reviewer",
      contract_user: "Customer",
      executive: "Executive",
    } [role] ?? role
  );
}

function getErrorMessage(err: any, fallback = "An unexpected error occurred"): string {
  if (!err) return fallback;
  if (typeof err === "string") return err;
  const data = err?.response?.data;
  if (data) {
    if (typeof data === "string") return data;
    if (typeof data?.detail === "string") return data.detail;
    if (data?.detail && typeof data.detail === "object") {
      if (typeof data.detail.message === "string") return data.detail.message;
      if (typeof data.detail.error === "string") return data.detail.error;
    }
    if (typeof data?.message === "string") return data.message;
    if (typeof data?.error === "string") return data.error;
  }
  if (typeof err?.message === "string") return err.message;
  try {
    return JSON.stringify(err);
  } catch {
    return fallback;
  }
}
