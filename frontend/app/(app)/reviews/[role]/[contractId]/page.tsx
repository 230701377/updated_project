"use client";

import ReviewerGuard from "@/components/reviewer/ReviewerGuard";
import ContractReviewWorkspace from "@/components/reviewer/ContractReviewWorkspace";
import { ReviewerRole } from "@/lib/reviewer";

export default function ReviewerContractPage({
  params,
}: {
  params: { role: string; contractId: string };
}) {
  return (
    <ReviewerGuard role={params.role}>
      <ContractReviewWorkspace
        role={params.role as ReviewerRole}
        contractId={params.contractId}
      />
    </ReviewerGuard>
  );
}
