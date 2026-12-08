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

## 已知限制

- 是否被 @ 目前靠正文里的 `@称呼` 判断；称呼要与机器人微信号在群里的昵称一致。结构化的 `atuserlist` 待 Windows 真机验证后接入。
- 只支持群聊；图片只会被当成「（发来一张图片）」占位，第二期接识图。
- 微信升级可能使 `wechatauto` 失效；同一个微信号不要同时开两个桥。
- 旧桥接 `_清空输入框` 里的键盘清空兜底引用了未定义的 `k32`，从没生效过；这里保持原样。
