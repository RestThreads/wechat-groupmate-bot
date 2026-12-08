"""最简状态页：只读，只监听本机，不暴露任何密钥。完整设置页在第三期。"""
from __future__ import annotations

from typing import Callable

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from ..config import Config
from ..core.grants import GrantStore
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
  add('DSH：' + (r.dsh_enabled ? '已开启' : '未开启') + '　已授权的群：' + (r.dsh_groups.length ? r.dsh_groups.join('、') : '（无）'), r.dsh_groups.length ? 'bad' : '');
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
    grants: GrantStore | None = None,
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
            "dsh_enabled": cfg.dsh.enabled,
            "dsh_groups": [g.chat_name for g in grants.list()] if grants else [],
            **snap,
        }

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return _PAGE

    return app
