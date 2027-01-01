"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { Building2, Save, Info } from "lucide-react";
import { api, getErrorMessage, useAuth } from "@/lib/api";
import SyntheticBadge from "@/components/SyntheticBadge";

const COMPANY_ROLES = ["supplier", "service_provider", "customer", "purchaser"];

type CompanyProfile = {
  id: string;
  name: string;
  industry?: string | null;
  default_role: string;
  settings: {
    max_payment_days: number;
    liability_cap_months: number;
    liability_cap_multiplier: number;
    allow_fraud_carveout: boolean;
  };
  is_synthetic: boolean;
  setting_limits: {
    max_payment_days: [number, number];
    liability_cap_months: [number, number];
    liability_cap_multiplier: [number, number];
  };
};

function roleLabel(role: string) {
  return role.replace(/_/g, " ");
}

/**
 * Company profile and deterministic policy settings.
 * Company roles are data attributes only; they do not grant or deny access.
 */
export default function CompanySettingsPage() {
  const qc = useQueryClient();
  const { user } = useAuth();
  const canEdit = ["admin", "legal"].includes(user?.role ?? "");

  const { data, isLoading } = useQuery({
    queryKey: ["company-profile"],
    queryFn: async () => (await api.get("/company/profile")).data as CompanyProfile,
  });

  const [profile, setProfile] = useState({
    name: "",
    industry: "",
    default_role: "supplier",
  });
  const [settings, setSettings] = useState({
    max_payment_days: 45,
    liability_cap_months: 12,
    liability_cap_multiplier: 1,
    allow_fraud_carveout: true,
  });

  useEffect(() => {
    if (!data) return;
    setProfile({
      name: data.name ?? "",
      industry: data.industry ?? "",
      default_role: data.default_role ?? "supplier",
    });
    setSettings({ ...data.settings });
  }, [data]);

  const saveProfile = useMutation({
    mutationFn: async () =>
      (await api.patch("/company/profile", profile)).data,
    onSuccess: () => {
      toast.success("Company profile saved");
      qc.invalidateQueries({ queryKey: ["company-profile"] });
    },
    onError: (e: any) => toast.error(getErrorMessage(e, "Could not save profile")),
  });

  const saveSettings = useMutation({
    mutationFn: async () =>
      (await api.patch("/company/policy-settings", settings)).data,
    onSuccess: () => {
      toast.success("Policy settings saved");
      qc.invalidateQueries({ queryKey: ["company-profile"] });
    },
    onError: (e: any) => toast.error(getErrorMessage(e, "Could not save settings")),
  });

  if (isLoading || !data) {
    return <div className="p-8 text-slate-500">Loading company settings…</div>;
  }

  return (
    <div className="p-8 max-w-3xl mx-auto space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900 flex flex-wrap items-center gap-2">
          <Building2 className="h-6 w-6 text-brand-600" /> Company Settings
          {data.is_synthetic && <SyntheticBadge />}
        </h1>
        <p className="text-sm text-slate-500 mt-1">
          Your company profile and the deterministic policy limits used in risk analysis.
        </p>
      </div>

      {!canEdit && (
        <div className="card p-3 text-xs text-slate-600 bg-slate-50">
          Read-only view. Only Admin and Legal can edit the company profile and policy settings.
        </div>
      )}

      <div className="card p-5 space-y-4">
        <h2 className="text-sm font-bold text-slate-900">Company profile</h2>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <label className="text-xs font-semibold text-slate-700">
            Company name
            <input
              className="input text-sm mt-1 w-full"
              value={profile.name}
              disabled={!canEdit}
              onChange={(e) => setProfile({ ...profile, name: e.target.value })}
            />
          </label>
          <label className="text-xs font-semibold text-slate-700">
            Industry
            <input
              className="input text-sm mt-1 w-full"
              value={profile.industry}
              disabled={!canEdit}
              onChange={(e) => setProfile({ ...profile, industry: e.target.value })}
            />
          </label>
          <label className="text-xs font-semibold text-slate-700">
            Default company role
            <select
              className="input text-sm mt-1 w-full"
              value={profile.default_role}
              disabled={!canEdit}
              onChange={(e) => setProfile({ ...profile, default_role: e.target.value })}
            >
              {COMPANY_ROLES.map((role) => (
                <option key={role} value={role}>{roleLabel(role)}</option>
              ))}
            </select>
            <span className="block text-[11px] font-normal text-slate-500 mt-1">
              This sets the side of the deal for new contracts. It does not change login or route access.
            </span>
          </label>
        </div>
        {canEdit && (
          <button
            className="btn btn-primary text-xs flex items-center gap-1"
            disabled={saveProfile.isPending || profile.name.trim().length < 2}
            onClick={() => saveProfile.mutate()}
          >
            <Save className="h-3.5 w-3.5" /> Save profile
          </button>
        )}
      </div>

      <div className="card p-5 space-y-4">
        <h2 className="text-sm font-bold text-slate-900">Policy settings</h2>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <label className="text-xs font-semibold text-slate-700">
            Maximum payment days ({data.setting_limits.max_payment_days[0]}–{data.setting_limits.max_payment_days[1]})
            <input
              type="number"
              className="input text-sm mt-1 w-full"
              value={settings.max_payment_days}
              disabled={!canEdit}
              onChange={(e) => setSettings({ ...settings, max_payment_days: Number(e.target.value) })}
            />
          </label>
          <label className="text-xs font-semibold text-slate-700">
            Liability cap months ({data.setting_limits.liability_cap_months[0]}–{data.setting_limits.liability_cap_months[1]})
            <input
              type="number"
              className="input text-sm mt-1 w-full"
              value={settings.liability_cap_months}
              disabled={!canEdit}
              onChange={(e) => setSettings({ ...settings, liability_cap_months: Number(e.target.value) })}
            />
          </label>
          <label className="text-xs font-semibold text-slate-700">
            Liability cap multiplier ({data.setting_limits.liability_cap_multiplier[0]}–{data.setting_limits.liability_cap_multiplier[1]})
            <input
              type="number"
              step="0.1"
              className="input text-sm mt-1 w-full"
              value={settings.liability_cap_multiplier}
              disabled={!canEdit}
              onChange={(e) => setSettings({ ...settings, liability_cap_multiplier: Number(e.target.value) })}
            />
          </label>
          <label className="text-xs font-semibold text-slate-700 flex items-center gap-2 md:mt-6">
            <input
              type="checkbox"
              checked={settings.allow_fraud_carveout}
              disabled={!canEdit}
              onChange={(e) => setSettings({ ...settings, allow_fraud_carveout: e.target.checked })}
            />
            Allow fraud and wilful misconduct carve-out
          </label>
        </div>
        {canEdit && (
          <button
            className="btn btn-primary text-xs flex items-center gap-1"
            disabled={saveSettings.isPending}
            onClick={() => saveSettings.mutate()}
          >
            <Save className="h-3.5 w-3.5" /> Save settings
          </button>
        )}
        <p className="text-[11px] text-slate-500 flex items-start gap-1.5">
          <Info className="h-3.5 w-3.5 shrink-0 mt-0.5" />
          These rules are deterministic. They apply to the next analysis or rescan. Saved
          findings are not rewritten silently; rescan the contract to use the new settings.
        </p>
      </div>
    </div>
  );
}
