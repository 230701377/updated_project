"use client";

import { useMemo, useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api, getErrorMessage } from "@/lib/api";
import toast from "react-hot-toast";
import {
  AlertTriangle, Check, X, Pencil, RotateCw, Sparkles, Save, Info,
} from "lucide-react";

type Suggestion = {
  clause_id: string;
  clause_number?: string | null;
  heading: string;
  page_number?: number | null;
  original_text: string;
  proposed_text: string;
  rationale: string;
  source: "risk_finding" | "redline_rule" | string;
  risk_type: string;
  severity: string;
  policy_key?: string | null;
  note?: string;
  disclaimer: string;
};

type Decision = {
  status: "accepted" | "rejected" | "edited";
  finalText: string;
};

export default function ClauseRedlineEditor({
  contractId,
  canEdit,
  onApplied,
}: {
  contractId: string;
  canEdit: boolean;
  onApplied?: () => void;
}) {
  const qc = useQueryClient();
  const [decisions, setDecisions] = useState<Record<string, Decision>>({});
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftText, setDraftText] = useState("");
  const [confirming, setConfirming] = useState(false);

  const { data, isLoading, error, refetch, isFetching } = useQuery({
    queryKey: ["redline-suggestions", contractId],
    queryFn: async () => (await api.get(`/redlines/suggestions/${contractId}`)).data,
    retry: false,
  });

  const items: Suggestion[] = data?.items ?? [];
  const accepted = useMemo(
    () => Object.entries(decisions)
      .filter(([, d]) => d.status === "accepted" || d.status === "edited")
      .map(([clauseId, d]) => ({ clause_id: clauseId, final_text: d.finalText.trim() }))
      .filter((c) => c.final_text.length > 0),
    [decisions]
  );

  const apply = useMutation({
    mutationFn: async () => (await api.post(`/redlines/apply/${contractId}`, {
      changes: accepted,
    })).data,
    onSuccess: (res: any) => {
      toast.success(res.message || "Clause changes saved as a new version");
      setDecisions({});
      setEditingId(null);
      setConfirming(false);
      qc.invalidateQueries({ queryKey: ["redline-suggestions", contractId] });
      qc.invalidateQueries({ queryKey: ["contract", contractId] });
      qc.invalidateQueries({ queryKey: ["versions", contractId] });
      qc.invalidateQueries({ queryKey: ["clauses", contractId] });
      qc.invalidateQueries({ queryKey: ["risks", contractId] });
      qc.invalidateQueries({ queryKey: ["approvals", contractId] });
      onApplied?.();
    },
    onError: (e: any) => toast.error(getErrorMessage(e, "Could not save clause changes"), { duration: 7000 }),
  });

  const accept = (item: Suggestion) => {
    setDecisions((prev) => ({
      ...prev,
      [item.clause_id]: { status: "accepted", finalText: item.proposed_text },
    }));
    if (editingId === item.clause_id) setEditingId(null);
  };

  const reject = (item: Suggestion) => {
    setDecisions((prev) => {
      const next = { ...prev };
      delete next[item.clause_id];
      return next;
    });
    if (editingId === item.clause_id) setEditingId(null);
  };

  const startEdit = (item: Suggestion) => {
    setEditingId(item.clause_id);
    setDraftText(decisions[item.clause_id]?.finalText ?? item.proposed_text);
  };

  const saveEdit = (item: Suggestion) => {
    if (!draftText.trim()) {
      toast.error("Clause text cannot be empty");
      return;
    }
    setDecisions((prev) => ({
      ...prev,
      [item.clause_id]: { status: "edited", finalText: draftText },
    }));
    setEditingId(null);
  };

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900 flex items-start gap-2.5">
        <AlertTriangle className="h-5 w-5 text-amber-600 shrink-0 mt-0.5" />
        <div>
          <div className="font-semibold">Draft AI suggestions for legal review only</div>
          <p className="text-xs mt-1 text-amber-800">
            Suggestions reuse stored risk findings, company policy mitigation wording and the deterministic
            redline rules. They are not legally validated advice. An authorised reviewer must check every
            change before it is used. Saving accepted changes creates a new contract version, restarts any
            version-bound approval chain and queues re-analysis.
          </p>
        </div>
      </div>

      {data && (
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
          <span>
            Version v{data.version_number} · {data.total_suggestions} suggestion(s) found
            {!canEdit ? " · read-only (admin or contract owner may apply changes)" : ""}
          </span>
          <button className="btn btn-secondary text-xs" onClick={() => refetch()} disabled={isFetching}>
            <RotateCw className={`h-3.5 w-3.5 ${isFetching ? "animate-spin" : ""}`} /> Refresh suggestions
          </button>
        </div>
      )}

      {isLoading && <div className="card p-8 text-center text-sm text-slate-500">Finding clause suggestions...</div>}

      {error && !isLoading && (
        <div className="card p-8 text-center border-slate-200" role="alert">
          <Sparkles className="h-8 w-8 text-slate-300 mx-auto mb-2" />
          <p className="text-sm text-slate-700">{getErrorMessage(error, "Could not load clause suggestions")}</p>
          <p className="text-xs text-slate-500 mt-1">
            Suggestions need an analysed version with extracted clauses and risk results.
          </p>
          <button className="btn btn-secondary mt-3" onClick={() => refetch()}>Try again</button>
        </div>
      )}

      {!isLoading && !error && items.length === 0 && (
        <div className="card p-8 text-center text-sm text-slate-500">
          No clause redline suggestions for the latest version. Run AI analysis or risk rescan first.
        </div>
      )}

      {!isLoading && !error && items.map((item) => {
        const decision = decisions[item.clause_id];
        const isEditing = editingId === item.clause_id;
        return (
          <div key={item.clause_id} className={`card p-4 border ${
            decision?.status === "accepted" || decision?.status === "edited"
              ? "border-emerald-300 bg-emerald-50/20"
              : decision?.status === "rejected"
              ? "border-slate-200 opacity-60"
              : "border-slate-200"
          }`}>
            <div className="flex flex-wrap items-start justify-between gap-2 mb-3">
              <div>
                <div className="font-semibold text-slate-900 text-sm">
                  {item.heading}
                  {item.page_number ? <span className="text-xs text-slate-400 font-normal"> · page {item.page_number}</span> : null}
                </div>
                <div className="flex flex-wrap items-center gap-1.5 mt-1">
                  <span className={`badge text-[11px] ${
                    item.severity === "critical" || item.severity === "high"
                      ? "bg-rose-50 text-rose-700 border-rose-200"
                      : "bg-amber-50 text-amber-800 border-amber-200"
                  }`}>
                    {item.severity} · {item.risk_type}
                  </span>
                  <span className="badge bg-slate-100 text-slate-600 border-slate-200 text-[11px]">
                    {item.source === "risk_finding" ? "Risk evidence + policy wording" : "Rule-based redline"}
                  </span>
                  {item.policy_key && (
                    <span className="badge bg-indigo-50 text-indigo-700 border-indigo-200 text-[11px]">
                      Policy {item.policy_key}
                    </span>
                  )}
                </div>
              </div>
              {decision && (
                <span className={`badge text-[11px] ${
                  decision.status === "rejected"
                    ? "bg-slate-100 text-slate-600 border-slate-200"
                    : "bg-emerald-100 text-emerald-800 border-emerald-200"
                }`}>
                  {decision.status === "rejected" ? "Rejected" : decision.status === "edited" ? "Manual edit accepted" : "Accepted"}
                </span>
              )}
            </div>

            <p className="text-xs text-slate-600 mb-3">
              <Info className="h-3.5 w-3.5 inline mr-1 -mt-0.5" />
              {item.rationale}
              {item.note ? ` ${item.note}` : ""}
            </p>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
              <div>
                <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 mb-1">Original clause</div>
                <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700 whitespace-pre-wrap max-h-56 overflow-y-auto">
                  {item.original_text}
                </div>
              </div>
              <div>
                <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 mb-1">
                  {isEditing ? "Manual edit" : "Proposed replacement"}
                </div>
                {isEditing ? (
                  <>
                    <textarea
                      className="input text-xs w-full min-h-[140px]"
                      aria-label={`Edit clause ${item.heading}`}
                      value={draftText}
                      onChange={(e) => setDraftText(e.target.value)}
                    />
                    <div className="flex items-center gap-2 mt-2">
                      <button className="btn btn-primary text-xs" onClick={() => saveEdit(item)}>
                        <Save className="h-3.5 w-3.5" /> Save manual edit
                      </button>
                      <button className="btn btn-secondary text-xs" onClick={() => setEditingId(null)}>Cancel</button>
                    </div>
                  </>
                ) : (
                  <div className={`rounded-lg border p-3 text-xs whitespace-pre-wrap max-h-56 overflow-y-auto ${
                    decision && decision.status !== "rejected"
                      ? "border-emerald-200 bg-emerald-50/40 text-slate-800"
                      : "border-brand-100 bg-brand-50/30 text-slate-800"
                  }`}>
                    {decision?.finalText ?? item.proposed_text}
                  </div>
                )}
              </div>
            </div>

            {canEdit && !isEditing && (
              <div className="flex flex-wrap items-center gap-2 mt-3">
                <button className="btn btn-primary bg-emerald-600 hover:bg-emerald-700 text-white text-xs"
                  onClick={() => accept(item)}>
                  <Check className="h-3.5 w-3.5" /> Accept suggestion
                </button>
                <button className="btn btn-secondary text-xs" onClick={() => startEdit(item)}>
                  <Pencil className="h-3.5 w-3.5" /> Edit manually
                </button>
                <button className="btn btn-secondary text-xs" onClick={() => reject(item)}>
                  <X className="h-3.5 w-3.5" /> Reject
                </button>
              </div>
            )}
            <p className="text-[10px] text-slate-400 mt-2">{item.disclaimer}</p>
          </div>
        );
      })}

      {canEdit && accepted.length > 0 && (
        <div className="sticky bottom-3 rounded-xl border border-brand-200 bg-white shadow-lg p-4 flex flex-wrap items-center justify-between gap-3">
          <span className="text-sm text-slate-700">
            <strong>{accepted.length}</strong> clause change(s) ready to save as a new contract version.
          </span>
          <div className="flex items-center gap-2">
            <button className="btn btn-secondary text-xs" onClick={() => setDecisions({})}>Discard selections</button>
            <button className="btn btn-primary text-sm" onClick={() => setConfirming(true)}>
              <Save className="h-4 w-4" /> Save as new version
            </button>
          </div>
        </div>
      )}

      {confirming && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4"
          role="dialog" aria-modal="true" aria-label="Confirm clause changes">
          <div className="bg-white rounded-2xl max-w-md w-full p-6 shadow-2xl border border-slate-100">
            <h2 className="text-lg font-bold text-slate-900 mb-2">Save {accepted.length} clause change(s)?</h2>
            <ul className="text-xs text-slate-600 space-y-1.5 list-disc pl-4 mb-4">
              <li>A new contract version is created with the accepted text.</li>
              <li>If the contract is pending approval, undecided steps on the old version are closed and a fresh chain starts on the new version.</li>
              <li>AI re-analysis runs in the background on the revised document.</li>
              <li>Risk gating, version binding and separation-of-duty checks stay enforced.</li>
            </ul>
            <div className="flex justify-end gap-2">
              <button className="btn btn-secondary text-sm" onClick={() => setConfirming(false)} disabled={apply.isPending}>
                Cancel
              </button>
              <button className="btn btn-primary text-sm" onClick={() => apply.mutate()} disabled={apply.isPending}>
                {apply.isPending ? "Saving new version..." : "Confirm and save"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
