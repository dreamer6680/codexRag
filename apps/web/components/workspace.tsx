"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { ChatPanel } from "@/components/chat-panel";
import { ChatSidebar } from "@/components/chat-sidebar";
import { DocumentDetailView, type DocumentDetail } from "@/components/document-detail-view";
import { ModelsView } from "@/components/models-view";
import {
  appendPendingTurn,
  completePendingTurn,
  failPendingTurn,
  type ChatMessage,
  type ConversationDetail,
  type ConversationListItem,
} from "@/lib/chat-state";
import {
  candidatesFromDataTransfer,
  candidatesFromFileList,
  filterUploadCandidates,
  MAX_BATCH_FILES,
  type UploadCandidate,
} from "@/lib/upload";
import { jsonRequest } from "@/lib/json-request";

type DocumentRecord = {
  document_id: string;
  document_name: string;
  version: number;
  content_type?: string | null;
  parser: string;
  status: "ready" | "index_failed";
  knowledge_base_id?: string | null;
  knowledge_base_name?: string | null;
  page_count?: number | null;
  pdf_type?: string | null;
  chunk_count: number;
  created_at?: string | null;
  updated_at?: string | null;
};
type KnowledgeBaseRecord = { id: string; name: string; description?: string; document_count: number };
type View = "chat" | "documents" | "detail" | "models";

export function Workspace() {
  const [view, setView] = useState<View>("chat");
  const [documents, setDocuments] = useState<DocumentRecord[]>([]);
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBaseRecord[]>([]);
  const [conversations, setConversations] = useState<ConversationListItem[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const activeIdRef = useRef<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [selectedDocumentIds, setSelectedDocumentIds] = useState<string[]>([]);
  const [selectedKnowledgeBaseIds, setSelectedKnowledgeBaseIds] = useState<string[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [filterSaving, setFilterSaving] = useState(false);
  const [knowledgeBaseSaving, setKnowledgeBaseSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [detail, setDetail] = useState<DocumentDetail | null>(null);

  useEffect(() => {
    void Promise.all([
      loadDocuments(),
      loadKnowledgeBases(),
      jsonRequest<{ conversations: ConversationListItem[] }>("/api/conversations"),
    ])
      .then(([, , payload]) => {
        setConversations(payload.conversations);
        if (payload.conversations[0]) void openConversation(payload.conversations[0].id);
      })
      .catch(error => setNotice(error instanceof Error ? error.message : "无法加载工作区"));
  }, []);

  async function loadDocuments() {
    const payload = await jsonRequest<{ documents: DocumentRecord[] }>("/api/documents");
    setDocuments(payload.documents || []);
  }

  async function loadKnowledgeBases() {
    const payload = await jsonRequest<{ knowledge_bases: KnowledgeBaseRecord[] }>("/api/knowledge-bases");
    setKnowledgeBases(payload.knowledge_bases || []);
  }

  function activate(id: string | null) {
    activeIdRef.current = id;
    setActiveId(id);
  }

  async function openConversation(id: string) {
    activate(id);
    setView("chat");
    setMessages([]);
    const payload = await jsonRequest<ConversationDetail>(`/api/conversations/${id}`);
    if (activeIdRef.current !== id) return;
    setMessages(payload.messages);
    setSelectedDocumentIds(payload.selected_document_ids);
    setSelectedKnowledgeBaseIds(payload.knowledge_base_ids ?? []);
  }

  async function createConversation(): Promise<ConversationListItem> {
    const item = await jsonRequest<ConversationListItem>("/api/conversations", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: "{}",
    });
    setConversations(current => [item, ...current.filter(value => value.id !== item.id)]);
    activate(item.id);
    setMessages([]);
    setSelectedDocumentIds([]);
    setSelectedKnowledgeBaseIds([]);
    setInput("");
    setView("chat");
    return item;
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    const question = input.trim();
    if (!question || sending) return;
    const conversationId = activeId || (await createConversation()).id;
    const userTempId = `user-${crypto.randomUUID()}`;
    const assistantTempId = `assistant-${crypto.randomUUID()}`;
    const optimistic = appendPendingTurn(messages, {
      conversationId,
      question,
      userMessageId: userTempId,
      assistantMessageId: assistantTempId,
      createdAt: new Date().toISOString(),
    });
    setMessages(optimistic.messages);
    setInput(optimistic.input);
    setSending(true);
    try {
      const payload = await jsonRequest<{
        conversation: ConversationListItem;
        user_message: ChatMessage;
        assistant_message: ChatMessage;
      }>(`/api/conversations/${conversationId}/messages`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ question }),
      });
      setConversations(current => [
        payload.conversation,
        ...current.filter(item => item.id !== conversationId),
      ]);
      if (activeIdRef.current === conversationId) {
        setMessages(current =>
          completePendingTurn(
            current,
            userTempId,
            assistantTempId,
            payload.user_message,
            payload.assistant_message,
          ),
        );
      }
    } catch (error) {
      if (activeIdRef.current === conversationId) {
        setMessages(current =>
          failPendingTurn(
            current,
            assistantTempId,
            error instanceof Error ? error.message : "发送失败",
          ),
        );
      }
    } finally {
      if (activeIdRef.current === conversationId) setSending(false);
    }
  }

  async function saveFilter(ids: string[]) {
    const conversationId = activeId || (await createConversation()).id;
    const previous = selectedDocumentIds;
    setSelectedDocumentIds(ids);
    setFilterSaving(true);
    try {
      const result = await jsonRequest<ConversationDetail>(`/api/conversations/${conversationId}`, {
        method: "PATCH",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ document_ids: ids }),
      });
      if (activeIdRef.current === conversationId) setSelectedDocumentIds(result.selected_document_ids);
    } catch (error) {
      setSelectedDocumentIds(previous);
      setNotice(error instanceof Error ? error.message : "无法保存文档范围");
    } finally {
      setFilterSaving(false);
    }
  }

  async function saveKnowledgeBaseFilter(ids: string[]) {
    const conversationId = activeId || (await createConversation()).id;
    const previous = selectedKnowledgeBaseIds;
    setSelectedKnowledgeBaseIds(ids);
    setKnowledgeBaseSaving(true);
    try {
      const result = await jsonRequest<ConversationDetail>(`/api/conversations/${conversationId}`, {
        method: "PATCH",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ knowledge_base_ids: ids }),
      });
      if (activeIdRef.current === conversationId) {
        setSelectedKnowledgeBaseIds(result.knowledge_base_ids ?? []);
      }
    } catch (error) {
      setSelectedKnowledgeBaseIds(previous);
      setNotice(error instanceof Error ? error.message : "无法保存知识库权限");
    } finally {
      setKnowledgeBaseSaving(false);
    }
  }

  async function upload(uploads: UploadCandidate[], knowledgeBaseId?: string) {
    if (!uploads.length) return;
    setUploading(true);
    try {
      let indexed = 0;
      for (const [index, item] of uploads.entries()) {
        const label = item.relativePath || item.file.name;
        setNotice(
          uploads.length > 1
            ? `正在解析 ${label}（${index + 1}/${uploads.length}）…`
            : `正在解析 ${label}…`,
        );
        const form = new FormData();
        form.append("file", item.file, item.file.name);
        form.append("relative_path", item.relativePath || item.file.name);
        if (knowledgeBaseId) form.append("knowledge_base_id", knowledgeBaseId);
        const result = await jsonRequest<{ indexed_chunks: number }>("/api/documents/upload", {
          method: "POST",
          body: form,
        });
        indexed += result.indexed_chunks;
      }
      setNotice(
        uploads.length > 1
          ? `已完成 ${uploads.length} 个文件，共索引 ${indexed} 个内容分块`
          : `已完成解析并索引 ${indexed} 个内容分块`,
      );
    } catch (error) {
      setNotice(error instanceof Error ? `上传失败：${error.message}` : "上传失败");
    } finally {
      // Reload even after a partial failure so successful files still appear.
      await Promise.all([loadDocuments(), loadKnowledgeBases()]);
      setUploading(false);
    }
  }

  async function createKnowledgeBase(name: string) {
    try {
      const created = await jsonRequest<KnowledgeBaseRecord>("/api/knowledge-bases", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ name }),
      });
      await loadKnowledgeBases();
      setNotice(`已创建知识库「${created.name}」`);
      return created;
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "无法创建知识库");
      return null;
    }
  }

  async function moveDocument(documentId: string, knowledgeBaseId: string) {
    try {
      await jsonRequest<DocumentRecord>(`/api/documents/${documentId}`, {
        method: "PATCH",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ knowledge_base_id: knowledgeBaseId }),
      });
      await Promise.all([loadDocuments(), loadKnowledgeBases()]);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "无法移动资料");
    }
  }

  async function openDocument(id: string) {
    try {
      setDetail(await jsonRequest<DocumentDetail>(`/api/documents/${id}`));
      setView("detail");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "无法读取文档");
    }
  }

  return (
    <div className="min-h-screen bg-[#f2f7f5] text-[#162422]">
      <ChatSidebar
        conversations={conversations}
        activeId={activeId}
        view={view}
        onNew={() => void createConversation()}
        onSelect={id => void openConversation(id)}
        onView={next => setView(next)}
      />
      <main className="lg:p-2 lg:pl-[236px]">
        <div className="min-h-screen bg-white lg:min-h-[calc(100vh-16px)] lg:rounded-2xl lg:border lg:border-[#dfeae6]">
          <header className="flex h-12 items-center justify-between border-b border-[#ebf2ef] px-4 lg:hidden">
            <span className="text-xs font-medium text-[#5b6e6a]">最近对话</span>
            <Select
              value={activeId || undefined}
              disabled={!conversations.length}
              onValueChange={next => next && void openConversation(next)}
            >
              <SelectTrigger
                aria-label="选择历史聊天"
                className="h-8 w-44 bg-[#f6faf8] px-2.5 text-xs"
              >
                <SelectValue placeholder="选择历史聊天" />
              </SelectTrigger>
              <SelectContent>
                {conversations.map(item => (
                  <SelectItem key={item.id} value={item.id}>
                    {item.title}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </header>

          <div className="mx-auto max-w-6xl px-5 py-6 sm:px-8 sm:py-8">
            {notice && (
              <div className="mb-5 flex items-center justify-between gap-3 rounded-xl border border-[#c6e3dc] bg-[#edf7f4] px-4 py-2.5 text-sm text-[#14554d]">
                <span>{notice}</span>
                <button
                  type="button"
                  onClick={() => setNotice(null)}
                  aria-label="关闭"
                  className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-[#14554d]/70 hover:bg-[#dceee9] hover:text-[#14554d]"
                >
                  ×
                </button>
              </div>
            )}

            {view === "chat" && (
              <ChatPanel
                messages={messages}
                input={input}
                sending={sending}
                documents={documents}
                selectedDocumentIds={selectedDocumentIds}
                filterSaving={filterSaving}
                onInput={setInput}
                onSend={send}
                onFilter={ids => void saveFilter(ids)}
                knowledgeBases={knowledgeBases}
                selectedKnowledgeBaseIds={selectedKnowledgeBaseIds}
                knowledgeBaseSaving={knowledgeBaseSaving}
                onKnowledgeBaseFilter={ids => void saveKnowledgeBaseFilter(ids)}
              />
            )}
            {view === "documents" && (
              <DocumentsView
                documents={documents}
                knowledgeBases={knowledgeBases}
                uploading={uploading}
                onUpload={upload}
                onOpen={openDocument}
                onCreateKnowledgeBase={createKnowledgeBase}
                onMoveDocument={moveDocument}
                onNotice={setNotice}
              />
            )}
            {view === "detail" && (
              <DocumentDetailView detail={detail} onBack={() => setView("documents")} />
            )}
            {view === "models" && <ModelsView onNotice={setNotice} />}
          </div>
        </div>
      </main>
    </div>
  );
}

function DocumentsView({
  documents,
  knowledgeBases,
  uploading,
  onUpload,
  onOpen,
  onCreateKnowledgeBase,
  onMoveDocument,
  onNotice,
}: {
  documents: DocumentRecord[];
  knowledgeBases: KnowledgeBaseRecord[];
  uploading: boolean;
  onUpload: (uploads: UploadCandidate[], knowledgeBaseId?: string) => void;
  onOpen: (id: string) => void;
  onCreateKnowledgeBase: (name: string) => Promise<KnowledgeBaseRecord | null>;
  onMoveDocument: (documentId: string, knowledgeBaseId: string) => void;
  onNotice: (message: string | null) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const folderInput = useRef<HTMLInputElement>(null);
  const dragDepth = useRef(0);
  const [dragging, setDragging] = useState(false);
  const [filter, setFilter] = useState<string>("all");
  const [target, setTarget] = useState<string>("");
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const effectiveTarget = target || knowledgeBases[0]?.id || "";
  const visible =
    filter === "all"
      ? documents
      : documents.filter(document => document.knowledge_base_id === filter);

  // Stop the browser from navigating to a file dropped outside the zone.
  useEffect(() => {
    if (!dragging) return;
    const block = (event: DragEvent) => event.preventDefault();
    window.addEventListener("dragover", block);
    window.addEventListener("drop", block);
    return () => {
      window.removeEventListener("dragover", block);
      window.removeEventListener("drop", block);
    };
  }, [dragging]);

  function queue(candidates: UploadCandidate[]) {
    if (!candidates.length || uploading) return;
    const { accepted, skipped } = filterUploadCandidates(candidates);
    if (skipped.length) {
      onNotice(
        `已跳过 ${skipped.length} 个不支持的文件（仅支持 PDF、TXT、Markdown）：${skipped
          .slice(0, 5)
          .map(candidate => candidate.relativePath)
          .join("、")}${skipped.length > 5 ? " 等" : ""}`,
      );
    }
    const batch = accepted.slice(0, MAX_BATCH_FILES);
    if (accepted.length > MAX_BATCH_FILES) {
      onNotice(`一次最多上传 ${MAX_BATCH_FILES} 个文件，本次先处理前 ${MAX_BATCH_FILES} 个。`);
    }
    if (batch.length) onUpload(batch, effectiveTarget);
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) return;
    const created = await onCreateKnowledgeBase(name.trim());
    if (created) {
      setTarget(created.id);
      setName("");
      setCreating(false);
    }
  }

  const targetBaseName =
    knowledgeBases.find(base => base.id === effectiveTarget)?.name || "所选知识库";

  return (
    <div
      onDragEnter={event => {
        event.preventDefault();
        dragDepth.current += 1;
        setDragging(true);
      }}
      onDragOver={event => event.preventDefault()}
      onDragLeave={() => {
        dragDepth.current = Math.max(0, dragDepth.current - 1);
        if (!dragDepth.current) setDragging(false);
      }}
      onDrop={event => {
        event.preventDefault();
        dragDepth.current = 0;
        setDragging(false);
        if (uploading) return;
        void candidatesFromDataTransfer(event.dataTransfer).then(queue);
      }}
    >
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[22px] font-semibold tracking-tight text-[#162422]">我的文档</h1>
          <p className="mt-1 text-sm text-[#5b6e6a]">
            资料按知识库归档，聊天时仅访问你授权的知识库。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Select
            value={effectiveTarget || undefined}
            disabled={!knowledgeBases.length}
            onValueChange={next => setTarget(next)}
          >
            <SelectTrigger aria-label="上传到知识库" className="w-40">
              <SelectValue placeholder="选择知识库" />
            </SelectTrigger>
            <SelectContent>
              {knowledgeBases.map(base => (
                <SelectItem key={base.id} value={base.id}>
                  {base.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button
            disabled={uploading || !effectiveTarget}
            onClick={() => input.current?.click()}
          >
            {uploading ? "解析中…" : "上传资料"}
          </Button>
          <Button
            variant="outline"
            disabled={uploading || !effectiveTarget}
            onClick={() => folderInput.current?.click()}
          >
            上传文件夹
          </Button>
          <Button variant="outline" onClick={() => setCreating(value => !value)}>
            {creating ? "取消" : "新建知识库"}
          </Button>
          <input
            ref={input}
            className="hidden"
            type="file"
            multiple
            accept=".pdf,.txt,.md"
            onChange={event => {
              queue(candidatesFromFileList(event.target.files || []));
              event.target.value = "";
            }}
          />
          <input
            ref={folderInput}
            className="hidden"
            type="file"
            multiple
            accept=".pdf,.txt,.md"
            {...{ webkitdirectory: "", directory: "" }}
            onChange={event => {
              queue(candidatesFromFileList(event.target.files || []));
              event.target.value = "";
            }}
          />
        </div>
      </div>

      {creating && (
        <form
          onSubmit={create}
          className="mt-4 flex gap-2 rounded-xl border border-[#dfeae6] bg-[#f6faf8] p-3"
        >
          <Input
            value={name}
            onChange={event => setName(event.target.value)}
            placeholder="知识库名称，例如「产品资料」"
            maxLength={60}
          />
          <Button type="submit" disabled={!name.trim()}>
            创建
          </Button>
        </form>
      )}

      <div
        role="button"
        tabIndex={0}
        aria-label="拖拽或点击上传资料"
        onClick={() => !uploading && effectiveTarget && input.current?.click()}
        onKeyDown={event => {
          if ((event.key === "Enter" || event.key === " ") && !uploading && effectiveTarget) {
            input.current?.click();
          }
        }}
        className={`mt-5 cursor-pointer rounded-xl border border-dashed px-5 py-6 text-center transition-colors ${
          dragging
            ? "border-[#187a6e] bg-[#e6f4f1]"
            : "border-[#c7ddd7] bg-[#f6faf8] hover:border-[#187a6e] hover:bg-[#ecf6f3]"
        } ${uploading ? "cursor-progress opacity-70" : ""}`}
      >
        <p className="text-sm font-medium text-[#162422]">
          {uploading
            ? "正在解析资料…"
            : dragging
              ? "松开即可上传文件或文件夹"
              : "把文件或文件夹拖到这里上传"}
        </p>
        <p className="mt-1 text-xs text-[#5b6e6a]">
          支持 PDF、TXT、Markdown，文件夹会递归展开（自动跳过隐藏目录和 node_modules）
          {effectiveTarget ? `，归档到「${targetBaseName}」` : ""}。
        </p>
      </div>

      <div className="mt-5 flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => setFilter("all")}
          className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
            filter === "all"
              ? "border-[#187a6e] bg-[#187a6e] text-white"
              : "border-[#dfeae6] bg-white text-[#526662] hover:bg-[#f2f7f5] hover:text-[#162422]"
          }`}
        >
          全部 <span className="tabular-nums opacity-75">{documents.length}</span>
        </button>
        {knowledgeBases.map(base => (
          <button
            key={base.id}
            type="button"
            onClick={() => setFilter(base.id)}
            className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
              filter === base.id
                ? "border-[#187a6e] bg-[#187a6e] text-white"
                : "border-[#dfeae6] bg-white text-[#526662] hover:bg-[#f2f7f5] hover:text-[#162422]"
            }`}
          >
            {base.name} <span className="tabular-nums opacity-75">{base.document_count}</span>
          </button>
        ))}
      </div>

      <div className="mt-5 overflow-hidden rounded-xl border border-[#dfeae6] bg-white">
        <div className="flex items-center justify-between border-b border-[#ebf2ef] px-5 py-3.5 text-sm font-medium text-[#162422]">
          <span>
            {filter === "all"
              ? "全部资料"
              : knowledgeBases.find(base => base.id === filter)?.name || "知识库"}
          </span>
          <span className="text-xs font-normal tabular-nums text-[#5b6e6a]">
            共 {visible.length} 份
          </span>
        </div>

        {visible.length ? (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] text-left text-sm">
              <thead className="border-b border-[#e2ece9] bg-white text-xs text-[#5b6e6a]">
                <tr>
                  <th className="px-5 py-3 font-medium">名称</th>
                  <th className="px-5 py-3 font-medium">知识库</th>
                  <th className="px-5 py-3 font-medium">状态</th>
                  <th className="px-5 py-3 text-right font-medium">分块</th>
                  <th className="px-5 py-3 font-medium">解析器</th>
                  <th className="px-5 py-3" />
                </tr>
              </thead>
              <tbody>
                {visible.map(document => (
                  <tr
                    key={document.document_id}
                    className="border-t border-[#edf3f1] transition-colors hover:bg-[#f6faf8]/60"
                  >
                    <td className="px-5 py-3.5 font-medium text-[#162422]">
                      {document.document_name}
                    </td>
                    <td className="px-5 py-3.5">
                      <Select
                        value={document.knowledge_base_id || undefined}
                        onValueChange={next => next && onMoveDocument(document.document_id, next)}
                      >
                        <SelectTrigger
                          aria-label={`移动 ${document.document_name}`}
                          className="h-8 w-36 px-2.5 text-xs"
                        >
                          <SelectValue placeholder="未分组" />
                        </SelectTrigger>
                        <SelectContent>
                          {knowledgeBases.map(base => (
                            <SelectItem key={base.id} value={base.id}>
                              {base.name}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </td>
                    <td className="px-5 py-3.5">
                      {document.status === "ready" ? (
                        <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[#16794f]">
                          <span className="h-1.5 w-1.5 rounded-full bg-[#16794f]" />
                          已就绪
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[#c4363c]">
                          <span className="h-1.5 w-1.5 rounded-full bg-[#c4363c]" />
                          索引失败
                        </span>
                      )}
                    </td>
                    <td className="px-5 py-3.5 text-right font-mono text-xs tabular-nums text-[#5b6e6a]">
                      {document.chunk_count}
                    </td>
                    <td className="px-5 py-3.5 font-mono text-xs text-[#5b6e6a]">
                      {document.parser}
                    </td>
                    <td className="px-5 py-3.5 text-right">
                      <Button
                        variant="ghost"
                        className="h-8 px-2.5 text-xs"
                        onClick={() => onOpen(document.document_id)}
                      >
                        查看
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="grid min-h-64 place-items-center px-6 text-center">
            <div>
              <p className="text-sm font-medium text-[#162422]">
                {filter === "all" ? "还没有个人文档" : "这个知识库还没有资料"}
              </p>
              <p className="mt-1.5 text-xs text-[#5b6e6a]">
                上传 PDF、TXT 或 Markdown 后即可开始检索。
              </p>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
