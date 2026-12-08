# 借用 DSH 能力（主人授权的群可调用）设计

> **2026-12-08 更新：对接方式已改为直接调用 `dsh --profile headless`，不再经过 dsh-wechat-bridge 插件。**
> 原因：插件接口要求在 DSH 里绑定「默认会话」，而且所有任务挤在同一间会话里，超时后结果可能错位。
> 现在每个任务起一个独立的 `dsh --profile headless --permission-mode <权限> --approval-policy never -` 进程：
> 任务从标准输入传入，标准输出即结果；工作目录是 `data/dsh-work`；权限默认 `read-only`（能联网搜索、看网页，不能改东西）；
> 超时连进程树一起结束。配置项 `dsh.base_url / token / poll_sec` 换成 `dsh.command / permission_mode`。
> 授权、指令、模型何时调用、结果整理这些部分不变。下文中关于插件接口、`drain()` 防错位的内容已过时。
>
> **再次更新：每个群一个独立的 DSH 会话。** 改用 `--json` 输出：第一行 `{"type":"session","sessionId":…}`，
> 最后一行 `{"type":"final","text":…,"reason":{"kind":…}}`，启动失败为 `{"type":"error","message":…}`。
> 会话 id 存在 `dsh_sessions` 表（chat_id → session_id），之后用 `--session-id` 续用；DSH 的会话和工作目录绑定，
> 所以每个群的工作目录是 `data/dsh-work/<群>/`。续不上（不存在 / 目录不符 / 锁住）就新建；收回授权会清掉会话；
> 主人指令「重置DSH会话」或设置页按钮可手动清。全部事件存到 `data/dsh-logs/<群>/`，设置页可查看。

日期：2026-12-08
状态：已与用户逐段确认

## 1. 目标

群里有人 @ 机器人、问题需要查网站或用工具时，由我们的模型调用 `ask_dsh` 工具，把任务交给本机的 DSH 执行，拿回结果后由我们的模型整理成群聊语气发出。只有**主人授权过的群**能用；授权后该群所有人都能触发。

已确认的决定：

| 项 | 决定 |
| --- | --- |
| DSH 对接 | 方案 A：复用 dsh-wechat-bridge 插件的 HTTP 接口（`/receive` + `/outbox`），DSH 侧不写代码；我们这边封装在 `DshClient` 后面，以后可换 |
| 环境 | DSH 与机器人同一台 Windows；插件需安装，但**不启动它自带的桥接** |
| 主人 | 机器人用小号，主人用大号；配置 `owners` 只认 wxid |
| 触发 | 我们的模型自行判断是否调用 `ask_dsh` |
| 授权期限 | 一直有效直到收回，持久化，重启保留 |

## 2. 插件侧要求（写进 README）

- 插件设置：总开关 = 开、试运行 = 关、**外人只能聊天 = 关**（工具闸改由我们把关）、入站白名单留空、默认会话选一间专给机器人用的会话、可选接口令牌。
- 不点「启动桥接」：否则它会和我们抢微信和 `/outbox`。
- 不冒充主人：发给 DSH 的发言人如实填写，避免 DSH 把群友当主人泄露私人信息。

插件接口（已读源码确认）：`POST /dsh-wechat-bridge/receive`（`text/chat/chatId/chatType/sender/senderId/atMe`），`GET /dsh-wechat-bridge/outbox`（一次取空全部待发，元素含 `chat/text/images`），`POST /dsh-wechat-bridge/outbox/ack`（仅记日志），`GET /dsh-wechat-bridge/state`（连通性）。令牌在请求头 `x-bridge-token`。

## 3. 授权与指令

- 配置：`owners: [wxid...]`；`dsh: {enabled, base_url, token, timeout_sec, poll_sec, ack_text, max_pending}`。
- 指令只由**主人 wxid** 在**已启用的群**里 @ 机器人发出，规则匹配、不经模型：
  - `授权DSH` → 授权本群（回复中提醒风险）
  - `取消授权DSH` / `收回授权DSH` → 收回
  - `DSH状态` → 本群授权情况与 DSH 连通性
- 非主人发指令 → 回「只有主人可以授权 DSH」。
- 授权存 `data/memory.db` 的 `dsh_grants` 表。

## 4. 调用流程

1. 群已授权且 `dsh.enabled` 时，模型的请求里才带 `ask_dsh(task)` 工具；否则与第一期完全相同。
2. 模型调用 `ask_dsh` → 路由先回 `ack_text`，把任务交给后台 `DshWorker`（单线程、串行；排队超过 `max_pending` 直接回「手上的活太多了」）。收消息线程不等待。
3. Worker 用唯一聊天名 `wgb-<id>` POST `/receive`，每 `poll_sec` 秒取 `/outbox`，按聊天名对号；对不上的旧结果记日志丢弃。
4. 拿到结果 → 带着工具结果再调一次模型（`tool_choice: none`）整理成群聊语气 → 发送并写入记忆。模型整理失败则直接发 DSH 原文（已回过「收到」，不能静默）。
5. 节流：一次查询记一次；「收到」不额外计数。DSH 返回的图片暂不转发，只记日志。
6. **超时后的错位防护**：插件按会话只记一个「回给谁」，新的 `/receive` 会覆盖它。若上一个任务超时但 DSH 仍在跑，其结果会被贴上新任务的聊天名。因此任务超时后，Worker 在发下一个任务前先 `drain()` 等这个迟到结果（最多 `timeout_sec`）并丢弃；仍等不到则继续并写警告日志。
7. **非主人发指令**也受节流约束，防止有人刷「授权DSH」逼机器人高频发消息。

## 5. 出错

| 情况 | 群里回复 |
| --- | --- |
| 插件拒收 / 连不上 / 令牌不对 | 「DSH 那边暂时用不了」，原因写日志 |
| 超过 `timeout_sec` | 「DSH 查太久了，这次先算了」 |

启动时若 `dsh.enabled`，请求一次 `/state` 并把结果写日志。

## 6. 风险

授权后，群友的话会经模型转述交给 DSH 执行；DSH 可执行命令、读写文件。只授权可信的群。主人身份只认 wxid（群昵称可被任何人改成相同）。

## 7. 测试

假插件 HTTP（`httpx.MockTransport`）+ 假模型，在 Mac 上覆盖：授权/收回/状态/非主人、工具只在授权群出现、对号、超时、拒收、繁忙、整理失败回退。真实 DSH 在 Windows 上验证。
