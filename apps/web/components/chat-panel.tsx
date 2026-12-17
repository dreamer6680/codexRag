"use client";

import { FormEvent, useState } from "react";
import { Activity } from "lucide-react";
import { BrandMark } from "@/components/brand-mark";
import { Button } from "@/components/ui/button";
import { DocumentFilter, type FilterDocument } from "@/components/document-filter";
import { KnowledgeBaseFilter, type FilterKnowledgeBase } from "@/components/knowledge-base-filter";
import { DocumentMarkdown } from "@/components/document-markdown";
import { TraceDrawer } from "@/components/trace-drawer";
import type { ChatMessage } from "@/lib/chat-state";
import { evidenceBanner } from "@/lib/query-presentation";
import {
  formatDuration,
  formatTokens,
  stepLabel,
  summarizeTrace,
  TRACE_NOTES,
} from "@/lib/trace-summary";

export function ChatPanel({
  messages,
  input,
  sending,
  documents,
  selectedDocumentIds,
  filterSaving,
  onInput,
  onSend,
  onFilter,
  knowledgeBases = [],
  selectedKnowledgeBaseIds = [],
  knowledgeBaseSaving = false,
  onKnowledgeBaseFilter,
}: {
  messages: ChatMessage[];
  input: string;
  sending: boolean;
  documents: FilterDocument[];
  selectedDocumentIds: string[];
  filterSaving: boolean;
  onInput: (value: string) => void;
  onSend: (event: FormEvent) => void;
  onFilter: (ids: string[]) => void;
  knowledgeBases?: FilterKnowledgeBase[];
  selectedKnowledgeBaseIds?: string[];
  knowledgeBaseSaving?: boolean;
  onKnowledgeBaseFilter?: (ids: string[]) => void;
}) {
  const [inspectingMessage, setInspectingMessage] = useState<ChatMessage | null>(null);

  // Keep the document picker consistent with the knowledge-base grant: a
  // document outside the allowed bases cannot be retrieved anyway.
  const visibleDocuments = selectedKnowledgeBaseIds.length
    ? documents.filter(
        document =>
          document.knowledge_base_id &&
          selectedKnowledgeBaseIds.includes(document.knowledge_base_id),
      )
    : documents;

  return (
    <div className="flex min-h-[calc(100vh-112px)] flex-col">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#ebf2ef] pb-4">
        <h1 className="text-[22px] font-semibold tracking-tight text-[#162422]">知识问答</h1>
        <div className="flex flex-wrap items-center gap-2">
          {onKnowledgeBaseFilter && (
            <KnowledgeBaseFilter
              bases={knowledgeBases}
              selected={selectedKnowledgeBaseIds}
              saving={knowledgeBaseSaving}
              onChange={onKnowledgeBaseFilter}
            />
          )}
          <DocumentFilter
            documents={visibleDocuments}
            selected={selectedDocumentIds}
            saving={filterSaving}
            onChange={onFilter}
          />
        </div>
      </div>

      <div className="mx-auto flex w-full max-w-3xl flex-1 flex-col py-6">
        {!messages.length ? (
          <div className="my-auto flex flex-col items-center py-12 text-center">
            <BrandMark size="lg" />
            <h2 className="mt-5 text-[18px] font-semibold tracking-tight text-[#162422]">
              开始一段有记忆的问答
            </h2>
            <p className="mt-2 max-w-md text-sm leading-6 text-[#5b6e6a]">
              默认检索你有权限访问的全部知识库。可在右上角限定检索范围，后续追问会自动结合对话上下文并保留原文引用。
            </p>
          </div>
        ) : (
          <div className="space-y-7">
            {messages.map(message => (
              <article
                key={message.id}
                className={
                  message.role === "user"
                    ? "ml-auto max-w-2xl rounded-2xl bg-[#ebf4f1] px-4 py-3.5 text-[#162422]"
                    : "max-w-3xl text-[#162422]"
                }
              >
                <p className="mb-1.5 text-xs font-medium text-[#5b6e6a]">
                  {message.role === "user" ? "你" : "知见助手"}
                </p>
                {message.status === "pending" ? (
                  <p className="text-sm text-[#5b6e6a]">正在检索个人资料并核验证据…</p>
                ) : message.status === "failed" ? (
                  <div className="rounded-xl border border-[#f0cfd1] bg-[#fdf2f2] px-3.5 py-2.5 text-sm text-[#c4363c]">
                    {message.error || "回答失败，请重新发送问题"}
                  </div>
                ) : message.role === "assistant" ? (
                  <DocumentMarkdown markdown={message.content} />
                ) : (
                  <p className="whitespace-pre-wrap text-sm leading-7 text-[#162422]">
                    {message.content}
                  </p>
                )}
                {message.role === "assistant" && message.status === "completed" && (
                  <EvidenceNotice message={message} />
                )}
                {message.role === "assistant" && message.status === "completed" && (
                  <RetrievalTrace
                    message={message}
                    onInspect={() => setInspectingMessage(message)}
                  />
                )}
                {message.citations?.length > 0 && (
                  <div className="mt-4 space-y-2 border-l-2 border-[#187a6e] pl-3.5">
                    {message.citations.map((citation, index) => (
                      <details key={`${citation.document_id}-${index}`} className="text-xs">
                        <summary className="cursor-pointer font-medium text-[#187a6e] hover:text-[#13665c]">
                          [{index + 1}] {citation.document_name}
                          {citation.page ? ` · 第 ${citation.page} 页` : ""}
                        </summary>
                        <p className="mt-1.5 leading-6 text-[#5b6e6a]">{citation.excerpt}</p>
                      </details>
                    ))}
                  </div>
                )}
              </article>
            ))}
          </div>
        )}
      </div>

      <div className="mx-auto w-full max-w-3xl pt-2">
        <form
          onSubmit={onSend}
          className="flex items-center gap-2 rounded-2xl border border-[#d7e5e0] bg-[#f6faf8] p-2 transition-colors focus-within:border-[#187a6e] focus-within:bg-white"
        >
          <input
            value={input}
            onChange={event => onInput(event.target.value)}
            disabled={sending}
            placeholder="继续提问，或引用上一条回答中的内容…"
            className="flex-1 bg-transparent px-3 py-1.5 text-sm text-[#162422] outline-none placeholder:text-[#849994] disabled:opacity-50"
          />
          <Button className="h-9 shrink-0 px-4" disabled={sending || !input.trim()}>
            {sending ? "发送中" : "发送"}
          </Button>
        </form>
      </div>

      <TraceDrawer message={inspectingMessage} onClose={() => setInspectingMessage(null)} />
    </div>
  );
}

function EvidenceNotice({ message }: { message: ChatMessage }) {
  const banner = evidenceBanner(message.confidence ?? "none", message.citations?.length ?? 0);
  if (!banner) return null;
  return (
    <div className={`mt-3 rounded-xl border px-3.5 py-2 text-xs ${banner.className}`}>
      {banner.label}
    </div>
  );
}

function RetrievalTrace({
  message,
  onInspect,
}: {
  message: ChatMessage;
  onInspect: () => void;
}) {
  const steps = message.trace ?? [];
  if (!steps.length) return null;
  const summary = summarizeTrace(steps);

  return (
    <div className="mt-3 rounded-xl border border-[#dfeae6] bg-[#f6faf8] px-3.5 py-2.5 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <details className="min-w-0 flex-1">
          <summary className="cursor-pointer font-medium text-[#5b6e6a] hover:text-[#162422]">
            检索过程 · {summary.totalSearches} 次检索
          </summary>
          <ol className="mt-2.5 space-y-2.5">
            {steps.map((step, index) => (
              <li key={index} className="border-l-2 border-[#c7ddd7] pl-2.5">
                <p className="font-medium text-[#162422]">
                  {stepLabel(step)}
                  {step.new_evidence ? ` · 新增 ${step.new_evidence} 条证据` : ""}
                </p>
                {step.thought && (
                  <p className="mt-1 whitespace-pre-wrap text-[#5b6e6a]">{step.thought}</p>
                )}
                {step.queries.length > 0 && (
                  <p className="mt-1 text-[#5b6e6a]">查询：{step.queries.join("；")}</p>
                )}
                {step.note && TRACE_NOTES[step.note] && (
                  <p className="mt-1 text-[#9a5b13]">{TRACE_NOTES[step.note]}</p>
                )}
              </li>
            ))}
          </ol>
        </details>

        <div className="flex shrink-0 items-center gap-2.5 self-start">
          {(summary.hasUsage || summary.totalDurationMs > 0) && (
            <span className="inline-flex items-center gap-1.5 text-[11px] tabular-nums text-[#5b6e6a]">
              {summary.hasUsage && <span>{formatTokens(summary.totalTokens)} tokens</span>}
              {summary.hasUsage && summary.totalDurationMs > 0 && (
                <span className="text-[#c7ddd7]">·</span>
              )}
              {summary.totalDurationMs > 0 && (
                <span>{formatDuration(summary.totalDurationMs)}</span>
              )}
            </span>
          )}
          <button
            type="button"
            onClick={onInspect}
            className="inline-flex items-center gap-1 rounded-lg border border-[#d7e5e0] bg-white px-2.5 py-1 text-xs font-medium text-[#187a6e] transition-colors hover:border-[#187a6e]/40 hover:bg-[#e6f4f1] hover:text-[#14554d]"
          >
            <Activity className="h-3.5 w-3.5" strokeWidth={1.75} />
            查看执行详情
          </button>
        </div>
      </div>
    </div>
  );
}
