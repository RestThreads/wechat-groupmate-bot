"""DSH 客户端：直接调用本机 DSH 自带的 `dsh --profile headless --json`，不需要任何插件。

- 每个群一个独立的 DSH 会话：第一次新建，记下会话 id，之后用 `--session-id` 续用，DSH 记得之前查过什么。
- DSH 的会话和工作目录绑定，所以每个群有自己的工作目录 data/dsh-work/<群>/。
- 任务从标准输入传进去（不拼命令行，不怕注入）；`--json` 每行一个事件：
  第一行 {"type":"session","sessionId":…}，最后一行 {"type":"final","text":…,"reason":{"kind":…}}，
  启动失败时是 {"type":"error","message":…}。全部事件原样存到 data/dsh-logs/<群>/，方便看过程。
- 权限默认 read-only：能联网搜索、看网页、读文件，不能改文件、不能执行有副作用的命令。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

PERMISSION_MODES = ("read-only", "workspace-write", "danger-full-access")
MAX_RESULT_CHARS = 8000
KEEP_EVENT_FILES = 50
PROGRESS_EVERY_SEC = 5.0
_MISSING_CREDENTIAL = "MISSING_CREDENTIAL"
_BIN = Path("resources") / "runtime" / "cli" / "bin"
_QUIET_TYPES = {"session", "status", "final", "error"}


@dataclass(frozen=True)
class DshResult:
    ok: bool
    text: str = ""
    error: str = ""
    timed_out: bool = False
    session_id: str = ""        # 这次用的（或新建的）会话；失败时也可能有
    elapsed_sec: float = 0.0


class DshTimeout(Exception):
    pass


LineHandler = Callable[[str], None]


class Runner(Protocol):
    def __call__(self, argv: list[str], stdin: str, cwd: str, env: Mapping[str, str],
                 timeout: float, on_line: LineHandler | None = None) -> tuple[int, str, str]: ...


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
                timeout: float, on_line: LineHandler | None = None) -> tuple[int, str, str]:
    """跑一个进程；标准输出逐行交给 on_line（边跑边记进度），超时连进程树结束并抛 DshTimeout。"""
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kwargs["start_new_session"] = True
    p = subprocess.Popen(
        argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd=cwd, env=dict(env), text=True, encoding="utf-8", errors="replace", **kwargs,
    )
    out_lines: list[str] = []
    err_chunks: list[str] = []

    def feed() -> None:
        try:
            p.stdin.write(stdin)          # type: ignore[union-attr]
            p.stdin.close()               # type: ignore[union-attr]
        except (OSError, ValueError):
            pass

    def read_out() -> None:
        for line in p.stdout:             # type: ignore[union-attr]
            out_lines.append(line)
            if on_line is not None:
                try:
                    on_line(line)
                except Exception:  # noqa: BLE001  记日志出错不能影响任务
                    pass

    def read_err() -> None:
        err_chunks.append(p.stderr.read())  # type: ignore[union-attr]

    threads = [threading.Thread(target=f, daemon=True) for f in (feed, read_out, read_err)]
    for t in threads:
        t.start()
    try:
        p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(p)
        try:
            p.wait(timeout=5)
        except subprocess.SubprocessError:
            pass
        raise DshTimeout() from None
    for t in threads:
        t.join(timeout=5)
    return p.returncode, "".join(out_lines), "".join(err_chunks)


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


def chat_dir_name(chat_id: str) -> str:
    """群 id（如 123@chatroom）转成安全的目录名。"""
    name = re.sub(r"[^0-9A-Za-z_.-]+", "_", chat_id or "default").strip("._") or "default"
    return name[:80]


def _tail(text: str, limit: int = 300) -> str:
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
    return (" ".join(lines[-3:]) if lines else "")[-limit:]


def _parse(line: str) -> dict[str, Any] | None:
    line = line.strip()
    if not line.startswith("{"):
        return None
    try:
        ev = json.loads(line)
    except ValueError:
        return None
    return ev if isinstance(ev, dict) else None


def describe_event(ev: dict[str, Any]) -> str:
    """把一条事件压成一句话给日志看（事件格式没有完整文档，只挑常见字段）。"""
    parts = [str(ev.get("type") or "?")]
    for k in ("name", "tool", "toolName", "title", "phase"):
        if isinstance(ev.get(k), str) and ev[k]:
            parts.append(ev[k])
            break
    for k in ("url", "query", "path", "command", "text", "message"):
        v = ev.get(k)
        if isinstance(v, str) and v.strip():
            parts.append(" ".join(v.split())[:60])
            break
    return " ".join(parts)[:100]


class _Collector:
    """逐行接 --json 事件：记会话 id / 最终结果，写事件文件，按间隔打进度日志。"""

    def __init__(self, events_file: Path | None, progress: LineHandler, clock: Callable[[], float]) -> None:
        self.session_id = ""
        self.final: dict[str, Any] | None = None
        self.error = ""
        self._file = None
        if events_file is not None:
            events_file.parent.mkdir(parents=True, exist_ok=True)
            self._file = events_file.open("a", encoding="utf-8")
        self._progress = progress
        self._clock = clock
        self._last = 0.0

    def __call__(self, line: str) -> None:
        if self._file is not None:
            self._file.write(line if line.endswith("\n") else line + "\n")
            self._file.flush()
        ev = _parse(line)
        if ev is None:
            return
        t = ev.get("type")
        if isinstance(ev.get("sessionId"), str) and ev["sessionId"]:
            self.session_id = ev["sessionId"]
        if t == "final":
            self.final = ev
        elif t == "error":
            self.error = str(ev.get("message") or ev)
        if t not in _QUIET_TYPES:
            now = self._clock()
            if now - self._last >= PROGRESS_EVERY_SEC:
                self._last = now
                self._progress(describe_event(ev))

    def close(self) -> None:
        if self._file is not None:
            self._file.close()


def _final_error(final: dict[str, Any]) -> str:
    reason = final.get("reason") if isinstance(final.get("reason"), dict) else {}
    if reason.get("kind") != "error":
        return ""
    err = reason.get("error") if isinstance(reason.get("error"), dict) else {}
    return str(err.get("message") or err or "DSH 报错")


def _prune(folder: Path, keep: int) -> None:
    try:
        files = sorted(folder.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
        for f in files[:-keep]:
            f.unlink()
    except OSError:
        pass


class DshHeadless:
    def __init__(
        self,
        command: str = "",
        permission_mode: str = "read-only",
        timeout_sec: float = 300.0,
        workdir: str | Path = "data/dsh-work",
        logs_dir: str | Path | None = "data/dsh-logs",
        fallback_api_key: str = "",
        log: Callable[[str], None] = print,
        runner: Runner = run_process,
        finder: Callable[[str], str | None] = find_dsh,
        environ: Mapping[str, str] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if permission_mode not in PERMISSION_MODES:
            raise ValueError(f"未知的权限等级：{permission_mode}")
        self._command = command
        self._mode = permission_mode
        self._timeout = timeout_sec
        self._workdir = Path(workdir)
        self._logs = Path(logs_dir) if logs_dir is not None else None
        self._fallback_key = fallback_api_key
        self._log = log
        self._run = runner
        self._find = finder
        self._environ = dict(os.environ if environ is None else environ)
        self._clock = clock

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

    def _once(self, exe: str, prompt: str, cwd: Path, session_id: str, env: dict[str, str],
              group_name: str, events_file: Path | None) -> tuple[int, str, _Collector]:
        argv = [exe, "--profile", "headless", "--json"]
        if session_id:
            argv += ["--session-id", session_id]
        argv += ["--permission-mode", self._mode, "--approval-policy", "never", "-"]
        col = _Collector(events_file, lambda s: self._log(f"[{group_name}] DSH 进行中：{s}"), self._clock)
        try:
            code, _out, err = self._run(argv, prompt, str(cwd), env, self._timeout, col)
        finally:
            col.close()
        return code, err, col

    def ask(self, task: str, sender_name: str, sender_id: str, group_name: str,
            chat_id: str = "", session_id: str = "") -> DshResult:
        exe = self._exe()
        if exe is None:
            return DshResult(False, error=self._not_found(), session_id=session_id)
        key = chat_dir_name(chat_id or group_name)
        cwd = self._workdir / key
        cwd.mkdir(parents=True, exist_ok=True)
        events_file = None
        if self._logs is not None:
            events_file = self._logs / key / (time.strftime("%Y%m%d-%H%M%S") + ".jsonl")
        prompt = (
            f"微信群「{group_name}」里的「{sender_name}」请你帮忙：\n{task}\n\n"
            "完成后直接给出结果，尽量简洁，用纯文本，不要用 Markdown。"
        )
        env = dict(self._environ)
        started = self._clock()
        try:
            code, err, col = self._once(exe, prompt, cwd, session_id, env, group_name, events_file)
            if (code != 0 and _MISSING_CREDENTIAL in (col.error + err)
                    and self._fallback_key and not env.get("DEEPSEEK_API_KEY")):
                self._log("DSH 里没有保存 DeepSeek key，改用机器人配置的 key 重试")
                env["DEEPSEEK_API_KEY"] = self._fallback_key
                code, err, col = self._once(exe, prompt, cwd, session_id, env, group_name, events_file)
            if (code != 0 and session_id and not col.session_id
                    and _MISSING_CREDENTIAL not in (col.error + err)):
                # 带着会话 id 却连会话都没开起来：会话不存在、被删、目录对不上或被锁，换新会话
                self._log(f"[{group_name}] 原 DSH 会话续不上（{(col.error or _tail(err))[:80]}），新建一个")
                session_id = ""
                code, err, col = self._once(exe, prompt, cwd, "", env, group_name, events_file)
        except DshTimeout:
            return DshResult(False, error=f"等了 {int(self._timeout)} 秒没有结果，已结束 DSH 进程",
                             timed_out=True, session_id=session_id,
                             elapsed_sec=self._clock() - started)
        except OSError as e:
            return DshResult(False, error=f"运行 dsh 失败：{e}", session_id=session_id)
        finally:
            if events_file is not None:
                _prune(events_file.parent, KEEP_EVENT_FILES)
        elapsed = self._clock() - started
        sid = col.session_id or session_id
        problem = col.error or (_final_error(col.final) if col.final else "")
        if _MISSING_CREDENTIAL in (problem + err):
            return DshResult(False, error="DSH 没有 DeepSeek key：在 DSH 的模型设置里填，或给机器人配置 llm.api_key",
                             session_id=sid, elapsed_sec=elapsed)
        text = str((col.final or {}).get("text") or "").strip()
        if problem or code != 0:
            return DshResult(False, error=problem or f"dsh 退出码 {code}：{_tail(err)}",
                             session_id=sid, elapsed_sec=elapsed)
        if not text:
            return DshResult(False, error=f"DSH 没有输出结果：{_tail(err)}", session_id=sid, elapsed_sec=elapsed)
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + "\n（结果太长，已截断）"
        return DshResult(True, text=text, session_id=sid, elapsed_sec=elapsed)
