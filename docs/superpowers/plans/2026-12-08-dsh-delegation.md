# 借用 DSH 能力 Implementation Plan

> **For agentic workers:** 用 superpowers:executing-plans 逐个任务执行；每个任务测试先行。

**Goal:** 主人授权的群里，模型可调用 `ask_dsh` 把任务交给本机 DSH（经 dsh-wechat-bridge 插件接口），结果由我们整理后发回群里。

**Architecture:** 新增 `GrantStore`（授权持久化）、`commands`（主人指令解析）、`DshClient`（插件 HTTP）、`DshWorker`（后台串行执行）；`ChatClient` 增加带工具的 `chat()`；`Agent` 增加 `respond()/finish()`；`Router` 在调用模型前处理主人指令，并在授权群开放工具。

**Tech Stack:** 现有栈 + httpx（已是 openai 的依赖，这里显式声明）。

**设计依据:** `docs/superpowers/specs/2026-12-08-dsh-delegation-design.md`

---

### Task 1: 配置 `owners` 与 `dsh` 段
- Modify: `wechat_groupmate_bot/config.py`（`DshConfig`、`Config.owners`、`Config.is_owner`）
- Test: `tests/test_config.py` 增加：默认 `dsh.enabled=False`、解析各字段、`is_owner` 只认 wxid、`owners` 非列表报错。

### Task 2: 授权存储 `GrantStore`
- Create: `wechat_groupmate_bot/core/grants.py`；Test: `tests/test_grants.py`
- 覆盖：授权/重复授权、收回/收回不存在、`is_granted`、`list`、重开数据库后仍在。

### Task 3: 主人指令解析
- Create: `wechat_groupmate_bot/core/commands.py`；Test: `tests/test_commands.py`
- 覆盖：`授权DSH`（大小写、空格不敏感）、`取消授权DSH`/`收回授权DSH`、`DSH状态`、普通句子含「授权」不算指令。

### Task 4: 模型工具调用
- Modify: `wechat_groupmate_bot/core/llm.py`（`ToolCall`、`LLMReply`、`DeepSeekClient.chat(messages, tools, tool_choice)`；`complete()` 保持不变）
- Test: `tests/test_llm.py` 增加：传 tools/tool_choice、解析 tool_calls、`assistant_message()` 可回填、重试仍生效。

### Task 5: Agent `respond()` / `finish()`
- Modify: `wechat_groupmate_bot/core/agent.py`；Test: `tests/test_agent.py` 增加
- 覆盖：不允许 DSH 时走旧路径（只用 `complete`）；允许时带工具；模型直接回答 → 分段；调用 `ask_dsh` → 返回待办（含 task 与续接消息，多余的 tool call 也有占位结果）；`finish` 用 `tool_choice=none` 整理；整理失败回退 DSH 原文；task 为空/JSON 坏 → 当普通回复失败处理。

### Task 6: `DshClient`
- Create: `wechat_groupmate_bot/core/dsh.py`；Test: `tests/test_dsh_client.py`（`httpx.MockTransport`）
- 覆盖：`ping`；`ask` 成功对号（夹杂别的聊天名的旧结果被丢弃并 ack 自己那条）；`/receive` 返回 `ok:false`；HTTP 异常；超时；令牌头。

### Task 7: `DshWorker`
- Create: `wechat_groupmate_bot/core/dsh_worker.py`；Test: `tests/test_dsh_worker.py`
- 覆盖：成功 → 整理后入发送队列并写记忆；失败/超时 → 固定提示；`max_pending` 满 → `submit` 返回 False；线程异常不死。

### Task 8: Router 接入
- Modify: `wechat_groupmate_bot/core/router.py`；Test: `tests/test_router.py` 增加
- 覆盖：主人授权/收回/状态；非主人发指令被拒；未启用群的指令无效；未授权群模型看不到工具；授权群调用工具 → 回「收到」并入队；繁忙提示；指令不走节流和模型。

### Task 9: 装配、状态页、样例配置、冒烟脚本、README
- Modify: `app.py`（GrantStore、DshWorker、启动连通性检查）、`web/server.py`（列出授权群）、`config.example.yaml`、`tools/smoke_windows.py`（打印发言人 wxid）、`README.md`（插件设置步骤与风险）、`pyproject.toml`（httpx）
- Test: `tests/test_app.py`、`tests/test_web.py` 增加端到端：授权 → 查询 → 结果发回。

### Task 10: 全量验证
- `pytest -q` 全绿；pyflakes 干净；`--fake` 手动跑一遍授权指令。
