"use client";

import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import {
  AlertTriangle,
  ArrowRight,
  BadgeCheck,
  CheckCircle2,
  ClipboardCheck,
  HelpCircle,
  Loader2,
  MessageSquare,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  XCircle,
} from "lucide-react";
import { api, getErrorMessage, useAuth } from "@/lib/api";
import { cn, formatDateTime, riskColor, severityColor } from "@/lib/utils";
import { useRealtimeAIReviews } from "@/lib/realtime";

const ROLE_TABS = [
  { role: "legal", label: "Legal AI Review", short: "Legal" },
  { role: "manager", label: "Manager AI Review", short: "Manager" },
  { role: "finance", label: "Finance AI Review", short: "Finance" },
  { role: "compliance_security", label: "Compliance AI Review", short: "Compliance" },
] as const;

type ReviewRole = (typeof ROLE_TABS)[number]["role"];
type FindingResult = "pass" | "warning" | "fail" | "not_evaluated";
type HumanStatus = "PENDING_REVIEW" | "REVIEWED" | "ACCEPTED" | "CORRECTED" | "ESCALATED";

type Finding = {
  id: string;
  report_id: string;
  contract_id: string;
  finding_key: string;
  finding_type: string;
  clause_name?: string | null;
  severity: string;
  result: FindingResult;
  description: string;
  evidence_text?: string | null;
  page_number?: number | null;
  confidence: number;
  recommendation?: string | null;
  human_review_status: HumanStatus;
  reviewer_comment?: string | null;
  corrected_text?: string | null;
  reviewed_by_name?: string | null;
  reviewed_at?: string | null;
};

type Report = {
  id: string;
  contract_id: string;
  contract_title?: string | null;
  contract_number?: string | null;
  version_id?: string | null;
  reviewer_role: string;
  role_label: string;
  overall_assessment?: string | null;
  risk_level: string;
  summary?: string | null;
  status: HumanStatus;
  confidence: number;
  model?: string | null;
  generated_at: string;
  updated_at: string;
  reviewed_by_name?: string | null;
  reviewed_at?: string | null;
  reviewer_comment?: string | null;
  stats: Record<FindingResult, number>;
  findings: Finding[];
};

type ReportList = { contract_id: string; reports: Report[] };

type EditorState = { finding: Finding; status: "CORRECTED" | "ESCALATED" } | null;

const RESULT_META: Record<
  FindingResult,
  { label: string; badge: string; border: string; icon: typeof CheckCircle2; iconColor: string }
> = {
  fail: {
    label: "High-risk",
    badge: "bg-rose-50 text-rose-700 border-rose-200",
    border: "border-l-rose-500",
    icon: XCircle,
    iconColor: "text-rose-500",
  },
  warning: {
    label: "Warning",
    badge: "bg-amber-50 text-amber-700 border-amber-200",
    border: "border-l-amber-500",
    icon: AlertTriangle,
    iconColor: "text-amber-500",
  },
  pass: {
    label: "Passed",
    badge: "bg-emerald-50 text-emerald-700 border-emerald-200",
    border: "border-l-emerald-500",
    icon: CheckCircle2,
    iconColor: "text-emerald-500",
  },
  not_evaluated: {
    label: "Not evaluated",
    badge: "bg-slate-100 text-slate-600 border-slate-200",
    border: "border-l-slate-300",
    icon: HelpCircle,
    iconColor: "text-slate-400",
  },
};

const HUMAN_STATUS_META: Record<HumanStatus, { label: string; badge: string }> = {
  PENDING_REVIEW: {
    label: "Pending human review",
    badge: "bg-slate-100 text-slate-700 border-slate-200",
  },
  REVIEWED: {
    label: "Reviewed",
    badge: "bg-indigo-50 text-indigo-700 border-indigo-200",
  },
  ACCEPTED: {
    label: "AI finding accepted",
    badge: "bg-emerald-50 text-emerald-700 border-emerald-200",
  },
  CORRECTED: {
    label: "AI finding corrected",
    badge: "bg-sky-50 text-sky-700 border-sky-200",
  },
  ESCALATED: {
    label: "Escalated",
    badge: "bg-rose-50 text-rose-700 border-rose-200",
  },
};

function tabDot(report?: Report) {
  if (!report) return "bg-slate-300";
  if ((report.stats.fail ?? 0) > 0) return "bg-rose-500";
  if ((report.stats.warning ?? 0) > 0) return "bg-amber-500";
  if ((report.stats.pass ?? 0) > 0) return "bg-emerald-500";
  return "bg-slate-300";
}

function confidencePct(value?: number | null) {
  return `${Math.round((value ?? 0) * 100)}%`;
}

function HumanStatusBadge({ status }: { status: HumanStatus }) {
  const meta = HUMAN_STATUS_META[status] ?? HUMAN_STATUS_META.PENDING_REVIEW;
  return <span className={cn("badge text-[11px]", meta.badge)}>{meta.label}</span>;
}

export default function AIReviewReports({
  contractId,
  onOpenApprovals,
}: {
  contractId: string;
  onOpenApprovals?: () => void;
}) {
  const { user } = useAuth();
  const qc = useQueryClient();
  useRealtimeAIReviews(contractId);

  const [role, setRole] = useState<ReviewRole>(() =>
    ROLE_TABS.some((tab) => tab.role === user?.role) ? (user!.role as ReviewRole) : "legal"
  );
  const [editor, setEditor] = useState<EditorState>(null);
  const [editorComment, setEditorComment] = useState("");
  const [editorCorrection, setEditorCorrection] = useState("");
  const [reportComment, setReportComment] = useState("");

  useEffect(() => {
    if (ROLE_TABS.some((tab) => tab.role === user?.role)) {
      setRole(user!.role as ReviewRole);
    }
  }, [user?.role]);

  const { data, isLoading, error } = useQuery<ReportList>({
    queryKey: ["ai-review", contractId],
    queryFn: async () => (await api.get(`/ai-review/${contractId}`)).data,
    refetchInterval: 30000,
  });

  const reports = data?.reports ?? [];
  const report = useMemo(
    () => reports.find((item) => item.reviewer_role === role),
    [reports, role]
  );

  useEffect(() => {
    // Only reset when the selected role's report changes so accepting one
    // finding does not wipe a report comment the reviewer is still drafting.
    setReportComment(report?.reviewer_comment ?? "");
    setEditor(null);
  }, [report?.id]);

  const applyReport = (updated: Report) => {
    qc.setQueryData<ReportList>(["ai-review", contractId], (old) => {
      const next = old?.reports?.map((item) =>
        item.reviewer_role === updated.reviewer_role ? updated : item
      ) ?? [updated];
      return { contract_id: contractId, reports: next };
    });
  };

  const generate = useMutation({
    mutationFn: async () => (await api.post(`/ai-review/${contractId}/generate`)).data as ReportList,
    onSuccess: (result) => {
      qc.setQueryData(["ai-review", contractId], result);
      toast.success("Four role-specific AI review reports generated.");
    },
    onError: (e) => toast.error(getErrorMessage(e, "Could not generate AI review reports")),
  });

  const updateFinding = useMutation({
    mutationFn: async (payload: {
      finding: Finding;
      status: HumanStatus;
      comment?: string;
      corrected?: string;
    }) =>
      (
        await api.put(
          `/ai-review/${contractId}/${role}/findings/${payload.finding.id}`,
          {
            human_review_status: payload.status,
            reviewer_comment: payload.comment || null,
            corrected_text: payload.corrected || null,
          }
        )
      ).data as Report,
    onSuccess: (updated) => {
      applyReport(updated);
      setEditor(null);
      setEditorComment("");
      setEditorCorrection("");
      toast.success("Finding updated. The review record and audit trail were updated.");
    },
    onError: (e) => toast.error(getErrorMessage(e, "Could not update this finding")),
  });

  const saveComment = useMutation({
    mutationFn: async (comment: string) =>
      (await api.post(`/ai-review/${contractId}/${role}/comments`, { comment })).data as Report,
    onSuccess: (updated) => {
      applyReport(updated);
      toast.success("Reviewer comment saved.");
    },
    onError: (e) => toast.error(getErrorMessage(e, "Could not save the comment")),
  });

  const markReviewed = useMutation({
    mutationFn: async (comment: string) =>
      (
        await api.post(`/ai-review/${contractId}/${role}/mark-reviewed`, {
          comment: comment || null,
        })
      ).data as Report,
    onSuccess: (updated) => {
      applyReport(updated);
      toast.success("Report marked as reviewed.");
    },
    onError: (e) => toast.error(getErrorMessage(e, "Could not mark the report reviewed")),
  });

  const canGenerate = user?.role === "admin" || user?.role === "contract_user";
  const canAct = Boolean(report) && (user?.role === "admin" || user?.role === report?.reviewer_role);
  const activeTab = ROLE_TABS.find((tab) => tab.role === role) ?? ROLE_TABS[0];
  const totalFindings = report?.findings.length ?? 0;

  const startEdit = (finding: Finding, status: "CORRECTED" | "ESCALATED") => {
    setEditor({ finding, status });
    setEditorComment(finding.reviewer_comment ?? "");
    setEditorCorrection(status === "CORRECTED" ? finding.corrected_text ?? "" : "");
  };

  const submitEditor = () => {
    if (!editor) return;
    if (!editorComment.trim() && !editorCorrection.trim()) {
      toast.error(
        editor.status === "ESCALATED"
          ? "A reason is required to escalate a finding."
          : "Add a comment or corrected text."
      );
      return;
    }
    updateFinding.mutate({
      finding: editor.finding,
      status: editor.status,
      comment: editorComment.trim(),
      corrected: editorCorrection.trim(),
    });
  };

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-20 text-sm text-slate-500">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
        Loading AI review reports…
      </div>
    );
  }

  if (error) {
    return (
      <div className="rounded-xl border border-rose-200 bg-rose-50 p-5 text-sm text-rose-700">
        <div className="flex items-center gap-2 font-semibold">
          <XCircle className="h-4 w-4" /> AI review reports unavailable
        </div>
        <p className="mt-1 text-xs">{getErrorMessage(error, "Could not load AI review reports.")}</p>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
            <Sparkles className="h-4 w-4 text-brand-600" />
            AI review reports
            <span className="rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-[10px] font-medium text-slate-500">
              decision support only
            </span>
          </div>
          <p className="mt-1 max-w-2xl text-xs text-slate-500">
            Each role has its own evidence-backed review. AI findings never approve, reject or
            submit a contract; final decisions remain with the authorized human reviewer in the
            sequential approval workflow.
          </p>
        </div>
        {canGenerate && (
          <button
            type="button"
            className="btn btn-secondary text-xs"
            onClick={() => generate.mutate()}
            disabled={generate.isPending}
          >
            {generate.isPending ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <RefreshCw className="h-3.5 w-3.5" />
            )}
            {reports.length ? "Regenerate reports" : "Generate AI reports"}
          </button>
        )}
      </div>

      <div className="flex flex-wrap gap-2 rounded-xl border border-slate-200 bg-slate-50/70 p-2">
        {ROLE_TABS.map((tab) => {
          const item = reports.find((candidate) => candidate.reviewer_role === tab.role);
          const selected = role === tab.role;
          return (
            <button
              key={tab.role}
              type="button"
              onClick={() => setRole(tab.role)}
              className={cn(
                "inline-flex items-center gap-2 rounded-lg border px-3 py-2 text-xs font-medium transition",
                selected
                  ? "border-brand-600 bg-white text-brand-700 shadow-sm"
                  : "border-transparent text-slate-600 hover:bg-white hover:text-slate-900"
              )}
            >
              <span className={cn("h-2 w-2 rounded-full", tabDot(item))} />
              {tab.label}
              {item && (
                <span className="rounded-full bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">
                  {item.findings.length}
                </span>
              )}
            </button>
          );
        })}
      </div>

      {!report ? (
        <div className="rounded-xl border border-dashed border-slate-300 bg-slate-50/60 p-8 text-center">
          <HelpCircle className="mx-auto h-9 w-9 text-slate-300" />
          <div className="mt-2 text-sm font-semibold text-slate-700">
            {activeTab.label} is not evaluated yet
          </div>
          <p className="mx-auto mt-1 max-w-md text-xs text-slate-500">
            No persisted AI review report exists for this role. Reports are generated after the
            document analysis completes, or on demand by the contract owner or an administrator.
          </p>
          {canGenerate && (
            <button
              type="button"
              onClick={() => generate.mutate()}
              disabled={generate.isPending}
              className="btn btn-primary mt-4 inline-flex items-center gap-2 text-xs"
            >
              {generate.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Sparkles className="h-3.5 w-3.5" />
              )}
              Generate all four reports
            </button>
          )}
        </div>
      ) : (
        <>
          <div className="card p-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-base font-semibold text-slate-900">
                    {report.role_label} AI review
                  </h3>
                  <span className={cn("badge text-[11px]", riskColor(report.risk_level))}>
                    Risk: {report.risk_level.toUpperCase()}
                  </span>
                  <HumanStatusBadge status={report.status} />
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-500">
                  {(report.contract_title || report.contract_number) && (
                    <span className="font-medium text-slate-600">
                      {[report.contract_title, report.contract_number].filter(Boolean).join(" · ")}
                    </span>
                  )}
                  <span>Generated {formatDateTime(report.generated_at)}</span>
                  <span>·</span>
                  <span>{totalFindings} findings</span>
                  <span>·</span>
                  <span>Model {report.model || "deterministic hybrid"}</span>
                  {report.version_id && (
                    <>
                      <span>·</span>
                      <span className="font-mono">version {report.version_id.slice(0, 8)}</span>
                    </>
                  )}
                </div>
              </div>
              <div className="min-w-[130px] rounded-lg border border-slate-200 bg-slate-50 px-3 py-2">
                <div className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
                  AI confidence
                </div>
                <div className="mt-1 flex items-center gap-2">
                  <span className="text-lg font-bold text-slate-900">
                    {confidencePct(report.confidence)}
                  </span>
                  <div className="h-1.5 w-16 overflow-hidden rounded-full bg-slate-200">
                    <div
                      className={cn(
                        "h-full rounded-full",
                        report.confidence < 0.6 ? "bg-amber-500" : "bg-emerald-500"
                      )}
                      style={{ width: `${Math.round(report.confidence * 100)}%` }}
                    />
                  </div>
                </div>
              </div>
            </div>

            {report.confidence < 0.6 && (
              <div className="mt-3 flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                <span>
                  This report has low overall confidence because some checks lack supporting
                  evidence. Verify those findings manually before relying on them.
                </span>
              </div>
            )}

            <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
              {(["pass", "warning", "fail", "not_evaluated"] as FindingResult[]).map((key) => {
                const meta = RESULT_META[key];
                return (
                  <div key={key} className="rounded-lg border border-slate-200 bg-white p-3">
                    <div className="flex items-center gap-1.5 text-[10px] font-medium uppercase tracking-wide text-slate-500">
                      <span className={cn("h-1.5 w-1.5 rounded-full", meta.badge.split(" ")[0])} />
                      {meta.label}
                    </div>
                    <div className="mt-1 text-xl font-bold text-slate-900">
                      {report.stats?.[key] ?? 0}
                    </div>
                  </div>
                );
              })}
            </div>

            <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50/70 p-4">
              <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                Overall assessment
              </div>
              <p className="mt-1 text-sm leading-relaxed text-slate-700">
                {report.overall_assessment || "Not specified."}
              </p>
              {report.summary && (
                <div className="mt-3 border-t border-slate-200 pt-3">
                  <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                    Review summary
                  </div>
                  <p className="mt-1 text-sm leading-relaxed text-slate-700">{report.summary}</p>
                </div>
              )}
            </div>
          </div>

          <div className="space-y-5">
            {(["fail", "warning", "pass", "not_evaluated"] as FindingResult[]).map((result) => {
              const findings = report.findings.filter((finding) => finding.result === result);
              if (!findings.length) return null;
              const meta = RESULT_META[result];
              const Icon = meta.icon;
              return (
                <section key={result}>
                  <div className="mb-2 flex items-center gap-2">
                    <Icon className={cn("h-4 w-4", meta.iconColor)} />
                    <h4 className="text-sm font-semibold text-slate-900">{meta.label} checks</h4>
                    <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-medium text-slate-500">
                      {findings.length}
                    </span>
                  </div>
                  <div className="space-y-3">
                    {findings.map((finding) => {
                      const lowConfidence = finding.confidence < 0.6;
                      const isEditing = editor?.finding.id === finding.id;
                      return (
                        <article
                          key={finding.id}
                          className={cn(
                            "rounded-lg border border-slate-200 border-l-4 bg-white p-4",
                            meta.border
                          )}
                        >
                          <div className="flex flex-wrap items-start justify-between gap-2">
                            <div className="min-w-0">
                              <div className="flex flex-wrap items-center gap-2">
                                <span className={cn("badge text-[10px]", meta.badge)}>
                                  {meta.label}
                                </span>
                                <span className="text-sm font-semibold text-slate-900">
                                  {finding.clause_name || "Not specified"}
                                </span>
                                {finding.severity !== "low" && (
                                  <span
                                    className={cn(
                                      "badge text-[10px]",
                                      severityColor(finding.severity)
                                    )}
                                  >
                                    {finding.severity}
                                  </span>
                                )}
                                {lowConfidence && (
                                  <span className="badge border-amber-200 bg-amber-50 text-[10px] text-amber-800">
                                    Low confidence — verify manually
                                  </span>
                                )}
                              </div>
                              <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-500">
                                <span>Confidence {confidencePct(finding.confidence)}</span>
                                <span>·</span>
                                <span>
                                  {finding.page_number != null
                                    ? `PDF page ${finding.page_number}`
                                    : "Page not available"}
                                </span>
                                <span>·</span>
                                <span className="font-mono text-[10px]">{finding.finding_type}</span>
                              </div>
                            </div>
                            <HumanStatusBadge status={finding.human_review_status} />
                          </div>

                          <p className="mt-2 text-sm leading-relaxed text-slate-700">
                            {finding.description}
                          </p>

                          <div
                            className={cn(
                              "mt-3 rounded-md border p-3",
                              /not specified/i.test(finding.evidence_text || "")
                                ? "border-amber-200 bg-amber-50/60"
                                : "border-slate-200 bg-slate-50"
                            )}
                          >
                            <div className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                              Supporting contract text
                            </div>
                            <blockquote className="mt-1 whitespace-pre-wrap text-xs leading-relaxed text-slate-700">
                              {finding.evidence_text || "Not specified in the contract."}
                            </blockquote>
                          </div>

                          {finding.recommendation && (
                            <div className="mt-3 rounded-md border border-indigo-200 bg-indigo-50/60 p-3 text-xs text-indigo-950">
                              <span className="font-semibold">Recommended action: </span>
                              {finding.recommendation}
                            </div>
                          )}

                          {(finding.reviewer_comment ||
                            finding.corrected_text ||
                            finding.human_review_status !== "PENDING_REVIEW") && (
                            <div className="mt-3 rounded-md border border-sky-200 bg-sky-50/50 p-3 text-xs text-slate-700">
                              <div className="flex flex-wrap items-center gap-2">
                                <span className="font-semibold text-sky-900">
                                  Human reviewer feedback
                                </span>
                                <HumanStatusBadge status={finding.human_review_status} />
                                {finding.reviewed_by_name && (
                                  <span className="text-[11px] text-slate-500">
                                    by {finding.reviewed_by_name}
                                  </span>
                                )}
                                {finding.reviewed_at && (
                                  <span className="text-[11px] text-slate-500">
                                    · {formatDateTime(finding.reviewed_at)}
                                  </span>
                                )}
                              </div>
                              {finding.reviewer_comment && (
                                <p className="mt-1.5">{finding.reviewer_comment}</p>
                              )}
                              {finding.corrected_text && (
                                <p className="mt-1.5">
                                  <span className="font-semibold">Correction: </span>
                                  {finding.corrected_text}
                                </p>
                              )}
                            </div>
                          )}

                          {canAct && (
                            <div className="mt-3 flex flex-wrap gap-2 border-t border-slate-100 pt-3">
                              <button
                                type="button"
                                className="btn btn-secondary text-[11px] text-emerald-700"
                                disabled={
                                  updateFinding.isPending ||
                                  finding.human_review_status === "ACCEPTED"
                                }
                                onClick={() =>
                                  updateFinding.mutate({
                                    finding,
                                    status: "ACCEPTED",
                                  })
                                }
                              >
                                <CheckCircle2 className="h-3.5 w-3.5" /> Accept AI finding
                              </button>
                              <button
                                type="button"
                                className="btn btn-secondary text-[11px]"
                                onClick={() => startEdit(finding, "CORRECTED")}
                              >
                                <ClipboardCheck className="h-3.5 w-3.5" /> Correct AI finding
                              </button>
                              <button
                                type="button"
                                className="btn btn-secondary text-[11px] text-rose-700"
                                onClick={() => startEdit(finding, "ESCALATED")}
                              >
                                <AlertTriangle className="h-3.5 w-3.5" /> Escalate
                              </button>
                              <button
                                type="button"
                                className="btn btn-ghost text-[11px]"
                                disabled={
                                  updateFinding.isPending ||
                                  finding.human_review_status === "REVIEWED"
                                }
                                onClick={() =>
                                  updateFinding.mutate({
                                    finding,
                                    status: "REVIEWED",
                                  })
                                }
                              >
                                <BadgeCheck className="h-3.5 w-3.5" /> Mark finding reviewed
                              </button>
                            </div>
                          )}

                          {isEditing && editor && (
                            <div className="mt-3 rounded-lg border border-brand-200 bg-brand-50/30 p-3">
                              <div className="text-xs font-semibold text-slate-800">
                                {editor.status === "CORRECTED"
                                  ? "Correct this AI finding"
                                  : "Escalate this AI finding"}
                              </div>
                              <textarea
                                rows={3}
                                className="input mt-2 w-full resize-none p-2 text-xs"
                                placeholder={
                                  editor.status === "CORRECTED"
                                    ? "What is incorrect, and what should the reviewer rely on?"
                                    : "Why does this need escalation?"
                                }
                                value={editorComment}
                                onChange={(event) => setEditorComment(event.target.value)}
                              />
                              {editor.status === "CORRECTED" && (
                                <textarea
                                  rows={2}
                                  className="input mt-2 w-full resize-none p-2 text-xs"
                                  placeholder="Corrected text or explanation (optional if a comment is provided)"
                                  value={editorCorrection}
                                  onChange={(event) => setEditorCorrection(event.target.value)}
                                />
                              )}
                              {editor.status === "CORRECTED" && editor.finding.corrected_text && (
                                <div className="mt-1 text-[10px] text-slate-500">
                                  Existing correction: {editor.finding.corrected_text}
                                </div>
                              )}
                              <div className="mt-2 flex justify-end gap-2">
                                <button
                                  type="button"
                                  className="btn btn-ghost text-xs"
                                  onClick={() => setEditor(null)}
                                >
                                  Cancel
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-primary text-xs"
                                  onClick={submitEditor}
                                  disabled={updateFinding.isPending}
                                >
                                  {updateFinding.isPending ? "Saving…" : "Save review action"}
                                </button>
                              </div>
                            </div>
                          )}
                        </article>
                      );
                    })}
                  </div>
                </section>
              );
            })}

            {totalFindings === 0 && (
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-6 text-center text-sm text-slate-500">
                No findings were generated for this role.
              </div>
            )}
          </div>

          {canAct && (
            <div className="card border-brand-200 bg-brand-50/20 p-5">
              <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
                <MessageSquare className="h-4 w-4 text-brand-600" />
                Report-level reviewer actions
              </div>
              <p className="mt-1 text-xs text-slate-500">
                These actions update this AI review report and the audit trail. They do not
                approve, reject or submit the contract.
              </p>
              <textarea
                rows={3}
                className="input mt-3 w-full resize-none p-2 text-xs"
                placeholder="Add a reviewer comment for this report…"
                value={reportComment}
                onChange={(event) => setReportComment(event.target.value)}
              />
              <div className="mt-2 flex flex-wrap justify-end gap-2">
                <button
                  type="button"
                  className="btn btn-secondary text-xs"
                  onClick={() => saveComment.mutate(reportComment.trim())}
                  disabled={!reportComment.trim() || saveComment.isPending}
                >
                  <MessageSquare className="h-3.5 w-3.5" />
                  {saveComment.isPending ? "Saving…" : "Add reviewer comment"}
                </button>
                <button
                  type="button"
                  className="btn btn-primary text-xs"
                  onClick={() => markReviewed.mutate(reportComment.trim())}
                  disabled={report.status === "REVIEWED" || markReviewed.isPending}
                >
                  <BadgeCheck className="h-3.5 w-3.5" />
                  {report.status === "REVIEWED"
                    ? "Report reviewed"
                    : markReviewed.isPending
                    ? "Saving…"
                    : "Mark as reviewed"}
                </button>
              </div>
              {report.reviewed_by_name && (
                <div className="mt-2 text-[11px] text-slate-500">
                  Last human action: {report.reviewed_by_name}
                  {report.reviewed_at ? ` · ${formatDateTime(report.reviewed_at)}` : ""}
                </div>
              )}
            </div>
          )}
        </>
      )}

      <div className="rounded-xl border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <div className="rounded-lg bg-slate-100 p-2 text-slate-600">
              <ShieldCheck className="h-5 w-5" />
            </div>
            <div>
              <div className="text-sm font-semibold text-slate-900">
                Final approval is separate from this AI review
              </div>
              <p className="mt-1 max-w-2xl text-xs leading-relaxed text-slate-500">
                Only the authorized reviewer for the currently active stage can approve, request
                changes or reject. The sequential Legal → Manager → Finance → Compliance workflow
                and the requirement for a comment on changes or rejection are unchanged.
              </p>
            </div>
          </div>
          {onOpenApprovals && (
            <button
              type="button"
              className="btn btn-secondary text-xs"
              onClick={onOpenApprovals}
            >
              Open approval step <ArrowRight className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
