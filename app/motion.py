"""本地交互动效的时钟。所有过渡按实际时间推进，停稳后不再刷新。"""
from __future__ import annotations

import math
from time import perf_counter

from PySide6.QtCore import Qt, QTimer

from .effects import effect


def rate(*screens):
    hz = max((s.refreshRate() for s in screens if s is not None), default=60)
    return min(180.0, max(60.0, hz))


def ease(u):
    return 1 - (1 - u) ** 3


def spring(u):
    if u >= 1:
        return 1.0
    return 1 - math.exp(-6.6 * u) * (math.cos(8 * u) + 0.825 * math.sin(8 * u))


def clamp(value, low=0., high=1.):
    return min(high, max(low, value))


def tuned(curve, settings):
    """保留静止位置。只调路径上的偏移，避免开关停在半程。"""
    if settings.intensity == settings.spring == 1.:
        return curve

    def sample(t):
        raw = curve(t)
        base = ease(t)
        if curve is spring:
            return base + (raw - base) * min(1.38, settings.intensity * settings.spring)
        nudge = .08 * (settings.spring - 1.) * math.sin(2 * math.pi * t) * (1 - t)
        return clamp(raw + (settings.intensity - 1.) * (raw - t) + nudge)
    return sample


class FrameClock(QTimer):
    """从同一个起点计算下一帧，抵消绘制耗时和定时器毫秒取整带来的漂移。"""
    def __init__(self, parent):
        super().__init__(parent)
        self.setSingleShot(True)
        self.setTimerType(Qt.PreciseTimer)

    def begin(self, hz):
        self.period = 1.0 / hz
        self.next_tick = perf_counter()
        self.again()

    def again(self):
        now = perf_counter()
        self.next_tick += self.period
        if self.next_tick + self.period < now:
            self.next_tick += int((now - self.next_tick) / self.period) * self.period
        self.start(max(1, round((self.next_tick - now) * 1000)))


class Motion(FrameClock):
    """同一控件的多个值共享时钟。换向从屏幕上当前的值继续，不堆积动画。"""
    def __init__(self, parent, kind="magnet", **values):
        super().__init__(parent)
        self.kind = kind
        self.values = values
        self.tracks = {}
        self.timeout.connect(self._advance)

    def __getitem__(self, name):
        return self.values.get(name, 0.0)

    def reset(self, **values):
        self.stop()
        self.tracks.clear()
        self.values.update(values)

    def to(self, name, end, ms=150, curve=ease, *, start=None, delay=0, kind=None):
        key = kind or self.kind
        settings = effect(key)
        if not settings.enabled or ms <= 0:
            self.tracks.pop(name, None)
            self.values[name] = end
            if not self.tracks:
                self.stop()
            self.parent().update()
            return
        ms, delay = settings.ms(ms), delay / settings.speed
        curve = tuned(curve, settings)
        if start is not None:
            self.values[name] = start
        elif name in self.tracks and self.tracks[name][1] == end:
            return
        start = self[name]
        if start == end:
            self.tracks.pop(name, None)
            self.values[name] = end
            return
        self.tracks[name] = start, end, perf_counter() + delay / 1000, ms / 1000, curve, key
        if not self.isActive():
            self.begin(rate(self.parent().screen()))

    def _advance(self):
        now = perf_counter()
        for name, (a, b, t0, duration, curve, key) in tuple(self.tracks.items()):
            t = max(0, (now - t0) / duration)
            if t >= 1 or not effect(key).enabled:
                self.values[name] = b
                del self.tracks[name]
            else:
                self.values[name] = a + (b - a) * curve(t)
        if self.tracks:
            self.again()
        owner = self.parent()
        getattr(owner, "motion_frame", owner.update)()


class FrameBudget:
    """从实际提交耗时、事件循环迟到和显卡背压判断是否需要减负。"""
    def __init__(self, refresh, adaptive=True):
        self.refresh = refresh
        self.adaptive = adaptive
        self.period = 1 / refresh
        self.level = 0
        self.bad = self.good = 0
        self.cost = 0.
        self._last = None

    @property
    def hz(self):
        return max(min(45., self.refresh), self.refresh / (1 + self.level * .5))

    @property
    def limit(self):
        # 先保留足够的曲线采样点，只有合成开销过高时才减少。
        nominal = min(288, round(24000 / self.refresh))
        if not self.adaptive:
            return nominal
        available = .61 / self.hz
        scale = min(1., available / max(.00001, self.cost))
        return max(36, round(nominal * scale / (1 + .25 * self.level)))

    def observe(self, now, cost, accepted=True):
        if not self.adaptive:
            return
        self.cost = self.cost * .78 + cost * .22 if self.cost else cost
        late = self._last is not None and (now - self._last) > 1.7 / self.hz
        self._last = now
        if late or not accepted or self.cost * self.hz > .74:
            self.bad += 1
            self.good = 0
            if self.bad >= 3:
                self.level = min(4, self.level + 1)
                self.bad = 0
        else:
            self.good += 1
            self.bad = max(0, self.bad - 1)
            if self.good >= 9 and self.cost < .5 / self.hz:
                self.level = max(0, self.level - 1)
                self.good = 0
