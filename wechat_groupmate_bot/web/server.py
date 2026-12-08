"""设置页后端：只监听本机；所有 /api/* 要带访问令牌（X-Token），并校验 Host 头防 DNS 重绑定。

密钥（模型 key、DSH token）只告诉页面「是否已设」，从不回传原文。
"""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets
from importlib import resources
from pathlib import Path
from typing import Any, Callable

from fastapi import Body, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

from ..config import Config, ConfigError
from ..config_edit import apply_patch, editable_view
from ..core.dsh import chat_dir_name, describe_event
from ..core.grants import GrantStore
from ..core.outbox import Outbox
from ..runtime import RuntimeState
from ..wechat.transport import ChatTransport

TOKEN_FILE = "web_token"
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_RUN_NAME = re.compile(r"[0-9A-Za-z_.-]{1,80}\.jsonl")


def load_or_create_token(data_dir: str | Path) -> str:
    """访问令牌存在 data/web_token；删掉文件重启就会换一个。"""
    path = Path(data_dir) / TOKEN_FILE
    try:
        token = path.read_text(encoding="utf-8").strip()
        if token:
            return token
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(24)
    path.write_text(token, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return token


def _hostname(host_header: str) -> str:
    h = host_header.strip().lower()
    if h.startswith("["):                       # [::1]:8765
        return h[1:h.find("]")] if "]" in h else h
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def _page() -> str:
    return resources.files(__package__).joinpath("page.html").read_text(encoding="utf-8")


def create_app(
    state: RuntimeState,
    get_cfg: Callable[[], Config],
    transport: ChatTransport,
    outbox: Outbox,
    grants: GrantStore | None = None,
    *,
    token: str,
    config_path: str | Path | None = None,
    reload_cfg: Callable[[], Any] | None = None,
    test_llm: Callable[[], tuple[bool, str]] | None = None,
    test_dsh: Callable[[], tuple[bool, str]] | None = None,
    dsh_logs_dir: str | Path | None = None,
) -> FastAPI:
    if not token:
        raise ValueError("设置页必须有访问令牌")
    app = FastAPI(title="wechat-groupmate-bot", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        allowed = set(_LOCAL_HOSTS)
        web_host = get_cfg().web_host.strip().lower()
        if web_host and web_host not in ("0.0.0.0", "::"):
            allowed.add(web_host)
        if _hostname(request.headers.get("host", "")) not in allowed:
            return JSONResponse({"error": "Host 不被允许"}, status_code=403)
        if request.url.path.startswith("/api/"):
            given = request.headers.get("x-token", "")
            if not hmac.compare_digest(given.encode(), token.encode()):
                return JSONResponse({"error": "访问令牌不对：请用启动日志里带 #token= 的链接打开"},
                                    status_code=401)
        resp = await call_next(request)
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/api/state")
    def api_state() -> dict:
        cfg = get_cfg()
        return {
            "connected": transport.is_connected(),
            "dry_run": cfg.dry_run,
            "queue": outbox.pending(),
            "sent": outbox.sent_count,
            "groups": sorted(n for n, r in cfg.groups.items() if r.enabled),
            "default_enabled": cfg.groups_default_enabled,
            "dsh_enabled": cfg.dsh.enabled,
            "dsh_grants": [
                {"chat_id": g.chat_id, "chat_name": g.chat_name, "granted_by": g.granted_by,
                 "granted_at": g.granted_at, "session_id": grants.get_session(g.chat_id)}
                for g in (grants.list() if grants else [])
            ],
            **state.snapshot(),
        }

    @app.get("/api/config")
    def api_config() -> dict:
        return {**editable_view(get_cfg()), "editable": config_path is not None}

    @app.post("/api/config")
    def api_save(patch: Any = Body(...)) -> JSONResponse:
        if config_path is None:
            return JSONResponse({"error": "当前运行方式不支持在页面上保存配置"}, status_code=400)
        try:
            apply_patch(config_path, patch)
        except ConfigError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        if reload_cfg is not None:
            reload_cfg()
        state.log("配置已在设置页保存")
        return JSONResponse({"ok": True, "config": {**editable_view(get_cfg()), "editable": True}})

    @app.post("/api/dsh/revoke")
    def api_revoke(body: dict = Body(...)) -> JSONResponse:
        chat_id = str(body.get("chat_id") or "")
        if grants is None or not chat_id:
            return JSONResponse({"error": "缺少 chat_id"}, status_code=400)
        removed = grants.revoke(chat_id)
        state.log(f"设置页收回了 DSH 授权：{chat_id}（之前{'有' if removed else '没有'}授权）")
        return JSONResponse({"ok": True, "removed": removed})

    @app.post("/api/dsh/reset")
    def api_reset(body: dict = Body(...)) -> JSONResponse:
        chat_id = str(body.get("chat_id") or "")
        if grants is None or not chat_id:
            return JSONResponse({"error": "缺少 chat_id"}, status_code=400)
        removed = grants.reset_session(chat_id)
        state.log(f"设置页重置了 DSH 会话：{chat_id}")
        return JSONResponse({"ok": True, "removed": removed})

    def _runs_folder(chat_id: str) -> Path | None:
        if dsh_logs_dir is None or not chat_id:
            return None
        return Path(dsh_logs_dir) / chat_dir_name(chat_id)

    @app.get("/api/dsh/runs")
    def api_runs(chat_id: str = "") -> JSONResponse:
        folder = _runs_folder(chat_id)
        if folder is None:
            return JSONResponse({"runs": []})
        files = sorted(folder.glob("*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True)[:20]
        return JSONResponse({"runs": [{"name": f.name, "size": f.stat().st_size, "mtime": f.stat().st_mtime}
                                      for f in files]})

    @app.get("/api/dsh/run")
    def api_run(chat_id: str = "", name: str = "") -> JSONResponse:
        folder = _runs_folder(chat_id)
        if folder is None or not _RUN_NAME.fullmatch(name):
            return JSONResponse({"error": "参数不对"}, status_code=400)
        path = folder / name
        if not path.is_file():
            return JSONResponse({"error": "找不到这次记录"}, status_code=404)
        steps, final = [], ""
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[-2000:]:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict) or ev.get("type") == "status":
                continue
            if ev.get("type") == "final":
                final = str(ev.get("text") or "")
            steps.append(describe_event(ev))
        return JSONResponse({"steps": steps[-300:], "final": final})

    def _run_test(fn: Callable[[], tuple[bool, str]] | None, what: str) -> dict:
        if fn is None:
            return {"ok": False, "message": f"当前运行方式不支持测试{what}"}
        try:
            ok, msg = fn()
        except Exception as e:  # noqa: BLE001  测试按钮把任何错误都原样告诉用户
            ok, msg = False, f"{e!r}"
        return {"ok": ok, "message": msg}

    @app.post("/api/test/llm")
    def api_test_llm() -> dict:
        return _run_test(test_llm, "模型")

    @app.post("/api/test/dsh")
    def api_test_dsh() -> dict:
        return _run_test(test_dsh, " DSH")

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return _page()

    return app
