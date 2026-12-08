"""一次性移植脚本：把旧桥接的「发送」代码原样搬进 wechat/windows_backend.py。

用法：python tools/port_windows_backend.py <旧 wechat_bridge.py 路径>

只搬旧文件第 462–1600 行（UIA 发送、熔断、防重复、发图），读库/监听部分是新写的，
见下面的 HEADER / FOOTER。搬完 windows_backend.py 就由人维护，本脚本可以删掉。
"""
from __future__ import annotations

import sys
from pathlib import Path

START, END = 462, 1600
START_MARK = 'gui_box = {"gui": None}'
END_MARK = "_还原窗口(窗口快照)"

HEADER = '''\
"""Windows 收发层：读微信 4.x 本地库收消息，UI Automation 发消息。

发送部分（build_backend 里 `# ===== 搬运开始 =====` 到 `# ===== 搬运结束 =====`）
由 tools/port_legacy 脚本从旧桥接 bridge/wechat_bridge.py 第 462–1600 行原样搬来，
来自 MIT 项目 dsh-wechat-bridge（见仓库 NOTICE）。底座是 wechatauto-replica。
读库/监听部分是新写的，只产出标准 Event。
"""
from __future__ import annotations

import html
import os
import re
import shutil
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
from types import SimpleNamespace
from typing import Callable

from .text import clean_text as 清洗正文
from .transport import Event, EventHandler

# 旧桥接的 clean_text：会把所有 `@xxx` 和 wxid 前缀删掉。
# 搬来的发送代码拿它比对「库里的消息」和「要发的话」，行为必须和原来一致，所以原样保留。
_MENTION_ID = re.compile(r"wxid_[0-9a-zA-Z_-]+[:：]?")
_AT_TAG = re.compile(r"@[^\\s@]{1,24}\\s?")


def _旧_clean_text(text):
    t = _MENTION_ID.sub("", text or "")
    t = _AT_TAG.sub("", t)
    return " ".join(t.split()).strip()


def build_backend(log_fn: Callable[[str], None], on_event: EventHandler,
                  skip_older: float = 15.0):
    """连微信、起监听、返回 SimpleNamespace(send_one, stop, alive, wxid)。

    把所有状态包在闭包里，是为了让搬来的发送代码一个字都不用改。
    """
    from wechatauto import WeChatDB, WeChatGUI  # noqa: F401  WeChatGUI 被搬来的代码用
    from wechatauto.db import Listener

    def log(*a):
        log_fn(" ".join(str(x) for x in a))

    clean_text = _旧_clean_text

    # 旧代码的 _清空输入框 用了从没定义过的 k32：NameError 一直被 except 吞掉，
    # 即「键盘清空输入框」这条兜底在线上从没生效过。这里显式置 None，行为与原来完全一致
    # （调用就 AttributeError、被吞掉）。要不要真启用，等在 Windows 上验证后再决定。
    k32 = None

    def find_meme(desc):
        return None          # 表情包第二期再接；现在 `[表情: xx]` 会保持文字原样

    # 拟人节流：默认档「120 秒最多 6 次写」，一次回复拆几段很容易撞线，调到 fast 档。
    try:
        from wechatauto import rhythm as _rhythm

        _rhythm.set_profile("fast")
        _rhythm.configure(burst=30)
    except Exception as e:  # noqa: BLE001
        log("发送节流档位调整失败（不影响使用）：%r" % (e,))

    log("连接微信数据库（只读）…")
    db = WeChatDB()
    me = getattr(db, "wxid", "")
    log("当前账号 wxid：", me)

    name_cache = {}

    def display_name(username):
        if username in name_cache:
            return name_cache[username]
        name = ""
        try:
            if str(username).endswith("@chatroom"):
                name = db.group_id_to_name(username) or ""
            else:
                name = db.get_nickname(username) or ""
        except Exception:  # noqa: BLE001
            name = ""
        if name:
            name_cache[username] = name
        return name

    # ===== 搬运开始（旧桥接第 <<START>>–<<END>> 行，原样）=====
'''.replace("<<START>>", str(START)).replace("<<END>>", str(END))

FOOTER = '''
    # ===== 搬运结束 =====

    # ---------- 收：读库监听，产出标准 Event ----------
    START_TS = time.time()
    seen = set()

    def _正文(mtype, raw):
        """整理成给模型看的一句话；不认识的消息类型返回空串。"""
        if mtype == "图片":
            return "（发来一张图片）"
        if mtype == "动画表情":
            return "（发来一个表情包）"
        if mtype == "文本":
            return 清洗正文(raw)
        if mtype == "文件/链接/卡片":
            # 引用回复：正文在 <title>，被引用的那句在 <refermsg><content>
            mt = re.search(r"<title>(.*?)</title>", raw, re.S)
            body = 清洗正文(html.unescape(mt.group(1))) if mt else ""
            mr = re.search(r"<refermsg>.*?<content>(.*?)</content>", raw, re.S)
            if mr:
                quoted = 清洗正文(html.unescape(mr.group(1)))
                return (f"（引用：{quoted}）{body}" if quoted else body).strip()
            return body
        return ""

    def _提及源(mtype, raw):
        """判断「是否被 @」只看发言人自己打的字：引用卡片只取 <title>，别把被引用的话算进去。"""
        if mtype == "文件/链接/卡片":
            mt = re.search(r"<title>(.*?)</title>", raw, re.S)
            return html.unescape(mt.group(1)) if mt else ""
        return raw

    def on_message(msg, listener):
        try:
            username = msg.get("username") or ""
            if not str(username).endswith("@chatroom"):
                return                                   # 第一期只处理群聊
            mtype = msg.get("type") or ""
            raw = msg.get("content") or ""
            text = _正文(mtype, raw)
            if not text or text.startswith("<"):
                return
            create_time = float(msg.get("create_time") or 0)
            if create_time and create_time < START_TS - skip_older:
                return                                   # 启动之前的旧消息
            sender = msg.get("sender_username") or ""
            key = "%s|%s|%s|%s" % (username, sender, create_time, raw[:60])
            if key in seen:
                return
            seen.add(key)
            if len(seen) > 2000:
                seen.clear()
            sender_name = ""
            try:
                sender_name = db.get_nickname(sender) or ""
            except Exception:  # noqa: BLE001
                pass
            on_event(Event(
                chat_id=username,
                chat_name=display_name(username) or username,
                is_group=True,
                sender_id=sender,
                sender_name=sender_name or sender or "某人",
                raw=_提及源(mtype, raw),
                text=text,
                ts=create_time or time.time(),
                is_self=bool(me and sender == me),
            ))
        except Exception:  # noqa: BLE001  一条消息出错不能让监听线程死掉
            log("处理消息出错：%s" % traceback.format_exc(limit=3))

    listener = Listener(db, interval=0.4)
    listener.add_all(on_message)
    listener.start()
    log("监听已启动（0.4 秒一轮）")

    stop_flag = threading.Event()

    def _watchdog():
        while not stop_flag.wait(30):
            th = getattr(listener, "_thread", None)
            if th is not None and not th.is_alive():
                log("监听线程掉了，重新拉起")
                try:
                    listener.start()
                except Exception:  # noqa: BLE001
                    log("拉不起来：%s" % traceback.format_exc(limit=2))

    threading.Thread(target=_watchdog, name="wx-watchdog", daemon=True).start()

    def stop():
        stop_flag.set()
        try:
            listener.stop()
        except Exception:  # noqa: BLE001
            pass

    def alive():
        th = getattr(listener, "_thread", None)
        return th is None or th.is_alive()

    return SimpleNamespace(send_one=send_one, stop=stop, alive=alive, wxid=me)


class WindowsTransport:
    """ChatTransport 的 Windows 实现。"""

    def __init__(self, log: Callable[[str], None] = print) -> None:
        import wechatauto  # noqa: F401  没装就在构造时报错，别等到 start

        self._log = log
        self._backend = None

    def start(self, on_event: EventHandler) -> None:
        self._backend = build_backend(self._log, on_event)

    def stop(self) -> None:
        if self._backend is not None:
            self._backend.stop()
            self._backend = None

    def send_text(self, chat_name: str, text: str) -> bool:
        if self._backend is None:
            return False
        result = self._backend.send_one({"chat": chat_name, "text": text, "images": []}) or {}
        if not result.get("ok"):
            self._log("发送未成功：%s" % result.get("说"))
        return bool(result.get("ok"))

    def is_connected(self) -> bool:
        return self._backend is not None and bool(self._backend.alive())
'''


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    src = Path(sys.argv[1]).read_text(encoding="utf-8").split("\n")
    first, last = src[START - 1], src[END - 1]
    if START_MARK not in first or END_MARK not in last:
        print(f"旧文件第 {START}/{END} 行对不上（{first.strip()!r} / {last.strip()!r}），"
              "不是预期的版本，停止。")
        return 1
    block = "\n".join(src[START - 1:END])
    out = Path(__file__).resolve().parent.parent / "wechat_groupmate_bot" / "wechat" / "windows_backend.py"
    out.write_text(HEADER + block + "\n" + FOOTER, encoding="utf-8")
    print(f"已生成 {out}（搬运 {END - START + 1} 行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
