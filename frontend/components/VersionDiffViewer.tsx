"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { FileCode, ArrowRightLeft, Check, AlertCircle, ShieldAlert, ShieldCheck, TrendingUp } from "lucide-react";

interface VersionDiffViewerProps {
  contractId: string;
  versions: any[];
}

export default function VersionDiffViewer({ contractId, versions }: VersionDiffViewerProps) {
  const [v1Id, setV1Id] = useState<string>(versions[1]?.id || versions[0]?.id || "");
  const [v2Id, setV2Id] = useState<string>(versions[0]?.id || "");

  const { data: diffData, isLoading } = useQuery({
    queryKey: ["version-diff", contractId, v1Id, v2Id],
    queryFn: async () => {
      if (!v1Id || !v2Id || v1Id === v2Id) return null;
      return (await api.get(`/contracts/${contractId}/compare`, {
        params: { v1: v1Id, v2: v2Id }
      })).data;
    },
    enabled: Boolean(v1Id && v2Id && v1Id !== v2Id),
  });

  if (versions.length < 2) {
    return (
      <div className="card p-8 text-center text-slate-500">
        <FileCode className="h-10 w-10 text-slate-300 mx-auto mb-2" />
        <div className="text-sm font-semibold">Multiple Versions Required for Diff</div>
        <div className="text-xs text-slate-400 mt-1">Upload a second contract version (amendment or draft) to unlock visual side-by-side diff comparison.</div>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Version Selector Bar */}
      <div className="card p-4 flex flex-wrap items-center justify-between gap-4 bg-slate-50/50">
        <div className="flex items-center gap-3">
          <ArrowRightLeft className="h-5 w-5 text-brand-600" />
          <span className="text-sm font-bold text-slate-900">Version Diff Comparison</span>
        </div>

        <div className="flex items-center gap-3">
          <div className="flex items-center gap-2">
            <span className="text-xs text-slate-500 font-medium">Base Version (v1):</span>
            <select
              className="input py-1 text-xs w-36"
              value={v1Id}
              onChange={(e) => setV1Id(e.target.value)}
            >
              {versions.map((v) => (
                <option key={v.id} value={v.id}>
                  Version {v.version_number} ({v.version_label})
                </option>
              ))}
            </select>
          </div>

          <span className="text-slate-400 font-bold">vs</span>

          <div className="flex items-center gap-2">
            <span className="text-xs text-slate-500 font-medium">Compare Version (v2):</span>
            <select
              className="input py-1 text-xs w-36"
              value={v2Id}
              onChange={(e) => setV2Id(e.target.value)}
            >
              {versions.map((v) => (
                <option key={v.id} value={v.id}>
                  Version {v.version_number} ({v.version_label})
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {isLoading && (
        <div className="card p-12 text-center text-slate-500">
          <div className="h-6 w-6 border-2 border-brand-600 border-t-transparent rounded-full animate-spin mx-auto mb-2"></div>
          <div className="text-xs font-medium">Computing semantic diff comparison...</div>
        </div>
      )}

      {diffData && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="card p-4 overflow-hidden border-l-4 border-l-slate-400">
            <div className="text-xs font-bold text-slate-600 uppercase mb-2 border-b pb-2 flex justify-between">
              <span>Base Version (v{diffData.v1_number || 1})</span>
              <span className="text-slate-400">{diffData.v1_label}</span>
            </div>
            <div
              className="text-xs font-mono leading-relaxed space-y-1 overflow-x-auto max-h-[500px] p-2 bg-slate-50 rounded"
              dangerouslySetInnerHTML={{ __html: diffData.html_v1 || diffData.raw_diff || "No changes detected." }}
            />
          </div>

          <div className="card p-4 overflow-hidden border-l-4 border-l-emerald-500">
            <div className="text-xs font-bold text-emerald-700 uppercase mb-2 border-b pb-2 flex justify-between">
              <span>Compared Version (v{diffData.v2_number || 2})</span>
              <span className="text-emerald-600">{diffData.v2_label}</span>
            </div>
            <div
              className="text-xs font-mono leading-relaxed space-y-1 overflow-x-auto max-h-[500px] p-2 bg-emerald-50/20 rounded"
              dangerouslySetInnerHTML={{ __html: diffData.html_v2 || diffData.raw_diff || "No changes detected." }}
            />
          </div>

          {/* Risk changes introduced by the new version. A textual diff alone
              hides that an amendment quietly removed a liability cap. */}
          <div className="lg:col-span-2 card p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-sm font-bold text-slate-900">Risk impact of this revision</span>
              <span className={`badge ${
                (diffData.risk_delta || 0) > 0
                  ? "bg-rose-50 text-rose-700 border-rose-200"
                  : (diffData.risk_delta || 0) < 0
                  ? "bg-emerald-50 text-emerald-700 border-emerald-200"
                  : "bg-slate-100 text-slate-600 border-slate-200"
              }`}>
                Risk score delta {(diffData.risk_delta || 0) > 0 ? "+" : ""}{(diffData.risk_delta || 0).toFixed(2)}
              </span>
            </div>
            <div className="text-xs text-slate-600">{diffData.risk_summary || "No risk changes."}</div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
              <div>
                <div className="font-semibold text-rose-700 flex items-center gap-1 mb-1">
                  <ShieldAlert className="h-3.5 w-3.5" /> New risks ({diffData.new_risks?.length ?? 0})
                </div>
                {(diffData.new_risks ?? []).length === 0 && <div className="text-slate-400">None</div>}
                {(diffData.new_risks ?? []).map((r: any, i: number) => (
                  <div key={i} className="mb-1.5">
                    <span className="font-medium text-slate-800">{r.title || r.finding_type}</span>
                    <span className="ml-1 text-slate-500">({r.severity}{r.source_page ? `, p.${r.source_page}` : ""})</span>
                  </div>
                ))}
              </div>
              <div>
                <div className="font-semibold text-amber-700 flex items-center gap-1 mb-1">
                  <TrendingUp className="h-3.5 w-3.5" /> Escalated ({diffData.escalated_risks?.length ?? 0})
                </div>
                {(diffData.escalated_risks ?? []).length === 0 && <div className="text-slate-400">None</div>}
                {(diffData.escalated_risks ?? []).map((r: any, i: number) => (
                  <div key={i} className="mb-1.5">
                    <span className="font-medium text-slate-800">{r.title || r.finding_type}</span>
                    <span className="ml-1 text-slate-500">({r.previous_severity} → {r.severity})</span>
                  </div>
                ))}
              </div>
              <div>
                <div className="font-semibold text-emerald-700 flex items-center gap-1 mb-1">
                  <ShieldCheck className="h-3.5 w-3.5" /> Resolved ({diffData.resolved_risks?.length ?? 0})
                </div>
                {(diffData.resolved_risks ?? []).length === 0 && <div className="text-slate-400">None</div>}
                {(diffData.resolved_risks ?? []).map((r: any, i: number) => (
                  <div key={i} className="mb-1.5">
                    <span className="font-medium text-slate-800">{r.title || r.finding_type}</span>
                    <span className="ml-1 text-slate-500">({r.severity})</span>
                  </div>
                ))}
              </div>
            </div>

            <div className="flex flex-wrap gap-3 text-xs text-slate-600 border-t border-slate-100 pt-2">
              <span>Clauses added: <strong>{diffData.added_clauses?.length ?? 0}</strong></span>
              <span>Modified: <strong>{diffData.modified_clauses?.length ?? 0}</strong></span>
              <span>Removed: <strong>{diffData.removed_clauses?.length ?? 0}</strong></span>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
