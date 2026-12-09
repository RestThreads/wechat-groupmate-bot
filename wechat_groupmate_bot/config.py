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


_PERMISSION_MODES = ("read-only", "workspace-write", "danger-full-access")
_LLM_APIS = ("chat", "responses")
_TOOL_MODES = ("native", "text")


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
    api: str = "chat"                    # chat = /chat/completions；responses = /responses
    tool_mode: str = "native"            # 调 DSH 的方式：native = 函数调用；text = 文字暗号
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
class DshConfig:
    """借用本机 DSH（直接调用 `dsh --profile headless`，不需要插件）。只有主人授权过的群能用。"""

    enabled: bool = False
    command: str = ""                    # dsh 的路径；留空 = 自动找
    permission_mode: str = "read-only"   # read-only / workspace-write / danger-full-access
    timeout_sec: float = 300.0
    ack_text: str = "收到，我查一下，稍等～"
    max_pending: int = 3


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
    owners: list[str] = field(default_factory=list)
    dsh: DshConfig = field(default_factory=DshConfig)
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

    def is_owner(self, sender_id: str) -> bool:
        """只认 wxid：群昵称任何人都能改成一样的，不能用来判断主人。"""
        return bool(sender_id) and sender_id in self.owners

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
        api = str(llm_d.get("api") or base.api).strip().lower()
        if api not in _LLM_APIS:
            raise ConfigError(f"llm.api 只能是 {' / '.join(_LLM_APIS)}")
        tool_mode = str(llm_d.get("tool_mode") or base.tool_mode).strip().lower()
        if tool_mode not in _TOOL_MODES:
            raise ConfigError(f"llm.tool_mode 只能是 {' / '.join(_TOOL_MODES)}")
        llm = LLMConfig(
            api=api,
            tool_mode=tool_mode,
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
        dsh_d = _section(d, "dsh")
        db = DshConfig()
        mode = str(dsh_d.get("permission_mode") or db.permission_mode).strip()
        if mode not in _PERMISSION_MODES:
            raise ConfigError(f"dsh.permission_mode 只能是 {' / '.join(_PERMISSION_MODES)}")
        dsh = DshConfig(
            enabled=bool(dsh_d.get("enabled", False)),
            command=str(dsh_d.get("command") or "").strip(),
            permission_mode=mode,
            timeout_sec=max(5.0, _as_float(dsh_d.get("timeout_sec"), "dsh.timeout_sec", db.timeout_sec)),
            ack_text=str(dsh_d["ack_text"]) if "ack_text" in dsh_d and dsh_d["ack_text"] is not None else db.ack_text,
            max_pending=max(1, _as_int(dsh_d.get("max_pending"), "dsh.max_pending", db.max_pending)),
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
            owners=_as_str_list(d.get("owners"), "owners"),
            dsh=dsh,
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

    def reload_if_changed(self, force: bool = False) -> bool:
        """文件改过就重载；force=True 不看修改时间直接重载（配置页保存后用）。"""
        try:
            mtime = self._path.stat().st_mtime_ns
        except OSError as e:
            self._log(f"配置文件读不到，继续用旧配置：{e}")
            return False
        if mtime == self._mtime and not force:
            return False
        self._mtime = mtime
        try:
            self._config = load_config(self._path)
        except (ConfigError, OSError) as e:
            self._log(f"配置有误，继续用旧配置：{e}")
            return False
        self._log("配置已热重载")
        return True
