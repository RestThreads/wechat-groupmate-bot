# wechat-groupmate-bot

微信群聊 AI 机器人：**被 @ 才回**（主人也一样），DeepSeek 驱动，不依赖 DSH。

- 收：读微信 4.x 本地数据库（只读，需微信保持登录）
- 发：Windows UI Automation 驱动微信窗口真的去打字
- 用的是你**自己的微信号**，不是官方机器人；有封号风险，建议先用小号 / 测试号

> 收发层移植自 [dsh-wechat-bridge](https://github.com/thawline/dsh-wechat-bridge)（MIT），见 `NOTICE`。

## 状态

第一期（核心闭环）：群聊 @ 触发、DeepSeek 对话、每群记忆与摘要、人设、节流、配置热重载、最简状态页。
识图、表情包、工具调用在第二期；完整网页设置页与群聊日记在第三期。设计见 `docs/superpowers/specs/`。

## 在没有微信的机器上试一试（Mac / Linux / Windows 均可）

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp config.example.yaml config.yaml          # 改 aliases、groups.overrides，填 llm.api_key 或设 DEEPSEEK_API_KEY
python -m wechat_groupmate_bot.app --fake   # 终端里输入：我的测试群|小明|@小助手 你好
pytest
```

默认 `dry_run: true`，只在日志里写「本该发什么」；状态页：<http://127.0.0.1:8765/>。

## 接真实微信（仅 Windows）

1. 微信 4.x 登录并保持运行。
2. 装依赖（`wechatauto-replica` 声明了需要 Rust 才能编译的 winsdk，桥接用不到它，所以单独 `--no-deps`）：

   ```powershell
   pip install -e ".[windows]"
   pip install --no-deps wechatauto-replica
   ```
3. 冒烟（见 `tools/smoke_windows.py`）：先只连接，再往测试群发一句，再监听确认「被@」判定。
4. 配好 `config.yaml`，把测试群写进 `groups.overrides` 并 `enabled: true`，先 `dry_run: true` 观察，再改 `false`。

## 配置要点

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `dry_run` | `true` | 试运行，不真发 |
| `aliases` | 空 | 机器人称呼；必须有人 `@称呼` 才回 |
| `require_at` | `true` | `false` = 正文出现名字就算（旧桥接的行为，容易误触发） |
| `groups.default_enabled` | `false` | 没列出的群一律不响应 |
| `throttle` | 30 秒 / 每小时 6 条 | 被拦时发一句简短提示，且提示本身限频 |

改完保存，约 5 秒内热重载；写错了会保留旧配置并记日志。

## 借用 DSH 的能力（可选）

主人授权某个群后，群里任何人 @ 机器人、问题需要上网查资料或用工具时，机器人会把任务交给本机的 DSH 执行，拿回结果后整理成群聊语气发出。未授权的群里，模型根本拿不到这个工具。

> ⚠ DSH 能执行命令、读写文件。授权后，群友的话会经模型转述交给 DSH 执行，有人故意让它做危险操作，它会照做。只授权你信得过的群。

**一、DSH 这边（插件只当接口用）**

1. 在 DSH 里安装插件：`dsh plugin --profile desktop add github:thawline/dsh-wechat-bridge`，重启 DSH。
2. 打开「设置 → 通到微信」：
   - **不要点「启动」**（插件自带的桥接会和本机器人抢微信和结果队列）
   - 总开关：开；试运行：关
   - 外人只能聊天：**关**（工具权限改由本机器人按「授权」把关）
   - 入站白名单：留空
   - 默认会话：新建一间专门给机器人用的会话并选中它（别和你自己日常聊天的会话混用）
   - 接口令牌：建议设一个，同时填进本机器人的 `dsh.token`
3. 确认 DSH 的地址：浏览器打开 `<DSH 地址>/dsh-wechat-bridge/state`，能看到含 `"ok": true` 的 JSON，这个地址就是 `dsh.base_url`。

**二、本机器人这边**

1. 查你大号的 wxid：`python tools/smoke_windows.py --listen 60`，用大号在群里随便说一句，终端里 `<wxid_...>` 就是。
2. `config.yaml` 里填 `owners: ["wxid_你的大号"]`，`dsh.enabled: true`，按需填 `dsh.base_url`、`dsh.token`。启动后日志会打印 DSH 是否在线、哪些群已授权。
3. 在已启用的群里，用大号 @ 机器人：

| 指令 | 作用 |
| --- | --- |
| `@小助手 授权DSH` | 授权本群（一直有效，重启保留） |
| `@小助手 取消授权DSH` | 收回本群授权 |
| `@小助手 DSH状态` | 查看本群授权与 DSH 连通性 |

非主人发指令会被拒绝。查询时机器人先回一句「收到」，DSH 跑完再发结果；失败或超时（默认 300 秒）也会回一句说明。DSH 一次只做一个任务，排队满了会回「太忙」。状态页会以红色列出已授权的群。

## 已知限制

- 是否被 @ 目前靠正文里的 `@称呼` 判断；称呼要与机器人微信号在群里的昵称一致。结构化的 `atuserlist` 待 Windows 真机验证后接入。
- 只支持群聊；图片只会被当成「（发来一张图片）」占位，第二期接识图。
- 微信升级可能使 `wechatauto` 失效；同一个微信号不要同时开两个桥。
- 旧桥接 `_清空输入框` 里的键盘清空兜底引用了未定义的 `k32`，从没生效过；这里保持原样。
- DSH 返回的图片暂不转发；DSH 对接复用了 dsh-wechat-bridge 插件的接口，插件对非主人消息附加的「好感度」提示也会带给 DSH。
