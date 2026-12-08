"""DSH 客户端：经 dsh-wechat-bridge 插件的 HTTP 接口把任务交给本机 DSH，取回结果。

插件接口（见设计文档）：POST /receive 交任务；GET /outbox 一次取空全部待发结果；
POST /outbox/ack 只是让插件记一条日志；GET /state 看连通性。令牌放在请求头 x-bridge-token。
插件自带的桥接**不能**同时运行，否则它会抢走 /outbox 里的结果。
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable

import httpx

PREFIX = "/dsh-wechat-bridge"


@dataclass(frozen=True)
class DshResult:
    ok: bool
    text: str = ""
    error: str = ""
    timed_out: bool = False
    tag: str = ""           # 本次请求的聊天名；超时后用它等迟到的结果


class DshClient:
    def __init__(
        self,
        base_url: str,
        token: str = "",
        timeout_sec: float = 300.0,
        poll_sec: float = 2.0,
        log: Callable[[str], None] = print,
        http: httpx.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._http = http or httpx.Client(base_url=base_url.rstrip("/"), timeout=15.0)
        self._headers = {"x-bridge-token": token} if token else {}
        self._timeout = timeout_sec
        self._poll = poll_sec
        self._log = log
        self._clock = clock
        self._sleep = sleep

    def close(self) -> None:
        self._http.close()

    def _get(self, path: str) -> dict[str, Any]:
        r = self._http.get(PREFIX + path, headers=self._headers)
        r.raise_for_status()
        return r.json()

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        r = self._http.post(PREFIX + path, json=body, headers=self._headers)
        r.raise_for_status()
        return r.json()

    def ping(self) -> tuple[bool, str]:
        try:
            st = self._get("/state")
        except (httpx.HTTPError, ValueError) as e:
            return False, f"连不上 DSH 插件：{e!r}"
        if not st.get("ok"):
            return False, f"DSH 插件应答异常：{st.get('说') or st}"
        return True, f"DSH 插件在线（{st.get('版本') or '版本未知'}）"

    def ask(self, task: str, sender_name: str, sender_id: str, group_name: str) -> DshResult:
        # 唯一聊天名：结果回到 /outbox 时靠它对号。chatType 用 private，免得插件再给正文加一遍署名。
        tag = f"wgb-{uuid.uuid4().hex[:10]}"
        text = (
            f"微信群「{group_name}」里的「{sender_name}」请你帮忙：\n{task}\n\n"
            "完成后直接给出结果，尽量简洁，用纯文本。"
        )
        try:
            r = self._post("/receive", {
                "text": text, "chat": tag, "chatId": tag, "chatType": "private",
                "sender": sender_name, "senderId": sender_id, "atMe": True,
            })
        except (httpx.HTTPError, ValueError) as e:
            return DshResult(False, error=f"交任务失败：{e!r}", tag=tag)
        if not r.get("ok"):
            return DshResult(False, error=f"插件拒收：{r.get('说') or r}", tag=tag)

        deadline = self._clock() + self._timeout
        while self._clock() < deadline:
            self._sleep(self._poll)
            try:
                items = self._get("/outbox").get("消息") or []
            except (httpx.HTTPError, ValueError) as e:
                self._log(f"取 DSH 结果时出错，继续等：{e!r}")     # 偶发网络抖动不算失败
                continue
            mine = None
            for item in items:
                if str(item.get("chat") or "") == tag and mine is None:
                    mine = item
                else:
                    self._log(f"丢弃对不上号的 DSH 结果（{item.get('chat')}）：{str(item.get('text') or '')[:40]}")
            if mine is not None:
                if mine.get("images"):
                    self._log(f"DSH 返回了 {len(mine['images'])} 张图片，暂不转发")
                try:
                    self._post("/outbox/ack", {"ok": True, "chat": tag})
                except (httpx.HTTPError, ValueError):
                    pass
                return DshResult(True, text=str(mine.get("text") or "").strip() or "（DSH 没有返回文字）", tag=tag)
        return DshResult(False, error=f"等了 {int(self._timeout)} 秒没有结果", timed_out=True, tag=tag)

    def drain(self, tags: set[str], wait_sec: float) -> set[str]:
        """等超时任务的迟到结果回来并丢弃，返回还没等到的。

        插件按会话只记一个「回给谁」，新的 /receive 会把它覆盖：如果上一个超时任务还在 DSH 里跑，
        它的结果会被贴上新任务的聊天名，新提问的人就会收到别人的答案。所以发下一个任务前先等它回来。
        """
        remaining = set(tags)
        deadline = self._clock() + wait_sec
        while remaining and self._clock() < deadline:
            self._sleep(self._poll)
            try:
                items = self._get("/outbox").get("消息") or []
            except (httpx.HTTPError, ValueError) as e:
                self._log(f"等迟到的 DSH 结果时出错，继续等：{e!r}")
                continue
            for item in items:
                chat = str(item.get("chat") or "")
                if chat in remaining:
                    remaining.discard(chat)
                    self._log(f"收到迟到的 DSH 结果（{chat}），已丢弃：{str(item.get('text') or '')[:40]}")
                else:
                    self._log(f"丢弃对不上号的 DSH 结果（{chat}）：{str(item.get('text') or '')[:40]}")
        return remaining
