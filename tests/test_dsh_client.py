import json
import os
import sys
import textwrap
import time

import pytest

from wechat_groupmate_bot.core.dsh import (
    DshHeadless, DshTimeout, candidate_paths, chat_dir_name, describe_event, find_dsh, run_process,
)

SID = "session-11111111-2222-3333-4444-555555555555"


def ev(**kw):
    return json.dumps(kw, ensure_ascii=False) + "\n"


def ok_run(text="结果", sid=SID, extra=()):
    lines = [ev(type="session", sessionId=sid, cwd="/w"), ev(type="status", phase="turn_start", turn=1),
             *extra, ev(type="final", sessionId=sid, reason={"kind": "completed"}, text=text)]
    return 0, "".join(lines), ""


def err_run(message, code=1, session=False, sid=SID):
    lines = []
    if session:
        lines.append(ev(type="session", sessionId=sid))
        lines.append(ev(type="final", sessionId=sid, text="",
                        reason={"kind": "error", "error": {"message": message}}))
    else:
        lines.append(ev(type="error", message=message))
    return code, "".join(lines), "dsh: " + message


class FakeRunner:
    def __init__(self, *results):
        self.results, self.calls = list(results), []

    def __call__(self, argv, stdin, cwd, env, timeout, on_line=None):
        self.calls.append({"argv": argv, "stdin": stdin, "cwd": cwd, "env": dict(env), "timeout": timeout})
        r = self.results.pop(0)
        if isinstance(r, BaseException):
            raise r
        code, out, err = r
        for line in out.splitlines(keepends=True):
            if on_line:
                on_line(line)
        return code, out, err


def make(runner, tmp_path, logs=None, **kw):
    kw.setdefault("finder", lambda c: "/opt/dsh")
    kw.setdefault("environ", {"PATH": "/bin"})
    return DshHeadless(workdir=tmp_path / "work", logs_dir=tmp_path / "logs", runner=runner,
                       log=(logs.append if logs is not None else (lambda m: None)), **kw)


def test_new_session_runs_json_in_group_dir_and_returns_id(tmp_path):
    r = FakeRunner(ok_run("福州明天多云"))
    res = make(r, tmp_path, timeout_sec=120).ask("查福州天气 --rm -rf", "小明", "wxid_a", "测试群",
                                                 chat_id="123@chatroom")
    assert res.ok and res.text == "福州明天多云" and res.session_id == SID
    call = r.calls[0]
    assert call["argv"] == ["/opt/dsh", "--profile", "headless", "--json", "--permission-mode", "read-only",
                            "--approval-policy", "never", "-"]
    assert "查福州天气 --rm -rf" in call["stdin"]                        # 任务不进命令行
    assert call["cwd"] == str(tmp_path / "work" / "123_chatroom")      # 每个群一个目录
    assert call["timeout"] == 120


def test_resume_passes_session_id(tmp_path):
    r = FakeRunner(ok_run())
    res = make(r, tmp_path).ask("t", "a", "b", "g", chat_id="1@chatroom", session_id=SID)
    assert res.ok and res.session_id == SID
    argv = r.calls[0]["argv"]
    assert argv[argv.index("--session-id") + 1] == SID


@pytest.mark.parametrize("msg", [
    f'session "{SID}" does not exist; omit --session-id to start a new Session',
    f'session "{SID}" was recorded in "/a", not "/b"',
])
def test_unresumable_session_falls_back_to_new(tmp_path, msg):
    new = "session-99999999-0000-0000-0000-000000000000"
    r, logs = FakeRunner(err_run(msg), ok_run("ok", sid=new)), []
    res = make(r, tmp_path, logs).ask("t", "a", "b", "g", chat_id="1@chatroom", session_id=SID)
    assert res.ok and res.session_id == new
    assert "--session-id" in r.calls[0]["argv"] and "--session-id" not in r.calls[1]["argv"]
    assert any("续不上" in l for l in logs)


def test_error_inside_session_does_not_drop_session(tmp_path):
    r = FakeRunner(err_run("Authentication Fails", session=True))
    res = make(r, tmp_path).ask("t", "a", "b", "g", session_id=SID)
    assert not res.ok and "Authentication" in res.error and res.session_id == SID
    assert len(r.calls) == 1                                    # 会话本身没问题，不重开


def test_missing_credential_retries_with_bot_key_keeping_session(tmp_path):
    r = FakeRunner(err_run("MISSING_CREDENTIAL: no API key"), ok_run())
    res = make(r, tmp_path, fallback_api_key="sk-bot").ask("t", "a", "b", "g", session_id=SID)
    assert res.ok
    assert "DEEPSEEK_API_KEY" not in r.calls[0]["env"]
    assert r.calls[1]["env"]["DEEPSEEK_API_KEY"] == "sk-bot"
    assert "--session-id" in r.calls[1]["argv"]                 # 缺 key 不等于会话坏了


def test_missing_credential_without_fallback_explains(tmp_path):
    r = FakeRunner(err_run("MISSING_CREDENTIAL: no API key"))
    res = make(r, tmp_path).ask("t", "a", "b", "g", session_id=SID)
    assert not res.ok and "没有 DeepSeek key" in res.error and len(r.calls) == 1


def test_empty_final_text_is_failure(tmp_path):
    res = make(FakeRunner(ok_run("  ")), tmp_path).ask("t", "a", "b", "g")
    assert not res.ok and "没有输出" in res.error and res.session_id == SID


def test_timeout(tmp_path):
    res = make(FakeRunner(DshTimeout()), tmp_path, timeout_sec=30).ask("t", "a", "b", "g", session_id=SID)
    assert not res.ok and res.timed_out and "30 秒" in res.error and res.session_id == SID


def test_long_output_truncated(tmp_path):
    res = make(FakeRunner(ok_run("字" * 9000)), tmp_path).ask("t", "a", "b", "g")
    assert res.ok and len(res.text) < 8100 and res.text.endswith("已截断）")


def test_events_saved_and_progress_logged(tmp_path):
    tool = ev(type="tool_call", name="ego_navigate", url="https://aramkit.cn/zh-CN/rating")
    logs = []
    make(FakeRunner(ok_run(extra=[tool])), tmp_path, logs).ask("t", "a", "b", "测试群", chat_id="1@chatroom")
    files = list((tmp_path / "logs" / "1_chatroom").glob("*.jsonl"))
    assert len(files) == 1 and "ego_navigate" in files[0].read_text(encoding="utf-8")
    assert any("DSH 进行中" in l and "ego_navigate" in l and "aramkit" in l for l in logs), logs


def test_old_event_files_pruned(tmp_path, monkeypatch):
    import wechat_groupmate_bot.core.dsh as D
    monkeypatch.setattr(D, "KEEP_EVENT_FILES", 2)
    folder = tmp_path / "logs" / "g"
    folder.mkdir(parents=True)
    for i in range(4):
        f = folder / f"old{i}.jsonl"
        f.write_text("{}")
        os.utime(f, (i, i))
    make(FakeRunner(ok_run()), tmp_path).ask("t", "a", "b", "g", chat_id="g")
    assert len(list(folder.glob("*.jsonl"))) == 2


def test_not_found(tmp_path):
    res = make(FakeRunner(), tmp_path, finder=lambda c: None).ask("t", "a", "b", "c")
    assert not res.ok and "找不到 dsh" in res.error
    ok, msg = make(FakeRunner(), tmp_path, finder=lambda c: None, command="D:/x/dsh.cmd").ping()
    assert not ok and "D:/x/dsh.cmd" in msg


def test_ping_uses_version(tmp_path):
    r = FakeRunner((0, "0.2.2\n", ""))
    ok, msg = make(r, tmp_path).ping()
    assert ok and "0.2.2" in msg and "read-only" in msg
    assert r.calls[0]["argv"] == ["/opt/dsh", "--version"]
    ok, msg = make(FakeRunner(OSError("权限不够")), tmp_path).ping()
    assert not ok and "权限不够" in msg


def test_permission_mode_validated(tmp_path):
    with pytest.raises(ValueError):
        make(FakeRunner(), tmp_path, permission_mode="root")


def test_chat_dir_name_is_safe():
    assert chat_dir_name("123@chatroom") == "123_chatroom"
    assert chat_dir_name("../../etc") == "etc"
    assert chat_dir_name("") == "default"


def test_describe_event():
    assert describe_event({"type": "tool_call", "name": "web_search", "query": "福州 天气"}) == "tool_call web_search 福州 天气"


def test_find_dsh_order(tmp_path):
    exe = tmp_path / "dsh.cmd"
    exe.write_text("")
    assert find_dsh(str(exe), which=lambda n: None) == str(exe)
    assert find_dsh("", which=lambda n: "/usr/local/bin/dsh") == "/usr/local/bin/dsh"
    assert find_dsh("", which=lambda n: None, candidates=[tmp_path / "nope", exe]) == str(exe)
    assert find_dsh("", which=lambda n: None, candidates=[tmp_path / "nope"]) is None
    assert find_dsh(str(tmp_path / "missing"), which=lambda n: None) is None


def test_windows_candidates():
    env = {"LOCALAPPDATA": r"C:\Users\me\AppData\Local", "ProgramFiles": r"C:\Program Files"}
    paths = [str(p).replace("\\", "/") for p in candidate_paths(env, "win32")]
    assert any(p.endswith("AppData/Local/Programs/DeepSeek Harness/resources/runtime/cli/bin/dsh.cmd") for p in paths)


@pytest.mark.skipif(os.name == "nt", reason="用 POSIX 脚本模拟 dsh")
def test_real_process_streams_events_and_kills_tree(tmp_path):
    fake = tmp_path / "dsh"
    fake.write_text(textwrap.dedent(f"""\
        #!{sys.executable}
        import json, subprocess, sys, time
        task = sys.stdin.read()
        sid = sys.argv[sys.argv.index("--session-id") + 1] if "--session-id" in sys.argv else "session-new"
        print(json.dumps({{"type": "session", "sessionId": sid}}), flush=True)
        if "sleep" in task:
            subprocess.Popen([{sys.executable!r}, "-c", "import os,time; open({str(tmp_path / 'child.pid')!r},'w').write(str(os.getpid())); time.sleep(60)"])
            time.sleep(60)
        print(json.dumps({{"type": "final", "sessionId": sid, "reason": {{"kind": "completed"}},
                          "text": "收到：" + task.splitlines()[1]}}, ensure_ascii=False), flush=True)
        """), encoding="utf-8")
    fake.chmod(0o755)
    client = DshHeadless(command=str(fake), workdir=tmp_path / "w", logs_dir=tmp_path / "l",
                         timeout_sec=3, log=lambda m: None)
    res = client.ask("你好", "a", "b", "g", chat_id="1@chatroom")
    assert res.ok and res.text == "收到：你好" and res.session_id == "session-new"
    res = client.ask("再来", "a", "b", "g", chat_id="1@chatroom", session_id="session-old")
    assert res.ok and res.session_id == "session-old"

    t0 = time.monotonic()
    res = client.ask("sleep", "a", "b", "g", chat_id="1@chatroom")
    assert res.timed_out and time.monotonic() - t0 < 15
    pid = int((tmp_path / "child.pid").read_text())
    time.sleep(0.3)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_run_process_raises_timeout(tmp_path):
    with pytest.raises(DshTimeout):
        run_process([sys.executable, "-c", "import time; time.sleep(30)"], "", str(tmp_path), os.environ, 1)
