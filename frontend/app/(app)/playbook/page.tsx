"use client";

import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { Shield, Plus, Save, Info } from "lucide-react";
import { api, getErrorMessage, useAuth } from "@/lib/api";

type Policy = {
  id: string;
  name: string;
  clause_category: string;
  requirement: "required" | "recommended" | "prohibited_terms";
  applies_to_types: string[];
  prohibited_patterns: string[];
  severity: string;
  guidance?: string | null;
  is_active: boolean;
  policy_key?: string | null;
  business_impact?: string | null;
  mitigation_steps?: string[];
  alternative_wordings?: { text: string; disclaimer?: string }[];
  wording_disclaimer?: string | null;
  applies_to_company_roles?: string[];
};

const SEVERITIES = ["low", "medium", "high", "critical"];
const CONTRACT_TYPES = [
  "nda", "msa", "sow", "vendor", "supplier", "customer", "service",
  "license", "lease", "employment", "partnership",
];

/**
 * Enterprise risk playbook editor.
 *
 * The detectors read this table directly, so a policy change takes effect on
 * the next analysis/rescan - no redeploy. Legal/admin can edit; everyone else
 * sees the current policy read-only.
 */
export default function PlaybookPage() {
  const qc = useQueryClient();
  const { user } = useAuth();
  const canEdit = ["admin", "legal"].includes(user?.role ?? "");
  const [showForm, setShowForm] = useState(false);
  const [viewpointRole, setViewpointRole] = useState("supplier");
  const [draft, setDraft] = useState({
    name: "",
    clause_category: "limitation_of_liability",
    requirement: "prohibited_terms",
    applies_to_types: "",
    prohibited_patterns: "",
    severity: "high",
    guidance: "",
  });

  const { data, isLoading } = useQuery({
    queryKey: ["playbook"],
    queryFn: async () => (await api.get("/governance/playbook")).data,
  });

  const updatePolicy = useMutation({
    mutationFn: async ({ id, patch }: { id: string; patch: any }) =>
      (await api.patch(`/governance/playbook/${id}`, patch)).data,
    onSuccess: () => {
      toast.success("Policy updated");
      qc.invalidateQueries({ queryKey: ["playbook"] });
    },
    onError: (e: any) => toast.error(getErrorMessage(e, "Could not update policy")),
  });

  const createPolicy = useMutation({
    mutationFn: async () =>
      (
        await api.post("/governance/playbook", {
          name: draft.name,
          clause_category: draft.clause_category,
          requirement: draft.requirement,
          applies_to_types: draft.applies_to_types
            .split(",")
            .map((t) => t.trim())
            .filter(Boolean),
          prohibited_patterns: draft.prohibited_patterns
            .split("\n")
            .map((p) => p.trim())
            .filter(Boolean),
          severity: draft.severity,
          guidance: draft.guidance || null,
        })
      ).data,
    onSuccess: () => {
      toast.success("Policy created");
      setShowForm(false);
      setDraft({ ...draft, name: "", guidance: "", prohibited_patterns: "" });
      qc.invalidateQueries({ queryKey: ["playbook"] });
    },
    onError: (e: any) => toast.error(getErrorMessage(e, "Could not create policy")),
  });

  const policies: Policy[] = data?.policies ?? [];
  const requirements: Record<string, Record<string, string>> = data?.requirements_by_type ?? {};

  return (
    <div className="p-8 max-w-screen-xl mx-auto space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 flex items-center gap-2">
            <Shield className="h-6 w-6 text-brand-600" /> Enterprise Risk Playbook
          </h1>
          <p className="text-sm text-slate-500 mt-1">
            Organisation-specific acceptable terms. Every analysis and rescan checks contracts
            against these policies; changes apply to the next analysis, no redeploy.
          </p>
        </div>
        {canEdit && (
          <button className="btn btn-primary text-xs flex items-center gap-1" onClick={() => setShowForm((v) => !v)}>
            <Plus className="h-3.5 w-3.5" /> {showForm ? "Close" : "New policy"}
          </button>
        )}
      </div>

      {showForm && canEdit && (
        <div className="card p-4 space-y-3">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <label className="text-xs font-semibold text-slate-700">
              Policy name
              <input
                className="input text-xs mt-1 w-full"
                value={draft.name}
                onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                placeholder="No liability cap above 24 months of fees"
              />
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Clause category
              <input
                className="input text-xs mt-1 w-full"
                value={draft.clause_category}
                onChange={(e) => setDraft({ ...draft, clause_category: e.target.value })}
              />
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Requirement
              <select
                className="input text-xs mt-1 w-full"
                value={draft.requirement}
                onChange={(e) => setDraft({ ...draft, requirement: e.target.value })}
              >
                <option value="prohibited_terms">prohibited_terms — no clause may match</option>
                <option value="required">required — the clause must exist</option>
                <option value="recommended">recommended — the clause should exist</option>
              </select>
            </label>
            <label className="text-xs font-semibold text-slate-700">
              Severity when breached
              <select
                className="input text-xs mt-1 w-full"
                value={draft.severity}
                onChange={(e) => setDraft({ ...draft, severity: e.target.value })}
              >
                {SEVERITIES.map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
            </label>
            <label className="text-xs font-semibold text-slate-700 md:col-span-2">
              Applies to contract types (comma separated, empty = all)
              <input
                className="input text-xs mt-1 w-full"
                value={draft.applies_to_types}
                onChange={(e) => setDraft({ ...draft, applies_to_types: e.target.value })}
                placeholder="msa, vendor, service"
              />
            </label>
            <label className="text-xs font-semibold text-slate-700 md:col-span-2">
              Prohibited patterns (one regex per line, used for prohibited_terms)
              <textarea
                rows={3}
                className="input text-xs mt-1 w-full font-mono"
                value={draft.prohibited_patterns}
                onChange={(e) => setDraft({ ...draft, prohibited_patterns: e.target.value })}
                placeholder={"\\bunlimited liability\\b"}
              />
            </label>
            <label className="text-xs font-semibold text-slate-700 md:col-span-2">
              Guidance shown to reviewers
              <textarea
                rows={2}
                className="input text-xs mt-1 w-full"
                value={draft.guidance}
                onChange={(e) => setDraft({ ...draft, guidance: e.target.value })}
              />
            </label>
          </div>
          <button
            className="btn btn-primary text-xs flex items-center gap-1"
            disabled={createPolicy.isPending || draft.name.trim().length < 3}
            onClick={() => createPolicy.mutate()}
          >
            <Save className="h-3.5 w-3.5" /> Create policy
          </button>
        </div>
      )}

      <div className="card p-4 flex flex-wrap items-center gap-3">
        <span className="text-sm font-bold text-slate-900">From the viewpoint of</span>
        <select
          className="input text-xs w-44"
          value={viewpointRole}
          onChange={(e) => setViewpointRole(e.target.value)}
        >
          {["supplier", "service_provider", "customer", "purchaser"].map((r) => (
            <option key={r} value={r}>{r.replace(/_/g, " ")}</option>
          ))}
        </select>
        <span className="text-xs text-slate-500">
          Policy findings can change severity from this side of the deal. Company roles never grant or deny access.
        </span>
      </div>

      <div className="card p-4">
        <div className="text-sm font-bold text-slate-900 mb-2">Required clauses by contract type</div>
        <div className="flex flex-wrap gap-2 text-[11px]">
          {Object.entries(requirements).map(([type, reqs]) => (
            <span key={type} className="badge bg-slate-100 text-slate-700 border-slate-200">
              {type}: {Object.entries(reqs).map(([c, lvl]) => `${c} (${lvl})`).join(", ") || "—"}
            </span>
          ))}
        </div>
      </div>

      {isLoading && <div className="text-sm text-slate-500">Loading playbook…</div>}

      <div className="space-y-3">
        {policies.map((p) => (
          <div key={p.id} className={`card p-4 ${p.is_active ? "" : "opacity-60"}`}>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold text-slate-900">{p.name}</span>
                  <span className="badge bg-slate-100 text-slate-700 border-slate-200">{p.clause_category}</span>
                  <span className={`badge border ${
                    p.requirement === "required"
                      ? "bg-blue-50 text-blue-700 border-blue-200"
                      : p.requirement === "recommended"
                      ? "bg-slate-50 text-slate-600 border-slate-200"
                      : "bg-rose-50 text-rose-700 border-rose-200"
                  }`}>
                    {p.requirement}
                  </span>
                  {!p.is_active && <span className="badge bg-slate-200 text-slate-600">inactive</span>}
                </div>
                {p.guidance && <p className="text-xs text-slate-600 mt-1">{p.guidance}</p>}
                <div className="text-[11px] text-slate-500 mt-1 flex flex-wrap gap-3">
                  {p.policy_key && <span>Key: {p.policy_key}</span>}
                  <span>Types: {p.applies_to_types.length ? p.applies_to_types.join(", ") : "all"}</span>
                  {p.prohibited_patterns.length > 0 && (
                    <span>Patterns: {p.prohibited_patterns.length}</span>
                  )}
                  {p.applies_to_company_roles && p.applies_to_company_roles.length > 0 && (
                    <span>
                      Company roles: {p.applies_to_company_roles.join(", ")}
                      {p.applies_to_company_roles.includes(viewpointRole) ? " · applies to this viewpoint" : " · not active for this viewpoint"}
                    </span>
                  )}
                </div>
                {(p.business_impact || (p.mitigation_steps && p.mitigation_steps.length > 0) || (p.alternative_wordings && p.alternative_wordings.length > 0)) && (
                  <div className="mt-2 rounded border border-amber-200 bg-amber-50/60 p-2 space-y-1">
                    {p.business_impact && (
                      <p className="text-[11px] text-slate-800"><span className="font-semibold">Business impact:</span> {p.business_impact}</p>
                    )}
                    {p.mitigation_steps && p.mitigation_steps.length > 0 && (
                      <ol className="list-decimal ml-4 text-[11px] text-slate-800 space-y-0.5">
                        {p.mitigation_steps.map((step, i) => <li key={i}>{step}</li>)}
                      </ol>
                    )}
                    {p.alternative_wordings && p.alternative_wordings.map((w, i) => (
                      <div key={i} className="text-[11px] text-slate-700">
                        <span className="font-semibold text-amber-800">
                          Alternative wording · {w.disclaimer || p.wording_disclaimer || "Draft, for legal review"}:
                        </span>{" "}
                        <span className="italic">“{w.text}”</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              <div className="flex items-center gap-2 shrink-0">
                <select
                  className="input text-xs w-28"
                  value={p.severity}
                  disabled={!canEdit || updatePolicy.isPending}
                  onChange={(e) => updatePolicy.mutate({ id: p.id, patch: { severity: e.target.value } })}
                >
                  {SEVERITIES.map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
                <button
                  className="btn btn-secondary text-xs"
                  disabled={!canEdit || updatePolicy.isPending}
                  onClick={() => updatePolicy.mutate({ id: p.id, patch: { is_active: !p.is_active } })}
                >
                  {p.is_active ? "Deactivate" : "Activate"}
                </button>
              </div>
            </div>
          </div>
        ))}
      </div>

      <div className="text-xs text-slate-500 flex items-start gap-2">
        <Info className="h-4 w-4 shrink-0" />
        Policies marked <strong>prohibited_terms</strong> are evaluated against every clause of the
        matching category; <strong>required</strong> policies feed the missing-clause check. Both
        appear in the contract risk panel and beside the approval controls.
      </div>
    </div>
  );
}
