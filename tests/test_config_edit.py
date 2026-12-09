import shutil
from pathlib import Path

import pytest

from wechat_groupmate_bot.config import ConfigError, load_config
from wechat_groupmate_bot.config_edit import apply_patch, editable_view

EXAMPLE = Path(__file__).resolve().parent.parent / "config.example.yaml"


@pytest.fixture
def cfg_path(tmp_path):
    p = tmp_path / "config.yaml"
    shutil.copy(EXAMPLE, p)
    text = p.read_text(encoding="utf-8").replace('api_key: ""', 'api_key: "sk-old"', 1)
    p.write_text(text, encoding="utf-8")
    return p


def test_view_masks_secrets_and_has_yaml_shape(cfg_path):
    v = editable_view(load_config(cfg_path))
    assert v["llm"]["api_key"] == "" and v["llm"]["api_key_set"] is True
    assert v["dsh"]["permission_mode"] == "read-only" and "command_found" in v["dsh"]
    assert v["groups"]["overrides"]["我的测试群"] == {"enabled": True, "persona": ""}
    assert v["readonly"]["web_port"] == 8765
    assert "sk-old" not in str(v)


def test_patch_changes_value_keeps_comments_and_backs_up(cfg_path):
    before = cfg_path.read_text(encoding="utf-8")
    cfg = apply_patch(cfg_path, {"dry_run": False, "throttle": {"max_per_hour": 20}})
    assert cfg.dry_run is False and cfg.throttle.max_per_hour == 20
    after = cfg_path.read_text(encoding="utf-8")
    assert "# 复制成 config.yaml 再改" in after                    # 顶部注释还在
    assert "# 同一个群每小时最多回复几次" in after                    # 行尾注释还在
    assert "max_per_hour: 20" in after and "dry_run: false" in after
    assert (cfg_path.parent / "config.yaml.bak").read_text(encoding="utf-8") == before
    assert load_config(cfg_path).throttle.min_interval_sec == 30    # 没提到的保持不变


def test_empty_secret_keeps_old_and_new_secret_is_saved(cfg_path):
    apply_patch(cfg_path, {"llm": {"api_key": "", "model": "deepseek-chat"}})
    assert load_config(cfg_path).llm.api_key == "sk-old"
    apply_patch(cfg_path, {"llm": {"api_key": None}})
    assert load_config(cfg_path).llm.api_key == "sk-old"
    apply_patch(cfg_path, {"llm": {"api_key": "sk-new"}})
    assert load_config(cfg_path).llm.api_key == "sk-new"


def test_overrides_are_replaced_so_groups_can_be_removed(cfg_path):
    apply_patch(cfg_path, {"groups": {"overrides": {"新群": {"enabled": True, "persona": "段子手"},
                                                    "关掉的群": {"enabled": False, "persona": ""}}}})
    c = load_config(cfg_path)
    assert set(c.groups) == {"新群", "关掉的群"}
    assert c.persona_for("新群", "x") == "段子手" and c.groups["关掉的群"].persona is None


def test_invalid_patch_leaves_file_untouched(cfg_path):
    before = cfg_path.read_text(encoding="utf-8")
    with pytest.raises(ConfigError):
        apply_patch(cfg_path, {"aliases": "不是列表"})
    assert cfg_path.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("patch", [{"web_port": 1}, {"data_dir": "x"}, {"nope": 1}, {"llm": {"nope": 1}}, []])
def test_unknown_or_readonly_keys_rejected(cfg_path, patch):
    with pytest.raises(ConfigError):
        apply_patch(cfg_path, patch)


def test_view_markers_are_ignored_in_patch(cfg_path):
    v = editable_view(load_config(cfg_path))
    v.pop("readonly")
    c = apply_patch(cfg_path, v)                     # 原样回传不应出错，也不改密钥
    assert c.llm.api_key == "sk-old"


def test_group_comments_and_quotes_survive(cfg_path):
    apply_patch(cfg_path, {"aliases": ["小助手", "Bot"],
                           "groups": {"overrides": {"我的测试群": {"enabled": True}, "新群": {"enabled": False}}}})
    text = cfg_path.read_text(encoding="utf-8")
    assert '# persona: "你是这个群的段子手"' in text
    assert 'aliases: ["小助手", "Bot"]' in text


def test_saving_dsh_drops_old_plugin_keys(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text("dsh:\n  enabled: false\n  base_url: \"http://127.0.0.1:3080\"  # 旧\n  token: \"x\"\n  poll_sec: 2\n"
                 "  timeout_sec: 300   # 单个任务最长等待秒数\n", encoding="utf-8")
    cfg = apply_patch(p, {"dsh": {"enabled": True, "permission_mode": "read-only", "command_found": "/x/dsh"}})
    text = p.read_text(encoding="utf-8")
    assert cfg.dsh.enabled and "base_url" not in text and "token" not in text and "poll_sec" not in text
    assert "# 单个任务最长等待秒数" in text and "command_found" not in text


def test_bad_permission_mode_rejected(cfg_path):
    with pytest.raises(ConfigError):
        apply_patch(cfg_path, {"dsh": {"permission_mode": "root"}})


def test_new_keys_follow_quote_style_and_keep_section_blank_line(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text('dsh:\n  enabled: false\n  base_url: "http://x"\n  ack_text: "收到"\n'
                 '  max_pending: 3     # 最多排队\n\ndata_dir: "data"\n', encoding="utf-8")
    apply_patch(p, {"dsh": {"command": "", "permission_mode": "read-only"}})
    assert p.read_text(encoding="utf-8") == (
        'dsh:\n  enabled: false\n  ack_text: "收到"\n  max_pending: 3     # 最多排队\n'
        '  command: ""\n  permission_mode: "read-only"\n\ndata_dir: "data"\n')


def test_llm_api_round_trips(cfg_path):
    assert editable_view(load_config(cfg_path))["llm"]["api"] == "chat"
    apply_patch(cfg_path, {"llm": {"api": "responses"}})
    assert load_config(cfg_path).llm.api == "responses"
