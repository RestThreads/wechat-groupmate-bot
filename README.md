# wechat-groupmate-bot

微信群聊 AI 机器人：**被 @ 才回**（主人也一样），DeepSeek 驱动，不依赖 DSH。

- 收：读微信 4.x 本地数据库（只读，需微信保持登录）
- 发：Windows UI Automation 驱动微信窗口真的去打字
- 用的是你**自己的微信号**，不是官方机器人；有封号风险，建议先用小号 / 测试号

> 收发层移植自 [dsh-wechat-bridge](https://github.com/thawline/dsh-wechat-bridge)（MIT），见 `NOTICE`。

## 状态

已完成：群聊 @ 触发、DeepSeek 对话、每群记忆与摘要、人设、节流、配置热重载、借用 DSH 的能力、网页设置页。
识图、表情包、群聊日记还没做。设计见 `docs/superpowers/specs/`。

## 在没有微信的机器上试一试（Mac / Linux / Windows 均可）

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp config.example.yaml config.yaml          # 改 aliases、groups.overrides，填 llm.api_key 或设 DEEPSEEK_API_KEY
python -m wechat_groupmate_bot.app --fake   # 终端里输入：我的测试群|小明|@小助手 你好
pytest
```

默认 `dry_run: true`，只在日志里写「本该发什么」。设置页见下一节。

## 网页设置页

启动后日志里有一行 `设置页（用这个带令牌的链接打开）：http://127.0.0.1:8765/#token=...`，用浏览器打开**这条完整链接**。
直接开 `http://127.0.0.1:8765/` 会提示缺少令牌；令牌也存在 `data/web_token` 里，删掉这个文件再重启就会换一个新的。

页面上能做的：

- 看运行状态、消息统计和日志
- 群管理：开关群、给某个群单独设人设；「最近出现的群」列出本次启动后收到过消息的群，点「添加」就能启用，不用手抄群名
- 改称呼、主人 wxid、屏蔽名单、默认人设、模型设置、节流与回复参数、DSH 设置
- 「测试模型」「测试 DSH 连接」按钮，测的是**已保存**的设置
- 收回某个群的 DSH 授权。授权只能由主人在群里 @ 机器人发「授权DSH」，页面上做不到

点「保存」会先校验，通过了才写回 `config.yaml`，保存后立即生效。文件里原有的注释和排版都会保留，写入前的版本备份为 `config.yaml.bak`。
API key 和 DSH 令牌不会显示在页面上，输入框留空就表示不修改。`data_dir`、`web_host`、`web_port` 改了要重启才生效，只能直接改文件。

安全：设置页默认只监听本机（`127.0.0.1`）；所有接口都要求带令牌，并且会校验 Host 头，其他网页无法冒充你去改配置。
**不要把 `web_host` 改成 `0.0.0.0` 暴露到局域网或公网**，拿到令牌的人就能改机器人的全部设置，包括开启 DSH。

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

**模型接口**：`llm.api` 选协议。`chat`（默认）走 `/chat/completions`，DeepSeek 等大多数服务都用这个；`responses` 走 OpenAI 的 `/responses`，适合只提供 Responses 接口的服务。例如：

```yaml
llm:
  api: "responses"
  base_url: "https://example.com/v1"
  api_key: "sk-..."
  model: "grok-4.3-fast"
```

有些服务（比如部分 grok 转发）不支持函数调用，模型调不了 `ask_dsh`。这时把 `llm.tool_mode` 设成 `text`（设置页「调用 DSH 的方式」选「文字暗号」）：机器人会让模型在需要 DSH 时只回一行 `[[DSH]] 任务`，识别到就交给 DSH，结果回来再让模型整理成群聊语气。DSH 自己用什么模型不受影响。模型回空内容会自动重试一次。实测 grok 不总是照做（有时自己编答案），要稳的话用下面的「点名 DSH」。

可以在设置页改，也可以直接改 `config.yaml`。直接改文件的话，保存后约 5 秒内热重载（模型设置也包括在内）；写错了会保留旧配置并记日志。

## 借用 DSH 的能力（可选）

主人授权某个群后，群里任何人 @ 机器人、问题需要上网查资料时，机器人会把任务交给本机的 DSH（DeepSeek Harness）执行，拿回结果后整理成群聊语气发出。未授权的群里，模型根本拿不到这个工具，会直接说查不了。

机器人直接调用 DSH 自带的 `dsh --profile headless`，**不需要装 dsh-wechat-bridge 插件**；装过的可以卸载。

- **每个群一个独立的 DSH 会话**：群里第一次用时新建，之后一直续用，DSH 记得这个群之前查过什么（比如先查了 12.07 的对局，再问「那 12.06 呢」）。不同群的会话互不相通。
- 每个群有自己的工作目录 `data/dsh-work/<群>/`（DSH 的会话和目录绑定）。
- 每个任务一个独立进程，超时会结束进程；会话续不上（被删、损坏）时自动新建。
- 每次任务的完整过程存在 `data/dsh-logs/<群>/`（每个群保留最近 50 次），设置页「已授权的群 → 查看过程」能直接看每一步做了什么；运行中每隔几秒在日志里打一行「DSH 进行中：…」，结束时打一行「DSH 完成（N 秒）」。

**权限（设置页或 `dsh.permission_mode`）**

| 权限 | 能做什么 |
| --- | --- |
| `read-only`（默认，推荐） | 联网搜索、看网页、读文件；不能改文件，也不能执行有副作用的命令 |
| `workspace-write` | 另外能在 `data/dsh-work` 里写文件 |
| `danger-full-access` | 完全不限制 |

> ⚠ 群友的话会经模型转述交给 DSH 执行。除非你完全信任这个群，否则保持 `read-only`。

**一、准备 DSH**

1. DSH 桌面版能正常对话（说明已经配好 DeepSeek key）。headless 和桌面版共用同一份登录；如果 DSH 里没存 key，机器人会把自己的 `llm.api_key` 传给它。
2. 让机器人找得到 `dsh` 命令，任选其一：
   - 在 DSH 里打开「安装命令行」（会把 `dsh` 加进 PATH，装完要重启机器人所在的终端）；
   - 或在设置页的「dsh 路径」里填完整路径，一般是 `<DSH 安装目录>\resources\runtime\cli\bin\dsh.cmd`。

   设置页会显示「当前使用：…」，说明找到了。
3. （可选）让 DSH 能开浏览器：headless 默认只能抓网页原始 HTML，像 aramkit 这类靠脚本加载数据的页面拿不到。给 headless 装上 `dsh-ego-browser` 插件后就能用浏览器打开页面。注意要装进 **headless** 这个 profile（桌面版装过的不算）。在 PowerShell 里：

   ```powershell
   $dsh = "<DSH 安装目录>\resources\runtime\cli\bin\dsh.cmd"   # 设置页「当前使用：」后面那串
   & $dsh plugin --profile headless add dsh-ego-browser
   ```

   浏览器在 `read-only` 权限下能否正常启动还没在 Windows 上实测；如果「查看过程」里看到浏览器启动被拒，把权限改成 `workspace-write` 再试。

**二、本机器人这边**

1. 用大号在群里 @ 一下机器人，日志里会有一行 `[群名] 昵称（wxid_...）@了我：...`，括号里就是你的 wxid。
2. 在设置页填「主人 wxid」，勾上「启用 DSH」，保存；点「测试 DSH」确认可用（只运行 `dsh --version`，不耗额度）。
3. 在已启用的群里，用大号 @ 机器人：

| 指令 | 作用 |
| --- | --- |
| `@小助手 授权DSH` | 授权本群（一直有效，重启保留） |
| `@小助手 取消授权DSH` | 收回本群授权 |
| `@小助手 DSH状态` | 查看本群授权、DSH 会话与 DSH 是否可用 |
| `@小助手 重置DSH会话` | 让本群下次开一个新的 DSH 会话（之前的上下文不再带上） |
| `@小助手 清空记忆` | 清空本群的聊天上下文和摘要，机器人从头开始（也可以说「清空上下文」「重置记忆」） |

**点名 DSH**：在已授权的群里 @ 机器人时以「DSH」开头，比如 `@小助手 DSH 查福州今天天气`、`@小助手 让DSH 打开 aramkit.cn 查…`，不经模型判断，直接交给 DSH，结果回来再整理成群聊语气。任何群友都能用，两种调用方式下都有效。

指令必须整句就是这几个字（空格、大小写无所谓），多加标点或别的字会被当成普通聊天。非主人发指令会被拒绝。「清空记忆」不需要开 DSH 也能用。主人平时 @ 机器人聊天时，机器人知道是主人在说话、会优先照做，且主人不受节流限制；主人身份只认 wxid，群里有人自称主人不算。查询时机器人先回一句「收到」，DSH 跑完再发结果；失败或超时（默认 300 秒）也会回一句说明，原因写在日志里。DSH 一次只做一个任务，排队满了会回「太忙」。设置页会列出已授权的群和各自的会话，能查看过程、重置会话、收回授权（收回会连会话一起清掉）。

## 已知限制

- 是否被 @ 目前靠正文里的 `@称呼` 判断；称呼要与机器人微信号在群里的昵称一致。结构化的 `atuserlist` 待 Windows 真机验证后接入。
- 只支持群聊；图片只会被当成「（发来一张图片）」占位，第二期接识图。
- 微信升级可能使 `wechatauto` 失效；同一个微信号不要同时开两个桥。
- 旧桥接 `_清空输入框` 里的键盘清空兜底引用了未定义的 `k32`，从没生效过；这里保持原样。
- DSH 一次只做一个任务（所有群排同一个队）；只转发文字结果。
- 群的 DSH 会话会越来越长，DSH 会自动压缩；想彻底清空就「重置DSH会话」。
- `dsh headless` 的实际耗时和输出格式只在 Mac 上用 `--version` 验证过，Windows 上请按上面第 3 步先手动跑一次。
