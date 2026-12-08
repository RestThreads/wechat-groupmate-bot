"""DSH 客户端：直接调用本机 DSH 自带的 `dsh --profile headless`，不需要任何插件。

每个任务起一个进程：任务从标准输入传进去（不拼命令行，不怕注入），标准输出就是结果，
失败原因在标准错误里。一个任务一个进程，结果天然对得上号。

权限默认 read-only：能联网搜索、抓网页、读文件，不能改文件、不能执行有副作用的命令。
工作目录是 data/dsh-work 这个空目录，读不到你别的项目。
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Protocol

PERMISSION_MODES = ("read-only", "workspace-write", "danger-full-access")
MAX_RESULT_CHARS = 8000
_MISSING_CREDENTIAL = "MISSING_CREDENTIAL"
_BIN = Path("resources") / "runtime" / "cli" / "bin"


@dataclass(frozen=True)
class DshResult:
    ok: bool
    text: str = ""
    error: str = ""
    timed_out: bool = False


class DshTimeout(Exception):
    pass


class Runner(Protocol):
    def __call__(self, argv: list[str], stdin: str, cwd: str, env: Mapping[str, str],
                 timeout: float) -> tuple[int, str, str]: ...


def _kill_tree(p: subprocess.Popen) -> None:
    """dsh 是脚本包装，真正干活的是它的子进程；超时要连子孙一起杀。"""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)],
                           capture_output=True, timeout=15)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        p.kill()
    except OSError:
        pass


def run_process(argv: list[str], stdin: str, cwd: str, env: Mapping[str, str],
                timeout: float) -> tuple[int, str, str]:
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kwargs["start_new_session"] = True
    p = subprocess.Popen(
        argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd=cwd, env=dict(env), text=True, encoding="utf-8", errors="replace", **kwargs,
    )
    try:
        out, err = p.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(p)
        try:
            p.communicate(timeout=5)
        except (subprocess.SubprocessError, ValueError):
            pass
        raise DshTimeout() from None
    return p.returncode, out or "", err or ""


def candidate_paths(environ: Mapping[str, str] = os.environ, platform: str = sys.platform) -> list[Path]:
    """PATH 里找不到时去这些常见安装位置找。"""
    if platform == "darwin":
        app = Path("/Applications/DeepSeek Harness.app/Contents")
        return [app / "Resources" / "runtime" / "cli" / "bin" / "dsh"]
    if platform.startswith("win"):
        roots = []
        if environ.get("LOCALAPPDATA"):
            roots.append(Path(environ["LOCALAPPDATA"]) / "Programs" / "DeepSeek Harness")
        for var in ("ProgramFiles", "ProgramFiles(x86)"):
            if environ.get(var):
                roots.append(Path(environ[var]) / "DeepSeek Harness")
        return [r / _BIN / name for r in roots for name in ("dsh.cmd", "dsh.exe", "dsh")]
    return []


def find_dsh(configured: str = "", which: Callable[[str], str | None] = shutil.which,
             candidates: list[Path] | None = None) -> str | None:
    """配置里填了就只用配置的；否则 PATH → 常见安装位置。找不到返回 None。"""
    configured = configured.strip().strip('"')
    if configured:
        if Path(configured).is_file():
            return configured
        return which(configured)
    found = which("dsh")
    if found:
        return found
    for c in candidate_paths() if candidates is None else candidates:
        if c.is_file():
            return str(c)
    return None


def _tail(text: str, limit: int = 300) -> str:
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
    return (" ".join(lines[-3:]) if lines else "")[-limit:]


class DshHeadless:
    def __init__(
        self,
        command: str = "",
        permission_mode: str = "read-only",
        timeout_sec: float = 300.0,
        workdir: str | Path = "data/dsh-work",
        fallback_api_key: str = "",
        log: Callable[[str], None] = print,
        runner: Runner = run_process,
        finder: Callable[[str], str | None] = find_dsh,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        if permission_mode not in PERMISSION_MODES:
            raise ValueError(f"未知的权限等级：{permission_mode}")
        self._command = command
        self._mode = permission_mode
        self._timeout = timeout_sec
        self._workdir = Path(workdir)
        self._fallback_key = fallback_api_key
        self._log = log
        self._run = runner
        self._find = finder
        self._environ = dict(os.environ if environ is None else environ)

    def _exe(self) -> str | None:
        return self._find(self._command)

    def _not_found(self) -> str:
        if self._command.strip():
            return f"找不到配置的 dsh 命令：{self._command}"
        return "找不到 dsh 命令：在 DSH 里打开「安装命令行」，或在设置页填 dsh 的完整路径"

    def ping(self) -> tuple[bool, str]:
        exe = self._exe()
        if exe is None:
            return False, self._not_found()
        self._workdir.mkdir(parents=True, exist_ok=True)
        try:
            code, out, err = self._run([exe, "--version"], "", str(self._workdir), self._environ, 60)
        except DshTimeout:
            return False, "dsh --version 一分钟没反应"
        except OSError as e:
            return False, f"运行 dsh 失败：{e}"
        if code != 0:
            return False, f"dsh 运行出错：{_tail(err or out)}"
        return True, f"DSH 可用（版本 {out.strip() or '未知'}，权限 {self._mode}）"

    def ask(self, task: str, sender_name: str, sender_id: str, group_name: str) -> DshResult:
        exe = self._exe()
        if exe is None:
            return DshResult(False, error=self._not_found())
        self._workdir.mkdir(parents=True, exist_ok=True)
        argv = [exe, "--profile", "headless", "--permission-mode", self._mode, "--approval-policy", "never", "-"]
        prompt = (
            f"微信群「{group_name}」里的「{sender_name}」请你帮忙：\n{task}\n\n"
            "完成后直接给出结果，尽量简洁，用纯文本，不要用 Markdown。"
        )
        env = dict(self._environ)
        try:
            code, out, err = self._run(argv, prompt, str(self._workdir), env, self._timeout)
            if code != 0 and _MISSING_CREDENTIAL in err and self._fallback_key and not env.get("DEEPSEEK_API_KEY"):
                self._log("DSH 里没有保存 DeepSeek key，改用机器人配置的 key 重试")
                env["DEEPSEEK_API_KEY"] = self._fallback_key
                code, out, err = self._run(argv, prompt, str(self._workdir), env, self._timeout)
        except DshTimeout:
            return DshResult(False, error=f"等了 {int(self._timeout)} 秒没有结果，已结束 DSH 进程", timed_out=True)
        except OSError as e:
            return DshResult(False, error=f"运行 dsh 失败：{e}")
        if code != 0:
            if _MISSING_CREDENTIAL in err:
                return DshResult(False, error="DSH 没有 DeepSeek key：在 DSH 的模型设置里填，或给机器人配置 llm.api_key")
            return DshResult(False, error=f"dsh 退出码 {code}：{_tail(err or out)}")
        text = out.strip()
        if not text:
            return DshResult(False, error=f"DSH 没有输出结果：{_tail(err)}")
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + "\n（结果太长，已截断）"
        return DshResult(True, text=text)
