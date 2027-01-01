"use client";

import { FlaskConical } from "lucide-react";

/**
 * Visible marker for Phase 6 synthetic demo rows (is_synthetic=true).
 * Synthetic data is sample data only and is never real business information.
 */
export default function SyntheticBadge({ className = "" }: { className?: string }) {
  return (
    <span
      title="Synthetic demo data. Not real business information."
      className={`inline-flex items-center gap-1 rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800 ${className}`}
    >
      <FlaskConical className="h-3 w-3" />
      Synthetic demo data
    </span>
  );
}
