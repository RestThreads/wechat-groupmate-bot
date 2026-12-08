from wechat_groupmate_bot.config import ThrottleConfig
from wechat_groupmate_bot.core.throttle import HOURLY, INTERVAL, Throttle


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(min_interval=30, per_hour=3, cooldown=300, notice="歇会儿"):
    clock = Clock()
    return Throttle(clock), clock, ThrottleConfig(
        min_interval_sec=min_interval, max_per_hour=per_hour,
        notice=notice, notice_cooldown_sec=cooldown,
    )


def test_first_reply_allowed():
    th, _, cfg = make()
    assert th.check("g1", cfg) is None


def test_interval_blocks_then_releases():
    th, clock, cfg = make()
    th.record("g1")
    clock.t += 10
    assert th.check("g1", cfg) == INTERVAL
    clock.t += 21
    assert th.check("g1", cfg) is None


def test_hourly_cap_and_window_expiry():
    th, clock, cfg = make(min_interval=0, per_hour=2)
    th.record("g1")
    th.record("g1")
    assert th.check("g1", cfg) == HOURLY
    clock.t += 3601
    assert th.check("g1", cfg) is None


def test_groups_are_independent():
    th, _, cfg = make()
    th.record("g1")
    assert th.check("g2", cfg) is None


def test_zero_means_unlimited():
    th, _, cfg = make(min_interval=0, per_hour=0)
    for _ in range(50):
        th.record("g1")
    assert th.check("g1", cfg) is None


def test_notice_is_rate_limited():
    th, clock, cfg = make(cooldown=300)
    assert th.should_notice("g1", cfg) is True
    assert th.should_notice("g1", cfg) is False
    clock.t += 301
    assert th.should_notice("g1", cfg) is True


def test_empty_notice_never_sent():
    th, _, cfg = make(notice="")
    assert th.should_notice("g1", cfg) is False
