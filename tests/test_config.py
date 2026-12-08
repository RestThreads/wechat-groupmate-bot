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


# ---- owners / dsh ----

def test_dsh_defaults_are_off():
    c = Config.from_dict({})
    assert c.owners == []
    assert c.dsh.enabled is False
    assert c.dsh.command == "" and c.dsh.permission_mode == "read-only"
    assert c.dsh.timeout_sec == 300 and c.dsh.max_pending == 3
    assert c.dsh.ack_text


def test_dsh_section_parsed():
    c = Config.from_dict({
        "owners": ["wxid_boss"],
        "dsh": {"enabled": True, "command": " D:/DSH/dsh.cmd ", "permission_mode": "workspace-write",
                "timeout_sec": 60, "ack_text": "", "max_pending": 1},
    })
    assert c.dsh.enabled is True
    assert c.dsh.command == "D:/DSH/dsh.cmd" and c.dsh.permission_mode == "workspace-write"
    assert c.dsh.timeout_sec == 60 and c.dsh.ack_text == "" and c.dsh.max_pending == 1


def test_dsh_old_plugin_keys_ignored_and_bad_mode_rejected():
    c = Config.from_dict({"dsh": {"base_url": "http://127.0.0.1:3080", "token": "t", "poll_sec": 2}})
    assert c.dsh.permission_mode == "read-only"          # 旧插件的配置项留在文件里也不报错
    with pytest.raises(ConfigError):
        Config.from_dict({"dsh": {"permission_mode": "root"}})


def test_is_owner_only_matches_wxid():
    c = Config.from_dict({"owners": ["wxid_boss"]})
    assert c.is_owner("wxid_boss")
    assert not c.is_owner("")
    assert not c.is_owner("老板")           # 昵称谁都能改，不认


@pytest.mark.parametrize("bad", [{"owners": "wxid_boss"}, {"dsh": "on"}, {"dsh": {"timeout_sec": "x"}}])
def test_invalid_owner_or_dsh_config(bad):
    with pytest.raises(ConfigError):
        Config.from_dict(bad)
