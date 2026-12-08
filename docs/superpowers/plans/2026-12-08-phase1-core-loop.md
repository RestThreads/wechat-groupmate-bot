# wechat-groupmate-bot 第一期（核心闭环）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 做出一个不依赖 DSH 的微信群聊机器人最小可用版本：群里被 `@` 才回复，DeepSeek 对话，每群独立记忆与摘要，节流，配置热重载，最简状态页，并带 Windows 真机收发层。

**Architecture:** Python 单进程。核心逻辑（router / agent / memory / throttle / outbox）只依赖 `ChatTransport` 抽象，用假实现即可在任何系统上测试；Windows 收发层把旧桥接的 UIA 发送代码**原样搬运**进一个工厂函数，读库监听部分重写成产出标准 `Event`。

**Tech Stack:** Python ≥3.10、PyYAML、openai SDK（指向 DeepSeek 的 OpenAI 兼容接口）、FastAPI + uvicorn（状态页）、SQLite（记忆）、pytest。Windows 侧：wechatauto-replica + uiautomation 等。

**设计依据:** `docs/superpowers/specs/2026-12-08-standalone-group-bot-design.md`

---

## 范围与已知偏离

- **只做第一期**：无识图、表情包、工具调用、日记总结、完整设置页（分别在第二、三期）。图片/表情在读库层只变成「（发来一张图片）」占位文字。
- **与设计文档的两处有意偏离**：
  1. `wechat/` 目录里读库与发送**没有**拆成 `reader.py` / `sender.py`，而是合在 `windows_backend.py` 里（旧发送代码是一千多行共享闭包状态的嵌套函数，原样搬运风险最小；对外边界仍是 `ChatTransport`，以后可在 Windows 上验证后再拆）。
  2. `require_at` 默认 `true`：必须出现 `@称呼`。旧桥接是正文含称呼就算，会被「顺嘴提到名字」误触发。设为 `false` 即恢复旧行为。
- **本机不是 Windows**：Task 1–13 全部可在 Mac 上执行并验证；Task 14（移植）能在 Mac 上用 pyflakes + 假 wechatauto 验证，但**发送路径只能在 Windows 真机验证**，见 Task 15 的验收清单。
- **运行目录**：仓库根目录（下文命令都在此目录执行；Python 包名 `wechat_groupmate_bot`）。
- **代码已预先验证**：下面每个文件的内容都已在临时目录里跑通（83 个测试通过、pyflakes 无未定义名字）。若你的结果与「Expected」不符，先查是否抄漏。

## 文件结构

| 文件 | 职责 |
| --- | --- |
| `wechat_groupmate_bot/wechat/text.py` | 正文清洗（去 wxid 前缀、压空白） |
| `wechat_groupmate_bot/wechat/transport.py` | `Event` 数据类、`ChatTransport` 协议 |
| `wechat_groupmate_bot/wechat/fake.py` | 内存假收发层 + 终端模拟器（测试与 `--fake`） |
| `wechat_groupmate_bot/wechat/mention.py` | 是否被 @、去掉 `@称呼` |
| `wechat_groupmate_bot/config.py` | 配置数据类、YAML 加载、懒热重载 |
| `wechat_groupmate_bot/core/throttle.py` | 每群最小间隔 / 每小时上限 / 提示限频 |
| `wechat_groupmate_bot/core/memory.py` | SQLite 每群消息 + 滚动摘要 |
| `wechat_groupmate_bot/core/llm.py` | DeepSeek 客户端（重试、`LLMError`） |
| `wechat_groupmate_bot/core/agent.py` | 提示词拼装、回复拆条、摘要 |
| `wechat_groupmate_bot/core/outbox.py` | 串行发送队列、试运行 |
| `wechat_groupmate_bot/core/router.py` | 过滤 → 记忆 → @ 判断 → 节流 → 回复 |
| `wechat_groupmate_bot/runtime.py` | 日志环形缓冲 + 计数器 |
| `wechat_groupmate_bot/web/server.py` | 只读状态页（`127.0.0.1`） |
| `wechat_groupmate_bot/app.py` | 装配与命令行入口 |
| `wechat_groupmate_bot/wechat/windows_backend.py` | Windows 收发（由 `tools/port_windows_backend.py` 生成） |
| `tools/port_windows_backend.py` | 一次性移植脚本（用完可删） |
| `tools/smoke_windows.py` | Windows 真机冒烟 |
| `config.example.yaml`、`README.md`、`NOTICE` | 配置样例、说明、版权归属 |

---

### Task 1: 项目脚手架

**Files:**
- Create: `pyproject.toml`、`.gitignore`、`README.md`（占位，Task 15 换成完整版）、`LICENSE`、`NOTICE`
- Create: `wechat_groupmate_bot/__init__.py`、`wechat_groupmate_bot/{wechat,core,web}/__init__.py`
- Test: `tests/test_smoke.py`

- [ ] **Step 1: 写冒烟测试**

`tests/test_smoke.py`：

```python
import wechat_groupmate_bot


def test_version():
    assert wechat_groupmate_bot.__version__ == "0.1.0"
```

- [ ] **Step 2: 建脚手架文件**

`pyproject.toml`：

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "wechat-groupmate-bot"
version = "0.1.0"
description = "微信群聊 AI 机器人：被 @ 才回，DeepSeek 驱动，不依赖 DSH"
readme = "README.md"
requires-python = ">=3.10"
license = { text = "MIT" }
dependencies = [
    "pyyaml>=6.0",
    "openai>=1.40",
    "fastapi>=0.110",
    "uvicorn>=0.29",
]

[project.optional-dependencies]
dev = ["pytest>=8.0", "httpx>=0.27", "pyflakes>=3.2"]
# wechatauto-replica 本身要 --no-deps 单独装（见 README），这里只列它真正用到的依赖
windows = [
    "uiautomation", "pywin32", "pyperclip", "Pillow",
    "psutil", "colorama", "cryptography", "numpy",
]

[project.scripts]
wechat-groupmate-bot = "wechat_groupmate_bot.app:main"

[tool.setuptools.packages.find]
include = ["wechat_groupmate_bot*"]

[tool.pytest.ini_options]
testpaths = ["tests"]
```

`.gitignore`：

```
.venv/
__pycache__/
*.egg-info/
.pytest_cache/
config.yaml
data/
*.log
```

`NOTICE`：

```
wechat_groupmate_bot/wechat/windows_backend.py 中「搬运开始/搬运结束」之间的发送代码，
移植自 dsh-wechat-bridge 的 bridge/wechat_bridge.py（MIT License）：
  上游  https://github.com/Yuuyuko-uu/dsh-wechat-bridge
  修改版 https://github.com/thawline/dsh-wechat-bridge
读微信本地库与 UI 自动化的底座是 wechatauto-replica：
  https://github.com/fanyuantaier/wechatauto-replica
```

`wechat_groupmate_bot/__init__.py`：

```python
__version__ = "0.1.0"
```

`README.md` 先放一行占位：

```markdown
# wechat-groupmate-bot
```

三个子包的 `__init__.py` 是空文件；LICENSE 沿用旧项目的 MIT 文本：

```bash
git init -q 2>/dev/null; git branch -M main
touch wechat_groupmate_bot/wechat/__init__.py wechat_groupmate_bot/core/__init__.py wechat_groupmate_bot/web/__init__.py
cp <旧仓库 dsh-wechat-bridge 的本地路径>/LICENSE LICENSE
mkdir -p tests
```

> 版权行说明：旧 LICENSE 的版权人是 `dsh-wechat-bridge contributors`。新仓库有自己的代码，推到 GitHub 前请把版权行补上你自己的名字，并**保留**对上游的署名（NOTICE 已写）。

- [ ] **Step 3: 建虚拟环境并安装**

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

Expected：安装成功，无报错。

- [ ] **Step 4: 跑测试**

Run: `pytest -q`
Expected: `1 passed`

- [ ] **Step 5: 提交（含设计文档与本计划）**

```bash
git add -A
git commit -m "chore: 项目脚手架、设计文档与第一期计划"
```

### Task 2: 正文清洗 `clean_text`

旧桥接的 `clean_text` 会贪婪删除所有 `@xxx`，把「@小助手你好」整句吞掉，所以这里只去 wxid 前缀和压空白，保留 `@` 文字。

**Files:**
- Create: `wechat_groupmate_bot/wechat/text.py`
- Test: `tests/test_text.py`

- [ ] **Step 1: 写失败的测试**

`tests/test_text.py`：

```python
from wechat_groupmate_bot.wechat.text import clean_text


def test_strips_wxid_prefix():
    assert clean_text("wxid_abc123:\n大家好") == "大家好"


def test_collapses_whitespace_including_wechat_at_space():
    assert clean_text("@小助手 你好   呀") == "@小助手 你好 呀"


def test_keeps_other_mentions():
    assert clean_text("@小明 看这里") == "@小明 看这里"


def test_none_and_empty():
    assert clean_text(None) == ""
    assert clean_text("") == ""
```

- [ ] **Step 2: 运行，确认失败**

Run: `pytest tests/test_text.py -q`
Expected: FAIL（ModuleNotFoundError: No module named 'wechat_groupmate_bot.wechat.text'）

- [ ] **Step 3: 写实现**

`wechat_groupmate_bot/wechat/text.py`：

```python
"""消息文本清洗。"""
from __future__ import annotations

import re

# 微信群消息正文前面会带「wxid_xxx:」这样的发言人前缀，看着像乱码
_WXID = re.compile(r"wxid_[0-9a-zA-Z_-]+[:：]?")


def clean_text(text: str | None) -> str:
    """去掉 wxid 前缀，把各种空白（含微信 @ 之后的 U+2005）压成单个空格。

    注意：不再像旧桥接那样删除所有 `@xxx`——它贪婪匹配，
    会把「@小助手你好」整句吞掉；而且别人被 @ 对模型理解上下文有用。
    """
    t = _WXID.sub("", text or "")
    return " ".join(t.split()).strip()
```

- [ ] **Step 4: 运行，确认通过**

Run: `pytest tests/test_text.py -q`
Expected: `4 passed`

- [ ] **Step 5: 提交**

```bash
git add tests/test_text.py wechat_groupmate_bot/wechat/text.py
git commit -m "feat: 正文清洗 clean_text"
```

### Task 3: 收发层抽象与假实现

核心逻辑只认 `Event` 和 `ChatTransport`。`FakeTransport` 同时用于测试和 `--fake` 联调。

**Files:**
- Create: `wechat_groupmate_bot/wechat/transport.py`
- Create: `wechat_groupmate_bot/wechat/fake.py`
- Test: `tests/test_fake_transport.py`

- [ ] **Step 1: 写失败的测试**

`tests/test_fake_transport.py`：

```python
import io

import pytest

from wechat_groupmate_bot.wechat.fake import FakeTransport, make_group_event, run_console


def test_emit_reaches_handler_and_send_is_recorded():
    t = FakeTransport()
    got = []
    t.start(got.append)
    ev = make_group_event("@小助手 你好", chat_name="周末群", sender_name="阿强")
    t.emit(ev)
    assert got == [ev]
    assert ev.is_group and ev.chat_name == "周末群" and ev.text == "@小助手 你好"
    assert ev.raw == "@小助手 你好"

    assert t.send_text("周末群", "你好呀") is True
    assert t.sent == [("周末群", "你好呀")]


def test_fail_sends_returns_false_and_records_nothing():
    t = FakeTransport()
    t.fail_sends = True
    assert t.send_text("群", "x") is False
    assert t.sent == []


def test_connected_flag_follows_start_stop():
    t = FakeTransport()
    assert not t.is_connected()
    t.start(lambda e: None)
    assert t.is_connected()
    t.stop()
    assert not t.is_connected()


def test_emit_before_start_raises():
    with pytest.raises(RuntimeError):
        FakeTransport().emit(make_group_event("hi"))


def test_run_console_parses_lines():
    t = FakeTransport()
    got = []
    t.start(got.append)
    run_console(t, io.StringIO("测试群|小红|@小助手 在吗\n\n格式错误\n"))
    assert len(got) == 1
    assert (got[0].chat_name, got[0].sender_name, got[0].text) == ("测试群", "小红", "@小助手 在吗")
```

- [ ] **Step 2: 运行，确认失败**

Run: `pytest tests/test_fake_transport.py -q`
Expected: FAIL（ModuleNotFoundError: No module named 'wechat_groupmate_bot.wechat.fake'）

- [ ] **Step 3: 写实现**

`wechat_groupmate_bot/wechat/transport.py`：

```python
"""收发层的抽象：核心逻辑只认这里的类型，不认具体怎么读微信。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol


@dataclass(frozen=True)
class Event:
    chat_id: str            # 会话底层 id，群是 xxx@chatroom
    chat_name: str          # 会话显示名（发送时用它找聊天）
    is_group: bool
    sender_id: str
    sender_name: str
    raw: str                # 原始正文，用来判断是否被 @
    text: str               # 清洗后的正文，用来给模型看
    ts: float
    is_self: bool = False   # 机器人所用微信号自己发的
    mentions: tuple[str, ...] = ()   # 被 @ 的 wxid 列表（读得到时才有，预留）


EventHandler = Callable[[Event], None]


class ChatTransport(Protocol):
    def start(self, on_event: EventHandler) -> None: ...

    def stop(self) -> None: ...

    def send_text(self, chat_name: str, text: str) -> bool: ...

    def is_connected(self) -> bool: ...
```

`wechat_groupmate_bot/wechat/fake.py`：

```python
"""内存里的假收发层：测试用，也用于在没有微信的机器上联调（--fake）。"""
from __future__ import annotations

import time
from typing import IO

from .text import clean_text
from .transport import Event, EventHandler


class FakeTransport:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.fail_sends = False
        self._handler: EventHandler | None = None
        self._connected = False

    def start(self, on_event: EventHandler) -> None:
        self._handler = on_event
        self._connected = True

    def stop(self) -> None:
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def send_text(self, chat_name: str, text: str) -> bool:
        if self.fail_sends:
            return False
        self.sent.append((chat_name, text))
        return True

    def emit(self, event: Event) -> None:
        if self._handler is None:
            raise RuntimeError("FakeTransport 还没 start()")
        self._handler(event)


def make_group_event(
    raw: str,
    chat_name: str = "测试群",
    sender_name: str = "小明",
    ts: float | None = None,
    is_self: bool = False,
) -> Event:
    return Event(
        chat_id=f"{chat_name}@chatroom",
        chat_name=chat_name,
        is_group=True,
        sender_id=f"wxid_{sender_name}",
        sender_name=sender_name,
        raw=raw,
        text=clean_text(raw),
        ts=time.time() if ts is None else ts,
        is_self=is_self,
    )


def run_console(transport: FakeTransport, stdin: IO[str]) -> None:
    """从输入流读 `群名|发言人|内容`，每行当作一条群消息喂给机器人。"""
    for line in stdin:
        line = line.rstrip("\n")
        if not line.strip():
            continue
        parts = line.split("|", 2)
        if len(parts) != 3:
            print("格式：群名|发言人|内容")
            continue
        chat, sender, content = (p.strip() for p in parts)
        transport.emit(make_group_event(content, chat_name=chat, sender_name=sender))
```

- [ ] **Step 4: 运行，确认通过**

Run: `pytest tests/test_fake_transport.py -q`
Expected: `5 passed`

- [ ] **Step 5: 提交**

```bash
git add tests/test_fake_transport.py wechat_groupmate_bot/wechat/transport.py wechat_groupmate_bot/wechat/fake.py
git commit -m "feat: ChatTransport 抽象与内存假实现"
```

### Task 4: 被 @ 判断 `mention`

第一期靠正文里的 `@称呼` 判断；`Event.mentions` 里有机器人 wxid 时直接算被 @（读得到 `atuserlist` 之后用，现在为空）。调用方只用 `is_mentioned(...)`，以后换实现不用改。

**Files:**
- Create: `wechat_groupmate_bot/wechat/mention.py`
- Test: `tests/test_mention.py`

- [ ] **Step 1: 写失败的测试**

`tests/test_mention.py`：

```python
from wechat_groupmate_bot.wechat.fake import make_group_event
from wechat_groupmate_bot.wechat.mention import is_mentioned, strip_bot_mentions
from wechat_groupmate_bot.wechat.transport import Event

ALIASES = ["小助手", "Bot"]


def test_at_alias_counts():
    assert is_mentioned(make_group_event("@小助手 今天天气"), ALIASES)


def test_case_insensitive():
    assert is_mentioned(make_group_event("@bot 在吗"), ALIASES)


def test_plain_name_without_at_does_not_count_by_default():
    assert not is_mentioned(make_group_event("小助手怎么还不说话"), ALIASES)


def test_plain_name_counts_when_require_at_false():
    assert is_mentioned(make_group_event("小助手怎么还不说话"), ALIASES, require_at=False)


def test_mentioning_someone_else_does_not_count():
    assert not is_mentioned(make_group_event("@小明 看这里"), ALIASES)


def test_empty_alias_is_ignored():
    assert not is_mentioned(make_group_event("@ 你好"), ["", "  "])


def test_bot_id_in_mentions_counts():
    base = make_group_event("你好")
    ev = Event(**{**base.__dict__, "mentions": ("wxid_bot",)})
    assert is_mentioned(ev, [], bot_ids=["wxid_bot"])
    assert not is_mentioned(ev, [], bot_ids=["wxid_other"])


def test_strip_removes_only_bot_mention():
    assert strip_bot_mentions("@小助手 帮我看看 @小明 的消息", ALIASES) == "帮我看看 @小明 的消息"


def test_strip_without_space_after_alias_keeps_question():
    assert strip_bot_mentions("@小助手你好", ALIASES) == "你好"
```

- [ ] **Step 2: 运行，确认失败**

Run: `pytest tests/test_mention.py -q`
Expected: FAIL（ModuleNotFoundError: No module named 'wechat_groupmate_bot.wechat.mention'）

- [ ] **Step 3: 写实现**

`wechat_groupmate_bot/wechat/mention.py`：

```python
"""判断「是否 @ 了机器人」。

现状（第一期）：靠正文里出现 `@别名` 判断，沿用旧桥接「看正文含别名」的思路，
但默认要求带 `@`（require_at=True），避免别人聊天时顺嘴提到名字也触发。
预留：Event.mentions 里有机器人 wxid（读得到 atuserlist 时）就直接算被 @。
"""
from __future__ import annotations

import re
from typing import Sequence

from .transport import Event


def is_mentioned(
    ev: Event,
    aliases: Sequence[str],
    bot_ids: Sequence[str] = (),
    require_at: bool = True,
) -> bool:
    if bot_ids and any(m in bot_ids for m in ev.mentions):
        return True
    raw = ev.raw.casefold()
    for alias in aliases:
        a = alias.strip().casefold()
        if not a:
            continue
        if ("@" + a if require_at else a) in raw:
            return True
    return False


def strip_bot_mentions(text: str, aliases: Sequence[str]) -> str:
    """把正文里的 `@别名` 去掉，留下真正的问题。别名最长的先处理。"""
    out = text
    for a in sorted((x.strip() for x in aliases if x.strip()), key=len, reverse=True):
        out = re.sub("@" + re.escape(a) + r"\s?", " ", out, flags=re.IGNORECASE)
    return " ".join(out.split())
```

- [ ] **Step 4: 运行，确认通过**

Run: `pytest tests/test_mention.py -q`
Expected: `9 passed`

- [ ] **Step 5: 提交**

```bash
git add tests/test_mention.py wechat_groupmate_bot/wechat/mention.py
git commit -m "feat: 被 @ 判断（别名匹配，预留 atuserlist）"
```

### Task 5: 配置与热重载

默认值全部偏安全：`dry_run: true`、群默认不启用、必须带 `@`。`ConfigStore.get()` 每隔几秒检查一次文件修改时间，新文件有错就保留旧配置并写日志，不用后台线程。

**Files:**
- Create: `wechat_groupmate_bot/config.py`
- Test: `tests/test_config.py`

- [ ] **Step 1: 写失败的测试**

`tests/test_config.py`：

```python
import os

import pytest

from wechat_groupmate_bot.config import (
    DEFAULT_PERSONA,
    Config,
    ConfigError,
    ConfigStore,
    load_config,
)


def test_defaults_are_safe():
    c = Config.from_dict({})
    assert c.dry_run is True
    assert c.require_at is True
    assert c.groups_default_enabled is False
    assert c.persona == DEFAULT_PERSONA
    assert c.llm.model == "deepseek-chat"
    assert c.throttle.max_per_hour == 6


def test_from_dict_parses_nested_values():
    c = Config.from_dict({
        "dry_run": False,
        "aliases": ["小助手", " Bot "],
        "blocklist": ["微信运动"],
        "llm": {"api_key": "sk-x", "model": "deepseek-chat", "retries": 1},
        "throttle": {"min_interval_sec": 10, "max_per_hour": 3, "notice": ""},
        "groups": {"default_enabled": False, "overrides": {
            "周末群": {"enabled": True, "persona": "你是周末群的段子手"},
            "吵闹群": {"enabled": False},
        }},
    })
    assert c.dry_run is False
    assert c.aliases == ["小助手", "Bot"]
    assert c.llm.api_key == "sk-x" and c.llm.retries == 1
    assert c.throttle.min_interval_sec == 10 and c.throttle.notice == ""
    assert c.group_enabled("周末群", "x@chatroom") is True
    assert c.group_enabled("吵闹群", "y@chatroom") is False
    assert c.group_enabled("别的群", "z@chatroom") is False
    assert c.persona_for("周末群", "x@chatroom") == "你是周末群的段子手"
    assert c.persona_for("别的群", "z@chatroom") == DEFAULT_PERSONA


def test_group_rule_matches_chat_id_too():
    c = Config.from_dict({"groups": {"overrides": {"123@chatroom": {"enabled": True}}}})
    assert c.group_enabled("随便什么名字", "123@chatroom") is True


def test_default_enabled_true_applies_to_unlisted_groups():
    c = Config.from_dict({"groups": {"default_enabled": True}})
    assert c.group_enabled("任意群", "a@chatroom") is True


def test_blocked_matches_any_name():
    c = Config.from_dict({"blocklist": ["微信运动", "wxid_bad"]})
    assert c.is_blocked("某群", "", "微信运动")
    assert c.is_blocked("x", "wxid_bad")
    assert not c.is_blocked("x", "y")


@pytest.mark.parametrize("bad", [
    {"aliases": "不是列表"},
    {"llm": "x"},
    {"throttle": {"max_per_hour": "abc"}},
    {"groups": {"overrides": []}},
])
def test_invalid_config_raises(bad):
    with pytest.raises(ConfigError):
        Config.from_dict(bad)


def test_api_key_falls_back_to_env(monkeypatch):
    c = Config.from_dict({})
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-env")
    assert c.llm.resolve_api_key() == "sk-env"
    c2 = Config.from_dict({"llm": {"api_key": "sk-file"}})
    assert c2.llm.resolve_api_key() == "sk-file"


def test_load_config_bad_yaml(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("a: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(p)


def test_store_hot_reloads_and_survives_bad_edit(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("aliases: [甲]\n", encoding="utf-8")
    logs = []
    now = [0.0]
    store = ConfigStore(p, log=logs.append, check_interval=5, clock=lambda: now[0])
    assert store.get().aliases == ["甲"]

    p.write_text("aliases: [乙]\n", encoding="utf-8")
    os.utime(p, ns=(2_000_000_000, 2_000_000_000))
    assert store.get().aliases == ["甲"]          # 还没到检查间隔
    now[0] = 6.0
    assert store.get().aliases == ["乙"]          # 到点了，热重载

    p.write_text("aliases: 坏的\n", encoding="utf-8")
    os.utime(p, ns=(3_000_000_000, 3_000_000_000))
    now[0] = 12.0
    assert store.get().aliases == ["乙"]          # 坏配置不生效
    assert any("配置有误" in m for m in logs)


def test_store_initial_load_failure_raises(tmp_path):
    with pytest.raises(Exception):
        ConfigStore(tmp_path / "missing.yaml")
```

- [ ] **Step 2: 运行，确认失败**

Run: `pytest tests/test_config.py -q`
Expected: FAIL（ModuleNotFoundError: No module named 'wechat_groupmate_bot.config'）

- [ ] **Step 3: 写实现**

`wechat_groupmate_bot/config.py`：

```python
"""配置：YAML 读写、校验、懒热重载。"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

DEFAULT_PERSONA = (
    "你是微信群里的一个群友，名字叫小助手。说话自然、简短、有点幽默，"
    "像真人一样聊天，不要自称 AI，不要长篇大论，不要使用 Markdown。"
)


class ConfigError(ValueError):
    """配置内容不合法。"""


def _as_str_list(value: Any, name: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(x).strip() for x in value if str(x).strip()]
    raise ConfigError(f"{name} 应该是列表")


def _as_float(value: Any, name: str, default: float) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ConfigError(f"{name} 应该是数字") from None


def _as_int(value: Any, name: str, default: int) -> int:
    return int(_as_float(value, name, default))


def _section(d: dict[str, Any], key: str) -> dict[str, Any]:
    v = d.get(key)
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise ConfigError(f"{key} 应该是映射")
    return v


@dataclass
class LLMConfig:
    base_url: str = "https://api.deepseek.com"
    api_key: str = ""
    model: str = "deepseek-chat"
    timeout: float = 60.0
    retries: int = 2

    def resolve_api_key(self) -> str:
        return self.api_key or os.environ.get("DEEPSEEK_API_KEY", "")


@dataclass
class ThrottleConfig:
    min_interval_sec: float = 30.0
    max_per_hour: int = 6
    notice: str = "我歇一会儿，稍后再 @ 我～"
    notice_cooldown_sec: float = 300.0


@dataclass
class GroupRule:
    enabled: bool | None = None
    persona: str | None = None


@dataclass
class Config:
    dry_run: bool = True
    aliases: list[str] = field(default_factory=list)
    require_at: bool = True
    blocklist: list[str] = field(default_factory=list)
    persona: str = DEFAULT_PERSONA
    context_messages: int = 20
    summary_trigger: int = 40
    max_segment_chars: int = 200
    max_segments: int = 4
    segment_delay_sec: float = 1.5
    groups_default_enabled: bool = False
    groups: dict[str, GroupRule] = field(default_factory=dict)
    llm: LLMConfig = field(default_factory=LLMConfig)
    throttle: ThrottleConfig = field(default_factory=ThrottleConfig)
    data_dir: str = "data"
    web_host: str = "127.0.0.1"
    web_port: int = 8765

    # ---- 查询 ----
    def _rule(self, chat_name: str, chat_id: str) -> GroupRule | None:
        return self.groups.get(chat_name) or self.groups.get(chat_id)

    def group_enabled(self, chat_name: str, chat_id: str) -> bool:
        rule = self._rule(chat_name, chat_id)
        if rule is not None and rule.enabled is not None:
            return rule.enabled
        return self.groups_default_enabled

    def persona_for(self, chat_name: str, chat_id: str) -> str:
        rule = self._rule(chat_name, chat_id)
        if rule is not None and rule.persona:
            return rule.persona
        return self.persona

    def is_blocked(self, *names: str) -> bool:
        blocked = set(self.blocklist)
        return any(n and n in blocked for n in names)

    # ---- 解析 ----
    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "Config":
        d = d or {}
        if not isinstance(d, dict):
            raise ConfigError("配置根节点必须是映射")
        llm_d = _section(d, "llm")
        th_d = _section(d, "throttle")
        groups_d = _section(d, "groups")
        overrides = groups_d.get("overrides")
        if overrides is None:
            overrides = {}
        if not isinstance(overrides, dict):
            raise ConfigError("groups.overrides 应该是映射")

        base = LLMConfig()
        llm = LLMConfig(
            base_url=str(llm_d.get("base_url") or base.base_url),
            api_key=str(llm_d.get("api_key") or ""),
            model=str(llm_d.get("model") or base.model),
            timeout=_as_float(llm_d.get("timeout"), "llm.timeout", base.timeout),
            retries=max(0, _as_int(llm_d.get("retries"), "llm.retries", base.retries)),
        )
        tb = ThrottleConfig()
        throttle = ThrottleConfig(
            min_interval_sec=_as_float(th_d.get("min_interval_sec"), "throttle.min_interval_sec", tb.min_interval_sec),
            max_per_hour=_as_int(th_d.get("max_per_hour"), "throttle.max_per_hour", tb.max_per_hour),
            notice=str(th_d["notice"]) if "notice" in th_d and th_d["notice"] is not None else tb.notice,
            notice_cooldown_sec=_as_float(th_d.get("notice_cooldown_sec"), "throttle.notice_cooldown_sec", tb.notice_cooldown_sec),
        )
        groups: dict[str, GroupRule] = {}
        for name, rule in overrides.items():
            rule = rule or {}
            if not isinstance(rule, dict):
                raise ConfigError(f"groups.overrides.{name} 应该是映射")
            groups[str(name)] = GroupRule(
                enabled=None if rule.get("enabled") is None else bool(rule["enabled"]),
                persona=str(rule["persona"]).strip() if rule.get("persona") else None,
            )
        defaults = cls()
        return cls(
            dry_run=bool(d.get("dry_run", True)),
            aliases=_as_str_list(d.get("aliases"), "aliases"),
            require_at=bool(d.get("require_at", True)),
            blocklist=_as_str_list(d.get("blocklist"), "blocklist"),
            persona=str(d.get("persona") or "").strip() or DEFAULT_PERSONA,
            context_messages=max(0, _as_int(d.get("context_messages"), "context_messages", defaults.context_messages)),
            summary_trigger=max(1, _as_int(d.get("summary_trigger"), "summary_trigger", defaults.summary_trigger)),
            max_segment_chars=max(10, _as_int(d.get("max_segment_chars"), "max_segment_chars", defaults.max_segment_chars)),
            max_segments=max(1, _as_int(d.get("max_segments"), "max_segments", defaults.max_segments)),
            segment_delay_sec=max(0.0, _as_float(d.get("segment_delay_sec"), "segment_delay_sec", defaults.segment_delay_sec)),
            groups_default_enabled=bool(groups_d.get("default_enabled", False)),
            groups=groups,
            llm=llm,
            throttle=throttle,
            data_dir=str(d.get("data_dir") or defaults.data_dir),
            web_host=str(d.get("web_host") or defaults.web_host),
            web_port=_as_int(d.get("web_port"), "web_port", defaults.web_port),
        )


def load_config(path: str | Path) -> Config:
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ConfigError(f"YAML 解析失败：{e}") from e
    return Config.from_dict(raw)


class ConfigStore:
    """持有当前配置；get() 时按间隔检查文件是否改过，改过就热重载。

    新文件有错时保留旧配置并写日志，不会因为手滑把机器人搞挂。
    """

    def __init__(
        self,
        path: str | Path,
        log: Callable[[str], None] = print,
        check_interval: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._path = Path(path)
        self._log = log
        self._interval = check_interval
        self._clock = clock
        self._config = load_config(self._path)   # 首次加载失败直接抛出，启动就该报错
        self._mtime = self._path.stat().st_mtime_ns
        self._last_check = clock()

    def get(self) -> Config:
        now = self._clock()
        if now - self._last_check >= self._interval:
            self._last_check = now
            self.reload_if_changed()
        return self._config

    def reload_if_changed(self) -> bool:
        try:
            mtime = self._path.stat().st_mtime_ns
        except OSError as e:
            self._log(f"配置文件读不到，继续用旧配置：{e}")
            return False
        if mtime == self._mtime:
            return False
        self._mtime = mtime
        try:
            self._config = load_config(self._path)
        except (ConfigError, OSError) as e:
            self._log(f"配置有误，继续用旧配置：{e}")
            return False
        self._log("配置已热重载")
        return True
```

- [ ] **Step 4: 运行，确认通过**

Run: `pytest tests/test_config.py -q`
Expected: `13 passed`

- [ ] **Step 5: 提交**

```bash
git add tests/test_config.py wechat_groupmate_bot/config.py
git commit -m "feat: 配置加载、校验与懒热重载"
```

### Task 6: 节流 `Throttle`

被 @ 但超限时不静默丢弃，而是发一句简短提示；提示本身在冷却期内每群只发一次，防止机器人自己刷屏。

**Files:**
- Create: `wechat_groupmate_bot/core/throttle.py`
- Test: `tests/test_throttle.py`

- [ ] **Step 1: 写失败的测试**

`tests/test_throttle.py`：

```python
from wechat_groupmate_bot.config import ThrottleConfig
from wechat_groupmate_bot.core.throttle import HOURLY, INTERVAL, Throttle


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(min_interval=30, per_hour=3, cooldown=300, notice="歇会儿"):
    clock = Clock()
    return Throttle(clock), clock, ThrottleConfig(
        min_interval_sec=min_interval, max_per_hour=per_hour,
        notice=notice, notice_cooldown_sec=cooldown,
    )


def test_first_reply_allowed():
    th, _, cfg = make()
    assert th.check("g1", cfg) is None


def test_interval_blocks_then_releases():
    th, clock, cfg = make()
    th.record("g1")
    clock.t += 10
    assert th.check("g1", cfg) == INTERVAL
    clock.t += 21
    assert th.check("g1", cfg) is None


def test_hourly_cap_and_window_expiry():
    th, clock, cfg = make(min_interval=0, per_hour=2)
    th.record("g1")
    th.record("g1")
    assert th.check("g1", cfg) == HOURLY
    clock.t += 3601
    assert th.check("g1", cfg) is None


def test_groups_are_independent():
    th, _, cfg = make()
    th.record("g1")
    assert th.check("g2", cfg) is None


def test_zero_means_unlimited():
    th, _, cfg = make(min_interval=0, per_hour=0)
    for _ in range(50):
        th.record("g1")
    assert th.check("g1", cfg) is None


def test_notice_is_rate_limited():
    th, clock, cfg = make(cooldown=300)
    assert th.should_notice("g1", cfg) is True
    assert th.should_notice("g1", cfg) is False
    clock.t += 301
    assert th.should_notice("g1", cfg) is True


def test_empty_notice_never_sent():
    th, _, cfg = make(notice="")
    assert th.should_notice("g1", cfg) is False
```

- [ ] **Step 2: 运行，确认失败**

Run: `pytest tests/test_throttle.py -q`
Expected: FAIL（ModuleNotFoundError: No module named 'wechat_groupmate_bot.core.throttle'）

- [ ] **Step 3: 写实现**

`wechat_groupmate_bot/core/throttle.py`：

```python
"""发送节流：每群最小间隔 + 每小时上限；超限时的提示也限频，免得自己刷屏。"""
from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Callable

from ..config import ThrottleConfig

INTERVAL = "interval"
HOURLY = "hourly"


class Throttle:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._sent: dict[str, deque[float]] = defaultdict(deque)
        self._last_notice: dict[str, float] = {}

    def check(self, chat_id: str, cfg: ThrottleConfig) -> str | None:
        """返回 None 表示可以回；否则返回被拦的原因。"""
        now = self._clock()
        hits = self._sent[chat_id]
        while hits and now - hits[0] >= 3600:
            hits.popleft()
        if cfg.min_interval_sec > 0 and hits and now - hits[-1] < cfg.min_interval_sec:
            return INTERVAL
        if cfg.max_per_hour > 0 and len(hits) >= cfg.max_per_hour:
            return HOURLY
        return None

    def record(self, chat_id: str) -> None:
        self._sent[chat_id].append(self._clock())

    def should_notice(self, chat_id: str, cfg: ThrottleConfig) -> bool:
        """被拦时要不要发一句提示。同一个群在冷却期内只提示一次。"""
        if not cfg.notice:
            return False
        now = self._clock()
        last = self._last_notice.get(chat_id)
        if last is not None and now - last < cfg.notice_cooldown_sec:
            return False
        self._last_notice[chat_id] = now
        return True
```

- [ ] **Step 4: 运行，确认通过**

Run: `pytest tests/test_throttle.py -q`
Expected: `7 passed`

- [ ] **Step 5: 提交**

```bash
git add tests/test_throttle.py wechat_groupmate_bot/core/throttle.py
git commit -m "feat: 每群节流与提示限频"
```

### Task 7: 每群记忆 `MemoryStore`

窗口（最近 N 条）之外、未摘要的旧消息攒够阈值就压成摘要；旧消息行不删（第三期日记要用）。摘要函数由调用方传入，所以这里不依赖模型。

**Files:**
- Create: `wechat_groupmate_bot/core/memory.py`
- Test: `tests/test_memory.py`

- [ ] **Step 1: 写失败的测试**

`tests/test_memory.py`：

```python
from wechat_groupmate_bot.core.memory import MemoryStore


def fill(store, chat, n, prefix="m"):
    for i in range(n):
        store.add(chat, "甲", f"{prefix}{i}", ts=float(i))


def test_recent_returns_oldest_first_and_limits():
    s = MemoryStore()
    fill(s, "g1", 5)
    assert [m.text for m in s.recent("g1", 3)] == ["m2", "m3", "m4"]
    assert s.recent("g1", 0) == []


def test_chats_are_isolated():
    s = MemoryStore()
    fill(s, "g1", 2, "a")
    fill(s, "g2", 2, "b")
    assert [m.text for m in s.recent("g1", 10)] == ["a0", "a1"]


def test_bot_flag_roundtrip():
    s = MemoryStore()
    s.add("g1", "我", "好的", is_bot=True)
    assert s.recent("g1", 1)[0].is_bot is True


def test_persists_across_reopen(tmp_path):
    p = str(tmp_path / "m.db")
    a = MemoryStore(p)
    a.add("g1", "甲", "你好")
    a.close()
    b = MemoryStore(p)
    assert [m.text for m in b.recent("g1", 5)] == ["你好"]


def test_compress_not_triggered_below_threshold():
    s = MemoryStore()
    fill(s, "g1", 8)
    calls = []
    assert s.compress_if_needed("g1", keep=5, trigger=10,
                                summarizer=lambda o, m: calls.append(1) or "x") is False
    assert calls == []


def test_compress_summarizes_overflow_only_once():
    s = MemoryStore()
    fill(s, "g1", 15)            # keep=5 → 前 10 条是溢出
    seen = {}

    def summarizer(old, msgs):
        seen["old"], seen["texts"] = old, [m.text for m in msgs]
        return "摘要一"

    assert s.compress_if_needed("g1", keep=5, trigger=10, summarizer=summarizer) is True
    assert seen["old"] == "" and seen["texts"] == [f"m{i}" for i in range(10)]
    assert s.get_summary("g1") == "摘要一"
    # 已经摘要过的不会再摘一遍
    assert s.compress_if_needed("g1", keep=5, trigger=10,
                                summarizer=lambda o, m: "不该被调用") is False
    assert s.get_summary("g1") == "摘要一"


def test_second_compress_passes_previous_summary():
    s = MemoryStore()
    fill(s, "g1", 15)
    s.compress_if_needed("g1", keep=5, trigger=10, summarizer=lambda o, m: "摘要一")
    fill(s, "g1", 10, "n")       # 再来 10 条 → 新溢出 10 条
    seen = {}

    def summarizer(old, msgs):
        seen["old"], seen["n"] = old, len(msgs)
        return "摘要二"

    assert s.compress_if_needed("g1", keep=5, trigger=10, summarizer=summarizer) is True
    assert seen == {"old": "摘要一", "n": 10}
    assert s.get_summary("g1") == "摘要二"


def test_empty_summary_does_not_advance():
    s = MemoryStore()
    fill(s, "g1", 15)
    assert s.compress_if_needed("g1", keep=5, trigger=10, summarizer=lambda o, m: "  ") is False
    assert s.get_summary("g1") == ""
```

- [ ] **Step 2: 运行，确认失败**

Run: `pytest tests/test_memory.py -q`
Expected: FAIL（ModuleNotFoundError: No module named 'wechat_groupmate_bot.core.memory'）

- [ ] **Step 3: 写实现**

`wechat_groupmate_bot/core/memory.py`：

```python
"""每个群独立的对话记忆：SQLite 存消息 + 滚动摘要，重启不丢。"""
from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Callable, Sequence


@dataclass(frozen=True)
class StoredMessage:
    id: int
    chat_id: str
    sender: str
    text: str
    ts: float
    is_bot: bool


Summarizer = Callable[[str, Sequence[StoredMessage]], str]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT    NOT NULL,
    sender  TEXT    NOT NULL,
    text    TEXT    NOT NULL,
    ts      REAL    NOT NULL,
    is_bot  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages (chat_id, id);
CREATE TABLE IF NOT EXISTS summaries (
    chat_id TEXT PRIMARY KEY,
    summary TEXT    NOT NULL,
    upto_id INTEGER NOT NULL
);
"""


class MemoryStore:
    def __init__(self, path: str = ":memory:") -> None:
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row(r: tuple) -> StoredMessage:
        return StoredMessage(r[0], r[1], r[2], r[3], r[4], bool(r[5]))

    def add(self, chat_id: str, sender: str, text: str,
            ts: float | None = None, is_bot: bool = False) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO messages (chat_id, sender, text, ts, is_bot) VALUES (?,?,?,?,?)",
                (chat_id, sender, text, time.time() if ts is None else ts, int(is_bot)),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def recent(self, chat_id: str, limit: int) -> list[StoredMessage]:
        """最近 limit 条，按时间从旧到新。"""
        if limit <= 0:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, chat_id, sender, text, ts, is_bot FROM messages "
                "WHERE chat_id=? ORDER BY id DESC LIMIT ?",
                (chat_id, limit),
            ).fetchall()
        return [self._row(r) for r in reversed(rows)]

    def get_summary(self, chat_id: str) -> str:
        with self._lock:
            r = self._conn.execute(
                "SELECT summary FROM summaries WHERE chat_id=?", (chat_id,)
            ).fetchone()
        return r[0] if r else ""

    def compress_if_needed(self, chat_id: str, keep: int, trigger: int,
                           summarizer: Summarizer) -> bool:
        """窗口（最近 keep 条）之外、还没摘要过的旧消息攒够 trigger 条，就压成摘要。

        旧消息行不删（日记功能以后还要用），只是推进「已摘要到哪一条」。
        """
        keep = max(1, keep)
        with self._lock:
            boundary_row = self._conn.execute(
                "SELECT id FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT 1 OFFSET ?",
                (chat_id, keep - 1),
            ).fetchone()
            if boundary_row is None:
                return False
            boundary = boundary_row[0]
            s = self._conn.execute(
                "SELECT summary, upto_id FROM summaries WHERE chat_id=?", (chat_id,)
            ).fetchone()
            old_summary, upto = (s[0], s[1]) if s else ("", 0)
            rows = self._conn.execute(
                "SELECT id, chat_id, sender, text, ts, is_bot FROM messages "
                "WHERE chat_id=? AND id>? AND id<? ORDER BY id",
                (chat_id, upto, boundary),
            ).fetchall()
        overflow = [self._row(r) for r in rows]
        if len(overflow) < trigger:
            return False
        new_summary = summarizer(old_summary, overflow).strip()   # 可能很慢，不占着锁
        if not new_summary:
            return False
        with self._lock:
            self._conn.execute(
                "INSERT INTO summaries (chat_id, summary, upto_id) VALUES (?,?,?) "
                "ON CONFLICT(chat_id) DO UPDATE SET summary=excluded.summary, upto_id=excluded.upto_id",
                (chat_id, new_summary, overflow[-1].id),
            )
            self._conn.commit()
        return True
```

- [ ] **Step 4: 运行，确认通过**

Run: `pytest tests/test_memory.py -q`
Expected: `8 passed`

- [ ] **Step 5: 提交**

```bash
git add tests/test_memory.py wechat_groupmate_bot/core/memory.py
git commit -m "feat: SQLite 每群记忆与滚动摘要"
```

### Task 8: DeepSeek 客户端

走 OpenAI 兼容接口，`base_url=https://api.deepseek.com`、模型 `deepseek-chat` 都是配置项（用真实 key 之前请到 DeepSeek 文档确认当前模型名）。重试间隔 1 秒、2 秒。

**Files:**
- Create: `wechat_groupmate_bot/core/llm.py`
- Test: `tests/test_llm.py`

- [ ] **Step 1: 写失败的测试**

`tests/test_llm.py`：

```python
from types import SimpleNamespace

import pytest

from wechat_groupmate_bot.core.llm import DeepSeekClient, LLMError


class FakeOpenAI:
    """依次执行 script 里的动作：Exception 就抛，字符串就当回复。"""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=step))])


def make(script, retries=2):
    fake = FakeOpenAI(script)
    sleeps = []
    client = DeepSeekClient("http://x", "k", "deepseek-chat", retries=retries,
                            _client=fake, _sleep=sleeps.append)
    return client, fake, sleeps


def test_returns_stripped_reply_and_sends_model_and_messages():
    client, fake, _ = make(["  你好呀 \n"])
    msgs = [{"role": "user", "content": "hi"}]
    assert client.complete(msgs) == "你好呀"
    assert fake.calls == [{"model": "deepseek-chat", "messages": msgs}]


def test_retries_then_succeeds_with_backoff():
    client, fake, sleeps = make([RuntimeError("boom"), RuntimeError("boom"), "好了"])
    assert client.complete([]) == "好了"
    assert len(fake.calls) == 3
    assert sleeps == [1, 2]


def test_raises_llmerror_after_all_retries():
    client, fake, _ = make([RuntimeError("a"), RuntimeError("b"), RuntimeError("c")])
    with pytest.raises(LLMError):
        client.complete([])
    assert len(fake.calls) == 3


def test_none_content_becomes_empty_string():
    client, _, _ = make([None])
    assert client.complete([]) == ""
```

- [ ] **Step 2: 运行，确认失败**

Run: `pytest tests/test_llm.py -q`
Expected: FAIL（ModuleNotFoundError: No module named 'wechat_groupmate_bot.core.llm'）

- [ ] **Step 3: 写实现**

`wechat_groupmate_bot/core/llm.py`：

```python
"""DeepSeek（OpenAI 兼容）对话客户端：带重试，失败抛 LLMError。"""
from __future__ import annotations

import time
from typing import Any, Callable, Protocol


class LLMError(RuntimeError):
    """模型调用重试后仍失败。"""


class ChatClient(Protocol):
    def complete(self, messages: list[dict[str, Any]]) -> str: ...


class DeepSeekClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 60.0,
        retries: int = 2,
        _client: Any = None,
        _sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if _client is None:
            from openai import OpenAI   # 延迟导入：测试和 --fake 不需要真的建连接

            _client = OpenAI(base_url=base_url, api_key=api_key or "missing", timeout=timeout)
        self._client = _client
        self._model = model
        self._retries = max(0, retries)
        self._sleep = _sleep

    def complete(self, messages: list[dict[str, Any]]) -> str:
        last: Exception | None = None
        for attempt in range(self._retries + 1):
            try:
                resp = self._client.chat.completions.create(
                    model=self._model, messages=messages
                )
                return (resp.choices[0].message.content or "").strip()
            except Exception as e:  # noqa: BLE001  网络/限流/鉴权都归到重试
                last = e
                if attempt < self._retries:
                    self._sleep(2 ** attempt)     # 1 秒、2 秒…
        raise LLMError(f"模型调用失败（重试 {self._retries} 次后）：{last!r}") from last
```

- [ ] **Step 4: 运行，确认通过**

Run: `pytest tests/test_llm.py -q`
Expected: `4 passed`

- [ ] **Step 5: 提交**

```bash
git add tests/test_llm.py wechat_groupmate_bot/core/llm.py
git commit -m "feat: DeepSeek 客户端（重试 + LLMError）"
```

### Task 9: 对话层 `Agent`

模型失败或回空时返回 `[]`，群里保持安静（不发「出错了」）。回复读的是**当前提问之前**的历史，所以路由要先生成回复、再把提问写入记忆（Task 11 保证）。

**Files:**
- Create: `wechat_groupmate_bot/core/agent.py`
- Test: `tests/test_agent.py`

- [ ] **Step 1: 写失败的测试**

`tests/test_agent.py`：

```python
from wechat_groupmate_bot.config import Config
from wechat_groupmate_bot.core.agent import Agent, build_messages, split_reply
from wechat_groupmate_bot.core.llm import LLMError
from wechat_groupmate_bot.core.memory import MemoryStore, StoredMessage
from wechat_groupmate_bot.wechat.fake import make_group_event


class FakeLLM:
    def __init__(self, reply="好的", error=None):
        self.reply, self.error, self.calls = reply, error, []

    def complete(self, messages):
        self.calls.append(messages)
        if self.error:
            raise self.error
        return self.reply


def msg(sender, text, is_bot=False):
    return StoredMessage(1, "g", sender, text, 0.0, is_bot)


def test_build_messages_includes_persona_summary_history_and_question():
    m = build_messages("你是群友", "之前聊过旅行", [msg("甲", "周末去哪"), msg("我", "爬山吧", True)],
                       "乙", "我也想去")
    assert m[0]["role"] == "system"
    assert "你是群友" in m[0]["content"] and "之前聊过旅行" in m[0]["content"]
    u = m[1]["content"]
    assert "甲: 周末去哪" in u and "我: 爬山吧" in u
    assert "乙 @ 了你，说】\n我也想去" in u


def test_build_messages_empty_question_has_placeholder():
    u = build_messages("p", "", [], "乙", "")[1]["content"]
    assert "只 @ 了你" in u and "最近的群聊记录" not in u


def test_split_reply_by_paragraph_and_sentence():
    assert split_reply("第一段\n\n第二段") == ["第一段", "第二段"]
    assert split_reply("一二三。四五六。七八九。", max_chars=5) == ["一二三。", "四五六。", "七八九。"]


def test_split_reply_hard_cuts_overlong_sentence_and_caps_segments():
    assert split_reply("甲" * 12, max_chars=5) == ["甲" * 5, "甲" * 5, "甲" * 2]
    assert len(split_reply("\n".join("x" * 3 for _ in range(10)), max_segments=4)) == 4
    assert split_reply("") == []


def make_agent(llm):
    mem = MemoryStore()
    logs = []
    return Agent(llm, mem, logs.append), mem, logs


def test_reply_uses_history_and_strips_bot_prefix():
    llm = FakeLLM("我：好呀，一起去")
    agent, mem, _ = make_agent(llm)
    ev = make_group_event("@小助手 周末去哪", sender_name="乙")
    mem.add(ev.chat_id, "甲", "有人想爬山吗")
    out = agent.reply(ev, Config(), "周末去哪", "你是群友")
    assert out == ["好呀，一起去"]
    assert "甲: 有人想爬山吗" in llm.calls[0][1]["content"]


def test_reply_returns_empty_on_llm_error_and_logs():
    agent, _, logs = make_agent(FakeLLM(error=LLMError("挂了")))
    ev = make_group_event("@小助手 在吗")
    assert agent.reply(ev, Config(), "在吗", "p") == []
    assert any("模型调用失败" in l for l in logs)


def test_summarize_passes_old_summary_and_lines():
    llm = FakeLLM("新摘要")
    agent, _, _ = make_agent(llm)
    out = agent.summarize("旧摘要", [msg("甲", "说了A"), msg("我", "回了B", True)])
    assert out == "新摘要"
    u = llm.calls[0][1]["content"]
    assert "旧摘要" in u and "甲: 说了A" in u and "我: 回了B" in u
```

- [ ] **Step 2: 运行，确认失败**

Run: `pytest tests/test_agent.py -q`
Expected: FAIL（ModuleNotFoundError: No module named 'wechat_groupmate_bot.core.agent'）

- [ ] **Step 3: 写实现**

`wechat_groupmate_bot/core/agent.py`：

```python
"""对话层：拼提示词 → 调模型 → 拆成适合发微信的几段。第一期不带工具。"""
from __future__ import annotations

import re
from typing import Callable, Sequence

from ..config import Config
from ..wechat.transport import Event
from .llm import ChatClient, LLMError
from .memory import MemoryStore, StoredMessage

BOT_LABEL = "我"
_SENT_SPLIT = re.compile(r"(?<=[。！？!?…])")
_BOT_PREFIX = re.compile(rf"^\s*{BOT_LABEL}\s*[:：]\s*")


def build_messages(
    persona: str,
    summary: str,
    history: Sequence[StoredMessage],
    sender_name: str,
    text: str,
) -> list[dict[str, str]]:
    system = persona.strip()
    if summary:
        system += "\n\n【此前群聊的摘要】\n" + summary
    parts: list[str] = []
    if history:
        lines = [f"{BOT_LABEL if m.is_bot else m.sender}: {m.text}" for m in history]
        parts.append("【最近的群聊记录】\n" + "\n".join(lines))
    parts.append(f"【现在 {sender_name} @ 了你，说】\n{text or '（只 @ 了你，没说别的）'}")
    parts.append("请直接用一两句话回复，语气自然；不要加“我：”之类的前缀，也不要复述上面的格式。")
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "\n\n".join(parts)},
    ]


def split_reply(text: str, max_chars: int = 200, max_segments: int = 4) -> list[str]:
    """按换行、再按句子拆成不超过 max_chars 的几段，最多 max_segments 段。"""
    segs: list[str] = []
    for para in re.split(r"\n+", str(text or "")):
        para = para.strip()
        if not para:
            continue
        if len(para) <= max_chars:
            segs.append(para)
            continue
        cur = ""
        for sent in _SENT_SPLIT.split(para):
            if not sent:
                continue
            while len(sent) > max_chars:          # 单句就超长：硬切
                if cur.strip():
                    segs.append(cur.strip())
                    cur = ""
                segs.append(sent[:max_chars])
                sent = sent[max_chars:]
            if len(cur) + len(sent) <= max_chars:
                cur += sent
            else:
                if cur.strip():
                    segs.append(cur.strip())
                cur = sent
        if cur.strip():
            segs.append(cur.strip())
    return segs[:max_segments]


class Agent:
    def __init__(
        self,
        llm: ChatClient,
        memory: MemoryStore,
        log: Callable[[str], None] = print,
    ) -> None:
        self._llm = llm
        self._memory = memory
        self._log = log

    def reply(self, ev: Event, cfg: Config, question: str, persona: str) -> list[str]:
        """返回要发的几段话；模型失败或没内容就返回 []（群里保持安静）。"""
        history = self._memory.recent(ev.chat_id, cfg.context_messages)
        summary = self._memory.get_summary(ev.chat_id)
        messages = build_messages(persona, summary, history, ev.sender_name, question)
        try:
            raw = self._llm.complete(messages)
        except LLMError as e:
            self._log(f"[{ev.chat_name}] 模型调用失败，本次不回复：{e}")
            return []
        raw = _BOT_PREFIX.sub("", raw)
        return split_reply(raw, cfg.max_segment_chars, cfg.max_segments)

    def summarize(self, old_summary: str, msgs: Sequence[StoredMessage]) -> str:
        lines = "\n".join(f"{BOT_LABEL if m.is_bot else m.sender}: {m.text}" for m in msgs)
        user = (f"已有摘要：\n{old_summary}\n\n" if old_summary else "") + f"新增群聊记录：\n{lines}"
        messages = [
            {"role": "system", "content": "你是群聊记录整理员。把已有摘要和新增记录合并成一份不超过 300 字的中文摘要，"
                                           "保留人物、关键事实、未完成的事项，去掉寒暄。只输出摘要正文。"},
            {"role": "user", "content": user},
        ]
        return self._llm.complete(messages)
```

- [ ] **Step 4: 运行，确认通过**

Run: `pytest tests/test_agent.py -q`
Expected: `7 passed`

- [ ] **Step 5: 提交**

```bash
git add tests/test_agent.py wechat_groupmate_bot/core/agent.py
git commit -m "feat: 提示词拼装、回复拆条与摘要"
```

### Task 10: 发送队列 `Outbox`

UI 自动化一次只能发一条，所以所有出站消息排队、逐段发送；某段失败就丢弃该条剩余段，不影响后面的条目。`dry_run` 只写日志。

**Files:**
- Create: `wechat_groupmate_bot/core/outbox.py`
- Test: `tests/test_outbox.py`

- [ ] **Step 1: 写失败的测试**

`tests/test_outbox.py`：

```python
from wechat_groupmate_bot.config import Config
from wechat_groupmate_bot.core.outbox import Outbox, OutItem
from wechat_groupmate_bot.wechat.fake import FakeTransport


def make(**cfg):
    t = FakeTransport()
    logs, sleeps = [], []
    conf = Config.from_dict({"dry_run": False, "segment_delay_sec": 1.5, **cfg})
    return Outbox(t, lambda: conf, logs.append, sleeps.append), t, logs, sleeps


def test_sends_segments_in_order_with_delay_between():
    box, t, _, sleeps = make()
    box.put(OutItem("群", ["一", "二", "三"]))
    assert box.run_once() is True
    assert t.sent == [("群", "一"), ("群", "二"), ("群", "三")]
    assert sleeps == [1.5, 1.5]
    assert box.sent_count == 3


def test_run_once_on_empty_queue_returns_false():
    box, *_ = make()
    assert box.run_once() is False


def test_dry_run_logs_but_does_not_send():
    box, t, logs, _ = make(dry_run=True)
    box.put(OutItem("群", ["你好"]))
    box.run_once()
    assert t.sent == []
    assert any("[试运行]" in l and "你好" in l for l in logs)


def test_failure_drops_remaining_segments_of_that_item_only():
    box, t, logs, _ = make()
    t.fail_sends = True
    box.put(OutItem("群", ["一", "二"]))
    box.put(OutItem("群2", ["三"]))
    box.run_once()
    t.fail_sends = False
    box.run_once()
    assert t.sent == [("群2", "三")]
    assert any("发送失败" in l for l in logs)


def test_transport_exception_is_caught():
    box, t, logs, _ = make()

    def boom(chat, text):
        raise RuntimeError("uia dead")

    t.send_text = boom
    box.put(OutItem("群", ["一"]))
    assert box.run_once() is True
    assert any("发送异常" in l for l in logs)
```

- [ ] **Step 2: 运行，确认失败**

Run: `pytest tests/test_outbox.py -q`
Expected: FAIL（ModuleNotFoundError: No module named 'wechat_groupmate_bot.core.outbox'）

- [ ] **Step 3: 写实现**

`wechat_groupmate_bot/core/outbox.py`：

```python
"""串行发送队列：UI 自动化一次只能发一条，所以所有出站消息排队、逐段发送。"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable

from ..config import Config
from ..wechat.transport import ChatTransport


@dataclass
class OutItem:
    chat_name: str
    segments: list[str]


class Outbox:
    def __init__(
        self,
        transport: ChatTransport,
        get_cfg: Callable[[], Config],
        log: Callable[[str], None] = print,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._transport = transport
        self._get_cfg = get_cfg
        self._log = log
        self._sleep = sleep
        self._q: "queue.Queue[OutItem]" = queue.Queue()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.sent_count = 0

    def put(self, item: OutItem) -> None:
        self._q.put(item)

    def pending(self) -> int:
        return self._q.qsize()

    def run_once(self, timeout: float = 0.0) -> bool:
        """处理队首一项。队列空返回 False。"""
        try:
            item = self._q.get(timeout=timeout) if timeout > 0 else self._q.get_nowait()
        except queue.Empty:
            return False
        cfg = self._get_cfg()
        for i, seg in enumerate(item.segments):
            if i > 0 and cfg.segment_delay_sec > 0:
                self._sleep(cfg.segment_delay_sec)
            if cfg.dry_run:
                self._log(f"[试运行] 本该发给「{item.chat_name}」：{seg}")
                continue
            try:
                ok = self._transport.send_text(item.chat_name, seg)
            except Exception as e:  # noqa: BLE001
                self._log(f"[{item.chat_name}] 发送异常：{e!r}")
                ok = False
            if not ok:
                self._log(f"[{item.chat_name}] 发送失败，丢弃剩余 {len(item.segments) - i - 1} 段")
                break
            self.sent_count += 1
        return True

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.run_once(timeout=0.5)
                except Exception as e:  # noqa: BLE001  发送线程不能死
                    self._log(f"发送线程异常：{e!r}")

        self._thread = threading.Thread(target=loop, name="outbox", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
```

- [ ] **Step 4: 运行，确认通过**

Run: `pytest tests/test_outbox.py -q`
Expected: `5 passed`

- [ ] **Step 5: 提交**

```bash
git add tests/test_outbox.py wechat_groupmate_bot/core/outbox.py
git commit -m "feat: 串行发送队列与试运行"
```

### Task 11: 路由 `Router`

这是第一期的中枢。规则：自己发的永远忽略（防自问自答）；私聊忽略；屏蔽名单；群未启用则**连记忆都不记**；没被 @ 只记录不调模型；被 @ 才走节流 → 模型 → 发送。主人也必须 @。

**Files:**
- Create: `wechat_groupmate_bot/core/router.py`
- Test: `tests/test_router.py`

- [ ] **Step 1: 写失败的测试**

`tests/test_router.py`：

```python
from wechat_groupmate_bot.config import Config
from wechat_groupmate_bot.core import router as R
from wechat_groupmate_bot.core.agent import Agent
from wechat_groupmate_bot.core.llm import LLMError
from wechat_groupmate_bot.core.memory import MemoryStore
from wechat_groupmate_bot.core.outbox import Outbox
from wechat_groupmate_bot.core.router import Router
from wechat_groupmate_bot.core.throttle import Throttle
from wechat_groupmate_bot.wechat.fake import FakeTransport, make_group_event


class FakeLLM:
    def __init__(self, reply="收到"):
        self.reply, self.calls, self.error = reply, [], None

    def complete(self, messages):
        self.calls.append(messages)
        if self.error:
            raise self.error
        return self.reply


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def build(cfg_dict=None):
    cfg = Config.from_dict({
        "dry_run": False,
        "aliases": ["小助手"],
        "segment_delay_sec": 0,
        "groups": {"default_enabled": True},
        **(cfg_dict or {}),
    })
    transport, llm, mem, clock = FakeTransport(), FakeLLM(), MemoryStore(), Clock()
    logs = []
    box = Outbox(transport, lambda: cfg, logs.append, lambda s: None)
    router = Router(lambda: cfg, mem, Agent(llm, mem, logs.append), Throttle(clock), box, logs.append)
    return router, box, transport, llm, mem, clock, logs


def test_mentioned_message_gets_reply_sent():
    router, box, t, llm, *_ = build()
    assert router.handle(make_group_event("@小助手 今天吃啥")) == R.REPLIED
    box.run_once()
    assert t.sent == [("测试群", "收到")]
    assert "今天吃啥" in llm.calls[0][1]["content"]
    assert "@小助手" not in llm.calls[0][1]["content"].split("说】")[1]


def test_not_mentioned_is_recorded_without_calling_model():
    router, box, t, llm, mem, *_ = build()
    ev = make_group_event("大家晚上好")
    assert router.handle(ev) == R.RECORDED
    assert llm.calls == [] and box.pending() == 0
    assert [m.text for m in mem.recent(ev.chat_id, 5)] == ["大家晚上好"]


def test_owner_must_also_mention_but_self_messages_are_ignored():
    router, *_ = build()
    assert router.handle(make_group_event("@小助手 hi", is_self=True)) == R.IGNORED_SELF


def test_private_chat_ignored():
    router, *_ = build()
    ev = make_group_event("@小助手 hi")
    private = type(ev)(**{**ev.__dict__, "is_group": False})
    assert router.handle(private) == R.IGNORED_PRIVATE


def test_blocked_sender_and_disabled_group_do_nothing():
    router, box, _, llm, mem, *_ = build({"blocklist": ["小坏"]})
    assert router.handle(make_group_event("@小助手 hi", sender_name="小坏")) == R.BLOCKED
    router2, _, _, llm2, mem2, *_ = build({"groups": {"default_enabled": False}})
    ev = make_group_event("@小助手 hi")
    assert router2.handle(ev) == R.GROUP_DISABLED
    assert llm.calls == [] and llm2.calls == [] and mem2.recent(ev.chat_id, 5) == []


def test_history_excludes_current_message_and_order_is_question_then_reply():
    router, box, _, llm, mem, *_ = build()
    router.handle(make_group_event("先说一句", sender_name="甲"))
    ev = make_group_event("@小助手 你怎么看", sender_name="乙")
    router.handle(ev)
    prompt = llm.calls[0][1]["content"]
    assert "甲: 先说一句" in prompt
    assert prompt.count("你怎么看") == 1          # 当前问题只出现在「现在…说」里
    texts = [(m.sender, m.text) for m in mem.recent(ev.chat_id, 10)]
    assert texts == [("甲", "先说一句"), ("乙", "@小助手 你怎么看"), ("我", "收到")]


def test_throttle_blocks_second_mention_and_sends_one_notice():
    router, box, t, llm, _, clock, _ = build({"throttle": {"min_interval_sec": 30, "notice": "歇会儿"}})
    assert router.handle(make_group_event("@小助手 一")) == R.REPLIED
    clock.t += 5
    assert router.handle(make_group_event("@小助手 二")) == R.THROTTLED
    clock.t += 5
    assert router.handle(make_group_event("@小助手 三")) == R.THROTTLED   # 提示冷却中，不再重复
    while box.run_once():
        pass
    assert t.sent == [("测试群", "收到"), ("测试群", "歇会儿")]
    assert len(llm.calls) == 1


def test_llm_failure_stays_silent():
    router, box, t, llm, mem, *_ = build()
    llm.error = LLMError("down")
    ev = make_group_event("@小助手 在吗")
    assert router.handle(ev) == R.LLM_FAILED
    assert box.pending() == 0
    assert [m.sender for m in mem.recent(ev.chat_id, 5)] == ["小明"]    # 提问仍被记录，没有机器人回复


def test_compress_runs_after_reply_when_overflow_is_large():
    router, box, _, llm, mem, *_ = build({"context_messages": 3, "summary_trigger": 2})
    for i in range(6):
        router.handle(make_group_event(f"闲聊{i}"))
    llm.reply = "这是摘要"
    router.handle(make_group_event("@小助手 总结下"))
    assert mem.get_summary(make_group_event("x").chat_id) == "这是摘要"


def test_per_group_persona_is_used():
    router, _, _, llm, *_ = build({"groups": {"default_enabled": True,
                                              "overrides": {"测试群": {"persona": "你是段子手"}}}})
    router.handle(make_group_event("@小助手 讲个笑话"))
    assert llm.calls[0][0]["content"].startswith("你是段子手")
```

- [ ] **Step 2: 运行，确认失败**

Run: `pytest tests/test_router.py -q`
Expected: FAIL（ImportError: cannot import name 'router'（或 ModuleNotFoundError））

- [ ] **Step 3: 写实现**

`wechat_groupmate_bot/core/router.py`：

```python
"""消息路由：过滤 → 记忆 → 判断是否被 @ → 节流 → 生成回复 → 入发送队列。"""
from __future__ import annotations

import time
from typing import Callable, Sequence

from ..config import Config
from ..wechat.mention import is_mentioned, strip_bot_mentions
from ..wechat.transport import Event
from .agent import BOT_LABEL, Agent
from .memory import MemoryStore
from .outbox import Outbox, OutItem
from .throttle import Throttle

# handle() 的返回值，测试和状态页计数都用它
IGNORED_SELF = "ignored_self"
IGNORED_PRIVATE = "ignored_private"
BLOCKED = "blocked"
GROUP_DISABLED = "group_disabled"
RECORDED = "recorded"
THROTTLED = "throttled"
LLM_FAILED = "llm_failed"
REPLIED = "replied"


class Router:
    def __init__(
        self,
        get_cfg: Callable[[], Config],
        memory: MemoryStore,
        agent: Agent,
        throttle: Throttle,
        outbox: Outbox,
        log: Callable[[str], None] = print,
        count: Callable[[str], None] = lambda key: None,
        bot_ids: Sequence[str] = (),
    ) -> None:
        self._get_cfg = get_cfg
        self._memory = memory
        self._agent = agent
        self._throttle = throttle
        self._outbox = outbox
        self._log = log
        self._count = count
        self._bot_ids = tuple(bot_ids)

    def handle(self, ev: Event) -> str:
        outcome = self._route(ev)
        self._count(outcome)
        return outcome

    def _route(self, ev: Event) -> str:
        cfg = self._get_cfg()
        if ev.is_self:
            return IGNORED_SELF                      # 机器人自己发的，永远不处理（防自问自答）
        if not ev.is_group:
            return IGNORED_PRIVATE                   # 第一期只做群聊
        if cfg.is_blocked(ev.chat_name, ev.chat_id, ev.sender_name, ev.sender_id):
            return BLOCKED
        if not cfg.group_enabled(ev.chat_name, ev.chat_id):
            return GROUP_DISABLED

        mentioned = is_mentioned(ev, cfg.aliases, self._bot_ids, cfg.require_at)
        segments: list[str] = []
        notice: str | None = None
        outcome = RECORDED
        if mentioned:
            outcome, segments, notice = self._respond(ev, cfg)

        # 先记提问再记回复，顺序才对；回复生成时读的是「提问之前」的历史
        self._memory.add(ev.chat_id, ev.sender_name, ev.text, ev.ts)
        if segments:
            self._memory.add(ev.chat_id, BOT_LABEL, "\n".join(segments), time.time(), is_bot=True)
            self._throttle.record(ev.chat_id)
            self._outbox.put(OutItem(ev.chat_name, segments))
            self._compress(ev, cfg)
        elif notice:
            self._outbox.put(OutItem(ev.chat_name, [notice]))
        return outcome

    def _respond(self, ev: Event, cfg: Config) -> tuple[str, list[str], str | None]:
        verdict = self._throttle.check(ev.chat_id, cfg.throttle)
        if verdict is not None:
            self._log(f"[{ev.chat_name}] 被 @ 但触发节流（{verdict}）")
            notice = cfg.throttle.notice if self._throttle.should_notice(ev.chat_id, cfg.throttle) else None
            return THROTTLED, [], notice
        question = strip_bot_mentions(ev.text, cfg.aliases)
        persona = cfg.persona_for(ev.chat_name, ev.chat_id)
        segments = self._agent.reply(ev, cfg, question, persona)
        if not segments:
            return LLM_FAILED, [], None
        return REPLIED, segments, None

    def _compress(self, ev: Event, cfg: Config) -> None:
        try:
            self._memory.compress_if_needed(
                ev.chat_id, keep=cfg.context_messages, trigger=cfg.summary_trigger,
                summarizer=self._agent.summarize,
            )
        except Exception as e:  # noqa: BLE001  摘要失败不影响聊天
            self._log(f"[{ev.chat_name}] 记忆压缩失败：{e!r}")
```

- [ ] **Step 4: 运行，确认通过**

Run: `pytest tests/test_router.py -q`
Expected: `10 passed`

- [ ] **Step 5: 提交**

```bash
git add tests/test_router.py wechat_groupmate_bot/core/router.py
git commit -m "feat: 路由（过滤、@ 判断、节流、回复、记忆）"
```

### Task 12: 运行时状态与状态页

状态页只读、只监听 `127.0.0.1`，接口不返回任何密钥。完整设置页在第三期。

**Files:**
- Create: `wechat_groupmate_bot/runtime.py`
- Create: `wechat_groupmate_bot/web/server.py`
- Test: `tests/test_web.py`

- [ ] **Step 1: 写失败的测试**

`tests/test_web.py`：

```python
from fastapi.testclient import TestClient

from wechat_groupmate_bot.config import Config
from wechat_groupmate_bot.core.outbox import Outbox
from wechat_groupmate_bot.runtime import RuntimeState
from wechat_groupmate_bot.web.server import create_app
from wechat_groupmate_bot.wechat.fake import FakeTransport


def test_state_endpoint_reports_status_without_secrets():
    cfg = Config.from_dict({
        "llm": {"api_key": "sk-secret"},
        "groups": {"overrides": {"周末群": {"enabled": True}, "关着的": {"enabled": False}}},
    })
    state, transport = RuntimeState(), FakeTransport()
    transport.start(lambda e: None)
    state.log("hello")
    state.count("replied")
    app = create_app(state, lambda: cfg, transport, Outbox(transport, lambda: cfg))
    client = TestClient(app)

    body = client.get("/api/state").json()
    assert body["connected"] is True and body["dry_run"] is True
    assert body["groups"] == ["周末群"]
    assert body["counters"] == {"replied": 1}
    assert any("hello" in l for l in body["logs"])
    assert "sk-secret" not in client.get("/api/state").text


def test_index_serves_html():
    cfg = Config()
    t = FakeTransport()
    client = TestClient(create_app(RuntimeState(), lambda: cfg, t, Outbox(t, lambda: cfg)))
    r = client.get("/")
    assert r.status_code == 200 and "wechat-groupmate-bot" in r.text
```

- [ ] **Step 2: 运行，确认失败**

Run: `pytest tests/test_web.py -q`
Expected: FAIL（ModuleNotFoundError: No module named 'wechat_groupmate_bot.runtime'）

- [ ] **Step 3: 写实现**

`wechat_groupmate_bot/runtime.py`：

```python
"""运行时状态：日志环形缓冲 + 计数器，状态页读它。"""
from __future__ import annotations

import threading
import time
from collections import Counter, deque


class RuntimeState:
    def __init__(self, max_logs: int = 200) -> None:
        self.started_at = time.time()
        self._logs: deque[str] = deque(maxlen=max_logs)
        self._counters: Counter[str] = Counter()
        self._lock = threading.Lock()

    def log(self, msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        with self._lock:
            self._logs.append(line)
        print(line, flush=True)

    def count(self, key: str) -> None:
        with self._lock:
            self._counters[key] += 1

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "uptime_sec": int(time.time() - self.started_at),
                "counters": dict(self._counters),
                "logs": list(self._logs),
            }
```

`wechat_groupmate_bot/web/server.py`：

```python
"""最简状态页：只读，只监听本机，不暴露任何密钥。完整设置页在第三期。"""
from __future__ import annotations

from typing import Callable

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from ..config import Config
from ..core.outbox import Outbox
from ..runtime import RuntimeState
from ..wechat.transport import ChatTransport

_PAGE = """<!doctype html><html lang="zh"><meta charset="utf-8">
<title>wechat-groupmate-bot</title>
<style>body{font:14px/1.5 system-ui;margin:2rem;max-width:60rem}
pre{background:#111;color:#ddd;padding:1rem;border-radius:6px;max-height:24rem;overflow:auto}
.ok{color:#2a2}.bad{color:#c22}</style>
<h2>wechat-groupmate-bot</h2><div id="s">加载中…</div><h3>日志</h3><pre id="l"></pre>
<script>
async function tick(){
  const r = await (await fetch('/api/state')).json();
  const s = document.getElementById('s'); s.textContent = '';
  const add = (t, cls) => { const p = document.createElement('div'); p.textContent = t; if (cls) p.className = cls; s.appendChild(p); };
  add('微信连接：' + (r.connected ? '已连接' : '未连接'), r.connected ? 'ok' : 'bad');
  add('模式：' + (r.dry_run ? '试运行（只记日志，不真发）' : '正式发送'));
  add('待发队列：' + r.queue + '　已发：' + r.sent);
  add('已启用的群：' + (r.groups.length ? r.groups.join('、') : '（无；默认全关）'));
  add('计数：' + JSON.stringify(r.counters));
  add('运行：' + r.uptime_sec + ' 秒');
  document.getElementById('l').textContent = r.logs.join('\\n');
}
tick(); setInterval(tick, 3000);
</script></html>"""


def create_app(
    state: RuntimeState,
    get_cfg: Callable[[], Config],
    transport: ChatTransport,
    outbox: Outbox,
) -> FastAPI:
    app = FastAPI(title="wechat-groupmate-bot", docs_url=None, redoc_url=None)

    @app.get("/api/state")
    def api_state() -> dict:
        cfg = get_cfg()
        snap = state.snapshot()
        return {
            "connected": transport.is_connected(),
            "dry_run": cfg.dry_run,
            "queue": outbox.pending(),
            "sent": outbox.sent_count,
            "groups": sorted(n for n, r in cfg.groups.items() if r.enabled),
            "default_enabled": cfg.groups_default_enabled,
            **snap,
        }

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return _PAGE

    return app
```

- [ ] **Step 4: 运行，确认通过**

Run: `pytest tests/test_web.py -q`
Expected: `2 passed`

- [ ] **Step 5: 提交**

```bash
git add tests/test_web.py wechat_groupmate_bot/runtime.py wechat_groupmate_bot/web/server.py
git commit -m "feat: 运行时状态与最简状态页"
```

### Task 13: 装配与命令行入口（含 `--fake` 联调）

`test_end_to_end_with_fake_transport` 把所有模块接起来跑一遍：启用的群被 @ 回复、未启用的群不回、没被 @ 只记录。

**Files:**
- Create: `wechat_groupmate_bot/app.py`
- Create: `config.example.yaml`
- Test: `tests/test_app.py`

- [ ] **Step 1: 写失败的测试**

`tests/test_app.py`：

```python
from wechat_groupmate_bot.app import build_bot, main
from wechat_groupmate_bot.wechat.fake import FakeTransport, make_group_event

CONFIG = """
dry_run: false
aliases: ["小助手"]
segment_delay_sec: 0
groups:
  default_enabled: false
  overrides:
    "测试群": {enabled: true}
"""


class FakeLLM:
    def complete(self, messages):
        return "在的"


def test_end_to_end_with_fake_transport(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)            # data/ 目录落在临时目录
    cfg = tmp_path / "config.yaml"
    cfg.write_text(CONFIG, encoding="utf-8")
    t = FakeTransport()
    bot = build_bot(cfg, t, llm=FakeLLM())
    bot.start()
    try:
        t.emit(make_group_event("@小助手 在吗"))
        t.emit(make_group_event("@小助手 在吗", chat_name="没启用的群"))
        t.emit(make_group_event("随便聊聊"))
        bot.outbox.run_once()
        assert t.sent == [("测试群", "在的")]
        assert bot.state.snapshot()["counters"] == {"replied": 1, "group_disabled": 1, "recorded": 1}
        assert (tmp_path / "data" / "memory.db").exists()
    finally:
        bot.stop()


def test_main_without_config_exits_2(tmp_path, capsys):
    assert main(["--config", str(tmp_path / "nope.yaml"), "--fake"]) == 2
    assert "config.example.yaml" in capsys.readouterr().out


def test_main_with_bad_config_exits_2(tmp_path, capsys):
    p = tmp_path / "c.yaml"
    p.write_text("aliases: 坏的\n", encoding="utf-8")
    assert main(["--config", str(p), "--fake", "--no-web"]) == 2
    assert "配置有误" in capsys.readouterr().out
```

- [ ] **Step 2: 运行，确认失败**

Run: `pytest tests/test_app.py -q`
Expected: FAIL（ModuleNotFoundError: No module named 'wechat_groupmate_bot.app'）

- [ ] **Step 3: 写实现**

`wechat_groupmate_bot/app.py`：

```python
"""装配与入口。"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .config import ConfigError, ConfigStore
from .core.agent import Agent
from .core.llm import ChatClient, DeepSeekClient
from .core.memory import MemoryStore
from .core.outbox import Outbox
from .core.router import Router
from .core.throttle import Throttle
from .runtime import RuntimeState
from .web.server import create_app
from .wechat.transport import ChatTransport


@dataclass
class Bot:
    store: ConfigStore
    state: RuntimeState
    memory: MemoryStore
    outbox: Outbox
    router: Router
    transport: ChatTransport

    def start(self) -> None:
        self.outbox.start()
        self.transport.start(self.router.handle)
        self.state.log("机器人已启动" + ("（试运行：不会真的发消息）" if self.store.get().dry_run else ""))

    def stop(self) -> None:
        self.transport.stop()
        self.outbox.stop()
        self.memory.close()


def build_bot(
    config_path: str | Path,
    transport: ChatTransport,
    llm: ChatClient | None = None,
) -> Bot:
    state = RuntimeState()
    store = ConfigStore(config_path, log=state.log)
    cfg = store.get()
    data_dir = Path(cfg.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    memory = MemoryStore(str(data_dir / "memory.db"))
    if llm is None:
        llm = DeepSeekClient(
            base_url=cfg.llm.base_url,
            api_key=cfg.llm.resolve_api_key(),
            model=cfg.llm.model,
            timeout=cfg.llm.timeout,
            retries=cfg.llm.retries,
        )
    outbox = Outbox(transport, store.get, state.log)
    router = Router(store.get, memory, Agent(llm, memory, state.log), Throttle(),
                    outbox, state.log, state.count)
    return Bot(store, state, memory, outbox, router, transport)


def _serve_web(bot: Bot) -> None:
    import uvicorn

    cfg = bot.store.get()
    app = create_app(bot.state, bot.store.get, bot.transport, bot.outbox)
    server = uvicorn.Server(uvicorn.Config(app, host=cfg.web_host, port=cfg.web_port, log_level="warning"))
    threading.Thread(target=server.run, name="web", daemon=True).start()
    bot.state.log(f"状态页：http://{cfg.web_host}:{cfg.web_port}/")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="wechat-groupmate-bot")
    ap.add_argument("--config", default="config.yaml", help="配置文件路径（默认 ./config.yaml）")
    ap.add_argument("--fake", action="store_true",
                    help="不连微信：从终端输入 `群名|发言人|内容` 模拟群消息（Mac/Linux 联调用）")
    ap.add_argument("--no-web", action="store_true", help="不启动状态页")
    args = ap.parse_args(argv)

    if not Path(args.config).exists():
        print(f"找不到配置文件 {args.config}。先执行：cp config.example.yaml config.yaml 再修改。")
        return 2

    if args.fake:
        from .wechat.fake import FakeTransport

        transport: ChatTransport = FakeTransport()
    else:
        try:
            from .wechat.windows_backend import WindowsTransport

            transport = WindowsTransport()
        except ImportError as e:
            print(f"真实微信收发只支持 Windows，并需要先装好 wechatauto（见 README）：{e}\n"
                  "没有微信环境时可加 --fake 联调。")
            return 2

    try:
        bot = build_bot(args.config, transport)
    except ConfigError as e:
        print(f"配置有误：{e}")
        return 2

    bot.start()
    if not args.no_web:
        _serve_web(bot)
    try:
        if args.fake:
            from .wechat.fake import run_console

            print("模拟模式：输入 `群名|发言人|内容`，Ctrl+D 结束。例：我的测试群|小明|@小助手 你好")
            run_console(transport, sys.stdin)   # type: ignore[arg-type]
            time.sleep(2)                        # 让发送队列把最后一条处理完
        else:
            while True:
                time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        bot.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

`config.example.yaml`：

```yaml
# 复制成 config.yaml 再改。改完保存，约 5 秒内自动热重载，不用重启。

# true = 试运行：只在日志里记「本该发什么」，不真发。确认回复合适后再改成 false。
dry_run: true

# 机器人在群里的称呼；有人 @ 这些名字才会回复（主人也一样，必须 @）。
# 要与机器人所用微信号在群里的昵称一致。
aliases: ["小助手"]
# true = 必须带 @（如「@小助手」）；false = 正文里出现名字就算（容易误触发）
require_at: true

# 完全忽略的会话 / 发言人（群名、wxid 都行），如微信运动
blocklist: ["微信运动"]

# 默认人设；群里可单独覆盖
persona: "你是微信群里的一个群友，名字叫小助手。说话自然、简短、有点幽默，像真人一样聊天，不要自称 AI，不要使用 Markdown。"

llm:
  base_url: "https://api.deepseek.com"
  api_key: ""            # 留空则读环境变量 DEEPSEEK_API_KEY
  model: "deepseek-chat"
  timeout: 60
  retries: 2

groups:
  default_enabled: false  # 没列出的群一律不响应
  overrides:
    "我的测试群":
      enabled: true
      # persona: "你是这个群的段子手"

throttle:
  min_interval_sec: 30    # 同一个群两次回复的最小间隔
  max_per_hour: 6         # 同一个群每小时最多回复几次
  notice: "我歇一会儿，稍后再 @ 我～"   # 被拦时的提示；留空 = 不提示
  notice_cooldown_sec: 300

context_messages: 20      # 给模型看的最近群聊条数
summary_trigger: 40       # 窗口外攒够这么多条就压成摘要
max_segment_chars: 200    # 单条消息最长字数
max_segments: 4           # 一次回复最多拆几条
segment_delay_sec: 1.5    # 多条之间的间隔

data_dir: "data"
web_host: "127.0.0.1"
web_port: 8765
```

- [ ] **Step 3b: 手动联调（可选，需要网络；没有 key 会看到 401，正好验证「模型失败时群里保持安静」）**

```bash
cp config.example.yaml config.yaml
printf '我的测试群|小明|@小助手 你好\n我的测试群|小红|随便聊聊\n' | python -m wechat_groupmate_bot.app --fake --no-web
```

Expected：日志依次出现 `机器人已启动（试运行：…）`、`[我的测试群] 模型调用失败，本次不回复：…`（无 key）或 `[试运行] 本该发给「我的测试群」：…`（有 key）。`data/memory.db` 被创建。
填入真实 key 的方法：`export DEEPSEEK_API_KEY=sk-...` 后重跑。

- [ ] **Step 4: 运行，确认通过**

Run: `pytest tests/test_app.py -q`
Expected: `3 passed`

- [ ] **Step 5: 提交**

```bash
git add tests/test_app.py wechat_groupmate_bot/app.py config.example.yaml
git commit -m "feat: 应用装配、命令行入口与配置样例"
```

### Task 14: Windows 收发层移植

**Files:**
- Create: `tools/port_windows_backend.py`（一次性移植脚本）
- Create（由脚本生成）: `wechat_groupmate_bot/wechat/windows_backend.py`
- Test: `tests/test_windows_reader.py`

旧桥接的发送部分是 `main()` 里一千多行共享状态的嵌套函数（UIA 引擎、熔断、防重复、输入框清空…），重写风险高且在本机无法验证。做法：**脚本原样搬运旧文件第 462–1600 行**到工厂函数 `build_backend` 内，读库监听部分新写，只产出 `Event`。本任务全程可在 Mac 上做，运行行为的验证在 Task 15。

- [ ] **Step 1: 写读库路径的测试（用假的 `wechatauto` 模块）**

`tests/test_windows_reader.py`：

```python
"""用假的 wechatauto 验证 Windows 收发层「读库 → Event」这条新写的路径。

发送代码是原样搬来的，只能在 Windows 真机上验证（见 README 的冒烟测试）。
"""
import sys
import time
import types

import pytest


class FakeDB:
    wxid = "wxid_me"

    def group_id_to_name(self, username):
        return {"123@chatroom": "周末群"}.get(username, "")

    def get_nickname(self, username):
        return {"wxid_a": "阿强", "wxid_me": "我自己"}.get(username, "")


class FakeListener:
    last = None

    def __init__(self, db, interval=0.4):
        self.callbacks = []
        self._thread = None
        FakeListener.last = self

    def add_all(self, cb):
        self.callbacks.append(cb)

    def start(self):
        pass

    def stop(self):
        pass

    def push(self, msg):
        for cb in self.callbacks:
            cb(msg, self)


@pytest.fixture
def backend(monkeypatch):
    pkg = types.ModuleType("wechatauto")
    pkg.WeChatDB = FakeDB
    pkg.WeChatGUI = object
    db_mod = types.ModuleType("wechatauto.db")
    db_mod.Listener = FakeListener
    pkg.db = db_mod
    monkeypatch.setitem(sys.modules, "wechatauto", pkg)
    monkeypatch.setitem(sys.modules, "wechatauto.db", db_mod)

    from wechat_groupmate_bot.wechat.windows_backend import WindowsTransport

    events = []
    t = WindowsTransport(log=lambda s: None)
    t.start(events.append)
    yield t, events, FakeListener.last
    t.stop()


def msg(**kw):
    base = {"username": "123@chatroom", "type": "文本", "content": "wxid_a:\n@小助手 你好",
            "sender_username": "wxid_a", "create_time": time.time()}
    return {**base, **kw}


def test_group_text_becomes_event(backend):
    t, events, listener = backend
    listener.push(msg())
    assert len(events) == 1
    ev = events[0]
    assert (ev.chat_id, ev.chat_name, ev.sender_name) == ("123@chatroom", "周末群", "阿强")
    assert ev.text == "@小助手 你好" and "@小助手" in ev.raw
    assert ev.is_group and not ev.is_self
    assert t.is_connected()


def test_private_chat_old_and_duplicate_messages_are_dropped(backend):
    _, events, listener = backend
    listener.push(msg(username="wxid_a"))                      # 私聊
    listener.push(msg(create_time=time.time() - 3600))         # 启动前的旧消息
    m = msg()
    listener.push(m)
    listener.push(m)                                           # 重复投递
    assert len(events) == 1


def test_own_message_is_marked_is_self(backend):
    _, events, listener = backend
    listener.push(msg(sender_username="wxid_me"))
    assert events[0].is_self is True


def test_image_and_unknown_types(backend):
    _, events, listener = backend
    listener.push(msg(type="图片", content="<msg><img/></msg>", create_time=time.time()))
    listener.push(msg(type="语音", content="<voice/>", sender_username="wxid_b"))
    assert [e.text for e in events] == ["（发来一张图片）"]


def test_quote_reply_mention_uses_only_the_title_not_the_quoted_text(backend):
    _, events, listener = backend
    xml = ("<msg><appmsg><title>@小助手 帮我看看</title>"
           "<refermsg><content>别人之前说过 @小助手 的坏话</content></refermsg></appmsg></msg>")
    listener.push(msg(type="文件/链接/卡片", content=xml))
    quote = "<msg><appmsg><title>好的呀</title><refermsg><content>@小助手 在吗</content></refermsg></appmsg></msg>"
    listener.push(msg(type="文件/链接/卡片", content=quote, create_time=time.time() + 1))
    assert "@小助手" in events[0].raw and events[0].text.endswith("帮我看看")
    assert "@小助手" not in events[1].raw                     # 被引用的话不算 @
    assert events[1].text == "（引用：@小助手 在吗）好的呀"
```

- [ ] **Step 2: 运行，确认失败**

Run: `pytest tests/test_windows_reader.py -q`
Expected: FAIL（`ModuleNotFoundError: No module named 'wechat_groupmate_bot.wechat.windows_backend'`）

- [ ] **Step 3: 写移植脚本**

`tools/port_windows_backend.py`：

```python
"""一次性移植脚本：把旧桥接的「发送」代码原样搬进 wechat/windows_backend.py。

用法：python tools/port_windows_backend.py <旧 wechat_bridge.py 路径>

只搬旧文件第 462–1600 行（UIA 发送、熔断、防重复、发图），读库/监听部分是新写的，
见下面的 HEADER / FOOTER。搬完 windows_backend.py 就由人维护，本脚本可以删掉。
"""
from __future__ import annotations

import sys
from pathlib import Path

START, END = 462, 1600
START_MARK = 'gui_box = {"gui": None}'
END_MARK = "_还原窗口(窗口快照)"

HEADER = '''\
"""Windows 收发层：读微信 4.x 本地库收消息，UI Automation 发消息。

发送部分（build_backend 里 `# ===== 搬运开始 =====` 到 `# ===== 搬运结束 =====`）
由 tools/port_legacy 脚本从旧桥接 bridge/wechat_bridge.py 第 462–1600 行原样搬来，
来自 MIT 项目 dsh-wechat-bridge（见仓库 NOTICE）。底座是 wechatauto-replica。
读库/监听部分是新写的，只产出标准 Event。
"""
from __future__ import annotations

import html
import os
import re
import shutil
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
from types import SimpleNamespace
from typing import Callable

from .text import clean_text as 清洗正文
from .transport import Event, EventHandler

# 旧桥接的 clean_text：会把所有 `@xxx` 和 wxid 前缀删掉。
# 搬来的发送代码拿它比对「库里的消息」和「要发的话」，行为必须和原来一致，所以原样保留。
_MENTION_ID = re.compile(r"wxid_[0-9a-zA-Z_-]+[:：]?")
_AT_TAG = re.compile(r"@[^\\s@]{1,24}\\s?")


def _旧_clean_text(text):
    t = _MENTION_ID.sub("", text or "")
    t = _AT_TAG.sub("", t)
    return " ".join(t.split()).strip()


def build_backend(log_fn: Callable[[str], None], on_event: EventHandler,
                  skip_older: float = 15.0):
    """连微信、起监听、返回 SimpleNamespace(send_one, stop, alive, wxid)。

    把所有状态包在闭包里，是为了让搬来的发送代码一个字都不用改。
    """
    from wechatauto import WeChatDB, WeChatGUI  # noqa: F401  WeChatGUI 被搬来的代码用
    from wechatauto.db import Listener

    def log(*a):
        log_fn(" ".join(str(x) for x in a))

    clean_text = _旧_clean_text

    # 旧代码的 _清空输入框 用了从没定义过的 k32：NameError 一直被 except 吞掉，
    # 即「键盘清空输入框」这条兜底在线上从没生效过。这里显式置 None，行为与原来完全一致
    # （调用就 AttributeError、被吞掉）。要不要真启用，等在 Windows 上验证后再决定。
    k32 = None

    def find_meme(desc):
        return None          # 表情包第二期再接；现在 `[表情: xx]` 会保持文字原样

    # 拟人节流：默认档「120 秒最多 6 次写」，一次回复拆几段很容易撞线，调到 fast 档。
    try:
        from wechatauto import rhythm as _rhythm

        _rhythm.set_profile("fast")
        _rhythm.configure(burst=30)
    except Exception as e:  # noqa: BLE001
        log("发送节流档位调整失败（不影响使用）：%r" % (e,))

    log("连接微信数据库（只读）…")
    db = WeChatDB()
    me = getattr(db, "wxid", "")
    log("当前账号 wxid：", me)

    name_cache = {}

    def display_name(username):
        if username in name_cache:
            return name_cache[username]
        name = ""
        try:
            if str(username).endswith("@chatroom"):
                name = db.group_id_to_name(username) or ""
            else:
                name = db.get_nickname(username) or ""
        except Exception:  # noqa: BLE001
            name = ""
        if name:
            name_cache[username] = name
        return name

    # ===== 搬运开始（旧桥接第 <<START>>–<<END>> 行，原样）=====
'''.replace("<<START>>", str(START)).replace("<<END>>", str(END))

FOOTER = '''
    # ===== 搬运结束 =====

    # ---------- 收：读库监听，产出标准 Event ----------
    START_TS = time.time()
    seen = set()

    def _正文(mtype, raw):
        """整理成给模型看的一句话；不认识的消息类型返回空串。"""
        if mtype == "图片":
            return "（发来一张图片）"
        if mtype == "动画表情":
            return "（发来一个表情包）"
        if mtype == "文本":
            return 清洗正文(raw)
        if mtype == "文件/链接/卡片":
            # 引用回复：正文在 <title>，被引用的那句在 <refermsg><content>
            mt = re.search(r"<title>(.*?)</title>", raw, re.S)
            body = 清洗正文(html.unescape(mt.group(1))) if mt else ""
            mr = re.search(r"<refermsg>.*?<content>(.*?)</content>", raw, re.S)
            if mr:
                quoted = 清洗正文(html.unescape(mr.group(1)))
                return (f"（引用：{quoted}）{body}" if quoted else body).strip()
            return body
        return ""

    def _提及源(mtype, raw):
        """判断「是否被 @」只看发言人自己打的字：引用卡片只取 <title>，别把被引用的话算进去。"""
        if mtype == "文件/链接/卡片":
            mt = re.search(r"<title>(.*?)</title>", raw, re.S)
            return html.unescape(mt.group(1)) if mt else ""
        return raw

    def on_message(msg, listener):
        try:
            username = msg.get("username") or ""
            if not str(username).endswith("@chatroom"):
                return                                   # 第一期只处理群聊
            mtype = msg.get("type") or ""
            raw = msg.get("content") or ""
            text = _正文(mtype, raw)
            if not text or text.startswith("<"):
                return
            create_time = float(msg.get("create_time") or 0)
            if create_time and create_time < START_TS - skip_older:
                return                                   # 启动之前的旧消息
            sender = msg.get("sender_username") or ""
            key = "%s|%s|%s|%s" % (username, sender, create_time, raw[:60])
            if key in seen:
                return
            seen.add(key)
            if len(seen) > 2000:
                seen.clear()
            sender_name = ""
            try:
                sender_name = db.get_nickname(sender) or ""
            except Exception:  # noqa: BLE001
                pass
            on_event(Event(
                chat_id=username,
                chat_name=display_name(username) or username,
                is_group=True,
                sender_id=sender,
                sender_name=sender_name or sender or "某人",
                raw=_提及源(mtype, raw),
                text=text,
                ts=create_time or time.time(),
                is_self=bool(me and sender == me),
            ))
        except Exception:  # noqa: BLE001  一条消息出错不能让监听线程死掉
            log("处理消息出错：%s" % traceback.format_exc(limit=3))

    listener = Listener(db, interval=0.4)
    listener.add_all(on_message)
    listener.start()
    log("监听已启动（0.4 秒一轮）")

    stop_flag = threading.Event()

    def _watchdog():
        while not stop_flag.wait(30):
            th = getattr(listener, "_thread", None)
            if th is not None and not th.is_alive():
                log("监听线程掉了，重新拉起")
                try:
                    listener.start()
                except Exception:  # noqa: BLE001
                    log("拉不起来：%s" % traceback.format_exc(limit=2))

    threading.Thread(target=_watchdog, name="wx-watchdog", daemon=True).start()

    def stop():
        stop_flag.set()
        try:
            listener.stop()
        except Exception:  # noqa: BLE001
            pass

    def alive():
        th = getattr(listener, "_thread", None)
        return th is None or th.is_alive()

    return SimpleNamespace(send_one=send_one, stop=stop, alive=alive, wxid=me)


class WindowsTransport:
    """ChatTransport 的 Windows 实现。"""

    def __init__(self, log: Callable[[str], None] = print) -> None:
        import wechatauto  # noqa: F401  没装就在构造时报错，别等到 start

        self._log = log
        self._backend = None

    def start(self, on_event: EventHandler) -> None:
        self._backend = build_backend(self._log, on_event)

    def stop(self) -> None:
        if self._backend is not None:
            self._backend.stop()
            self._backend = None

    def send_text(self, chat_name: str, text: str) -> bool:
        if self._backend is None:
            return False
        result = self._backend.send_one({"chat": chat_name, "text": text, "images": []}) or {}
        if not result.get("ok"):
            self._log("发送未成功：%s" % result.get("说"))
        return bool(result.get("ok"))

    def is_connected(self) -> bool:
        return self._backend is not None and bool(self._backend.alive())
'''


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    src = Path(sys.argv[1]).read_text(encoding="utf-8").split("\n")
    first, last = src[START - 1], src[END - 1]
    if START_MARK not in first or END_MARK not in last:
        print(f"旧文件第 {START}/{END} 行对不上（{first.strip()!r} / {last.strip()!r}），"
              "不是预期的版本，停止。")
        return 1
    block = "\n".join(src[START - 1:END])
    out = Path(__file__).resolve().parent.parent / "wechat_groupmate_bot" / "wechat" / "windows_backend.py"
    out.write_text(HEADER + block + "\n" + FOOTER, encoding="utf-8")
    print(f"已生成 {out}（搬运 {END - START + 1} 行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: 运行脚本生成模块**

```bash
python tools/port_windows_backend.py <旧仓库 dsh-wechat-bridge 的本地路径>/bridge/wechat_bridge.py
```

Expected：`已生成 …/windows_backend.py（搬运 1139 行）`。若提示「第 462/1600 行对不上」说明旧文件版本不同，**不要硬改行号**，先对照旧文件重新确定 `START`/`END`。

- [ ] **Step 5: 静态检查——不能有未定义名字**

```bash
python -m pyflakes wechat_groupmate_bot/wechat/windows_backend.py | grep -v "imported but unused\|assigned to but never used"
```

Expected：**无输出**（只剩 unused 类提示，已被过滤）。如果出现 `undefined name 'xxx'`，说明搬来的代码依赖了脚本 HEADER 里没提供的外部名字，把它补进 HEADER（参考旧文件 `main()` 开头的定义），重新生成。

> 已知旧缺陷：旧 `_清空输入框` 用了从没定义的 `k32`，`NameError` 一直被 `except` 吞掉，等于键盘清空兜底从没生效。HEADER 里显式设 `k32 = None` 保持原行为，并留了注释，不要顺手「修好」——它会发全局键盘事件，没在 Windows 上验证前不应启用。

- [ ] **Step 6: 运行测试，确认通过**

Run: `pytest tests/test_windows_reader.py -q`
Expected: `5 passed`

然后跑全部：`pytest -q`，Expected: `83 passed`。

- [ ] **Step 7: 提交**

```bash
git add tools/port_windows_backend.py wechat_groupmate_bot/wechat/windows_backend.py tests/test_windows_reader.py
git commit -m "feat: Windows 收发层（原样搬运旧发送代码 + 新写读库监听）"
```

### Task 15: 冒烟脚本、README 与 Windows 验收

**Files:**
- Create: `tools/smoke_windows.py`
- Modify: `README.md`（换成完整版）

- [ ] **Step 1: 写冒烟脚本**

`tools/smoke_windows.py`：

```python
"""Windows 真机冒烟：连微信、（可选）发一条、（可选）监听一阵子并显示是否判定为被 @。

用法（在已登录微信的 Windows 上）：
  python tools/smoke_windows.py                              # 只连接，打印账号
  python tools/smoke_windows.py --send-to 我的测试群 --text 测试一下   # 往群里发一句
  python tools/smoke_windows.py --listen 60 --aliases 小助手  # 监听 60 秒，让别人在群里 @ 一下
"""
from __future__ import annotations

import argparse
import time

from wechat_groupmate_bot.wechat.mention import is_mentioned
from wechat_groupmate_bot.wechat.windows_backend import WindowsTransport


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--send-to", help="要发消息的群显示名")
    ap.add_argument("--text", default="冒烟测试，请忽略")
    ap.add_argument("--listen", type=int, default=0, help="监听秒数")
    ap.add_argument("--aliases", default="", help="机器人称呼，逗号分隔，用于显示是否被 @")
    args = ap.parse_args()
    aliases = [a.strip() for a in args.aliases.split(",") if a.strip()]

    def on_event(ev) -> None:
        flag = "被@" if is_mentioned(ev, aliases) else "   "
        who = "（自己）" if ev.is_self else ""
        print(f"[{flag}] {ev.chat_name} / {ev.sender_name}{who}: {ev.text}   (raw={ev.raw!r})")

    t = WindowsTransport()
    t.start(on_event)
    print("已连接微信：", t.is_connected())
    if args.send_to:
        print("发送结果：", t.send_text(args.send_to, args.text))
    if args.listen:
        print(f"监听 {args.listen} 秒，去群里发几句话 / @ 一下机器人 …")
        time.sleep(args.listen)
    t.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 2: 写完整 README**

用下面的内容**整个替换** `README.md`：

````markdown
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
````

- [ ] **Step 3: Mac 上的最终检查**

```bash
pytest -q
python -m pyflakes wechat_groupmate_bot tools tests | grep -v "windows_backend.py"
```

Expected：`83 passed`；pyflakes 无输出。

- [ ] **Step 4: 提交**

```bash
git add tools/smoke_windows.py README.md
git commit -m "docs: 完整 README 与 Windows 冒烟脚本"
```

- [ ] **Step 5: Windows 真机验收（**这一步由你在 Windows 上做，Mac 上无法验证**）**

前置：Windows 机器上微信 4.x 已登录；准备一个**测试群**（建议小号）；按 README「接真实微信」装好依赖。逐项勾选：

- [ ] `python tools/smoke_windows.py` 只连接：输出 `已连接微信： True`，没有 `ImportError` / 连不上数据库。
- [ ] `python tools/smoke_windows.py --send-to 你的测试群 --text 冒烟测试`：群里真的出现这句话，输出 `发送结果： True`；再发一次确认**没有重复发两遍**。
- [ ] `python tools/smoke_windows.py --listen 60 --aliases 小助手`：在群里让**另一个账号**发 `@小助手 你好`，终端打印出该条且带 `[被@]`；再发一条不带 `@` 的，显示为未被 @。**把这两条的 `raw=` 内容记下来**——它决定别名匹配够不够用、是否值得接 `atuserlist`。
- [ ] 在 `config.yaml` 设 `dry_run: true`、测试群 `enabled: true`、`aliases` 填机器人在群里的昵称：别人 `@` 之后，日志出现 `[试运行] 本该发给「测试群」：…`，群里**没有**真实回复。
- [ ] 改成 `dry_run: false`（约 5 秒热重载，日志出现「配置已热重载」）：别人 `@` 后群里收到回复；连续 `@` 两次，第二次被节流并收到一次简短提示。
- [ ] 机器人所用账号自己在群里发 `@小助手 …`：**不应**触发回复（`ignored_self`）。
- [ ] 把 DeepSeek key 改错：`@` 之后群里保持安静，日志有「模型调用失败」。
- [ ] 打开 <http://127.0.0.1:8765/>，能看到连接状态、计数与日志。

验收中发现的问题记录下来，作为第二期之前的修复清单。

---

## Self-Review（计划自检）

**1. 设计文档覆盖（第一期范围）**

| 设计文档要求 | 对应任务 |
| --- | --- |
| `ChatTransport` 抽象 + 假实现 | Task 3 |
| 被 @ 才回、主人也必须 @ | Task 4、11（`test_owner_must_also_mention…`） |
| 沿用别名匹配、预留 `atuserlist` | Task 4（含两处偏离说明） |
| 每群记忆 + 摘要 + SQLite | Task 7、11（`test_compress_runs…`） |
| 人设（全局 + 每群覆盖） | Task 5、11（`test_per_group_persona…`） |
| 节流 + 超限提示 | Task 6、11 |
| 失败静默、重试 2 次 | Task 8、9、11 |
| 配置热重载、坏配置保留旧值 | Task 5 |
| 最简状态页 | Task 12 |
| Windows 收发 + UIA 熔断（沿用） | Task 14（原样搬运） |
| `dry_run` 试运行 | Task 5、10 |
| 屏蔽名单、群开关 | Task 5、11 |
| 假 transport / 假 LLM 单测 | Task 3、8、9、11 |
| Windows 冒烟脚本 | Task 15 |

不在第一期（有意留空）：识图、表情包、工具调用（第二期）；日记/定时总结、完整设置页（第三期）；私聊（保留 `is_group` 字段与忽略逻辑）。

**2. 占位符扫描**：无 TBD/TODO；每个代码步骤都给出完整文件内容。Task 14 的 1139 行搬运代码不贴进计划，而是由脚本从旧文件按行号取，并带有首尾行校验。

**3. 类型一致性**：`Event` 字段在 Task 3 定义，Task 4/9/11/14 使用一致；`Config.group_enabled/persona_for/is_blocked`（Task 5）与 Task 11 调用一致；`Throttle.check/record/should_notice` 签名（Task 6）与 Router 调用一致；`MemoryStore.compress_if_needed(chat_id, keep, trigger, summarizer)`（Task 7）与 Router 调用一致；`Outbox/OutItem`（Task 10）与 Router、`app.py` 一致。以上文件已作为一个整体在临时目录跑通。
