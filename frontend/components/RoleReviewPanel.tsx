"use client";

import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ClipboardCheck,
  Loader2,
  Lock,
  Sparkles,
  XCircle,
} from "lucide-react";
import { api, getErrorMessage, useAuth } from "@/lib/api";
import { cn, formatDateTime, roleLabel, severityColor } from "@/lib/utils";

const REVIEW_ROLES = ["legal", "manager", "finance", "compliance_security"] as const;
type ReviewRole = (typeof REVIEW_ROLES)[number];
type CheckStatus = "pass" | "attention" | "fail";
type Decision = "approved" | "changes_requested" | "rejected";

type ReviewEvidence = {
  kind: string;
  label: string;
  detail?: string | null;
  page?: number | null;
  clause_id?: string | null;
  severity?: string | null;
  recommendation?: string | null;
};

type ReviewCheck = {
  id: string;
  label: string;
  question: string;
  status: CheckStatus;
  severity: "blocking" | "advisory";
  finding: string;
  evidence: ReviewEvidence[];
  recommendation?: string | null;
};

type FocusRisk = {
  id: string;
  title: string;
  severity: string;
  score_total: number;
  description: string;
  recommendation?: string | null;
  source_excerpt?: string | null;
  source_page?: number | null;
  finding_type?: string | null;
};

type ReviewPacket = {
  contract_id: string;
  role: ReviewRole;
  role_label: string;
  contract_title: string;
  contract_number: string;
  status: string;
  risk_level: string;
  risk_score: number;
  value_amount: number | null;
  value_currency: string | null;
  counterparty: string | null;
  analysis_ready: boolean;
  generated_at: string;
  summary: {
    readiness_score: number;
    recommendation: "proceed" | "review" | "block";
    headline: string;
    passed: number;
    attention: number;
    failed: number;
    total: number;
    blockers: string[];
    warnings: string[];
  };
  checks: ReviewCheck[];
  focus_risks: FocusRisk[];
  review: {
    decision: string;
    comments?: string | null;
    reviewer_name?: string | null;
    reviewer_role?: string | null;
    updated_at: string;
    checklist?: { id: string; acknowledged?: boolean; note?: string }[];
  } | null;
  approval_step: {
    id: string;
    step_name: string;
    decision: string;
    due_at?: string | null;
    decided_at?: string | null;
    comments?: string | null;
  } | null;
  can_submit: boolean;
  is_own_role: boolean;
  approval_applied?: boolean;
  approval_note?: string | null;
};

const STATUS_META: Record<CheckStatus, { label: string; badge: string }> = {
  pass: { label: "Passed", badge: "bg-emerald-50 text-emerald-700 border-emerald-200" },
  attention: { label: "Needs attention", badge: "bg-amber-50 text-amber-700 border-amber-200" },
  fail: { label: "Blocking", badge: "bg-rose-50 text-rose-700 border-rose-200" },
};

const RECOMMENDATION_META = {
  proceed: {
    title: "Ready to proceed",
    cls: "border-emerald-200 bg-emerald-50 text-emerald-900",
    bar: "bg-emerald-500",
  },
  review: {
    title: "Reviewer judgement needed",
    cls: "border-amber-200 bg-amber-50 text-amber-900",
    bar: "bg-amber-500",
  },
  block: {
    title: "Blocking issues found",
    cls: "border-rose-200 bg-rose-50 text-rose-900",
    bar: "bg-rose-500",
  },
};

const DECISIONS: {
  value: Decision;
  label: string;
  noun: string;
  active: string;
}[] = [
  {
    value: "approved",
    label: "Approve",
    noun: "approval",
    active: "border-emerald-500 bg-emerald-50 text-emerald-700",
  },
  {
    value: "changes_requested",
    label: "Request changes",
    noun: "change request",
    active: "border-amber-500 bg-amber-50 text-amber-700",
  },
  {
    value: "rejected",
    label: "Reject",
    noun: "rejection",
    active: "border-rose-500 bg-rose-50 text-rose-700",
  },
];

function decisionMeta(decision?: string | null) {
  return DECISIONS.find((d) => d.value === decision);
}

function StatusIcon({ status }: { status: CheckStatus }) {
  if (status === "pass") return <CheckCircle2 className="h-5 w-5 shrink-0 text-emerald-500" />;
  if (status === "fail") return <XCircle className="h-5 w-5 shrink-0 text-rose-500" />;
  return <AlertTriangle className="h-5 w-5 shrink-0 text-amber-500" />;
}

export default function RoleReviewPanel({ contractId }: { contractId: string }) {
  const { user } = useAuth();
  const qc = useQueryClient();
  const isAdmin = user?.role === "admin";
  const isExecutive = user?.role === "executive";

  const allowedRoles = useMemo<ReviewRole[]>(() => {
    if (isAdmin || isExecutive) return [...REVIEW_ROLES];
    return REVIEW_ROLES.filter((r) => r === user?.role);
  }, [isAdmin, isExecutive, user?.role]);

  const [role, setRole] = useState<ReviewRole>(() =>
    REVIEW_ROLES.includes(user?.role as ReviewRole) ? (user!.role as ReviewRole) : "legal"
  );
  const [ack, setAck] = useState<Record<string, boolean>>({});
  const [decision, setDecision] = useState<Decision | null>(null);
  const [comments, setComments] = useState("");

  useEffect(() => {
    if (allowedRoles.length && !allowedRoles.includes(role)) {
      setRole(allowedRoles[0]);
    }
  }, [allowedRoles, role]);

  const { data: packet, isLoading, error } = useQuery<ReviewPacket>({
    queryKey: ["role-review", contractId, role],
    queryFn: async () => (await api.get(`/reviews/${contractId}/${role}`)).data,
    enabled: Boolean(contractId && role),
    retry: false,
  });

  useEffect(() => {
    const saved = packet?.review?.checklist ?? [];
    const next: Record<string, boolean> = {};
    saved.forEach((item) => {
      if (item?.id) next[item.id] = Boolean(item.acknowledged);
    });
    setAck(next);
    setDecision(null);
    setComments("");
  }, [packet?.role, packet?.review?.updated_at]);

  const submit = useMutation({
    mutationFn: async (payload: {
      decision: Decision;
      comments: string;
      checklist: { id: string; acknowledged: boolean }[];
    }) => (await api.post(`/reviews/${contractId}/${role}`, payload)).data as ReviewPacket,
    onSuccess: (data) => {
      qc.setQueryData(["role-review", contractId, role], data);
      qc.invalidateQueries({ queryKey: ["contract", contractId] });
      qc.invalidateQueries({ queryKey: ["approvals", contractId] });
      qc.invalidateQueries({ queryKey: ["analytics-overview"] });
      setDecision(null);
      setComments("");
      toast.success(
        data.approval_applied
          ? "Review recorded and your approval step completed."
          : "Review recorded."
      );
      if (data.approval_note) {
        toast(data.approval_note, { icon: "⚠️" });
      }
    },
    onError: (e) => toast.error(getErrorMessage(e, "Could not record review")),
  });

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-20 text-sm text-slate-500">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
        Building the pre-review packet…
      </div>
    );
  }

  if (error || !packet) {
    return (
      <div className="rounded-xl border border-rose-200 bg-rose-50 p-5 text-sm text-rose-700">
        <div className="flex items-center gap-2 font-semibold">
          <XCircle className="h-4 w-4" />
          Review packet unavailable
        </div>
        <p className="mt-1 text-xs">{getErrorMessage(error, "Could not load this review packet.")}</p>
      </div>
    );
  }

  const recommendation =
    RECOMMENDATION_META[packet.summary.recommendation] ?? RECOMMENDATION_META.review;
  const requiresComment = decision === "changes_requested" || decision === "rejected";
  const canSubmit =
    packet.can_submit &&
    Boolean(decision) &&
    (!requiresComment || comments.trim().length > 0) &&
    !submit.isPending;
  const savedDecision = decisionMeta(packet.review?.decision);
  const step = packet.approval_step;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
          <ClipboardCheck className="h-4 w-4 text-brand-600" />
          Role review workspace
          {(isAdmin || isExecutive) && (
            <span className="text-[11px] font-medium text-slate-400">
              {isAdmin ? "admin view" : "read-only"}
            </span>
          )}
        </div>
        {(isAdmin || isExecutive) && (
          <div className="flex flex-wrap gap-1.5">
            {REVIEW_ROLES.map((r) => (
              <button
                key={r}
                type="button"
                onClick={() => setRole(r)}
                className={cn(
                  "rounded-full border px-3 py-1 text-xs font-medium transition",
                  role === r
                    ? "border-brand-600 bg-brand-600 text-white"
                    : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                )}
              >
                {roleLabel(r)}
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Packet summary */}
      <div className="card p-5">
        <div className="flex flex-col gap-5 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0">
            <div className="section-title">Pre-review packet</div>
            <h2 className="mt-1 text-lg font-semibold text-slate-900">
              {packet.role_label} review
            </h2>
            <p className="mt-1 max-w-2xl text-sm leading-relaxed text-slate-500">
              The AI analysis of this contract has been converted into {packet.summary.total}{" "}
              role-specific checks. Confirm each one, review the cited evidence, then record your
              decision.
            </p>
          </div>
          <div className="w-full shrink-0 sm:w-52">
            <div className="flex items-baseline justify-between">
              <span className="text-xs font-medium text-slate-500">Readiness</span>
              <span className="text-2xl font-bold text-slate-900">
                {packet.summary.readiness_score}
                <span className="ml-0.5 text-xs font-medium text-slate-400">/100</span>
              </span>
            </div>
            <div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-100">
              <div
                className={cn("h-full rounded-full transition-all", recommendation.bar)}
                style={{ width: `${Math.min(100, Math.max(0, packet.summary.readiness_score))}%` }}
              />
            </div>
            <div className="mt-2 text-[11px] text-slate-400">
              Generated {formatDateTime(packet.generated_at)}
            </div>
          </div>
        </div>

        <div className={cn("mt-4 rounded-xl border px-4 py-3", recommendation.cls)}>
          <div className="flex items-start gap-2.5">
            {packet.summary.recommendation === "proceed" ? (
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
            ) : packet.summary.recommendation === "block" ? (
              <XCircle className="mt-0.5 h-4 w-4 shrink-0" />
            ) : (
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            )}
            <div>
              <div className="text-sm font-semibold">{recommendation.title}</div>
              <div className="mt-0.5 text-xs leading-relaxed opacity-90">
                {packet.summary.headline}
              </div>
            </div>
          </div>
        </div>

        <div className="mt-4 grid grid-cols-3 gap-2">
          {[
            { label: "Passed", value: packet.summary.passed, cls: "text-emerald-700" },
            { label: "Needs attention", value: packet.summary.attention, cls: "text-amber-700" },
            { label: "Blocking", value: packet.summary.failed, cls: "text-rose-700" },
          ].map((stat) => (
            <div key={stat.label} className="rounded-lg border border-slate-200 bg-slate-50/70 px-3 py-2">
              <div className={cn("text-xl font-bold", stat.cls)}>{stat.value}</div>
              <div className="text-[11px] font-medium text-slate-500">{stat.label}</div>
            </div>
          ))}
        </div>

        {!packet.analysis_ready && (
          <div className="mt-4 flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2.5 text-xs text-amber-800">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            AI analysis has not produced clauses for this contract yet. The checklist below cannot
            cite evidence until analysis completes.
          </div>
        )}
      </div>

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_360px]">
        {/* Checklist */}
        <div className="space-y-3">
          <div className="flex items-center justify-between px-1">
            <h3 className="text-sm font-semibold text-slate-900">What to verify</h3>
            <span className="text-[11px] font-medium text-slate-400">
              {Object.values(ack).filter(Boolean).length}/{packet.checks.length} reviewed
            </span>
          </div>

          {packet.checks.map((check) => {
            const meta = STATUS_META[check.status];
            return (
              <div
                key={check.id}
                className={cn(
                  "rounded-xl border bg-white p-4 shadow-sm transition",
                  check.status === "fail"
                    ? "border-rose-200"
                    : check.status === "attention"
                    ? "border-amber-200"
                    : "border-slate-200"
                )}
              >
                <div className="flex items-start gap-3">
                  <StatusIcon status={check.status} />
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h4 className="text-sm font-semibold text-slate-900">{check.label}</h4>
                      <span className={cn("badge", meta.badge)}>{meta.label}</span>
                      {check.severity === "blocking" && (
                        <span className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                          blocking check
                        </span>
                      )}
                    </div>
                    <p className="mt-1 text-xs leading-relaxed text-slate-500">{check.question}</p>
                    <p className="mt-2 text-sm leading-relaxed text-slate-700">{check.finding}</p>

                    {check.evidence.length > 0 && (
                      <details className="group mt-3 rounded-lg border border-slate-200 bg-slate-50/70">
                        <summary className="flex cursor-pointer list-none items-center gap-1.5 px-3 py-2 text-xs font-medium text-slate-600">
                          <ChevronDown className="h-3.5 w-3.5 transition group-open:rotate-180" />
                          Evidence ({check.evidence.length})
                        </summary>
                        <div className="space-y-2 px-3 pb-3">
                          {check.evidence.map((evidence, index) => (
                            <div
                              key={`${check.id}-${index}`}
                              className="rounded-md border border-slate-200 bg-white p-2.5"
                            >
                              <div className="flex items-start justify-between gap-2">
                                <span className="text-[11px] font-semibold text-slate-700">
                                  {evidence.label}
                                </span>
                                {evidence.page != null && (
                                  <span className="shrink-0 text-[10px] text-slate-400">
                                    page {evidence.page}
                                  </span>
                                )}
                              </div>
                              {evidence.detail && (
                                <p className="mt-1 line-clamp-4 text-xs leading-relaxed text-slate-600">
                                  {evidence.detail}
                                </p>
                              )}
                              {evidence.recommendation && (
                                <p className="mt-1.5 text-[11px] leading-relaxed text-amber-700">
                                  Recommendation: {evidence.recommendation}
                                </p>
                              )}
                            </div>
                          ))}
                        </div>
                      </details>
                    )}

                    {check.recommendation && (
                      <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs leading-relaxed text-amber-900">
                        <span className="font-semibold">Suggested action:</span>{" "}
                        {check.recommendation}
                      </div>
                    )}

                    <label className="mt-3 inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-slate-600">
                      <input
                        type="checkbox"
                        checked={Boolean(ack[check.id])}
                        onChange={(e) =>
                          setAck((current) => ({ ...current, [check.id]: e.target.checked }))
                        }
                        className="h-3.5 w-3.5 rounded border-slate-300 text-brand-600 focus:ring-brand-500"
                      />
                      Mark as reviewed
                    </label>
                  </div>
                </div>
              </div>
            );
          })}
        </div>

        {/* Predicted issues and decision */}
        <div className="space-y-5">
          <div className="card p-5">
            <div className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-brand-500" />
              <h3 className="text-sm font-semibold text-slate-900">
                Predicted issues for {packet.role_label}
              </h3>
            </div>
            <p className="mt-1 text-xs leading-relaxed text-slate-500">
              Highest-signal findings from the hybrid risk engine in this role&apos;s remit.
            </p>

            {packet.focus_risks.length === 0 ? (
              <div className="mt-3 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2.5 text-xs text-emerald-800">
                No role-specific risk findings were detected.
              </div>
            ) : (
              <div className="mt-3 space-y-2.5">
                {packet.focus_risks.map((risk) => (
                  <div key={risk.id || risk.title} className="rounded-lg border border-slate-200 p-3">
                    <div className="flex items-start justify-between gap-2">
                      <div className="text-xs font-semibold leading-snug text-slate-800">
                        {risk.title}
                      </div>
                      <span className={cn("badge shrink-0", severityColor(risk.severity))}>
                        {risk.severity}
                      </span>
                    </div>
                    <p className="mt-1.5 line-clamp-2 text-[11px] leading-relaxed text-slate-600">
                      {risk.description}
                    </p>
                    <div className="mt-1.5 flex items-center gap-2 text-[10px] text-slate-400">
                      <span>score {risk.score_total.toFixed(1)}</span>
                      {risk.source_page != null && <span>· page {risk.source_page}</span>}
                    </div>
                    {risk.recommendation && (
                      <p className="mt-1.5 text-[11px] leading-relaxed text-amber-700">
                        {risk.recommendation}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="card p-5">
            <div className="flex items-center gap-2">
              <ClipboardCheck className="h-4 w-4 text-brand-500" />
              <h3 className="text-sm font-semibold text-slate-900">Your review</h3>
            </div>

            {packet.review && savedDecision && (
              <div className="mt-3 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2.5">
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="font-semibold text-slate-800">
                    Recorded: {savedDecision.label}
                  </span>
                  <span className="text-slate-500">
                    by {packet.review.reviewer_name || "reviewer"} ·{" "}
                    {formatDateTime(packet.review.updated_at)}
                  </span>
                </div>
                {packet.review.comments && (
                  <p className="mt-1 text-xs italic leading-relaxed text-slate-600">
                    &ldquo;{packet.review.comments}&rdquo;
                  </p>
                )}
              </div>
            )}

            {step && (
              <div
                className={cn(
                  "mt-3 rounded-lg border px-3 py-2.5 text-xs leading-relaxed",
                  step.decision === "pending"
                    ? "border-amber-200 bg-amber-50 text-amber-800"
                    : step.decision === "not_started"
                    ? "border-slate-200 bg-slate-50 text-slate-600"
                    : "border-slate-200 bg-slate-50 text-slate-600"
                )}
              >
                <div className="flex items-center gap-1.5 font-semibold">
                  {step.decision === "not_started" && <Lock className="h-3 w-3" />}
                  {step.step_name}
                  {step.decision === "pending" ? " is your active approval step" : ""}
                </div>
                {step.decision === "pending" && (
                  <p className="mt-1">
                    Recording a decision here also completes this approval step.
                    {step.due_at ? ` Due ${formatDateTime(step.due_at)}.` : ""}
                  </p>
                )}
                {step.decision === "not_started" && (
                  <p className="mt-1">
                    This step is locked until the earlier approval steps are complete. Your review
                    is still saved on the contract.
                  </p>
                )}
                {!["pending", "not_started"].includes(step.decision) && (
                  <p className="mt-1 capitalize">
                    Step already decided: {step.decision.replace(/_/g, " ")}.
                  </p>
                )}
              </div>
            )}

            {packet.can_submit ? (
              <div className="mt-4 space-y-3">
                {!packet.is_own_role && (
                  <div className="rounded-lg border border-brand-200 bg-brand-50 px-3 py-2 text-[11px] text-brand-800">
                    Admin override: this decision is recorded as a {packet.role_label} review.
                  </div>
                )}

                <div className="grid grid-cols-1 gap-2 sm:grid-cols-3 lg:grid-cols-1">
                  {DECISIONS.map((option) => (
                    <button
                      key={option.value}
                      type="button"
                      onClick={() => setDecision(option.value)}
                      className={cn(
                        "rounded-lg border px-3 py-2 text-xs font-semibold transition",
                        decision === option.value
                          ? option.active
                          : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                      )}
                    >
                      {option.label}
                    </button>
                  ))}
                </div>

                <textarea
                  rows={3}
                  value={comments}
                  onChange={(e) => setComments(e.target.value)}
                  placeholder={
                    requiresComment
                      ? "Reason for the change request or rejection (required)…"
                      : "Optional review notes…"
                  }
                  className="input resize-none text-xs"
                />

                <button
                  type="button"
                  onClick={() =>
                    decision &&
                    submit.mutate({
                      decision,
                      comments: comments.trim(),
                      checklist: packet.checks.map((check) => ({
                        id: check.id,
                        acknowledged: Boolean(ack[check.id]),
                      })),
                    })
                  }
                  disabled={!canSubmit}
                  className="btn btn-primary w-full justify-center"
                >
                  {submit.isPending ? (
                    <>
                      <Loader2 className="h-4 w-4 animate-spin" />
                      Recording…
                    </>
                  ) : (
                    <>
                      <ClipboardCheck className="h-4 w-4" />
                      {decision
                        ? `Record ${DECISIONS.find((d) => d.value === decision)?.noun}`
                        : "Select a decision"}
                    </>
                  )}
                </button>

                <p className="text-[11px] leading-relaxed text-slate-400">
                  The decision, comments and checklist acknowledgement are written to the audit
                  chain.
                </p>
              </div>
            ) : (
              <div className="mt-4 flex items-start gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs leading-relaxed text-slate-600">
                <Lock className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-400" />
                {isExecutive
                  ? "Executives have read-only access to review packets."
                  : `Only the ${packet.role_label} reviewer or an administrator can record this decision.`}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
