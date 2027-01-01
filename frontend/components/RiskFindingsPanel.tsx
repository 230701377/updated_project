"use client";

import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import {
  AlertTriangle, ArrowUp, Check, FileWarning, GitMerge, ShieldAlert, X, Loader2,
} from "lucide-react";
import { api, getErrorMessage, useAuth } from "@/lib/api";
import { severityColor } from "@/lib/utils";

type ComplianceReport = {
  status: string;
  contract_type?: string | null;
  counts?: { open: number; blocking: number; by_severity: Record<string, number> };
  findings: any[];
  missing_clauses: any[];
  conflicts: any[];
  playbook_violations: any[];
  version_id?: string | null;
};

/**
 * Risk-at-decision-point panel.
 *
 * Shows the findings the reviewer must see where they decide: severity, the
 * verbatim excerpt, the page it came from, the mitigation and - separately -
 * how confident the detector is. Missing clauses, cross-clause conflicts and
 * playbook breaches are shown alongside single-clause risks because they are
 * the same kind of decision input.
 *
 * Each finding shows three separate blocks:
 * 1. Model prediction (or a clear note that the finding is a rule/policy match).
 * 2. Company policy violation with the matched clause evidence and location.
 * 3. Suggested mitigation: business impact, steps and draft wording, marked
 *    "Draft, for legal review".
 *
 * Reviewers can accept, dismiss or escalate a finding here. That writes only
 * the finding's review fields; contract text is never changed.
 */
export default function RiskFindingsPanel({
  contractId,
  compact = false,
  onlyBlocking = false,
  limit,
  processingStatus,
}: {
  contractId: string;
  compact?: boolean;
  onlyBlocking?: boolean;
  limit?: number;
  processingStatus?: string | null;
}) {
  const qc = useQueryClient();
  const { user } = useAuth();
  const [overrideFor, setOverrideFor] = useState<string | null>(null);
  const [overrideReason, setOverrideReason] = useState("");
  const { data, isLoading, isError } = useQuery<ComplianceReport>({
    queryKey: ["compliance", contractId],
    queryFn: async () => (await api.get(`/governance/contracts/${contractId}/compliance`)).data,
    enabled: Boolean(contractId),
    // While the background pipeline is still running, the findings table is
    // empty; poll so the panel fills in as soon as analysis finishes instead
    // of looking broken until a manual refresh.
    refetchInterval: () =>
      processingStatus === "PROCESSING" || processingStatus === "QUEUED"
        ? 2000
        : false,
  });

  const gateOverride = useMutation({
    mutationFn: async ({ id, reason }: { id: string; reason: string }) =>
      (await api.post(`/governance/risks/${id}/override`, { reason })).data,
    onSuccess: () => {
      toast.success("Gate override recorded");
      setOverrideFor(null);
      setOverrideReason("");
      qc.invalidateQueries({ queryKey: ["compliance", contractId] });
    },
    onError: (e: any) => toast.error(getErrorMessage(e, "Could not record override")),
  });

  const review = useMutation({
    mutationFn: async ({ id, status }: { id: string; status: string }) =>
      (await api.post(`/governance/risks/${id}/review`, { review_status: status })).data,
    onSuccess: () => {
      toast.success("Review recorded");
      qc.invalidateQueries({ queryKey: ["compliance", contractId] });
      qc.invalidateQueries({ queryKey: ["risks"] });
    },
    onError: (e: any) => toast.error(getErrorMessage(e, "Could not record review")),
  });

  if (isLoading) {
    return (
      <div className="text-xs text-slate-500 flex items-center gap-2 py-2">
        <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading risk findings…
      </div>
    );
  }
  if (isError || !data) {
    return <div className="text-xs text-rose-600 py-2">Risk findings could not be loaded.</div>;
  }

  const openFindings = (data.findings || []).filter((f) => f.review_status === "open");
  const visible = (onlyBlocking
    ? openFindings.filter((f) => ["critical", "high"].includes(f.severity))
    : openFindings
  ).slice(0, limit ?? (compact ? 4 : 50));

  const blocking = data.counts?.blocking ?? 0;
  const missing = data.missing_clauses || [];
  const conflicts = data.conflicts || [];
  const violations = data.playbook_violations || [];

  const empty =
    visible.length === 0 && missing.length === 0 && conflicts.length === 0 && violations.length === 0;

  return (
    <div className="space-y-3">
      {!compact && (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className={`badge ${blocking > 0 ? "bg-rose-50 text-rose-700 border-rose-200" : "bg-emerald-50 text-emerald-700 border-emerald-200"}`}>
            <ShieldAlert className="h-3.5 w-3.5 mr-1" />
            {blocking > 0 ? `${blocking} blocking finding${blocking === 1 ? "" : "s"}` : "No blocking findings"}
          </span>
          <span className="badge bg-slate-100 text-slate-700 border-slate-200">
            {openFindings.length} open
          </span>
          <span className="badge bg-slate-100 text-slate-700 border-slate-200">
            {missing.length} missing clause{missing.length === 1 ? "" : "s"}
          </span>
          <span className="badge bg-slate-100 text-slate-700 border-slate-200">
            {conflicts.length} conflict{conflicts.length === 1 ? "" : "s"}
          </span>
          <span className="badge bg-slate-100 text-slate-700 border-slate-200">
            {violations.length} playbook breach{violations.length === 1 ? "" : "es"}
          </span>
        </div>
      )}

      {empty && (
        <div className="text-xs text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-lg p-3">
          No open risks, missing clauses, conflicts or playbook breaches for this contract.
        </div>
      )}

      {visible.map((f) => {
        const source = f.source ?? (String(f.finding_type || "").startsWith("playbook:") ? "policy_violation" : "rule_match");
        const sourceLabel = source === "model_prediction" ? "Model prediction" : source === "policy_violation" ? "Policy violation" : "Rule match";
        const evidence = f.clause_evidence ?? { text: f.source_excerpt, page: f.source_page };
        const steps: string[] = Array.isArray(f.mitigation_steps) ? f.mitigation_steps : [];
        const wordings: { text: string; disclaimer?: string }[] = Array.isArray(f.alternative_wordings) && f.alternative_wordings.length > 0
          ? f.alternative_wordings
          : (f.alternative_wording ? [{ text: f.alternative_wording, disclaimer: f.wording_disclaimer }] : []);
        return (
        <div key={f.id} className="border border-slate-200 rounded-lg p-3 bg-white">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="flex items-center gap-2 min-w-0 max-w-full">
              <AlertTriangle className={`h-4 w-4 shrink-0 ${f.severity === "critical" ? "text-rose-600" : f.severity === "high" ? "text-orange-500" : "text-amber-500"}`} />
              <span className="text-sm font-semibold text-slate-900 truncate">{f.title}</span>
              <span className={`badge ${severityColor(f.severity)}`}>{f.severity}</span>
              <span className="badge bg-slate-100 text-slate-600 border-slate-200 text-[10px]">{sourceLabel}</span>
            </div>
            <div className="flex items-center gap-1 shrink-0">
              <button
                className="btn btn-secondary text-[11px] px-2 py-1 flex items-center gap-1"
                disabled={review.isPending}
                onClick={() => review.mutate({ id: f.id, status: "accepted" })}
                title="Accept this finding"
              >
                <Check className="h-3 w-3" /> Accept
              </button>
              <button
                className="btn btn-secondary text-[11px] px-2 py-1 flex items-center gap-1"
                disabled={review.isPending}
                onClick={() => review.mutate({ id: f.id, status: "dismissed" })}
                title="Dismiss as a false positive"
              >
                <X className="h-3 w-3" /> Dismiss
              </button>
              <button
                className="btn btn-secondary text-[11px] px-2 py-1 flex items-center gap-1"
                disabled={review.isPending}
                onClick={() => review.mutate({ id: f.id, status: "escalated" })}
                title="Escalate to Legal"
              >
                <ArrowUp className="h-3 w-3" /> Escalate
              </button>
              {user?.role === "admin" && f.severity === "critical" && f.review_status === "open" && !f.gate_override && (
                <button
                  className="btn btn-secondary text-[11px] px-2 py-1 flex items-center gap-1"
                  disabled={gateOverride.isPending}
                  onClick={() => {
                    setOverrideFor(overrideFor === f.id ? null : f.id);
                    setOverrideReason("");
                  }}
                  title="Admin override: allow the final approval to pass with this open critical finding"
                >
                  <ShieldAlert className="h-3 w-3" /> Override gate
                </button>
              )}
            </div>
          </div>

          {f.gate_override && (
            <div className="mt-2 text-[11px] text-violet-800 bg-violet-50 border border-violet-200 rounded px-2 py-1">
              Gate override recorded by admin: “{f.gate_override.reason}”
            </div>
          )}

          {overrideFor === f.id && (
            <div className="mt-2 rounded border border-violet-200 bg-violet-50/50 p-2 space-y-1.5">
              <div className="text-[11px] font-semibold text-violet-900">
                Admin override for the final approval risk gate. The finding stays open.
              </div>
              <textarea
                rows={2}
                className="input text-xs w-full p-2 resize-none"
                placeholder="Reason for the override (required)..."
                value={overrideReason}
                onChange={(e) => setOverrideReason(e.target.value)}
              />
              <div className="flex items-center gap-2">
                <button
                  className="btn btn-primary text-[11px] px-2 py-1"
                  disabled={gateOverride.isPending || !overrideReason.trim()}
                  onClick={() => gateOverride.mutate({ id: f.id, reason: overrideReason.trim() })}
                >
                  Record override
                </button>
                <button
                  className="btn btn-secondary text-[11px] px-2 py-1"
                  disabled={gateOverride.isPending}
                  onClick={() => setOverrideFor(null)}
                >
                  Cancel
                </button>
              </div>
            </div>
          )}

          {!compact && f.description && <p className="text-xs text-slate-600 mt-1.5">{f.description}</p>}

          <div className="mt-2 grid grid-cols-1 gap-2">
            <div className="rounded border border-slate-200 bg-slate-50 p-2">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">1 · Model prediction</div>
              {f.model_prediction ? (
                <div className="text-xs text-slate-800 mt-0.5">
                  Label: <span className="font-medium">{f.model_prediction.label}</span> · Confidence{" "}
                  {Math.round((f.model_prediction.confidence ?? 0) * 100)}%
                  <span className="text-slate-400"> (not a severity)</span>
                </div>
              ) : (
                <div className="text-xs text-slate-700 mt-0.5">
                  {sourceLabel} — no model prediction. {f.model_prediction_reason ?? ""}
                </div>
              )}
            </div>

            <div className="rounded border border-slate-200 bg-slate-50 p-2">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">2 · Company policy violation</div>
              {f.policy ? (
                <div className="text-xs text-slate-800 mt-0.5">
                  {f.policy_violation ? "Violates" : "Related"} policy{" "}
                  {f.policy.key ? `${f.policy.key}: ` : ""}{f.policy.name}
                </div>
              ) : (
                <div className="text-xs text-slate-600 mt-0.5">No playbook policy matched this finding.</div>
              )}
              {evidence?.text && (
                <blockquote className="mt-1 border-l-2 border-slate-300 pl-2 text-xs italic text-slate-600 line-clamp-4">
                  “{evidence.text}”
                </blockquote>
              )}
              {(evidence?.page != null || evidence?.heading || f.source_page != null) && (
                <div className="text-[11px] text-slate-500 mt-1">
                  {evidence?.page != null ? `Page ${evidence.page}` : `Page ${f.source_page}`}
                  {evidence?.heading ? ` · ${evidence.heading}` : ""}
                </div>
              )}
            </div>

            <div className="rounded border border-amber-200 bg-amber-50/60 p-2">
              <div className="flex flex-wrap items-center gap-2">
                <div className="text-[10px] font-semibold uppercase tracking-wide text-amber-800">3 · Suggested mitigation</div>
                {f.mitigation_is_generic && (
                  <span className="badge bg-slate-100 text-slate-600 border-slate-200 text-[10px]">
                    General review
                  </span>
                )}
              </div>
              <div className="text-[11px] text-slate-500 mt-0.5">From the viewpoint of: {f.viewpoint ?? "neutral"}</div>
              {f.mitigation_is_generic && (
                <p className="text-[11px] text-slate-500 mt-0.5">
                  No specific company policy matched this finding. These are general review steps.
                </p>
              )}
              {f.business_impact && (
                <p className="text-xs text-slate-800 mt-1"><span className="font-semibold">Business impact:</span> {f.business_impact}</p>
              )}
              {steps.length > 0 && (
                <ol className="list-decimal ml-4 mt-1 space-y-0.5 text-xs text-slate-800">
                  {steps.map((step, i) => <li key={i}>{step}</li>)}
                </ol>
              )}
              {wordings.length > 0 && (
                <div className="mt-1.5 space-y-1.5">
                  {wordings.map((w, i) => (
                    <div key={i} className="rounded bg-white border border-amber-200 p-1.5">
                      <div className="text-[10px] font-semibold text-amber-800">
                        Alternative wording · {w.disclaimer || f.wording_disclaimer || "Draft, for legal review"}
                      </div>
                      <p className="text-xs italic text-slate-700 mt-0.5">“{w.text}”</p>
                    </div>
                  ))}
                </div>
              )}
              {!f.business_impact && steps.length === 0 && wordings.length === 0 && (
                <p className="text-xs text-slate-700 mt-1">{f.mitigation || f.recommendation || "No mitigation guidance for this finding."}</p>
              )}
            </div>
          </div>
        </div>
        );
      })}

      {!compact && conflicts.length > 0 && (
        <div className="border border-rose-200 bg-rose-50/50 rounded-lg p-3">
          <div className="text-xs font-semibold text-rose-800 flex items-center gap-1.5 mb-2">
            <GitMerge className="h-3.5 w-3.5" /> Cross-clause conflicts
          </div>
          <ul className="space-y-2">
            {conflicts.map((c, i) => (
              <li key={i} className="text-xs text-rose-900">
                <span className="font-semibold">{c.title}</span>
                <span className="ml-1 text-rose-700">({c.severity})</span>
                <div className="text-rose-800/90 mt-0.5">{c.description}</div>
                {c.recommendation && <div className="text-rose-700 mt-0.5">Fix: {c.recommendation}</div>}
              </li>
            ))}
          </ul>
        </div>
      )}

      {!compact && missing.length > 0 && (
        <div className="border border-amber-200 bg-amber-50/60 rounded-lg p-3">
          <div className="text-xs font-semibold text-amber-900 flex items-center gap-1.5 mb-2">
            <FileWarning className="h-3.5 w-3.5" /> Missing clauses for this contract type
          </div>
          <ul className="space-y-1.5">
            {missing.map((m, i) => (
              <li key={i} className="text-xs text-amber-900">
                <span className="font-semibold">{m.title}</span>
                <span className="ml-1">({m.severity})</span>
                <div className="text-amber-800/90">{m.recommendation}</div>
              </li>
            ))}
          </ul>
        </div>
      )}

      {!compact && violations.length > 0 && (
        <div className="border border-orange-200 bg-orange-50/60 rounded-lg p-3">
          <div className="text-xs font-semibold text-orange-900 flex items-center gap-1.5 mb-2">
            <ShieldAlert className="h-3.5 w-3.5" /> Playbook breaches
          </div>
          <ul className="space-y-1.5">
            {violations.map((v, i) => (
              <li key={i} className="text-xs text-orange-900">
                <span className="font-semibold">{v.title}</span>
                <div className="text-orange-800/90">{v.recommendation}</div>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
