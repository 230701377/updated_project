"use client";

import { Check, Clock, Loader2, X, RotateCcw } from "lucide-react";
import {
  MILESTONE_STYLES,
  TrackingMilestone,
  formatTrackingDate,
  milestoneLabel,
} from "@/lib/tracking";

function StageIcon({ status }: { status: TrackingMilestone["status"] }) {
  const style = MILESTONE_STYLES[status];
  if (style.icon === "check") return <Check className="h-3.5 w-3.5 text-white" strokeWidth={3} />;
  if (style.icon === "active") return <Loader2 className="h-3.5 w-3.5 text-white animate-spin" />;
  if (style.icon === "rejected") return <X className="h-3.5 w-3.5 text-white" strokeWidth={3} />;
  if (style.icon === "changes") return <RotateCcw className="h-3.5 w-3.5 text-white" strokeWidth={3} />;
  return <Clock className="h-3 w-3 text-slate-400" />;
}

export default function TrackingTimeline({
  milestones,
}: {
  milestones: TrackingMilestone[];
}) {
  if (!milestones.length) {
    return (
      <div className="text-sm text-slate-500 py-8 text-center">
        No lifecycle events recorded yet.
      </div>
    );
  }

  return (
    <ol className="relative">
      {milestones.map((m, index) => {
        const style = MILESTONE_STYLES[m.status];
        const isLast = index === milestones.length - 1;
        const isCurrent = m.status === "active";

        return (
          <li key={`${m.key}-${index}`} className="relative pl-10 pb-6 last:pb-0">
            {!isLast && (
              <span
                className={`absolute left-[13px] top-7 bottom-0 w-0.5 ${
                  m.status === "completed" ? "bg-emerald-200" : "bg-slate-200"
                }`}
                aria-hidden="true"
              />
            )}
            <span
              className={`absolute left-0 top-0.5 h-7 w-7 rounded-full border-2 flex items-center justify-center ring-4 ${style.dot} ${style.ring} ${
                isCurrent ? "animate-pulse" : ""
              }`}
            >
              <StageIcon status={m.status} />
            </span>

            <div
              className={`rounded-xl border p-4 ${
                isCurrent
                  ? "border-blue-200 bg-blue-50/60"
                  : m.status === "rejected"
                  ? "border-rose-200 bg-rose-50/40"
                  : m.status === "changes_requested"
                  ? "border-orange-200 bg-orange-50/40"
                  : m.status === "completed"
                  ? "border-slate-200 bg-white"
                  : "border-slate-200 bg-slate-50/50"
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className={`text-sm font-semibold ${style.text}`}>{m.label}</div>
                <span className={`badge text-[10px] font-bold uppercase tracking-wide ${style.label}`}>
                  {milestoneLabel(m.status)}
                </span>
              </div>

              {m.description && (
                <p className="text-xs text-slate-600 mt-1 leading-relaxed">{m.description}</p>
              )}

              <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-500 mt-2">
                {m.occurred_at && <span>At {formatTrackingDate(m.occurred_at)}</span>}
                {m.department && <span>Department: {m.department}</span>}
                {m.actor_name && (
                  <span>
                    {m.status === "active" ? "Reviewer" : "By"}: {m.actor_name}
                  </span>
                )}
              </div>

              {m.comments && (
                <div className="mt-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700">
                  <span className="font-semibold">
                    {m.status === "rejected"
                      ? "Rejection reason: "
                      : m.status === "changes_requested"
                      ? "Changes requested: "
                      : "Comment: "}
                  </span>
                  {m.comments}
                </div>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
