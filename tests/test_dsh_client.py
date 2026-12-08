import os
import sys
import textwrap
import time

import pytest

from wechat_groupmate_bot.core.dsh import (
    DshHeadless, DshTimeout, candidate_paths, find_dsh, run_process,
)


class FakeRunner:
    def __init__(self, *results):
        self.results, self.calls = list(results), []

    def __call__(self, argv, stdin, cwd, env, timeout):
        self.calls.append({"argv": argv, "stdin": stdin, "cwd": cwd, "env": dict(env), "timeout": timeout})
        r = self.results.pop(0)
        if isinstance(r, BaseException):
            raise r
        return r


def make(runner, tmp_path, **kw):
    kw.setdefault("finder", lambda c: "/opt/dsh")
    kw.setdefault("environ", {"PATH": "/bin"})
    return DshHeadless(workdir=tmp_path / "work", runner=runner, log=lambda m: None, **kw)


def test_ask_runs_headless_read_only_with_task_on_stdin(tmp_path):
    r = FakeRunner((0, "福州明天多云，18~25℃\n", ""))
    res = make(r, tmp_path, timeout_sec=120).ask("查福州天气 --rm -rf", "小明", "wxid_a", "测试群")
    assert res.ok and res.text == "福州明天多云，18~25℃"
    call = r.calls[0]
    assert call["argv"] == ["/opt/dsh", "--profile", "headless", "--permission-mode", "read-only",
                            "--approval-policy", "never", "-"]
    assert "查福州天气 --rm -rf" in call["stdin"] and "测试群" in call["stdin"]   # 任务不进命令行
    assert call["cwd"] == str(tmp_path / "work") and (tmp_path / "work").is_dir()
    assert call["timeout"] == 120


def test_permission_mode_passed_and_validated(tmp_path):
    r = FakeRunner((0, "ok", ""))
    make(r, tmp_path, permission_mode="workspace-write").ask("t", "a", "b", "c")
    assert r.calls[0]["argv"][4] == "workspace-write"
    with pytest.raises(ValueError):
        make(r, tmp_path, permission_mode="root")


def test_nonzero_exit_reports_stderr_tail(tmp_path):
    res = make(FakeRunner((1, "", "启动中\n\ndsh: 网络错误 ECONNRESET\n")), tmp_path).ask("t", "a", "b", "c")
    assert not res.ok and "退出码 1" in res.error and "ECONNRESET" in res.error


def test_empty_output_is_failure(tmp_path):
    res = make(FakeRunner((0, "  \n", "")), tmp_path).ask("t", "a", "b", "c")
    assert not res.ok and "没有输出" in res.error


def test_timeout(tmp_path):
    res = make(FakeRunner(DshTimeout()), tmp_path, timeout_sec=30).ask("t", "a", "b", "c")
    assert not res.ok and res.timed_out and "30 秒" in res.error


def test_long_output_truncated(tmp_path):
    res = make(FakeRunner((0, "字" * 9000, "")), tmp_path).ask("t", "a", "b", "c")
    assert res.ok and len(res.text) < 8100 and res.text.endswith("已截断）")


def test_missing_credential_retries_with_bot_key(tmp_path):
    r = FakeRunner((1, "", "dsh: MISSING_CREDENTIAL: no API key"), (0, "结果", ""))
    res = make(r, tmp_path, fallback_api_key="sk-bot").ask("t", "a", "b", "c")
    assert res.ok and res.text == "结果"
    assert "DEEPSEEK_API_KEY" not in r.calls[0]["env"]          # 先用 DSH 自己的凭据
    assert r.calls[1]["env"]["DEEPSEEK_API_KEY"] == "sk-bot"


def test_missing_credential_without_fallback_explains(tmp_path):
    r = FakeRunner((1, "", "dsh: MISSING_CREDENTIAL: no API key"))
    res = make(r, tmp_path).ask("t", "a", "b", "c")
    assert not res.ok and "没有 DeepSeek key" in res.error and len(r.calls) == 1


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


def test_find_dsh_order(tmp_path):
    exe = tmp_path / "dsh.cmd"
    exe.write_text("")
    assert find_dsh(str(exe), which=lambda n: None) == str(exe)                 # 配置的路径优先
    assert find_dsh("", which=lambda n: "/usr/local/bin/dsh") == "/usr/local/bin/dsh"
    assert find_dsh("", which=lambda n: None, candidates=[tmp_path / "nope", exe]) == str(exe)
    assert find_dsh("", which=lambda n: None, candidates=[tmp_path / "nope"]) is None
    assert find_dsh(str(tmp_path / "missing"), which=lambda n: None) is None     # 配置了就不再瞎找


def test_windows_candidates():
    env = {"LOCALAPPDATA": r"C:\Users\me\AppData\Local", "ProgramFiles": r"C:\Program Files"}
    paths = [str(p).replace("\\", "/") for p in candidate_paths(env, "win32")]
    assert any(p.endswith("AppData/Local/Programs/DeepSeek Harness/resources/runtime/cli/bin/dsh.cmd") for p in paths)
    assert any("Program Files/DeepSeek Harness" in p for p in paths)


@pytest.mark.skipif(os.name == "nt", reason="用 POSIX 脚本模拟 dsh")
def test_real_process_stdin_and_tree_kill(tmp_path):
    fake = tmp_path / "dsh"
    fake.write_text(textwrap.dedent(f"""\
        #!{sys.executable}
        import subprocess, sys, time
        task = sys.stdin.read()
        if "sleep" in task:
            subprocess.Popen([{sys.executable!r}, "-c", "import time; open({str(tmp_path / 'child.pid')!r},'w').write(str(__import__('os').getpid())); time.sleep(60)"])
            time.sleep(60)
        print("收到：" + task.splitlines()[1])
        """), encoding="utf-8")
    fake.chmod(0o755)
    client = DshHeadless(command=str(fake), workdir=tmp_path / "w", timeout_sec=3, log=lambda m: None)
    res = client.ask("你好", "a", "b", "c")
    assert res.ok and res.text == "收到：你好"

    t0 = time.monotonic()
    res = client.ask("sleep", "a", "b", "c")
    assert res.timed_out and time.monotonic() - t0 < 15
    pid = int((tmp_path / "child.pid").read_text())
    time.sleep(0.3)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)                                   # 孙子进程也被杀了


def test_run_process_raises_timeout(tmp_path):
    with pytest.raises(DshTimeout):
        run_process([sys.executable, "-c", "import time; time.sleep(30)"], "", str(tmp_path), os.environ, 1)
