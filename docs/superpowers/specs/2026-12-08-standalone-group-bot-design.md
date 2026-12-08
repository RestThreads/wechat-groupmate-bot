# 独立群聊 AI 机器人（脱离 DSH）设计

日期：2026-12-08
状态：已按用户反馈修订，待用户审阅

## 1. 目标与范围

把 `dsh-wechat-bridge` 改造成**不依赖 DSH** 的独立微信群聊 AI 机器人。

已确认的决定：

| 项 | 决定 |
| --- | --- |
| 运行环境 | Windows 机器 / 虚拟机；沿用「读微信 4.x 本地库 + UI Automation 发送」，底座仍是 `wechatauto-replica` |
| 模型 | 只用 DeepSeek（OpenAI 兼容接口），识图也用 DeepSeek 的多模态能力 |
| 触发 | 仅群聊，**被 @ 才回，主人也必须 @**（去掉原有「主人免 @」「活跃群」） |
| 能力 | 每群独立记忆 + 人设（基础）；识图；表情包发送；工具调用；群聊日记/总结 |
| 管理界面 | 完整网页设置页（本机访问） |
| 架构 | Python 单进程（FastAPI），桥接作为内部模块，不再走 HTTP 轮询 |

非目标：Mac/Linux 上收发微信；多模型提供商抽象；私聊机器人（默认忽略私聊，保留开关）。

## 2. 目录结构

```
wechat-groupmate-bot/
  app.py              入口：起 FastAPI、起收发线程、起定时任务
  config.py           配置读写、校验、热重载（config.yaml，30 秒内生效）
  wechat/
    transport.py      ChatTransport 抽象接口 + 标准化事件类型
    reader.py         读本地库 → 事件（从 bridge/wechat_bridge.py 拆出）
    sender.py         UIA 发文字/图片、失败熔断（同上）
    mention.py        判断「是否 @ 了机器人」
  core/
    router.py         过滤与触发判断
    agent.py          DeepSeek 对话 + 工具调用循环
    memory.py         每群上下文窗口 + 摘要（SQLite）
    throttle.py       发送节流
    outbox.py         串行发送队列
  features/
    vision.py         图片落盘与多模态消息构造
    memes.py          表情库与 `[表情: 描述]` 解析
    tools/            工具注册表 + 内置工具（天气、搜索）
    diary.py          日记落盘与定时总结
  web/                FastAPI 路由 + 静态前端
  tests/
```

## 3. 数据流

读库 → 标准化事件 → `router`（屏蔽名单 → 群开关/白名单 → 是否 @ 机器人）→ 取该群上下文 → `agent`（DeepSeek，可多轮工具调用）→ `throttle` → `outbox` → `sender`（UIA）。

未被 @ 的群消息：只写入记忆窗口与日记，**不调用模型**。

## 4. 各模块要点

### 4.1 `wechat/`
- `ChatTransport` 抽象：`poll() -> list[Event]`、`send_text(chat, text)`、`send_image(chat, path)`。真实实现在 Windows；测试用内存假实现。
- 事件字段：`chat_id`、`chat_name`、`is_group`、`sender_id`、`sender_name`、`text`、`image_path?`、`mentions: list[wxid]`、`ts`。
- 机器人自己发的消息不进触发判断（沿用「最近发送记录」+ 发送后窗口期防回环）。
- UIA 发送失败熔断沿用现有行为：连续失败暂停发送，状态页告警。

### 4.2 `mention.py`
- **第一期沿用原有做法**：正文（`raw`）里含机器人别名（`@<群昵称>` 等，可配置）即视为被 @。已知缺点：可能误触发或漏判。
- 抽成独立模块、对外只暴露 `is_mentioned(event) -> bool`，并在 `Event` 里预留 `mentions` 字段。
- 开发机不是 Windows，无法验证 `atuserlist` 是否可读；以后在 Windows 真机上确认可读，再把它作为首选实现，别名匹配作为兜底，调用方不用改。

### 4.3 `router.py`
顺序：屏蔽名单 → 非群聊则忽略（配置可开私聊）→ 群开关与白名单 → 是否 @ 机器人。主人身份只影响工具权限，不影响是否回复。

### 4.4 `agent.py`
- 输入：人设 system prompt（全局默认，可按群覆盖）+ 该群最近 N 条上下文（每条带发言人昵称）+ 当前消息（含图片则用多模态消息）。
- 工具调用循环最多 4 轮，超限则带已有信息直接回答。
- 一次触发最多回复一条；过长则按字数拆段发送，仍计一次。
- 失败：重试 2 次，仍失败则群内静默，只写日志。

### 4.5 `memory.py`
- 每群滚动窗口，窗口外旧消息由模型压缩成摘要，存 `data/memory.db`（SQLite），重启不丢。
- 未被 @ 的消息也入窗口。

### 4.6 `throttle.py`
群回复最小间隔（默认 30 秒）、每群每小时上限（默认 6）。被 @ 但超限时回一条简短提示，不静默丢弃。

### 4.7 `features/vision.py`
- 被 @ 的消息带图，或 @ 时引用了图：落盘后用 OpenAI 兼容的多模态消息交给 DeepSeek。
- 配置项 `vision_model` 可选覆盖，留空则用对话模型。
- 图片传参格式与可用模型名**尚未确认**，放到第二期开头对照 DeepSeek 当前文档解决；第一期不做识图。
- 未取到图或调用失败：在上下文里标「图片未能识别」，不阻断回复。

### 4.8 `features/memes.py`
- 保留 `[表情: 描述]` 约定。表情库为本地目录 + `index.json`（文件名、caption、关键词），按关键词匹配。
- 匹配不到则退化成文字，不丢内容。

### 4.9 `features/tools/`
- 注册表：每个工具声明名称、JSON schema、权限档（`safe` / `owner`）、超时。
- 群友只能触发 `safe`；`owner` 档默认不提供任何内置工具。
- 内置：天气、网页搜索（服务商可配置）。自定义工具 = 往 `tools/` 放 Python 文件，用装饰器注册。
- 调用出错：把错误文本回给模型，不使整轮失败。

### 4.10 `features/diary.py`
- 所有群消息（含未 @ 的）按天落盘 `data/diary/<群>/<日期>.md`。
- 定时任务（默认每日固定时刻）让 DeepSeek 总结前一天；也可 @ 后说「总结一下今天」触发。

### 4.11 `web/`
- FastAPI 后端 + 静态单页前端（原生 JS，免构建），只监听 `127.0.0.1`，带本地访问令牌。
- 页面：状态（桥接连接、日志、发送队列）、群管理（开关/人设/白名单）、模型（DeepSeek key/接口/视觉覆盖/人设模板）、表情库、工具开关、屏蔽名单、日记查看。
- API key 只存本地配置文件，页面只显示掩码。

## 5. 测试

- `router / agent / memory / throttle / tools / memes` 基于假 `ChatTransport` 与假 DeepSeek 客户端做单元测试，可在 Mac 上跑。
- `wechat/` 真实实现只能在 Windows 验证：提供冒烟脚本（连微信 → 向「文件传输助手」发一句 → 读回）。

## 6. 分期

1. **核心闭环**：拆出 `wechat/`、`mention`（别名匹配）、`router`、`agent`（无工具）、`memory`、`throttle`、`outbox`、配置热重载、最简状态页。
2. **增强能力**：识图、表情包、工具调用。
3. **管理与沉淀**：完整网页设置页、日记与定时总结。

每期各自走「计划 → 实现」，上一期结束时机器人必须可独立运行。

## 7. 从旧代码迁移

- 保留并拆分：`bridge/wechat_bridge.py` 里的读库、UIA 发送、熔断、防回环、日记落盘逻辑。
- 丢弃：`lib/host.js` 中与 DSH `ctx`、会话绑定、会话标题、agent 绑定相关的全部代码，`lib/client.js` 的 DSH 插槽 UI，`cordis.patch.yml`，`package.json` 里的 `dsh` 字段。
- 重写：权限模型（改为工具分档）、配置（JSON → YAML）、设置页。
- **新建仓库**实现，旧仓库只作参考，不在其上改。新仓库路径待用户选定。

## 8. 风险

- 微信个人号自动化非官方接口，有封号风险；被 @ 才回、节流与熔断是主要缓解手段，建议先用小号。
- 微信升级可能使 `wechatauto` 的控件地址表失效。
- 别名匹配式 @ 识别不精确（见 4.2）；`atuserlist` 方案待 Windows 真机验证。
- 同一微信号不得同时运行两个桥。
