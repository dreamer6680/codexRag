# 评测实时监控台（Eval Live Monitor）需求与实施计划

> **目标**：让用户在评测运行过程中与结束后，都能清晰看到每一题的 Agent 完整处理流程——正在跑第 2 题时，既可以实时盯着第 2 题在思考、检索还是调用工具、当前已耗时多久，也可以随时切到第 1 题复盘 AI 干了什么、每个环节分别花了多久、为何通过或未通过。
> **关联原型**：[eval-live-monitor-prototype.html](file:///Users/dream/study/codexRag/design-review/eval-live-monitor-prototype.html)

---

## 1. 业务与交互路线（对照基准）

### 1.1 角色与权限
- **适用角色**：具备当前租户访问权限的登录用户（与现有 `/api/v1/eval/*`、`/api/v1/benchmarks/*` 租户上下文与 RBAC 一致）。
- **数据隔离**：`list_eval_runs`、`get_eval_run`、`stream_eval_run`、`list_benchmark_runs`、`get_benchmark_run`、`stream_benchmark_run` 在运行态与持久化态均强制按 `tenant_id` 隔离，严禁跨租户枚举或订阅。

### 1.2 页面与入口
- **入口一：评测实验室 → 评测集 (`datasets`) → 评测记录与对比 (`runs`)**
  - 默认执行模式为 **真实 LLM 评测 (`Live`)**，工具栏提供 **抽样题数选择器（`3 / 5 / 10 / 全部`）**（默认 `5` 题），可一键切回「快速规则评测 (Simulated)」。
  - 点击「运行 Pipeline 评测」或「运行 Agentic 评测」后，立即创建异步评测任务并跳转至 `runs` Tab，直接展开**左右分栏实时监控台**。
  - 点击历史评测列表中的「查看评测明细」，在同一个左右分栏监控台组件中回放整批题目的完整处理流程与单轴耗时瀑布流。
- **入口二：评测实验室 → 性能与指标监控 (`monitor` / Benchmark DB)**
  - 点击「运行检索基准」或「运行端到端 Agent 基准」后，按所选抽样题数发起异步基准并在顶部展开**同一套左右分栏实时监控台**；历史记录「查看明细」复用该组件回放。

### 1.3 核心交互形式与全状态分支
- **整体布局（左右分栏实时监控台）**：
  - **顶部总览栏**：评测名称、模式徽章、实时连接状态（`SSE 实时流已连接` / `轮询同步中`）、**「自动跟随运行题」开关**、整批总耗时秒表、总体进度条（`已完成 X / N 题`）及实时汇总 KPI。
  - **左侧：固定题序队列（`planned_items`）**：
    - 启动即完整展示 1 ~ N 题：已完成（通过/未通过/报错 + 步数/得分/耗时）、运行中（主色高亮 + 呼吸灯 + 实时阶段 + 单题秒表）、排队中（等待提示）。
    - 支持 `全部` / `已完成` / `只看错题` 及错因分类 chips 筛选。
  - **右侧：当前选中题的完整处理流程与耗时**：
    - **非遮罩快捷跳回条**：正在看非运行题（如第 1 题）时，顶部提示「第 2 题正在实时运行 → 跳回第 2 题实时流」，不打断复盘。
    - **单条水平连续时间轴耗时瀑布流**：将本题的「思考 → 检索/重排 → 业务工具 → 生成回答」按发生顺序排在同一条水平时间轴上，按耗时占比着色，悬停看步骤耗时与占比，点击任意分段直接定位下方对应时间线节点，并附阶段耗时汇总图例与单题秒表。
    - **Agent 执行全流程时间线**：按轮次展示每步动作、耗时、工具入参、返回预览（可折叠）、思考记录与命中引用来源（文档/章节/相似度/摘录）。
    - **双栏结果核对**：左侧 AI 实时回答草稿 / 最终回答，右侧参考答案、期望证据命中清单、计分要点核对与错因诊断卡片。
- **加载、成功、失败与异常边界**：
  - **SSE 断线重连与降级**：支持 `\r\n\r\n` / `\n\n` 帧解析，SSE 异常中断最多自动短退避重连 2 次，仍不可用或上游未返回 `text/event-stream` 时自动降级为 **500ms 轮询**（瞬时轮询报错带 5 次退避容错，不停摆）。
  - **单题异常 / 整批失败**：保留已完成题目与报错详情，不阻塞整体排查。

---

## 2. 状态机与核心不变量

1. **Run 状态机**：`pending -> running -> completed | failed`（终态不可逆，服务端推送 `done` 后结束 SSE 流）。
2. **单题状态机**：`queued -> running -> passed | failed | error`。
3. **前端选中与跟随状态机**：`autoFollow = true` 时随新运行题自动切换；用户点击任意非运行题时自动置为 `false` 锁定当前阅读题；点击「跳回实时流」恢复 `true`。
4. **核心不变量**：
   - **切题不丢流**：SSE 订阅绑定在 `runId` 级，切看第 1 题时第 2 题事件持续更新。
   - **稳定 `slotKey`**：统一以 `slot:${item_id}` 标识队列项，任务结束回落持久化数据时绝不强制踢回第 1 题。
   - **历史回放一致**：Postgres / SQLite / 内存均持久化并兼容回填 `timeline_steps` 与 `stage_timings`。

---

## 3. 涉及文件与改造清单

| 层级 | 文件路径 | 核心改造点 |
| --- | --- | --- |
| 后端事件源 | `services/python-rag/app/graph.py` | Pipeline 模式检索与生成节点补全 `tool_start` / `tool_end` / `step` 流式事件 |
| 后端汇总与持久化 | `services/python-rag/app/evaluation/runner.py`<br>`services/python-rag/app/evaluation/benchmark_db.py`<br>`services/python-rag/app/evaluation/dataset.py` | 生成与回填 `timeline_steps` / `stage_timings`；`get_run` 严格按 `tenant_id` 隔离；支持 `run_all` 全量评测 |
| 后端 SSE 与队列 | `services/python-rag/app/routers/platform.py` | 下发 `planned_items` / `current_item_index` / `current_item_elapsed_ms` / `current_stage_timings`；新增 `/eval/runs/{id}/stream` 与 `/benchmarks/runs/{id}/stream` SSE 端点；租户强隔离与队列清理 |
| Next.js 代理 | `apps/web/app/api/platform/[...path]/route.ts` | 仅对明确 `GET .../stream` 路由启用 `timeoutMs: 0` 与无缓冲 SSE 流式透传 |
| 前端 SSE 客户端 | `apps/web/lib/platform-api.ts` | 新增 `subscribeEvalRunStream` / `subscribeBenchmarkRunStream`（含 2 次短退避重连与非流立即降级） |
| 共享监控组件 | `apps/web/components/platform/eval-live-monitor.tsx` | 左右分栏实时监控台 + 单条水平连续时间轴耗时瀑布流 + 稳定题序队列 + 完整轨迹与错因诊断 |
| 评测页集成 | `apps/web/components/platform/eval-lab-view.tsx` | `runs` 与 `monitor` 统一复用 `EvalLiveMonitor`；默认 `Live` 模式；工具栏新增「抽样题数：3 / 5 / 10 / 全部」选择器 |

---

## 4. 阶段排期与细粒度任务清单（Checklist）

### 阶段 1：方案与原型确认（已完成）
- [x] 梳理现有评测前后端代码与体验差距
- [x] 输出可交互 HTML 原型并确认采用**单条水平时间轴耗时瀑布流**、在当前 `agentRag` 分支修改、工具栏新增「抽样题数：3 / 5 / 10 / 全部」选择器

### 阶段 2：后端实时数据结构、计时与 SSE 推送（已完成）
- [x] 补全 `graph.py` Pipeline 模式检索/生成流式事件
- [x] 增强 `platform.py` 步骤耗时记录、`planned_items` 队列下发与 SSE 广播端点
- [x] 持久化并兼容回填 `stage_timings` 与 `timeline_steps`，补全 `run_all` 与跨租户强隔离
- [x] 后端 pytest 32 项测试全部通过

### 阶段 3：Next.js 流式代理与共享左右分栏监控台组件（已完成）
- [x] 修复 `/api/platform/[...path]/route.ts` SSE 无缓冲流式透传（限定 `GET .../stream`）
- [x] 封装前端 SSE 订阅客户端（含重连、清理与 500ms 轮询自动降级）
- [x] 开发共享 `EvalLiveMonitor`（左右分栏 + 单轴耗时瀑布流 + 自动跟随与快捷跳回）
- [x] 接入 `eval-lab-view.tsx` 的 `runs` 与 `monitor` 入口，默认 Live 模式并支持抽样题数选择

### 阶段 4：端到端验证、对抗 Review 与交付（已完成代码交付，待人工登录态抽检）
- [x] 无上下文对抗审查并逐条修复所有高/中/低危发现（租户隔离、Benchmark 完成刷新竞态、SSE 队列泄漏与重连、稳定 `slotKey`、瀑布流 `NaN`/索引对齐）
- [x] 重跑后端 pytest（32 passed）、前端 Vitest（130 passed）、TypeScript 校验与 `next build` 全绿
- [ ] 浏览器登录态实测（因本地 `.env.local` 启用了 Supabase 登录鉴权，浏览器自动跳转 `/login`，待用户登录后按人工链路抽检）
- [x] 按“改一点交一点”提交代码至 `agentRag` 分支
