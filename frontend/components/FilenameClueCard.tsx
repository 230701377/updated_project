"use client";

import { AlertTriangle, CheckCircle2, FileSearch, HelpCircle, Info } from "lucide-react";

export type FilenameClueStatus = "agrees" | "disagrees" | "unknown";

export type FilenameClueCheck = {
  status: FilenameClueStatus;
  reason: string;
  selected?: string | null;
  suggested?: string | null;
  candidates?: string[];
  text_candidates?: string[];
  text_mentions?: string[];
  filename_dates?: string[];
  text_dates?: string[];
};

export type FilenameClueResult = {
  filename: string;
  extension: string;
  suggested_type: string | null;
  suggested_type_candidates: string[];
  suggested_company: string | null;
  suggested_companies: string[];
  suggested_date: string | null;
  suggested_dates: string[];
  type_check: FilenameClueCheck;
  company_check: FilenameClueCheck;
  date_check: FilenameClueCheck;
  overall_status: FilenameClueStatus;
  reason: string;
  applied: boolean;
  read_only: boolean;
  note: string;
  text_preview_used?: boolean;
};

const TYPE_LABELS: Record<string, string> = {
  nda: "NDA",
  msa: "MSA",
  sow: "SOW",
  vendor: "Vendor Agreement",
  service: "Service Agreement",
};

const STATUS_STYLE: Record<FilenameClueStatus, string> = {
  agrees: "bg-emerald-50 text-emerald-700 border-emerald-200",
  disagrees: "bg-rose-50 text-rose-700 border-rose-200",
  unknown: "bg-slate-50 text-slate-600 border-slate-200",
};

const STATUS_LABEL: Record<FilenameClueStatus, string> = {
  agrees: "Agrees",
  disagrees: "Disagrees",
  unknown: "Unknown",
};

function StatusIcon({ status }: { status: FilenameClueStatus }) {
  if (status === "agrees") return <CheckCircle2 className="h-3.5 w-3.5" />;
  if (status === "disagrees") return <AlertTriangle className="h-3.5 w-3.5" />;
  return <HelpCircle className="h-3.5 w-3.5" />;
}

function CheckRow({ label, check }: { label: string; check: FilenameClueCheck }) {
  return (
    <div className="flex items-start gap-2 text-[11px]">
      <span
        className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded border font-semibold shrink-0 ${STATUS_STYLE[check.status]}`}
      >
        <StatusIcon status={check.status} />
        {label}: {STATUS_LABEL[check.status]}
      </span>
      <span className="text-slate-600 pt-0.5">{check.reason}</span>
    </div>
  );
}

export default function FilenameClueCard({
  clue,
  loading,
  error,
}: {
  clue: FilenameClueResult | null;
  loading?: boolean;
  error?: string | null;
}) {
  if (loading) {
    return (
      <div className="mt-3 p-3 rounded-xl border border-slate-200 bg-slate-50 text-xs text-slate-600 flex items-center gap-2">
        <FileSearch className="h-4 w-4 animate-pulse text-slate-500" />
        Checking filename clues (read-only)...
      </div>
    );
  }
  if (error) {
    return (
      <div className="mt-3 p-3 rounded-xl border border-amber-200 bg-amber-50 text-xs text-amber-800">
        Filename clue unavailable: {error}
      </div>
    );
  }
  if (!clue) return null;

  const typeText = clue.suggested_type
    ? TYPE_LABELS[clue.suggested_type] ?? clue.suggested_type
    : clue.suggested_type_candidates.length > 1
    ? `Ambiguous: ${clue.suggested_type_candidates
        .map((t) => TYPE_LABELS[t] ?? t)
        .join(", ")}`
    : "Not found";

  return (
    <div className="mt-3 p-3 rounded-xl border border-sky-200 bg-sky-50/60 text-xs space-y-2">
      <div className="flex items-center justify-between gap-2">
        <div className="font-semibold text-slate-800 flex items-center gap-1.5">
          <FileSearch className="h-4 w-4 text-sky-700" />
          Filename clue (read-only)
        </div>
        <span
          className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border font-semibold text-[11px] ${STATUS_STYLE[clue.overall_status]}`}
        >
          <StatusIcon status={clue.overall_status} />
          {STATUS_LABEL[clue.overall_status]}
        </span>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-[11px]">
        <div className="rounded-lg bg-white border border-slate-200 p-2">
          <div className="text-slate-500">Suggested type</div>
          <div className="font-semibold text-slate-800">{typeText}</div>
        </div>
        <div className="rounded-lg bg-white border border-slate-200 p-2">
          <div className="text-slate-500">Suggested company</div>
          <div className="font-semibold text-slate-800">
            {clue.suggested_companies.length > 0
              ? clue.suggested_companies.join(", ")
              : "Not found"}
          </div>
        </div>
        <div className="rounded-lg bg-white border border-slate-200 p-2">
          <div className="text-slate-500">Suggested date</div>
          <div className="font-semibold text-slate-800">
            {clue.suggested_dates.length > 0
              ? clue.suggested_dates.join(", ")
              : "Not found"}
          </div>
        </div>
      </div>

      <div className="space-y-1.5">
        <CheckRow label="Type" check={clue.type_check} />
        <CheckRow label="Company" check={clue.company_check} />
        <CheckRow label="Date" check={clue.date_check} />
      </div>

      <div className="flex items-start gap-1.5 rounded-md bg-white/70 border border-sky-200 p-2 text-[11px] text-slate-600">
        <Info className="h-3.5 w-3.5 shrink-0 text-sky-700 mt-0.5" />
        <span>
          <strong>Not applied.</strong> {clue.note}
          {clue.text_preview_used
            ? " The check compared against the first 1500 characters of the text preview."
            : " No text preview was sent, so only filename clues and your choices were compared."}
        </span>
      </div>
    </div>
  );
}
