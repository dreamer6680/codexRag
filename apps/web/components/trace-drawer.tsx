"use client";

import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Cpu,
  Terminal,
  X,
} from "lucide-react";
import type { AgentStep, ChatMessage, ToolInvocation } from "@/lib/chat-state";
import {
  formatDuration,
  formatTokens,
  stepLabel,
  summarizeTrace,
  TRACE_NOTES,
} from "@/lib/trace-summary";

const TOOL_RESULT_PREVIEW_LIMIT = 360;

type KindMeta = {
  label: string;
  className: string;
};

const STEP_KIND_META: Record<NonNullable<AgentStep["kind"]>, KindMeta> = {
  agent_round: {
    label: "思考与调用",
    className: "bg-[#e6f4f1] text-[#14554d]",
  },
  rag_retrieve: {
    label: "RAG 检索",
    className: "bg-[#eaf8f0] text-[#16794f]",
  },
  llm_answer: {
    label: "回答生成",
    className: "border border-[#dfeae6] bg-[#f2f7f5] text-[#162422]",
  },
  status: {
    label: "状态",
    className: "bg-[#fef7e6] text-[#9a5b13]",
  },
};

function formatToolArguments(args: Record<string, unknown> | undefined): string {
  if (!args || Object.keys(args).length === 0) return "{}";
  try {
    return JSON.stringify(args, null, 2);
  } catch {
    return String(args);
  }
}

export function TraceDrawer({
  message,
  onClose,
}: {
  message: ChatMessage | null;
  onClose: () => void;
}) {
  const isOpen = Boolean(message);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    const previousFocus =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    closeButtonRef.current?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onCloseRef.current();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      document.body.style.overflow = previousOverflow;
      previousFocus?.focus();
    };
  }, [isOpen]);

  if (!message) return null;

  const steps = message.trace ?? [];
  const summary = summarizeTrace(steps);

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div
        className="fixed inset-0 bg-[#162422]/20 transition-opacity"
        onClick={onClose}
        aria-hidden="true"
      />

      <aside
        role="dialog"
        aria-modal="true"
        aria-label="执行过程详情"
        className="relative z-10 flex h-full w-full max-w-2xl flex-col border-l border-[#dfeae6] bg-white shadow-xl"
      >
        <header className="flex items-start justify-between gap-3 border-b border-[#ebf2ef] px-6 py-4">
          <div className="min-w-0 space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold tracking-tight text-[#162422]">
                执行过程详情
              </h2>
              <span className="inline-flex items-center rounded-full bg-[#e6f4f1] px-2.5 py-0.5 text-xs font-medium text-[#14554d]">
                {summary.modeLabel}
              </span>
            </div>
            {summary.models.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                {summary.models.map(model => (
                  <span
                    key={model}
                    className="inline-flex items-center gap-1 rounded-md border border-[#dfeae6] bg-[#f6faf8] px-2 py-0.5 font-mono text-[11px] text-[#5b6e6a]"
                  >
                    <Cpu className="h-3.5 w-3.5 text-[#187a6e]" strokeWidth={1.75} />
                    {model}
                  </span>
                ))}
              </div>
            )}
          </div>

          <button
            ref={closeButtonRef}
            type="button"
            onClick={onClose}
            aria-label="关闭执行过程详情"
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-[#5b6e6a] transition-colors hover:bg-[#f2f7f5] hover:text-[#162422]"
          >
            <X className="h-4 w-4" strokeWidth={1.75} />
          </button>
        </header>

        <div className="flex-1 space-y-5 overflow-y-auto px-6 py-5">
          <section className="rounded-xl border border-[#dfeae6] bg-[#f6faf8] p-4">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div>
                <p className="text-xs text-[#5b6e6a]">总 Token</p>
                <div className="mt-1 flex flex-wrap items-center gap-1.5">
                  <span className="text-base font-semibold tabular-nums text-[#162422]">
                    {summary.hasUsage ? formatTokens(summary.totalTokens) : "—"}
                  </span>
                  {summary.hasUsage && summary.anyEstimated && (
                    <span className="rounded-full bg-[#fef7e6] px-1.5 py-0.5 text-[11px] font-medium text-[#9a5b13]">
                      估算
                    </span>
                  )}
                </div>
              </div>

              <div>
                <p className="text-xs text-[#5b6e6a]">输入 / 输出</p>
                <p className="mt-1 text-sm font-medium tabular-nums text-[#162422]">
                  {summary.hasUsage
                    ? `${formatTokens(summary.inputTokens)} / ${formatTokens(summary.outputTokens)}`
                    : "—"}
                </p>
              </div>

              <div>
                <p className="text-xs text-[#5b6e6a]">工具调用次数</p>
                <p className="mt-1 text-sm font-medium tabular-nums text-[#162422]">
                  {summary.totalToolCalls} 次
                </p>
                {summary.totalToolCalls === 0 && summary.totalSearches > 0 && (
                  <p className="mt-0.5 text-[11px] tabular-nums text-[#5b6e6a]">
                    含 {summary.totalSearches} 次检索
                  </p>
                )}
              </div>

              <div>
                <p className="text-xs text-[#5b6e6a]">总耗时</p>
                <p className="mt-1 text-sm font-medium tabular-nums text-[#162422]">
                  {summary.totalDurationMs > 0 ? formatDuration(summary.totalDurationMs) : "—"}
                </p>
              </div>
            </div>

            {!summary.hasUsage && (
              <p className="mt-3 border-t border-[#ebf2ef] pt-2.5 text-xs text-[#5b6e6a]">
                旧消息未记录 Token 明细
              </p>
            )}

            {summary.tokenBreakdown.length > 0 && (
              <div className="mt-4 border-t border-[#ebf2ef] pt-3.5">
                <p className="mb-2.5 text-xs font-medium text-[#5b6e6a]">Token 消耗分布</p>
                <ul className="space-y-2.5">
                  {summary.tokenBreakdown.map((item, index) => (
                    <li key={`${item.label}-${index}`} className="space-y-1">
                      <div className="flex flex-wrap items-baseline justify-between gap-2 text-xs">
                        <span className="font-medium text-[#162422]">
                          {item.label}
                          {item.estimated && (
                            <span className="ml-1.5 rounded bg-[#fef7e6] px-1 py-0.5 text-[10px] font-medium text-[#9a5b13]">
                              估算
                            </span>
                          )}
                        </span>
                        <span className="tabular-nums text-[#5b6e6a]">
                          {formatTokens(item.totalTokens)}（输入 {formatTokens(item.inputTokens)} / 输出{" "}
                          {formatTokens(item.outputTokens)}）· {item.percent}%
                        </span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-[#e4f0ec]">
                        <div
                          className="h-full rounded-full bg-[#187a6e]"
                          style={{
                            width: `${item.percent > 0 ? Math.min(100, Math.max(item.percent, 2)) : 0}%`,
                          }}
                        />
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </section>

          <section className="space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-medium text-[#5b6e6a]">执行时间线</h3>
              <span className="text-xs tabular-nums text-[#5b6e6a]">共 {steps.length} 步</span>
            </div>

            <ol className="space-y-3">
              {steps.map((step, index) => (
                <StepCard key={`${step.round}-${step.kind ?? "step"}-${index}`} step={step} />
              ))}
            </ol>
          </section>
        </div>
      </aside>
    </div>
  );
}

function StepCard({ step }: { step: AgentStep }) {
  const kindMeta = STEP_KIND_META[step.kind ?? "agent_round"];
  const title = stepLabel(step);
  const stepInput = Math.max(0, step.usage?.input_tokens ?? 0);
  const stepOutput = Math.max(0, step.usage?.output_tokens ?? 0);
  const stepTotal =
    step.usage && step.usage.total_tokens > 0
      ? step.usage.total_tokens
      : stepInput + stepOutput;
  const hasStepUsage = Boolean(step.usage && (stepTotal > 0 || stepInput > 0 || stepOutput > 0));
  const toolCalls = step.tool_calls ?? [];
  const noteText = step.note ? TRACE_NOTES[step.note] ?? step.note : null;

  return (
    <li className="rounded-xl border border-[#dfeae6] bg-white p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <span
            className={`inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${kindMeta.className}`}
          >
            {kindMeta.label}
          </span>
          <h4 className="text-sm font-medium text-[#162422]">{title}</h4>
          {step.model && (
            <span className="rounded bg-[#f6faf8] px-1.5 py-0.5 font-mono text-[11px] text-[#5b6e6a]">
              {step.model}
            </span>
          )}
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2.5 text-xs tabular-nums text-[#5b6e6a]">
          {typeof step.duration_ms === "number" && (
            <span className="inline-flex items-center gap-1">
              <Clock className="h-3.5 w-3.5" strokeWidth={1.75} />
              {formatDuration(step.duration_ms)}
            </span>
          )}
          {hasStepUsage && (
            <span>
              {formatTokens(stepTotal)} tokens（输入 {formatTokens(stepInput)} / 输出{" "}
              {formatTokens(stepOutput)}）
            </span>
          )}
        </div>
      </div>

      {step.thought?.trim() && (
        <div className="mt-3 rounded-lg border-l-2 border-[#187a6e]/40 bg-[#f6faf8] px-3 py-2">
          <p className="text-[11px] font-medium text-[#5b6e6a]">AI 思考</p>
          <p className="mt-1 whitespace-pre-wrap text-xs leading-relaxed text-[#162422]">
            {step.thought}
          </p>
        </div>
      )}

      {toolCalls.length > 0 ? (
        <div className="mt-3 space-y-2.5">
          {toolCalls.map((call, index) => (
            <ToolCallCard key={call.id ?? `${call.name}-${index}`} invocation={call} />
          ))}
          {(step.new_evidence > 0 || step.evidence_total > 0) && (
            <p className="text-[11px] tabular-nums text-[#5b6e6a]">
              新增证据 {step.new_evidence} 条 / 累计 {step.evidence_total} 条
            </p>
          )}
        </div>
      ) : step.queries.length > 0 ? (
        <div className="mt-3 space-y-2 rounded-lg border border-[#e3edea] bg-[#f8fbfa] p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] font-medium text-[#5b6e6a]">检索查询</span>
            <span className="text-[11px] tabular-nums text-[#5b6e6a]">
              新增证据 {step.new_evidence} 条 / 累计 {step.evidence_total} 条
            </span>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {step.queries.map((query, index) => (
              <span
                key={`${query}-${index}`}
                className="rounded-md border border-[#dfeae6] bg-white px-2 py-0.5 text-xs text-[#162422]"
              >
                {query}
              </span>
            ))}
          </div>
        </div>
      ) : null}

      {noteText && (
        <div className="mt-3 inline-flex items-center gap-1.5 rounded-lg bg-[#fef7e6] px-2.5 py-1 text-xs text-[#9a5b13]">
          <AlertCircle className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} />
          <span>{noteText}</span>
        </div>
      )}
    </li>
  );
}

function ToolCallCard({ invocation }: { invocation: ToolInvocation }) {
  const [expanded, setExpanded] = useState(false);
  const isError = invocation.status === "error";
  const resultText = invocation.result ?? "";
  const isLong = resultText.length > TOOL_RESULT_PREVIEW_LIMIT;
  const visibleResult =
    isLong && !expanded
      ? `${resultText.slice(0, TOOL_RESULT_PREVIEW_LIMIT)}…`
      : resultText;

  return (
    <div className="rounded-lg border border-[#e3edea] bg-[#f8fbfa] p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 font-mono text-xs font-medium text-[#162422]">
            <Terminal className="h-3.5 w-3.5 text-[#187a6e]" strokeWidth={1.75} />
            {invocation.name}
          </span>
          <span
            className={
              isError
                ? "inline-flex items-center gap-1 rounded-full bg-[#fdf0f0] px-2 py-0.5 text-[11px] font-medium text-[#c4363c]"
                : "inline-flex items-center gap-1 rounded-full bg-[#eaf8f0] px-2 py-0.5 text-[11px] font-medium text-[#16794f]"
            }
          >
            {isError ? (
              <AlertCircle className="h-3 w-3" strokeWidth={1.75} />
            ) : (
              <CheckCircle2 className="h-3 w-3" strokeWidth={1.75} />
            )}
            {isError ? "失败" : "成功"}
          </span>
        </div>

        <div className="flex items-center gap-2 text-[11px] tabular-nums text-[#5b6e6a]">
          {typeof invocation.hits === "number" && <span>命中 {invocation.hits} 条</span>}
          {typeof invocation.duration_ms === "number" && (
            <span>{formatDuration(invocation.duration_ms)}</span>
          )}
        </div>
      </div>

      <div className="mt-2.5 space-y-2">
        <div>
          <p className="mb-1 text-[11px] font-medium text-[#5b6e6a]">调用参数</p>
          <pre className="overflow-x-auto rounded-md border border-[#ebf2ef] bg-white px-2.5 py-2 font-mono text-xs leading-5 text-[#162422] whitespace-pre-wrap break-all">
            {formatToolArguments(invocation.arguments)}
          </pre>
        </div>

        <div>
          <div className="mb-1 flex items-center justify-between gap-2">
            <p className="text-[11px] font-medium text-[#5b6e6a]">工具回复</p>
            {isLong && (
              <button
                type="button"
                onClick={() => setExpanded(current => !current)}
                className="inline-flex items-center gap-0.5 text-[11px] font-medium text-[#187a6e] hover:text-[#14554d]"
              >
                {expanded ? (
                  <>
                    收起
                    <ChevronUp className="h-3.5 w-3.5" strokeWidth={1.75} />
                  </>
                ) : (
                  <>
                    展开全部
                    <ChevronDown className="h-3.5 w-3.5" strokeWidth={1.75} />
                  </>
                )}
              </button>
            )}
          </div>
          <pre className="overflow-x-auto rounded-md border border-[#ebf2ef] bg-white px-2.5 py-2 font-mono text-xs leading-5 text-[#162422] whitespace-pre-wrap break-words">
            {visibleResult || "（无返回内容）"}
          </pre>
        </div>
      </div>
    </div>
  );
}
