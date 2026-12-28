"use client";

import * as React from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton, TopProgressBar } from "@/components/ui/skeleton";
import {
  createAgent,
  createConnector,
  deleteAgent,
  deleteMemory,
  listAgents,
  listConnectors,
  listMemories,
  probeConnector,
  updateAgent,
  upsertMemory,
  type AgentProfile,
  type ConnectorProbeResult,
  type MemoryItem,
  type TenantConnector,
} from "@/lib/platform-api";
import { cn } from "@/lib/utils";

type HubTab = "agents" | "connectors" | "memories";

const AVAILABLE_TOOLS = [
  "knowledge_search",
  "business_query",
  "workflow_action",
  "external_connector",
  "memory_recall",
];

export interface AgentsHubViewProps {
  tenantId: string;
}

export function AgentsHubView({ tenantId }: AgentsHubViewProps) {
  const [activeTab, setActiveTab] = React.useState<HubTab>("agents");
  const [loading, setLoading] = React.useState(true);
  const [refreshing, setRefreshing] = React.useState(false);
  const hasLoadedRef = React.useRef(false);
  const [error, setError] = React.useState<string | null>(null);

  const [agents, setAgents] = React.useState<AgentProfile[]>([]);
  const [connectors, setConnectors] = React.useState<TenantConnector[]>([]);
  const [memories, setMemories] = React.useState<MemoryItem[]>([]);

  // Agent form state
  const [editingAgentId, setEditingAgentId] = React.useState<string | null>(null);
  const [agentName, setAgentName] = React.useState("");
  const [agentDesc, setAgentDesc] = React.useState("");
  const [agentMode, setAgentMode] = React.useState<"pipeline" | "agentic" | "hybrid">("agentic");
  const [agentTools, setAgentTools] = React.useState<string[]>(["knowledge_search", "business_query"]);
  const [agentMaxCalls, setAgentMaxCalls] = React.useState(6);
  const [agentIsDefault, setAgentIsDefault] = React.useState(false);
  const [savingAgent, setSavingAgent] = React.useState(false);

  // Connector form state
  const [connName, setConnName] = React.useState("");
  const [connType, setConnType] = React.useState<"http" | "mcp">("http");
  const [connEndpoint, setConnEndpoint] = React.useState("");
  const [connRequireApproval, setConnRequireApproval] = React.useState(true);
  const [savingConnector, setSavingConnector] = React.useState(false);
  const [probeResults, setProbeResults] = React.useState<Record<string, ConnectorProbeResult>>({});
  const [probingId, setProbingId] = React.useState<string | null>(null);

  // Memory form state
  const [memScope, setMemScope] = React.useState<"user" | "tenant">("tenant");
  const [memKey, setMemKey] = React.useState("");
  const [memContent, setMemContent] = React.useState("");
  const [savingMemory, setSavingMemory] = React.useState(false);

  const loadAll = React.useCallback(async () => {
    if (hasLoadedRef.current) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }
    setError(null);
    try {
      const [agentList, connectorList, memoryList] = await Promise.all([
        listAgents({ tenantId }),
        listConnectors({ tenantId }),
        listMemories(undefined, { tenantId }),
      ]);
      setAgents(agentList);
      setConnectors(connectorList);
      setMemories(memoryList);
      hasLoadedRef.current = true;
    } catch (err) {
      const message = err instanceof Error ? err.message : "加载 Agent 中心数据失败";
      setError(message);
      toast.error(message);
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [tenantId]);

  React.useEffect(() => {
    void loadAll();
  }, [loadAll]);

  function resetAgentForm() {
    setEditingAgentId(null);
    setAgentName("");
    setAgentDesc("");
    setAgentMode("agentic");
    setAgentTools(["knowledge_search", "business_query"]);
    setAgentMaxCalls(6);
    setAgentIsDefault(false);
  }

  function startEditAgent(agent: AgentProfile) {
    setEditingAgentId(agent.id);
    setAgentName(agent.name);
    setAgentDesc(agent.description ?? "");
    setAgentMode(agent.mode);
    setAgentTools(agent.tools);
    setAgentMaxCalls(agent.max_tool_calls);
    setAgentIsDefault(Boolean(agent.is_default));
  }

  function toggleTool(tool: string) {
    setAgentTools((prev) =>
      prev.includes(tool) ? prev.filter((item) => item !== tool) : [...prev, tool],
    );
  }

  async function handleSaveAgent(event: React.FormEvent) {
    event.preventDefault();
    if (!agentName.trim()) return;
    setSavingAgent(true);
    setError(null);
    try {
      const payload = {
        name: agentName.trim(),
        description: agentDesc.trim() || undefined,
        mode: agentMode,
        tools: agentTools,
        max_tool_calls: Number(agentMaxCalls) || 6,
        is_default: agentIsDefault,
      };
      if (editingAgentId) {
        const updated = await updateAgent(editingAgentId, payload, { tenantId });
        setAgents((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
        toast.success("Agent 配置已更新");
      } else {
        const created = await createAgent(payload, { tenantId });
        setAgents((prev) => [...prev, created]);
        toast.success("已创建 Agent 配置");
      }
      resetAgentForm();
    } catch (err) {
      const message = err instanceof Error ? err.message : "保存 Agent 失败";
      setError(message);
      toast.error(message);
    } finally {
      setSavingAgent(false);
    }
  }

  async function handleDeleteAgent(agentId: string) {
    try {
      await deleteAgent(agentId, { tenantId });
      setAgents((prev) => prev.filter((item) => item.id !== agentId));
      toast.success("已删除 Agent");
    } catch (err) {
      const message = err instanceof Error ? err.message : "删除 Agent 失败";
      setError(message);
      toast.error(message);
    }
  }

  async function handleCreateConnector(event: React.FormEvent) {
    event.preventDefault();
    if (!connName.trim() || !connEndpoint.trim()) return;
    setSavingConnector(true);
    setError(null);
    try {
      const created = await createConnector(
        {
          name: connName.trim(),
          type: connType,
          endpoint_url: connEndpoint.trim(),
          require_approval: connRequireApproval,
        },
        { tenantId },
      );
      setConnectors((prev) => [...prev, created]);
      setConnName("");
      setConnEndpoint("");
      toast.success("已添加租户连接器");
    } catch (err) {
      const message = err instanceof Error ? err.message : "新增连接器失败";
      setError(message);
      toast.error(message);
    } finally {
      setSavingConnector(false);
    }
  }

  async function handleProbeConnector(connectorId: string) {
    setProbingId(connectorId);
    try {
      const result = await probeConnector(connectorId, { tenantId });
      setProbeResults((prev) => ({ ...prev, [connectorId]: result }));
    } catch (err) {
      setProbeResults((prev) => ({
        ...prev,
        [connectorId]: {
          ok: false,
          message: err instanceof Error ? err.message : "探测失败",
        },
      }));
    } finally {
      setProbingId(null);
    }
  }

  async function handleUpsertMemory(event: React.FormEvent) {
    event.preventDefault();
    if (!memKey.trim() || !memContent.trim()) return;
    setSavingMemory(true);
    setError(null);
    try {
      const saved = await upsertMemory(
        { scope: memScope, key: memKey.trim(), content: memContent.trim() },
        { tenantId },
      );
      setMemories((prev) => {
        const exists = prev.some((item) => item.id === saved.id);
        return exists ? prev.map((item) => (item.id === saved.id ? saved : item)) : [saved, ...prev];
      });
      setMemKey("");
      setMemContent("");
      toast.success("记忆条目已保存");
    } catch (err) {
      const message = err instanceof Error ? err.message : "保存记忆失败";
      setError(message);
      toast.error(message);
    } finally {
      setSavingMemory(false);
    }
  }

  async function handleDeleteMemory(memoryId: string) {
    try {
      await deleteMemory(memoryId, { tenantId });
      setMemories((prev) => prev.filter((item) => item.id !== memoryId));
      toast.success("已删除记忆条目");
    } catch (err) {
      const message = err instanceof Error ? err.message : "删除记忆失败";
      setError(message);
      toast.error(message);
    }
  }

  return (
    <div className="relative space-y-4 rounded-2xl bg-[#f2f7f5] p-5 text-[#162422]">
      <TopProgressBar active={refreshing} />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-[#162422]">Agent 能力中心</h2>
          <p className="text-xs text-[#5b6e6a]">
            管理租户 Agent 配置、外部 HTTP/MCP 连接器以及三层记忆规则
          </p>
        </div>
        <div className="flex rounded-xl border border-[#dfeae6] bg-[#ffffff] p-1">
          {(
            [
              { id: "agents", label: "Agent 广场与配置" },
              { id: "connectors", label: "租户连接器 (HTTP / MCP)" },
              { id: "memories", label: "租户与个人记忆" },
            ] as const
          ).map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id)}
              className={cn(
                "rounded-lg px-3 py-1.5 text-xs font-medium transition-colors",
                activeTab === tab.id
                  ? "bg-[#187a6e] text-white"
                  : "text-[#5b6e6a] hover:bg-[#f2f7f5] hover:text-[#162422]",
              )}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      {error ? (
        <div className="rounded-xl border border-[#c4363c]/30 bg-[#c4363c]/5 px-4 py-2.5 text-sm text-[#c4363c]">
          {error}
        </div>
      ) : null}

      {loading ? (
        <div
          role="status"
          aria-label="正在加载租户配置"
          className="grid gap-4 lg:grid-cols-3"
        >
          <div className="space-y-3 lg:col-span-2">
            {Array.from({ length: 4 }).map((_, index) => (
              <div
                key={index}
                className="rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-xs"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="flex-1 space-y-2">
                    <div className="flex items-center gap-2">
                      <Skeleton className="h-4 w-36" />
                      <Skeleton className="h-5 w-14 rounded-full" />
                      <Skeleton className="h-5 w-20 rounded-full" />
                    </div>
                    <Skeleton className="h-3.5 w-3/4" />
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Skeleton className="h-8 w-12" />
                    <Skeleton className="h-8 w-12" />
                  </div>
                </div>
                <div className="mt-3 flex flex-wrap gap-1.5">
                  <Skeleton className="h-5 w-24 rounded-full" />
                  <Skeleton className="h-5 w-20 rounded-full" />
                  <Skeleton className="h-5 w-28 rounded-full" />
                </div>
              </div>
            ))}
          </div>
          <div className="space-y-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4">
            <Skeleton className="h-4 w-32" />
            <div className="space-y-1.5">
              <Skeleton className="h-3 w-16" />
              <Skeleton className="h-9 w-full" />
            </div>
            <div className="space-y-1.5">
              <Skeleton className="h-3 w-12" />
              <Skeleton className="h-9 w-full" />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div className="space-y-1.5">
                <Skeleton className="h-3 w-14" />
                <Skeleton className="h-9 w-full" />
              </div>
              <div className="space-y-1.5">
                <Skeleton className="h-3 w-16" />
                <Skeleton className="h-9 w-full" />
              </div>
            </div>
            <div className="space-y-1.5">
              <Skeleton className="h-3 w-16" />
              <div className="flex flex-wrap gap-1.5">
                <Skeleton className="h-6 w-24 rounded-full" />
                <Skeleton className="h-6 w-20 rounded-full" />
                <Skeleton className="h-6 w-24 rounded-full" />
              </div>
            </div>
            <Skeleton className="h-9 w-full" />
          </div>
        </div>
      ) : activeTab === "agents" ? (
        <div
          className={cn(
            "grid gap-4 lg:grid-cols-3",
            refreshing && "pointer-events-none opacity-60 transition-opacity",
          )}
        >
          <div className="space-y-3 lg:col-span-2">
            {agents.length === 0 ? (
              <div className="rounded-xl border border-[#dfeae6] bg-[#ffffff] p-6 text-sm text-[#5b6e6a]">
                暂无 Agent 配置，请在右侧创建。
              </div>
            ) : (
              agents.map((agent) => (
                <div
                  key={agent.id}
                  className="rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4 shadow-xs"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <h3 className="text-sm font-semibold text-[#162422]">{agent.name}</h3>
                        {agent.is_default ? (
                          <Badge className="border-[#187a6e]/30 bg-[#187a6e]/10 text-[#187a6e]">
                            默认
                          </Badge>
                        ) : null}
                        <Badge>{agent.mode}</Badge>
                        <Badge>最多 {agent.max_tool_calls} 次调用</Badge>
                      </div>
                      {agent.description ? (
                        <p className="mt-1 text-xs text-[#5b6e6a]">{agent.description}</p>
                      ) : null}
                    </div>
                    <div className="flex items-center gap-1.5">
                      <Button
                        type="button"
                        variant="outline"
                        className="h-8 px-2.5 text-xs"
                        onClick={() => startEditAgent(agent)}
                      >
                        编辑
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        className="h-8 px-2.5 text-xs text-[#c4363c]"
                        onClick={() => void handleDeleteAgent(agent.id)}
                      >
                        删除
                      </Button>
                    </div>
                  </div>
                  <div className="mt-3 flex flex-wrap gap-1.5">
                    {agent.tools.map((tool) => (
                      <Badge key={tool} className="bg-[#f6faf8] font-mono text-[11px]">
                        {tool}
                      </Badge>
                    ))}
                  </div>
                </div>
              ))
            )}
          </div>

          <form
            onSubmit={handleSaveAgent}
            className="space-y-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4"
          >
            <h3 className="text-sm font-semibold text-[#162422]">
              {editingAgentId ? "编辑 Agent Profile" : "新建 Agent Profile"}
            </h3>
            <div>
              <label htmlFor="agent-name-input" className="block text-xs text-[#5b6e6a]">
                Agent 名称
              </label>
              <input
                id="agent-name-input"
                type="text"
                required
                value={agentName}
                onChange={(e) => setAgentName(e.target.value)}
                placeholder="例如：星海售后分析助手"
                className="mt-1 h-9 w-full rounded-lg border border-[#d7e5e0] bg-[#f6faf8] px-3 text-sm"
              />
            </div>
            <div>
              <label htmlFor="agent-desc-input" className="block text-xs text-[#5b6e6a]">
                说明
              </label>
              <input
                id="agent-desc-input"
                type="text"
                value={agentDesc}
                onChange={(e) => setAgentDesc(e.target.value)}
                placeholder="适用业务场景"
                className="mt-1 h-9 w-full rounded-lg border border-[#d7e5e0] bg-[#f6faf8] px-3 text-sm"
              />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label htmlFor="agent-mode-select" className="block text-xs text-[#5b6e6a]">
                  运行模式
                </label>
                <Select
                  value={agentMode}
                  onValueChange={(value) =>
                    setAgentMode(value as "pipeline" | "agentic" | "hybrid")
                  }
                >
                  <SelectTrigger
                    id="agent-mode-select"
                    size="md"
                    className="mt-1 w-full bg-[#f6faf8]"
                  >
                    <SelectValue placeholder="选择运行模式" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="agentic" description="自动多步规划与工具调用">
                      agentic
                    </SelectItem>
                    <SelectItem value="pipeline" description="固定检索生成链路">
                      pipeline
                    </SelectItem>
                    <SelectItem value="hybrid" description="按需混合调度">
                      hybrid
                    </SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div>
                <label htmlFor="agent-max-calls" className="block text-xs text-[#5b6e6a]">
                  最大工具调用
                </label>
                <input
                  id="agent-max-calls"
                  type="number"
                  min={1}
                  max={20}
                  value={agentMaxCalls}
                  onChange={(e) => setAgentMaxCalls(Number(e.target.value))}
                  className="mt-1 h-9 w-full rounded-lg border border-[#d7e5e0] bg-[#f6faf8] px-2.5 text-sm"
                />
              </div>
            </div>
            <div>
              <span className="block text-xs text-[#5b6e6a]">启用工具</span>
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {AVAILABLE_TOOLS.map((tool) => {
                  const selected = agentTools.includes(tool);
                  return (
                    <button
                      key={tool}
                      type="button"
                      onClick={() => toggleTool(tool)}
                      className={cn(
                        "rounded-full border px-2.5 py-0.5 font-mono text-[11px] transition-colors",
                        selected
                          ? "border-[#187a6e] bg-[#187a6e] text-white"
                          : "border-[#dfeae6] bg-[#f6faf8] text-[#5b6e6a]",
                      )}
                    >
                      {tool}
                    </button>
                  );
                })}
              </div>
            </div>
            <label className="flex items-center gap-2 text-xs text-[#162422]">
              <input
                type="checkbox"
                checked={agentIsDefault}
                onChange={(e) => setAgentIsDefault(e.target.checked)}
              />
              设为租户默认 Agent
            </label>
            <div className="flex items-center gap-2">
              <Button type="submit" disabled={savingAgent} className="flex-1">
                {savingAgent ? "保存中..." : editingAgentId ? "更新配置" : "创建 Agent"}
              </Button>
              {editingAgentId ? (
                <Button type="button" variant="outline" onClick={resetAgentForm}>
                  取消
                </Button>
              ) : null}
            </div>
          </form>
        </div>
      ) : activeTab === "connectors" ? (
        <div
          className={cn(
            "grid gap-4 lg:grid-cols-3",
            refreshing && "pointer-events-none opacity-60 transition-opacity",
          )}
        >
          <div className="space-y-3 lg:col-span-2">
            {connectors.length === 0 ? (
              <div className="rounded-xl border border-[#dfeae6] bg-[#ffffff] p-6 text-sm text-[#5b6e6a]">
                暂无租户连接器。
              </div>
            ) : (
              connectors.map((connector) => {
                const probe = probeResults[connector.id];
                return (
                  <div
                    key={connector.id}
                    className="rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="text-sm font-semibold">{connector.name}</span>
                          <Badge className="uppercase">{connector.type}</Badge>
                          {connector.require_approval ? (
                            <Badge className="border-[#9a5b13]/30 bg-[#9a5b13]/10 text-[#9a5b13]">
                              需人工审批
                            </Badge>
                          ) : null}
                        </div>
                        <p className="mt-1 font-mono text-xs text-[#5b6e6a]">
                          {connector.endpoint_url}
                        </p>
                      </div>
                      <Button
                        type="button"
                        variant="outline"
                        disabled={probingId === connector.id}
                        onClick={() => void handleProbeConnector(connector.id)}
                      >
                        {probingId === connector.id ? "探测中..." : "连通性探测"}
                      </Button>
                    </div>
                    {probe ? (
                      <p
                        className={cn(
                          "mt-2 text-xs",
                          probe.ok ? "text-[#16794f]" : "text-[#c4363c]",
                        )}
                      >
                        {probe.ok
                          ? `探测成功 (${probe.latency_ms ?? 0}ms)`
                          : `探测失败：${probe.message ?? "不可达"}`}
                      </p>
                    ) : null}
                  </div>
                );
              })
            )}
          </div>

          <form
            onSubmit={handleCreateConnector}
            className="space-y-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4"
          >
            <h3 className="text-sm font-semibold">新增 HTTP / MCP 连接器</h3>
            <div>
              <label htmlFor="conn-name-input" className="block text-xs text-[#5b6e6a]">
                连接器名称
              </label>
              <input
                id="conn-name-input"
                type="text"
                required
                value={connName}
                onChange={(e) => setConnName(e.target.value)}
                placeholder="例如：ERP 订单回调"
                className="mt-1 h-9 w-full rounded-lg border border-[#d7e5e0] bg-[#f6faf8] px-3 text-sm"
              />
            </div>
            <div>
              <label htmlFor="conn-type-select" className="block text-xs text-[#5b6e6a]">
                协议类型
              </label>
              <Select
                value={connType}
                onValueChange={(value) => setConnType(value as "http" | "mcp")}
              >
                <SelectTrigger
                  id="conn-type-select"
                  size="md"
                  className="mt-1 w-full bg-[#f6faf8]"
                >
                  <SelectValue placeholder="选择协议类型" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="http" description="标准 REST / Webhook 回调">
                    HTTP
                  </SelectItem>
                  <SelectItem value="mcp" description="Model Context Protocol 工具服务">
                    MCP
                  </SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div>
              <label htmlFor="conn-url-input" className="block text-xs text-[#5b6e6a]">
                Endpoint URL
              </label>
              <input
                id="conn-url-input"
                type="url"
                required
                value={connEndpoint}
                onChange={(e) => setConnEndpoint(e.target.value)}
                placeholder="https://api.example.com/mcp"
                className="mt-1 h-9 w-full rounded-lg border border-[#d7e5e0] bg-[#f6faf8] px-3 text-sm"
              />
            </div>
            <label className="flex items-center gap-2 text-xs text-[#162422]">
              <input
                type="checkbox"
                checked={connRequireApproval}
                onChange={(e) => setConnRequireApproval(e.target.checked)}
              />
              写操作需人工审批 (require_approval)
            </label>
            <Button type="submit" disabled={savingConnector} className="w-full">
              {savingConnector ? "添加中..." : "添加连接器"}
            </Button>
          </form>
        </div>
      ) : (
        <div
          className={cn(
            "grid gap-4 lg:grid-cols-3",
            refreshing && "pointer-events-none opacity-60 transition-opacity",
          )}
        >
          <div className="space-y-3 lg:col-span-2">
            {memories.length === 0 ? (
              <div className="rounded-xl border border-[#dfeae6] bg-[#ffffff] p-6 text-sm text-[#5b6e6a]">
                暂无租户或个人记忆条目。
              </div>
            ) : (
              memories.map((mem) => (
                <div
                  key={mem.id}
                  className="flex items-start justify-between gap-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4"
                >
                  <div>
                    <div className="flex items-center gap-2">
                      <Badge
                        className={
                          mem.scope === "tenant"
                            ? "border-[#187a6e]/30 bg-[#187a6e]/10 text-[#187a6e]"
                            : "bg-[#f6faf8]"
                        }
                      >
                        {mem.scope === "tenant" ? "租户记忆" : "个人记忆"}
                      </Badge>
                      <span className="font-mono text-xs font-semibold">{mem.key}</span>
                    </div>
                    <p className="mt-1.5 text-sm text-[#162422]">{mem.content}</p>
                  </div>
                  <Button
                    type="button"
                    variant="ghost"
                    className="h-8 px-2.5 text-xs text-[#c4363c]"
                    onClick={() => void handleDeleteMemory(mem.id)}
                  >
                    删除
                  </Button>
                </div>
              ))
            )}
          </div>

          <form
            onSubmit={handleUpsertMemory}
            className="space-y-3 rounded-xl border border-[#dfeae6] bg-[#ffffff] p-4"
          >
            <h3 className="text-sm font-semibold">写入记忆条目</h3>
            <div>
              <label htmlFor="mem-scope-select" className="block text-xs text-[#5b6e6a]">
                作用域
              </label>
              <Select
                value={memScope}
                onValueChange={(value) => setMemScope(value as "user" | "tenant")}
              >
                <SelectTrigger
                  id="mem-scope-select"
                  size="md"
                  className="mt-1 w-full bg-[#f6faf8]"
                >
                  <SelectValue placeholder="选择记忆作用域" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="tenant" description="全租户共享的业务口径与规则">
                    租户级 (tenant)
                  </SelectItem>
                  <SelectItem value="user" description="仅当前成员可见的个人偏好">
                    个人级 (user)
                  </SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div>
              <label htmlFor="mem-key-input" className="block text-xs text-[#5b6e6a]">
                记忆键 (key)
              </label>
              <input
                id="mem-key-input"
                type="text"
                required
                value={memKey}
                onChange={(e) => setMemKey(e.target.value)}
                placeholder="例如：refund_policy_note"
                className="mt-1 h-9 w-full rounded-lg border border-[#d7e5e0] bg-[#f6faf8] px-3 text-sm"
              />
            </div>
            <div>
              <label htmlFor="mem-content-input" className="block text-xs text-[#5b6e6a]">
                记忆内容
              </label>
              <textarea
                id="mem-content-input"
                required
                rows={3}
                value={memContent}
                onChange={(e) => setMemContent(e.target.value)}
                placeholder="输入长期偏好或租户业务口径"
                className="mt-1 w-full rounded-lg border border-[#d7e5e0] bg-[#f6faf8] p-2.5 text-sm"
              />
            </div>
            <Button type="submit" disabled={savingMemory} className="w-full">
              {savingMemory ? "保存中..." : "保存记忆"}
            </Button>
          </form>
        </div>
      )}
    </div>
  );
}
