"use client";

import ReviewerGuard from "@/components/reviewer/ReviewerGuard";
import ReviewerQueue from "@/components/reviewer/ReviewerQueue";
import { ReviewerRole } from "@/lib/reviewer";

export default function ReviewHistoryPage({ params }: { params: { role: string } }) {
  return (
    <ReviewerGuard role={params.role}>
      <ReviewerQueue role={params.role as ReviewerRole} mode="reviewed" />
    </ReviewerGuard>
  );
}
