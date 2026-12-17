"use client";

import { FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { DocumentFilter, type FilterDocument } from "@/components/document-filter";
import { KnowledgeBaseFilter, type FilterKnowledgeBase } from "@/components/knowledge-base-filter";
import { DocumentMarkdown } from "@/components/document-markdown";
import type { ChatMessage } from "@/lib/chat-state";
import { evidenceBanner } from "@/lib/query-presentation";

export function ChatPanel({ messages, input, sending, documents, selectedDocumentIds, filterSaving, onInput, onSend, onFilter, knowledgeBases = [], selectedKnowledgeBaseIds = [], knowledgeBaseSaving = false, onKnowledgeBaseFilter }: {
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
  // Keep the document picker consistent with the knowledge-base grant: a
  // document outside the allowed bases cannot be retrieved anyway.
  const visibleDocuments = selectedKnowledgeBaseIds.length
    ? documents.filter(document => document.knowledge_base_id && selectedKnowledgeBaseIds.includes(document.knowledge_base_id))
    : documents;
  return <div>
    <div className="mb-6 flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
      <div><p className="font-mono text-xs tracking-[.16em] text-blue-600">PERSONAL EVIDENCE THREAD</p><h1 className="mt-2 text-3xl font-semibold tracking-tight">从自己的资料继续追问。</h1></div>
      <div className="flex flex-wrap items-center gap-2">
        {onKnowledgeBaseFilter && <KnowledgeBaseFilter bases={knowledgeBases} selected={selectedKnowledgeBaseIds} saving={knowledgeBaseSaving} onChange={onKnowledgeBaseFilter} />}
        <DocumentFilter documents={visibleDocuments} selected={selectedDocumentIds} saving={filterSaving} onChange={onFilter} />
      </div>
    </div>
    <Card className="overflow-hidden">
      <div className="min-h-[560px] space-y-6 p-5 sm:p-7">
        {!messages.length && <div className="grid min-h-[500px] place-items-center text-center"><div className="max-w-md"><span className="mx-auto grid h-12 w-12 place-items-center rounded-xl bg-zinc-950 text-white">知</span><h2 className="mt-5 text-xl font-semibold">开始一段有记忆的问答</h2><p className="mt-2 text-sm leading-6 text-zinc-500">默认检索你有权限访问的全部知识库。可以在右上角限定 AI 能访问的知识库，后续问题会结合最近对话和长期摘要理解上下文。</p></div></div>}
        {messages.map(message => <article key={message.id} className={message.role === "user" ? "ml-auto max-w-2xl rounded-xl bg-zinc-100 p-4" : "max-w-3xl"}>
          <p className="mb-2 text-xs font-medium text-zinc-500">{message.role === "user" ? "你" : "知见助手"}</p>
          {message.status === "pending" ? <p className="text-sm text-zinc-500">正在检索个人资料并核验证据…</p> : message.status === "failed" ? <div className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">{message.error || "回答失败，请重新发送问题"}</div> : message.role === "assistant" ? <DocumentMarkdown markdown={message.content} /> : <p className="whitespace-pre-wrap text-sm leading-7">{message.content}</p>}
          {message.role === "assistant" && message.status === "completed" && <EvidenceNotice message={message} />}
          {message.role === "assistant" && message.status === "completed" && <RetrievalTrace message={message} />}
          {message.citations?.length > 0 && <div className="mt-4 space-y-2 border-l-2 border-blue-500 pl-3">{message.citations.map((citation, index) => <details key={`${citation.document_id}-${index}`} className="text-xs"><summary className="cursor-pointer font-medium text-blue-700">[{index + 1}] {citation.document_name}{citation.page ? ` · 第 ${citation.page} 页` : ""}</summary><p className="mt-2 leading-5 text-zinc-600">{citation.excerpt}</p></details>)}</div>}
        </article>)}
      </div>
      <form onSubmit={onSend} className="flex gap-2 border-t bg-white p-4">
        <Input value={input} onChange={event => onInput(event.target.value)} disabled={sending} placeholder="继续提问，或引用上一条回答中的内容…" />
        <Button className="w-[100px]" disabled={sending || !input.trim()}>{sending ? "发送中" : "发送"}</Button>
      </form>
    </Card>
  </div>;
}

function EvidenceNotice({ message }: { message: ChatMessage }) {
  const banner = evidenceBanner(message.confidence ?? "none", message.citations?.length ?? 0);
  if (!banner) return null;
  return <div className={`mt-3 rounded-md border px-3 py-2 text-xs ${banner.className}`}>{banner.label}</div>;
}

const TRACE_NOTES: Record<string, string> = {
  no_new_evidence: "连续检索没有新资料，已用现有资料作答",
  budget_exhausted: "检索次数已用完，已用现有资料作答",
  pipeline_fallback: "Agent 不可用，已降级为固定流程",
};

function RetrievalTrace({ message }: { message: ChatMessage }) {
  const steps = message.trace ?? [];
  if (!steps.length) return null;
  const searches = steps.reduce((total, step) => total + step.queries.length, 0);
  return <details className="mt-3 rounded-md border bg-zinc-50 px-3 py-2 text-xs">
    <summary className="cursor-pointer font-medium text-zinc-600">检索过程 · {searches} 次检索</summary>
    <ol className="mt-2 space-y-2">
      {steps.map((step, index) => <li key={index} className="border-l-2 border-zinc-300 pl-2">
        <p className="font-medium text-zinc-700">第 {step.round} 轮{step.new_evidence ? ` · 新增 ${step.new_evidence} 条证据` : ""}</p>
        {step.thought && <p className="mt-1 whitespace-pre-wrap text-zinc-500">{step.thought}</p>}
        {step.queries.length > 0 && <p className="mt-1 text-zinc-500">查询：{step.queries.join("；")}</p>}
        {step.note && TRACE_NOTES[step.note] && <p className="mt-1 text-amber-700">{TRACE_NOTES[step.note]}</p>}
      </li>)}
    </ol>
  </details>;
}
