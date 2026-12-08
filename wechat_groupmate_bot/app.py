"""装配与入口。"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .config import ConfigError, ConfigStore
from .config import Config
from .core.agent import Agent
from .core.dsh_worker import DshAsker, DshWorker, default_client_factory
from .core.grants import GrantStore
from .core.llm import ChatClient, ReloadingClient, deepseek_from_config
from .core.memory import MemoryStore
from .core.outbox import Outbox
from .core.router import Router
from .core.throttle import Throttle
from .runtime import RuntimeState
from .web.server import create_app, load_or_create_token
from .wechat.transport import ChatTransport, Event


@dataclass
class Bot:
    store: ConfigStore
    state: RuntimeState
    memory: MemoryStore
    outbox: Outbox
    router: Router
    transport: ChatTransport
    grants: GrantStore
    dsh_worker: DshWorker
    dsh_ping: Callable[[], tuple[bool, str]]
    llm_ping: Callable[[], tuple[bool, str]]
    config_path: Path

    def on_event(self, ev: Event) -> str:
        if ev.is_group and not ev.is_self:
            self.state.seen_chat(ev.chat_id, ev.chat_name)   # 设置页「最近出现的群」用
        return self.router.handle(ev)

    def start(self) -> None:
        self.outbox.start()
        self.dsh_worker.start()
        self.transport.start(self.on_event)
        cfg = self.store.get()
        self.state.log("机器人已启动" + ("（试运行：不会真的发消息）" if cfg.dry_run else ""))
        if cfg.dsh.enabled:
            granted = "、".join(g.chat_name for g in self.grants.list()) or "（暂无）"
            self.state.log(f"DSH：{self.dsh_ping()[1]}｜已授权的群：{granted}")

    def stop(self) -> None:
        self.transport.stop()
        self.dsh_worker.stop()
        self.outbox.stop()
        self.memory.close()
        self.grants.close()


def build_bot(
    config_path: str | Path,
    transport: ChatTransport,
    llm: ChatClient | None = None,
    dsh_client_factory: Callable[[Config], DshAsker] | None = None,
) -> Bot:
    state = RuntimeState()
    store = ConfigStore(config_path, log=state.log)
    cfg = store.get()
    data_dir = Path(cfg.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    memory = MemoryStore(str(data_dir / "memory.db"))
    if llm is None:
        llm = ReloadingClient(lambda: store.get().llm, deepseek_from_config)
    grants = GrantStore(str(data_dir / "memory.db"))
    outbox = Outbox(transport, store.get, state.log)
    agent = Agent(llm, memory, state.log)
    factory = dsh_client_factory or default_client_factory(state.log)
    worker = DshWorker(factory, agent, memory, outbox, store.get, state.log, state.count, sessions=grants)

    def dsh_ping() -> tuple[bool, str]:
        client = factory(store.get())
        try:
            ping = getattr(client, "ping", None)
            return ping() if callable(ping) else (True, "DSH 客户端不支持连通性检查")
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                close()

    def llm_ping() -> tuple[bool, str]:
        try:
            text = llm.complete([{"role": "user", "content": "连通性测试，请只回复：在的"}])
        except Exception as e:  # noqa: BLE001
            return False, f"模型调用失败：{e}"
        return True, f"模型已回复：{text[:60]}"

    router = Router(store.get, memory, agent, Throttle(), outbox, state.log, state.count,
                    grants=grants, dsh_worker=worker, dsh_ping=dsh_ping)
    return Bot(store, state, memory, outbox, router, transport, grants, worker, dsh_ping,
               llm_ping, Path(config_path))


def _serve_web(bot: Bot) -> None:
    import uvicorn

    cfg = bot.store.get()
    token = load_or_create_token(cfg.data_dir)
    app = create_app(
        bot.state, bot.store.get, bot.transport, bot.outbox, bot.grants,
        token=token, config_path=bot.config_path,
        reload_cfg=lambda: bot.store.reload_if_changed(force=True),
        test_llm=bot.llm_ping, test_dsh=bot.dsh_ping,
        dsh_logs_dir=Path(cfg.data_dir) / "dsh-logs",
    )
    server = uvicorn.Server(uvicorn.Config(app, host=cfg.web_host, port=cfg.web_port, log_level="warning"))
    threading.Thread(target=server.run, name="web", daemon=True).start()
    host = "127.0.0.1" if cfg.web_host in ("0.0.0.0", "::") else cfg.web_host
    bot.state.log(f"设置页（用这个带令牌的链接打开）：http://{host}:{cfg.web_port}/#token={token}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="wechat-groupmate-bot")
    ap.add_argument("--config", default="config.yaml", help="配置文件路径（默认 ./config.yaml）")
    ap.add_argument("--fake", action="store_true",
                    help="不连微信：从终端输入 `群名|发言人|内容` 模拟群消息（Mac/Linux 联调用）")
    ap.add_argument("--no-web", action="store_true", help="不启动设置页")
    args = ap.parse_args(argv)

    if not Path(args.config).exists():
        print(f"找不到配置文件 {args.config}。先执行：cp config.example.yaml config.yaml 再修改。")
        return 2

    if args.fake:
        from .wechat.fake import FakeTransport

        transport: ChatTransport = FakeTransport()
    else:
        try:
            from .wechat.windows_backend import WindowsTransport

            transport = WindowsTransport()
        except ImportError as e:
            print(f"真实微信收发只支持 Windows，并需要先装好 wechatauto（见 README）：{e}\n"
                  "没有微信环境时可加 --fake 联调。")
            return 2

    try:
        bot = build_bot(args.config, transport)
    except ConfigError as e:
        print(f"配置有误：{e}")
        return 2

    bot.start()
    if not args.no_web:
        _serve_web(bot)
    try:
        if args.fake:
            from .wechat.fake import run_console

            print("模拟模式：输入 `群名|发言人|内容`，Ctrl+D 结束。例：我的测试群|小明|@小助手 你好")
            run_console(transport, sys.stdin)   # type: ignore[arg-type]
            time.sleep(2)                        # 让发送队列把最后一条处理完
        else:
            while True:
                time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        bot.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
