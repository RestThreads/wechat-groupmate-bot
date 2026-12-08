"""Windows 真机冒烟：连微信、（可选）发一条、（可选）监听一阵子并显示是否判定为被 @。

用法（在已登录微信的 Windows 上）：
  python tools/smoke_windows.py                              # 只连接，打印账号
  python tools/smoke_windows.py --send-to 我的测试群 --text 测试一下   # 往群里发一句
  python tools/smoke_windows.py --listen 60 --aliases 小助手  # 监听 60 秒，让别人在群里 @ 一下
                                                             # 每条都会打印发言人 wxid（填 owners 用）
"""
from __future__ import annotations

import argparse
import time

from wechat_groupmate_bot.wechat.mention import is_mentioned
from wechat_groupmate_bot.wechat.windows_backend import WindowsTransport


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--send-to", help="要发消息的群显示名")
    ap.add_argument("--text", default="冒烟测试，请忽略")
    ap.add_argument("--listen", type=int, default=0, help="监听秒数")
    ap.add_argument("--aliases", default="", help="机器人称呼，逗号分隔，用于显示是否被 @")
    args = ap.parse_args()
    aliases = [a.strip() for a in args.aliases.split(",") if a.strip()]

    def on_event(ev) -> None:
        flag = "被@" if is_mentioned(ev, aliases) else "   "
        who = "（自己）" if ev.is_self else ""
        print(f"[{flag}] {ev.chat_name} / {ev.sender_name}{who} <{ev.sender_id}>: {ev.text}   (raw={ev.raw!r})")

    t = WindowsTransport()
    t.start(on_event)
    print("已连接微信：", t.is_connected())
    if args.send_to:
        print("发送结果：", t.send_text(args.send_to, args.text))
    if args.listen:
        print(f"监听 {args.listen} 秒，去群里发几句话 / @ 一下机器人 …")
        time.sleep(args.listen)
    t.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
