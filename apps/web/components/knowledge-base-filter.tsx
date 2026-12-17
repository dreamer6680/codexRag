"use client";

export type FilterKnowledgeBase = {
  id: string;
  name: string;
  document_count: number;
};

export function KnowledgeBaseFilter({ bases, selected, saving, onChange }: {
  bases: FilterKnowledgeBase[];
  selected: string[];
  saving: boolean;
  onChange: (ids: string[]) => void;
}) {
  const label = !bases.length
    ? "暂无知识库"
    : selected.length
      ? `可访问 ${selected.length}/${bases.length} 个知识库`
      : `可访问全部 ${bases.length} 个知识库`;

  return <details className="relative">
    <summary className="list-none cursor-pointer rounded-md border bg-white px-3 py-2 text-sm font-medium hover:bg-zinc-50">{label}</summary>
    <div className="absolute right-0 z-20 mt-2 w-80 rounded-lg border bg-white p-4 shadow-xl">
      <div className="flex items-center justify-between"><p className="text-sm font-medium">AI 可访问的知识库</p>{saving && <span className="text-xs text-zinc-500">保存中…</span>}</div>
      <p className="mt-1 text-xs leading-5 text-zinc-500">未勾选的知识库不会参与本次聊天检索。</p>
      <label className="mt-3 flex cursor-pointer items-center gap-2 rounded-md p-2 text-sm hover:bg-zinc-50">
        <input type="radio" checked={!selected.length} onChange={() => onChange([])} />全部知识库
      </label>
      <div className="mt-2 max-h-56 space-y-1 overflow-y-auto border-t pt-2">
        {bases.map(base => <label key={base.id} className="flex cursor-pointer items-center gap-2 rounded-md p-2 text-sm hover:bg-zinc-50">
          <input type="checkbox" checked={selected.includes(base.id)} onChange={event => {
            const next = event.target.checked
              ? [...selected, base.id]
              : selected.filter(id => id !== base.id);
            onChange(next);
          }} />
          <span className="min-w-0 flex-1 truncate">{base.name}</span>
          <span className="text-xs text-zinc-400">{base.document_count} 份</span>
        </label>)}
        {!bases.length && <p className="p-2 text-sm text-zinc-500">还没有知识库，请先在「我的文档」中创建。</p>}
      </div>
    </div>
  </details>;
}
