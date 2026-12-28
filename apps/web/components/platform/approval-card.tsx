"use client";

import * as React from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { ApprovalRecord, ApprovalStatus } from "@/lib/platform-api";
import { cn } from "@/lib/utils";

const STATUS_META: Record<ApprovalStatus, { label: string; className: string }> = {
  pending: {
    label: "等待审批",
    className: "border-[#9a5b13]/30 bg-[#9a5b13]/10 text-[#9a5b13]",
  },
  approved: {
    label: "已执行",
    className: "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]",
  },
  executed: {
    label: "已执行",
    className: "border-[#16794f]/30 bg-[#16794f]/10 text-[#16794f]",
  },
  rejected: {
    label: "已拒绝",
    className: "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]",
  },
  failed: {
    label: "执行失败",
    className: "border-[#c4363c]/30 bg-[#c4363c]/10 text-[#c4363c]",
  },
};

export interface ApprovalCardProps {
  approval: ApprovalRecord;
  onApprove?: (approvalId: string, note?: string) => Promise<void> | void;
  onReject?: (approvalId: string, note?: string) => Promise<void> | void;
  busy?: boolean;
  className?: string;
}

export function ApprovalCard({
  approval,
  onApprove,
  onReject,
  busy = false,
  className,
}: ApprovalCardProps) {
  const [note, setNote] = React.useState(approval.decision_note ?? "");
  const [submitting, setSubmitting] = React.useState<"approve" | "reject" | null>(null);

  const meta = STATUS_META[approval.status] ?? STATUS_META.pending;
  const isPending = approval.status === "pending";
  const disabled = busy || submitting !== null;

  async function handleAction(decision: "approve" | "reject") {
    const handler = decision === "approve" ? onApprove : onReject;
    if (!handler) return;
    setSubmitting(decision);
    try {
      await handler(approval.id, note.trim() || undefined);
    } finally {
      setSubmitting(null);
    }
  }

  return (
    <div
      className={cn(
        "rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 text-[#162422] shadow-xs",
        className,
      )}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs font-semibold text-[#187a6e]">
              {approval.tool_name}
            </span>
            <Badge className={meta.className}>{meta.label}</Badge>
          </div>
          <p className="mt-1 text-sm font-medium text-[#162422]">{approval.summary}</p>
        </div>
        <span className="rounded-md bg-[#f6faf8] px-2 py-0.5 font-mono text-[11px] text-[#5b6e6a]">
          幂等键: {approval.idempotency_key}
        </span>
      </div>

      <pre className="mt-3 max-h-40 overflow-auto rounded-lg border border-[#dfeae6] bg-[#f6faf8] p-2.5 font-mono text-xs text-[#162422]">
        {JSON.stringify(approval.arguments, null, 2)}
      </pre>

      {isPending ? (
        <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
          <input
            type="text"
            aria-label="审批备注"
            placeholder="可选：填写审批备注"
            value={note}
            onChange={(event) => setNote(event.target.value)}
            disabled={disabled}
            className="h-9 flex-1 rounded-lg border border-[#d7e5e0] bg-[#f6faf8] px-3 text-sm text-[#162422] placeholder:text-[#5b6e6a] focus:border-[#187a6e] focus:outline-none"
          />
          <div className="flex items-center gap-2">
            <Button
              type="button"
              disabled={disabled}
              onClick={() => void handleAction("approve")}
            >
              {submitting === "approve" ? "执行中..." : "批准并执行"}
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={disabled}
              className="border-[#c4363c]/30 text-[#c4363c] hover:bg-[#c4363c]/5"
              onClick={() => void handleAction("reject")}
            >
              {submitting === "reject" ? "处理中..." : "拒绝"}
            </Button>
          </div>
        </div>
      ) : approval.decision_note ? (
        <p className="mt-2.5 text-xs text-[#5b6e6a]">审批备注：{approval.decision_note}</p>
      ) : null}
    </div>
  );
}
