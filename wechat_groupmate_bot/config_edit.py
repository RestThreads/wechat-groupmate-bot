"""配置页的读写：把配置给页面看（密钥只给「是否已设」），把页面的修改写回 config.yaml。

写回用 ruamel.yaml 往返解析，保留文件里的注释和排版；先校验、再备份成 .bak、最后原子替换。
"""
from __future__ import annotations

import io
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.scalarstring import DoubleQuotedScalarString
from ruamel.yaml.tokens import CommentToken

from .config import Config, ConfigError
from .core.dsh import find_dsh

# 页面可以改的字段（与 YAML 结构一致）。data_dir / web_host / web_port 改了要重启，只读。
_TOP = {
    "dry_run", "aliases", "require_at", "blocklist", "persona", "owners",
    "context_messages", "summary_trigger", "max_segment_chars", "max_segments", "segment_delay_sec",
    "groups", "llm", "throttle", "dsh",
}
_NESTED = {
    "groups": {"default_enabled", "overrides"},
    "llm": {"api", "tool_mode", "base_url", "api_key", "model", "timeout", "retries", "api_key_set"},
    "throttle": {"min_interval_sec", "max_per_hour", "notice", "notice_cooldown_sec"},
    "dsh": {"enabled", "command", "permission_mode", "timeout_sec", "ack_text", "max_pending", "command_found"},
}
_SECRETS = {("llm", "api_key")}
_MARKERS = {("llm", "api_key_set"), ("dsh", "command_found")}      # 只给页面看，回传时忽略
_OBSOLETE = {"dsh": ("base_url", "token", "poll_sec")}            # 旧版走插件时的配置项，保存时顺手清掉


def editable_view(cfg: Config) -> dict[str, Any]:
    return {
        "dry_run": cfg.dry_run,
        "aliases": list(cfg.aliases),
        "require_at": cfg.require_at,
        "blocklist": list(cfg.blocklist),
        "persona": cfg.persona,
        "owners": list(cfg.owners),
        "context_messages": cfg.context_messages,
        "summary_trigger": cfg.summary_trigger,
        "max_segment_chars": cfg.max_segment_chars,
        "max_segments": cfg.max_segments,
        "segment_delay_sec": cfg.segment_delay_sec,
        "groups": {
            "default_enabled": cfg.groups_default_enabled,
            "overrides": {
                name: {"enabled": rule.enabled, "persona": rule.persona or ""}
                for name, rule in cfg.groups.items()
            },
        },
        "llm": {
            "api": cfg.llm.api,
            "tool_mode": cfg.llm.tool_mode,
            "base_url": cfg.llm.base_url,
            "model": cfg.llm.model,
            "timeout": cfg.llm.timeout,
            "retries": cfg.llm.retries,
            "api_key": "",
            "api_key_set": bool(cfg.llm.api_key),
            "api_key_from_env": not cfg.llm.api_key and bool(os.environ.get("DEEPSEEK_API_KEY")),
        },
        "throttle": {
            "min_interval_sec": cfg.throttle.min_interval_sec,
            "max_per_hour": cfg.throttle.max_per_hour,
            "notice": cfg.throttle.notice,
            "notice_cooldown_sec": cfg.throttle.notice_cooldown_sec,
        },
        "dsh": {
            "enabled": cfg.dsh.enabled,
            "command": cfg.dsh.command,
            "command_found": find_dsh(cfg.dsh.command) or "",
            "permission_mode": cfg.dsh.permission_mode,
            "timeout_sec": cfg.dsh.timeout_sec,
            "ack_text": cfg.dsh.ack_text,
            "max_pending": cfg.dsh.max_pending,
        },
        "readonly": {"data_dir": cfg.data_dir, "web_host": cfg.web_host, "web_port": cfg.web_port},
    }


def _yaml() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    y.width = 4096
    return y


def _like(old: Any, new: Any) -> Any:
    """沿用原来的写法：流式列表（`aliases: ["小助手"]`）不改成多行，原来带引号的字符串继续带引号。"""
    if isinstance(new, list):
        quoted = isinstance(old, list) and any(isinstance(x, DoubleQuotedScalarString) for x in old)
        seq = CommentedSeq(DoubleQuotedScalarString(x) if quoted and isinstance(x, str) else x for x in new)
        if isinstance(old, CommentedSeq) and old.fa.flow_style():
            seq.fa.set_flow_style()
        return seq
    if isinstance(new, str) and isinstance(old, DoubleQuotedScalarString):
        return DoubleQuotedScalarString(new)
    return new


def _set_new(node: CommentedMap, key: str, value: Any) -> None:
    """往已有映射末尾加新键：沿用同级字符串的引号风格；原来末尾的空行挪到新键后面，不和下一段挤在一起。"""
    if isinstance(value, str) and any(isinstance(v, DoubleQuotedScalarString) for v in node.values()):
        value = DoubleQuotedScalarString(value)
    last = list(node)[-1] if len(node) else None
    tok = node.ca.items.get(last, [None] * 4)[2] if last is not None else None
    blank = ""
    if isinstance(tok, CommentToken) and tok.value.endswith("\n\n"):
        body = tok.value.rstrip("\n") + "\n"
        blank, tok.value = tok.value[len(body):], body
    node[key] = value
    if blank:
        node.ca.items[key] = [None, None, CommentToken("\n" + blank, tok.start_mark, None), None]


def _merge_overrides(node: CommentedMap, value: Any) -> None:
    """逐个群就地更新（保留每个群下面的注释），页面上删掉的群才删除。"""
    if not isinstance(value, dict):
        raise ConfigError("groups.overrides 应该是映射")
    old = node.get("overrides")
    if not isinstance(old, CommentedMap):
        old = CommentedMap()
        node["overrides"] = old
    wanted = {str(k): v for k, v in value.items()}
    for name in [k for k in old if str(k) not in wanted]:
        del old[name]
    for name, rule in wanted.items():
        if not isinstance(rule, dict):
            raise ConfigError(f"groups.overrides.{name} 应该是映射")
        r = old.get(name)
        if not isinstance(r, CommentedMap):
            r = CommentedMap()
            old[name] = r
        if rule.get("enabled") is None:
            r.pop("enabled", None)
        else:
            r["enabled"] = bool(rule["enabled"])
        persona = str(rule.get("persona") or "").strip()
        if persona:
            r["persona"] = _like(r.get("persona"), persona)
        else:
            r.pop("persona", None)


def _merge(doc: CommentedMap, patch: dict[str, Any]) -> None:
    for key, value in patch.items():
        if key not in _TOP:
            raise ConfigError(f"不能在页面上修改 {key}")
        if key not in _NESTED:
            if value is None:
                raise ConfigError(f"{key} 不能为空")
            doc[key] = _like(doc.get(key), value)
            continue
        if not isinstance(value, dict):
            raise ConfigError(f"{key} 应该是映射")
        node = doc.get(key)
        if not isinstance(node, dict):
            node = CommentedMap()
            doc[key] = node
        for old in _OBSOLETE.get(key, ()):
            node.pop(old, None)
        for sub, sub_value in value.items():
            if sub not in _NESTED[key] and sub != "api_key_from_env":
                raise ConfigError(f"不能在页面上修改 {key}.{sub}")
            if (key, sub) in _MARKERS or sub == "api_key_from_env":
                continue
            if (key, sub) in _SECRETS and not sub_value:
                continue                              # 留空 = 保持原密钥
            if sub_value is None:
                raise ConfigError(f"{key}.{sub} 不能为空")
            if (key, sub) == ("groups", "overrides"):
                _merge_overrides(node, sub_value)
            elif sub in node or not isinstance(node, CommentedMap):
                node[sub] = _like(node.get(sub), sub_value)
            else:
                _set_new(node, sub, _like(None, sub_value))


def apply_patch(path: str | Path, patch: dict[str, Any]) -> Config:
    """校验通过才写盘；返回写入后的配置。任何问题抛 ConfigError，文件保持原样。"""
    if not isinstance(patch, dict):
        raise ConfigError("提交的内容应该是对象")
    path = Path(path)
    y = _yaml()
    doc = y.load(path.read_text(encoding="utf-8")) or CommentedMap()
    if not isinstance(doc, CommentedMap):
        raise ConfigError("配置文件根节点必须是映射")
    _merge(doc, patch)
    cfg = Config.from_dict(doc)                       # 校验；失败直接抛，不写盘

    buf = io.StringIO()
    y.dump(doc, buf)
    shutil.copy2(path, path.with_name(path.name + ".bak"))
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".config-", suffix=".yaml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(buf.getvalue())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return cfg
