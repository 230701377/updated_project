"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  ClipboardCheck,
  FileText,
  Loader2,
  MessageSquare,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  XCircle,
} from "lucide-react";
import { api, getErrorMessage } from "@/lib/api";
import {
  REVIEWER_LABELS,
  ReviewerRole,
  analysisBadge,
} from "@/lib/reviewer";
import {
  cn,
  formatCurrency,
  formatDate,
  formatDateTime,
  riskColor,
  severityColor,
  statusColor,
} from "@/lib/utils";
import PdfViewer from "./PdfViewer";

type CheckStatus = "pass" | "warning" | "fail" | "not_evaluated";
type Decision = "approved" | "changes_requested" | "rejected";

type Finding = {
  id: string;
  clause_name?: string | null;
  finding_type: string;
  severity: string;
  result: CheckStatus;
  description: string;
  evidence_text?: string | null;
  page_number?: number | null;
  confidence: number;
  recommendation?: string | null;
};

type Report = {
  id: string;
  summary?: string | null;
  overall_assessment?: string | null;
  risk_level: string;
  risk_score: number;
  confidence: number;
  status: string;
  generated_at: string;
  model?: string | null;
  stats: Record<CheckStatus, number>;
  findings: Finding[];
};

type Packet = {
  role_label: string;
  analysis_ready: boolean;
  summary: {
    readiness_score: number;
    recommendation: "proceed" | "review" | "block";
    headline: string;
    passed: number;
    attention: number;
    failed: number;
    total: number;
  };
  review: {
    decision: string;
    comments?: string | null;
    reviewer_name?: string | null;
    updated_at: string;
  } | null;
  approval_step: {
    id: string;
    step_name: string;
    decision: string;
    due_at?: string | null;
  } | null;
  can_submit: boolean;
};

const RESULT_META: Record<
  CheckStatus,
  { label: string; badge: string; border: string; icon: typeof CheckCircle2; color: string }
> = {
  fail: {
    label: "High risk",
    badge: "bg-rose-50 text-rose-700 border-rose-200",
    border: "border-l-rose-500",
    icon: XCircle,
    color: "text-rose-500",
  },
  warning: {
    label: "Needs attention",
    badge: "bg-amber-50 text-amber-800 border-amber-200",
    border: "border-l-amber-500",
    icon: AlertTriangle,
    color: "text-amber-500",
  },
  not_evaluated: {
    label: "Not evaluated",
    badge: "bg-slate-100 text-slate-600 border-slate-200",
    border: "border-l-slate-300",
    icon: ShieldAlert,
    color: "text-slate-400",
  },
  pass: {
    label: "Passed",
    badge: "bg-emerald-50 text-emerald-700 border-emerald-200",
    border: "border-l-emerald-500",
    icon: CheckCircle2,
    color: "text-emerald-500",
  },
};

const DECISION_OPTIONS: { value: Decision; label: string; cls: string; icon: typeof CheckCircle2 }[] = [
  {
    value: "approved",
    label: "Approve",
    cls: "bg-emerald-600 hover:bg-emerald-700 text-white",
    icon: CheckCircle2,
  },
  {
    value: "changes_requested",
    label: "Request Changes",
    cls: "bg-amber-600 hover:bg-amber-700 text-white",
    icon: RotateCcw,
  },
  {
    value: "rejected",
    label: "Reject",
    cls: "bg-rose-600 hover:bg-rose-700 text-white",
    icon: XCircle,
  },
];

function isMissing(finding: Finding) {
  return (
    (finding.clause_name || "").toLowerCase().startsWith("not specified") ||
    (finding.evidence_text || "").toLowerCase().startsWith("not specified")
  );
}

function ScoreGauge({ score, level }: { score: number; level: string }) {
  const value = Math.min(100, Math.max(0, Math.round(score)));
  const bar =
    level === "critical"
      ? "bg-red-600"
      : level === "high"
      ? "bg-orange-500"
      : level === "medium"
      ? "bg-amber-500"
      : "bg-emerald-500";
  return (
    <div className="w-full">
      <div className="flex items-baseline justify-between">
        <span className="text-[11px] font-medium uppercase tracking-wide text-slate-500">
          AI risk score
        </span>
        <span className="text-2xl font-bold text-slate-900">
          {value}
          <span className="ml-0.5 text-xs font-medium text-slate-400">/100</span>
        </span>
      </div>
      <div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-200">
        <div className={cn("h-full rounded-full", bar)} style={{ width: `${value}%` }} />
      </div>
      <div className={cn("mt-2 inline-flex badge text-[11px]", riskColor(level))}>
        {level?.toUpperCase()}
      </div>
    </div>
  );
}

export default function ContractReviewWorkspace({
  contractId,
  role,
}: {
  contractId: string;
  role: ReviewerRole;
}) {
  const qc = useQueryClient();
  const [comment, setComment] = useState("");
  const [decision, setDecision] = useState<Decision | null>(null);

  const contractQuery = useQuery({
    queryKey: ["reviewer-contract", contractId],
    queryFn: async () => (await api.get(`/contracts/${contractId}`)).data,
  });
  const packetQuery = useQuery<Packet>({
    queryKey: ["role-review", contractId, role],
    queryFn: async () => (await api.get(`/reviews/${contractId}/${role}`)).data,
    retry: false,
  });
  const versionsQuery = useQuery({
    queryKey: ["versions", contractId],
    queryFn: async () => (await api.get(`/contracts/${contractId}/versions`)).data,
  });
  const reportQuery = useQuery<Report>({
    queryKey: ["ai-review", contractId, role],
    queryFn: async () => (await api.get(`/ai-review/${contractId}/${role}`)).data,
    retry: false,
  });

  const contract = contractQuery.data;
  const packet = packetQuery.data;
  const version = versionsQuery.data?.[0];
  const report = reportQuery.data;
  const reportMissing =
    reportQuery.isError && (reportQuery.error as any)?.response?.status === 404;

  useEffect(() => {
    if (packet?.review) {
      setDecision(
        ["approved", "rejected", "changes_requested"].includes(packet.review.decision)
          ? (packet.review.decision as Decision)
          : null
      );
      setComment(packet.review.comments || "");
    }
  }, [packet?.review?.updated_at, packet?.review]);

  const analyze = useMutation({
    mutationFn: async () =>
      (await api.post(`/reviews/${contractId}/analyze`)).data as Report,
    onSuccess: (data) => {
      qc.setQueryData(["ai-review", contractId, role], data);
      qc.invalidateQueries({ queryKey: ["role-review", contractId, role] });
      qc.invalidateQueries({ queryKey: ["reviewer-queue"] });
      toast.success("AI analysis completed.");
    },
    onError: (error) =>
      toast.error(getErrorMessage(error, "AI analysis failed. You can retry.")),
  });

  // A reviewer opening a contract that has never been analysed should not have
  // to discover a button first: run the analysis once on open. Failures are
  // shown with a retry action and are never treated as a completed review.
  const autoAnalyzed = useRef<string | null>(null);
  useEffect(() => {
    if (!reportMissing || analyze.isPending) return;
    const key = `${contractId}:${role}`;
    if (autoAnalyzed.current === key) return;
    autoAnalyzed.current = key;
    analyze.mutate();
  }, [reportMissing, contractId, role, analyze.isPending, analyze.mutate]);

  const submit = useMutation({
    mutationFn: async (payload: { decision: Decision; comments: string }) =>
      (await api.post(`/reviews/${contractId}/${role}`, {
        ...payload,
        checklist: [],
      })).data as Packet,
    onSuccess: (data) => {
      qc.setQueryData(["role-review", contractId, role], data);
      qc.invalidateQueries({ queryKey: ["reviewer-queue"] });
      qc.invalidateQueries({ queryKey: ["reviewer-contract", contractId] });
      qc.invalidateQueries({ queryKey: ["contract", contractId] });
      qc.invalidateQueries({ queryKey: ["approvals", contractId] });
      toast.success(
        data.approval_step && data.approval_step.decision !== "pending"
          ? "Decision recorded and the approval workflow advanced."
          : "Review recorded."
      );
    },
    onError: (error) => toast.error(getErrorMessage(error, "Could not record the decision.")),
  });

  const findings = report?.findings ?? [];
  const grouped = useMemo(
    () =>
      (["fail", "warning", "not_evaluated", "pass"] as CheckStatus[])
        .map((status) => ({
          status,
          items: findings.filter((finding) => finding.result === status),
        }))
        .filter((group) => group.items.length > 0),
    [findings]
  );
  const missing = findings.filter((finding) => finding.result !== "pass" && isMissing(finding));

  if (contractQuery.isLoading || packetQuery.isLoading) {
    return (
      <div className="flex items-center justify-center py-24 text-sm text-slate-500">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Loading the review workspace…
      </div>
    );
  }

  if (contractQuery.error || !contract) {
    return (
      <div className="mx-auto max-w-2xl p-8">
        <div className="card border-rose-200 bg-rose-50 p-6 text-sm text-rose-700">
          <div className="flex items-center gap-2 font-semibold">
            <XCircle className="h-4 w-4" /> Contract unavailable
          </div>
          <p className="mt-1 text-xs">
            {getErrorMessage(contractQuery.error, "Could not load this contract.")}
          </p>
          <Link href={`/reviews/${role}`} className="btn btn-secondary mt-4 text-xs">
            Back to my queue
          </Link>
        </div>
      </div>
    );
  }

  const requiresComment = decision === "changes_requested" || decision === "rejected";
  const canSubmit =
    Boolean(packet?.can_submit) &&
    Boolean(decision) &&
    (!requiresComment || comment.trim().length > 0) &&
    !submit.isPending;

  return (
    <div className="mx-auto max-w-screen-2xl space-y-5 p-4 lg:p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Link href={`/reviews/${role}`} className="btn btn-ghost text-xs">
          <ArrowLeft className="h-3.5 w-3.5" /> Back to {REVIEWER_LABELS[role]} queue
        </Link>
        <span className="badge border-brand-200 bg-brand-50 text-[11px] text-brand-700">
          {REVIEWER_LABELS[role]} reviewer module
        </span>
      </div>

      {/* Contract information */}
      <div className="card p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-bold tracking-tight text-slate-900">{contract.title}</h1>
              <span className={cn("badge text-[11px]", statusColor(contract.status))}>
                {(contract.status || "draft").replace(/_/g, " ")}
              </span>
              <span className={cn("badge text-[11px]", riskColor(contract.risk_level))}>
                Contract risk: {String(contract.risk_level || "low").toUpperCase()}
              </span>
            </div>
            <div className="mt-1 font-mono text-[11px] text-slate-400">{contract.contract_number}</div>
          </div>
          {packet?.approval_step && (
            <div className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs">
              <div className="font-semibold text-slate-800">{packet.approval_step.step_name}</div>
              <div className="text-slate-500">
                {packet.approval_step.decision === "pending"
                  ? "Your active approval step"
                  : `Step status: ${packet.approval_step.decision.replace(/_/g, " ")}`}
                {packet.approval_step.due_at
                  ? ` · due ${formatDateTime(packet.approval_step.due_at)}`
                  : ""}
              </div>
            </div>
          )}
        </div>

        <dl className="mt-4 grid grid-cols-2 gap-3 text-xs md:grid-cols-4 xl:grid-cols-6">
          {[
            { label: "Contract ID", value: String(contract.id).slice(0, 8) },
            { label: "Contract type", value: (contract.contract_type || "—").replace(/_/g, " ") },
            {
              label: "Relationship type",
              value: contract.is_amendment ? "Amendment" : "Direct agreement",
            },
            {
              label: "First party",
              value: contract.owner?.full_name || contract.owner_name || "—",
            },
            { label: "Second party", value: contract.counterparty || "—" },
            { label: "Start date", value: formatDate(contract.effective_date) },
            { label: "Expiration date", value: formatDate(contract.expiration_date) },
            {
              label: "Contract value",
              value:
                contract.value_amount != null
                  ? formatCurrency(contract.value_amount, contract.value_currency || "USD")
                  : "Not Found",
            },
            { label: "Document", value: version?.original_filename || "Not uploaded" },
          ].map((field) => (
            <div key={field.label}>
              <dt className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                {field.label}
              </dt>
              <dd className="mt-0.5 truncate font-medium capitalize text-slate-800" title={field.value}>
                {field.value}
              </dd>
            </div>
          ))}
        </dl>
      </div>

      <div className="grid gap-5 xl:grid-cols-[minmax(0,1.1fr)_minmax(0,0.9fr)]">
        {/* Document */}
        <div className="space-y-3 xl:sticky xl:top-4 xl:self-start">
          <PdfViewer
            contractId={contractId}
            versionId={version?.id}
            filename={version?.original_filename}
            pageCount={version?.page_count}
          />
          {version && (
            <p className="px-1 text-[11px] text-slate-400">
              Viewing version {version.version_number}
              {version.version_label ? ` · ${version.version_label}` : ""} — follow the page
              references in the findings to verify each clause.
            </p>
          )}
        </div>

        {/* AI analysis */}
        <div className="space-y-4">
          {analyze.isPending && (
            <div className="card flex items-center gap-3 border-brand-200 bg-brand-50/50 p-4 text-sm text-brand-800">
              <Loader2 className="h-4 w-4 animate-spin" />
              Running the AI analysis for all four departments. This can take a moment…
            </div>
          )}

          {analyze.isError && (
            <div className="card border-rose-200 bg-rose-50 p-4 text-sm text-rose-700">
              <div className="flex items-center gap-2 font-semibold">
                <AlertTriangle className="h-4 w-4" /> AI analysis failed
              </div>
              <p className="mt-1 text-xs">
                {getErrorMessage(analyze.error, "The analysis service did not complete.")} An
                analysis failure is never treated as a successful review.
              </p>
              <button
                type="button"
                className="btn btn-secondary mt-3 text-xs"
                onClick={() => analyze.mutate()}
              >
                <RefreshCw className="h-3.5 w-3.5" /> Retry analysis
              </button>
            </div>
          )}

          {reportQuery.isLoading && (
            <div className="card flex items-center justify-center p-8 text-sm text-slate-500">
              <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Loading AI findings…
            </div>
          )}

          {reportMissing && (
            <div className="card border-amber-200 bg-amber-50 p-5 text-sm text-amber-900">
              <div className="flex items-center gap-2 font-semibold">
                <Sparkles className="h-4 w-4" /> AI analysis has not run for this contract
              </div>
              <p className="mt-1 text-xs leading-relaxed">
                No {REVIEWER_LABELS[role]} analysis exists for this version yet. Run the analysis to
                generate evidence-backed findings, then review them against the document.
              </p>
              <button
                type="button"
                className="btn btn-primary mt-3 text-xs"
                onClick={() => analyze.mutate()}
                disabled={analyze.isPending}
              >
                <Sparkles className="h-3.5 w-3.5" /> Run AI analysis
              </button>
            </div>
          )}

          {reportQuery.isError && !reportMissing && (
            <div className="card border-rose-200 bg-rose-50 p-5 text-sm text-rose-700">
              <div className="flex items-center gap-2 font-semibold">
                <XCircle className="h-4 w-4" /> AI findings unavailable
              </div>
              <p className="mt-1 text-xs">
                {getErrorMessage(reportQuery.error, "Could not load the AI review report.")}
              </p>
              <button
                type="button"
                className="btn btn-secondary mt-3 text-xs"
                onClick={() => reportQuery.refetch()}
              >
                <RefreshCw className="h-3.5 w-3.5" /> Retry
              </button>
            </div>
          )}

          {report && (
            <>
              <div className="card p-5">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
                      <Sparkles className="h-4 w-4 text-brand-600" />
                      {REVIEWER_LABELS[role]} AI summary
                      <span className="badge border-slate-200 bg-slate-50 text-[10px] text-slate-500">
                        AI-assisted · verify manually
                      </span>
                    </div>
                    <div className="mt-1 text-[11px] text-slate-500">
                      Generated {formatDateTime(report.generated_at)}
                      {report.model ? ` · model ${report.model}` : ""} · confidence{" "}
                      {Math.round((report.confidence ?? 0) * 100)}%
                    </div>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-1.5">
                    <span className={cn("badge text-[11px]", analysisBadge(report.status).cls)}>
                      {analysisBadge(report.status).label}
                    </span>
                    <button
                      type="button"
                      className="btn btn-ghost text-[11px]"
                      onClick={() => analyze.mutate()}
                      disabled={analyze.isPending}
                    >
                      <RefreshCw className="h-3 w-3" /> Re-run analysis
                    </button>
                  </div>
                </div>

                <div className="mt-4 grid gap-4 sm:grid-cols-[minmax(0,1fr)_150px]">
                  <div className="space-y-3">
                    <p className="text-sm leading-relaxed text-slate-700">
                      {report.summary || "No summary was produced."}
                    </p>
                    <p className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs leading-relaxed text-slate-600">
                      {report.overall_assessment ||
                        "This report supports your review; it is not an approval or a legal opinion."}
                    </p>
                  </div>
                  <ScoreGauge score={report.risk_score ?? 0} level={report.risk_level} />
                </div>

                {packet && (
                  <div
                    className={cn(
                      "mt-4 rounded-lg border px-3 py-2.5 text-xs",
                      packet.summary.recommendation === "block"
                        ? "border-rose-200 bg-rose-50 text-rose-900"
                        : packet.summary.recommendation === "proceed"
                        ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                        : "border-amber-200 bg-amber-50 text-amber-900"
                    )}
                  >
                    <span className="font-semibold">AI recommendation: </span>
                    {packet.summary.headline} Readiness {packet.summary.readiness_score}/100 —
                    {" "}
                    {packet.summary.failed} blocking, {packet.summary.attention} needing attention,{" "}
                    {packet.summary.passed} passed.
                  </div>
                )}

                {!packet?.analysis_ready && (
                  <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                    The shared clause analysis has not produced clauses for this contract yet, so
                    some checks could not be evaluated against evidence.
                  </div>
                )}
              </div>

              {missing.length > 0 && (
                <div className="card border-amber-200 bg-amber-50/60 p-4">
                  <div className="flex items-center gap-2 text-sm font-semibold text-amber-900">
                    <ShieldAlert className="h-4 w-4" /> Missing or incomplete provisions ({missing.length})
                  </div>
                  <ul className="mt-2 space-y-1.5 text-xs text-amber-900">
                    {missing.slice(0, 8).map((finding) => (
                      <li key={finding.id} className="flex gap-2">
                        <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-amber-500" />
                        <span>
                          <span className="font-medium">
                            {finding.clause_name || finding.finding_type}
                          </span>
                          {": "}
                          {finding.description}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="space-y-4">
                {grouped.map((group) => {
                  const meta = RESULT_META[group.status];
                  const Icon = meta.icon;
                  return (
                    <section key={group.status}>
                      <div className="mb-2 flex items-center gap-2">
                        <Icon className={cn("h-4 w-4", meta.color)} />
                        <h2 className="text-sm font-semibold text-slate-900">{meta.label}</h2>
                        <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-medium text-slate-500">
                          {group.items.length}
                        </span>
                      </div>
                      <div className="space-y-3">
                        {group.items.map((finding) => (
                          <article
                            key={finding.id}
                            className={cn(
                              "card border-l-4 p-4",
                              meta.border
                            )}
                          >
                            <div className="flex flex-wrap items-center gap-2">
                              <span className={cn("badge text-[10px]", meta.badge)}>
                                {meta.label}
                              </span>
                              <span className="text-sm font-semibold text-slate-900">
                                {finding.clause_name || "Not specified"}
                              </span>
                              <span className={cn("badge text-[10px]", severityColor(finding.severity))}>
                                {finding.severity}
                              </span>
                              {finding.page_number != null ? (
                                <span className="inline-flex items-center gap-1 text-[11px] text-slate-500">
                                  <FileText className="h-3 w-3" /> Page {finding.page_number}
                                </span>
                              ) : (
                                <span className="text-[11px] text-slate-400">Page not available</span>
                              )}
                              {finding.confidence < 0.6 && (
                                <span className="badge border-amber-200 bg-amber-50 text-[10px] text-amber-800">
                                  Low confidence — verify manually
                                </span>
                              )}
                            </div>

                            <p className="mt-2 text-sm leading-relaxed text-slate-700">
                              {finding.description}
                            </p>

                            <div
                              className={cn(
                                "mt-3 rounded-md border p-2.5",
                                isMissing(finding)
                                  ? "border-amber-200 bg-amber-50/70"
                                  : "border-slate-200 bg-slate-50"
                              )}
                            >
                              <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                                Extracted contract text
                              </div>
                              <blockquote className="mt-1 whitespace-pre-wrap text-xs leading-relaxed text-slate-700">
                                {finding.evidence_text || "Not Found"}
                              </blockquote>
                            </div>

                            {finding.recommendation && (
                              <div className="mt-2 rounded-md border border-indigo-200 bg-indigo-50/60 p-2.5 text-xs text-indigo-950">
                                <span className="font-semibold">Suggested correction: </span>
                                {finding.recommendation}
                              </div>
                            )}
                          </article>
                        ))}
                      </div>
                    </section>
                  );
                })}
              </div>
            </>
          )}
        </div>
      </div>

      {/* Reviewer decision */}
      <div className="card border-brand-200 bg-brand-50/20 p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
              <ClipboardCheck className="h-4 w-4 text-brand-600" /> Your decision
            </div>
            <p className="mt-1 max-w-3xl text-xs text-slate-500">
              Approving records your review and advances the sequential workflow to the next
              department. Rejecting sets the contract to REJECTED; requesting changes sets it to
              CHANGES_REQUESTED. AI never submits a decision for you.
            </p>
          </div>
          {packet?.review && (
            <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-600">
              <span className="font-semibold text-slate-800">
                Recorded: {packet.review.decision.replace(/_/g, " ")}
              </span>
              {packet.review.reviewer_name ? ` · ${packet.review.reviewer_name}` : ""}
              {packet.review.updated_at ? ` · ${formatDateTime(packet.review.updated_at)}` : ""}
            </div>
          )}
        </div>

        <div className="mt-4">
          <label className="label flex items-center gap-1.5">
            <MessageSquare className="h-3.5 w-3.5" />
            Reviewer comments {requiresComment && <span className="text-rose-600">(required)</span>}
          </label>
          <textarea
            rows={3}
            className="input w-full resize-none p-3 text-sm"
            placeholder={
              requiresComment
                ? "Explain what must change or why this contract is rejected. This is mandatory."
                : "Optional notes or references to support your decision…"
            }
            value={comment}
            onChange={(event) => setComment(event.target.value)}
          />
        </div>

        <div className="mt-3 flex flex-wrap justify-end gap-2">
          {DECISION_OPTIONS.map((option) => {
            const Icon = option.icon;
            const selected = decision === option.value;
            return (
              <button
                key={option.value}
                type="button"
                className={cn(
                  "btn text-xs",
                  selected ? option.cls : "btn-secondary",
                  selected && "ring-2 ring-offset-1 ring-slate-300"
                )}
                onClick={() => setDecision(option.value)}
                disabled={submit.isPending}
              >
                <Icon className="h-3.5 w-3.5" /> {option.label}
              </button>
            );
          })}
          <button
            type="button"
            className="btn btn-primary text-xs"
            disabled={!canSubmit}
            onClick={() => {
              if (!decision) {
                toast.error("Choose Approve, Request Changes or Reject first.");
                return;
              }
              if (requiresComment && !comment.trim()) {
                toast.error("A comment is required for a rejection or change request.");
                return;
              }
              submit.mutate({ decision, comments: comment.trim() });
            }}
          >
            {submit.isPending ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <ShieldCheck className="h-3.5 w-3.5" />
            )}
            Submit decision
          </button>
        </div>

        {!packet?.can_submit && (
          <p className="mt-2 text-right text-[11px] text-amber-700">
            This contract is not currently at your review stage, so a new decision cannot be submitted.
          </p>
        )}
      </div>
    </div>
  );
}
