"""整局模拟：真的 Executor + 虚拟时间 + 按各台电脑真机日志量出来的延迟，把一条轴从头打到尾。不连游戏、不发输入，一局不到一秒。

模型（数来自 2026-12-09 ～ 12-14 的真机日志）：
- 游戏每个渲染帧看一次输入；按键到游戏生效 = 那台电脑的延迟 + 等下一个渲染帧；按住的时间比一个渲染帧短，可能整个漏掉；
- 取消暂停到再暂停之间游戏照每秒 30 帧（二倍速 60）走，小数留着；
- 画面晚 show 毫秒才看得到；时钟每 17～23 毫秒截一张，再过约 10 毫秒程序才读得到；
- 选中单位那一组触摸同一瞬间发，没有键盘那种晚到（真机 5 台电脑 255 次里 254 次走 0 帧）；
- 开局：1 秒不在战斗，第 0 帧站 1.5 秒（这时时钟读“第 0 帧、暂停”，只有费用条可读），然后自己走起来。
"""
from __future__ import annotations

import math
import random
import time as REAL

from arkautoplay import axis as AX
from arkautoplay import executor as E
from arkautoplay import inputs as I
from arkautoplay.cli import check_axis, load_stage
from arkautoplay.clock import Reading
from arkautoplay.names import Names

# hz 渲染帧率；esc / space：取消暂停、暂停从发出到游戏收到要多少毫秒（范围）；space 是在 esc 之上再晚多少；sample：时钟多久截一张
MACHINES = {
    "1-2-4 普通 120 帧": dict(hz=120, esc=(0, 6), space=(0, 4), show=(18, 26), sample=(16.5, 18.5), speed=1),
    "5 普通 180 帧，前半局二倍速": dict(hz=180, esc=(0, 5), space=(0, 3), show=(16, 24), sample=(12, 13.5), speed=2),
    "3 键盘晚到 144 帧": dict(hz=144, esc=(30, 72), space=(5, 58), show=(20, 28), sample=(16.5, 23.5), speed=1),
    "极端：比 3 再慢一截": dict(hz=60, esc=(40, 100), space=(10, 75), show=(25, 45), sample=(18, 40), speed=1),
}


# 读到的设置不是正在玩的这个客户端的（区服选错）：程序按 120 帧算，游戏其实每秒只画 60 帧。真机 2026-12-18 三局的毛病用它能复现。
WRONG_SETTINGS = dict(hz=60, think=120, esc=(0, 6), space=(0, 4), show=(18, 26), sample=(16.5, 18.5), speed=1)


# 第三台电脑的一种假设：暂停键松开才生效，按多久游戏就多跑多久。
# 旧日志没有收到按键的时刻，无法排除上面的“键盘晚到”。两种情况分开测。
ON_RELEASE = dict(hz=144, esc=(0, 6), space=(0, 4), show=(20, 28), sample=(16.5, 23.5), speed=1, release=True)


class VT:
    """虚拟时间。perf_counter 每问一次走 1 微秒，忙等才出得来。"""
    strftime, localtime = staticmethod(REAL.strftime), staticmethod(REAL.localtime)

    def __init__(self):
        self.now = 1000.0

    def perf_counter(self):
        self.now += 1e-6
        return self.now

    monotonic = perf_counter

    def time(self):
        return 1.7e9 + self.now

    def sleep(self, s):
        self.now += max(0.0, s) + 2e-5


class Game:
    """游戏 + 时钟。开局：1 秒不在战斗，第 0 帧站 1.5 秒（只有费用条可读），然后开始走。"""
    error = None

    def __init__(self, vt, m, rng):
        self.vt, self.m, self.rng = vt, m, rng
        self.t0 = vt.now
        self.paused, self.f, self.t = False, 0.0, vt.now + 2.5
        self.ev = []                                          # 还没生效的切换时刻
        self.hist = [(vt.now, 0.0, False)]                    # (时刻, 帧, 停着)：每次切换记一条
        self.cap_next, self.cap = vt.now, []                  # 截过的图：(截的时刻, 读得到的时刻, 读数)
        self.last = Reading(None, False, False, "idle", vt.now, "out_of_battle")
        self.phase = rng.uniform(0, 1 / m["hz"])
        self.speed = m["speed"]
        self.down = {}
        self.lost = 0
        self.base = (-1.0, 0.0)
        self.deaf = m.get("deaf", False)

    def start(self):
        pass

    stop = start

    def ui_scaler(self):
        return None

    def trace(self, limit=600):
        return []

    def _frame_at(self, t):
        i = len(self.hist) - 1
        while i > 0 and self.hist[i][0] > t:
            i -= 1
        t1, f, p = self.hist[i]
        if p:
            return f, True
        a, b = max(t1, self.t0 + 2.5), t
        return f + max(0.0, b - a) * 30.0 * self._speed(f), False

    def _speed(self, f):
        return self.speed if f < 2500 else 1                  # 二倍速只开前半局（真机 2026-12-13 就是这样）

    def _render(self, t):
        T = 1 / self.m["hz"]
        k = -(-(t - self.t0 - self.phase) // T)
        return self.t0 + self.phase + k * T

    def toggle(self, at):
        """at 时刻收到一次切换，下一个渲染帧生效。"""
        te = max(self._render(at), self.hist[-1][0] + 1e-9)
        if self.deaf and te < self.t0 + 2.5:                  # 开局动画里游戏不理按键（真机是哪一种不知道，两种都要能过）
            return
        f, p = self._frame_at(te)
        self.hist.append((te, f, not p))
        return te

    def press(self, kind):
        if self.vt.now - self.base[0] > 0.15:                 # 一步里的两下隔得近，底子一样，差的只是暂停多晚到的那一截（真机 5～58 毫秒）
            self.base = (self.vt.now, self.rng.uniform(*self.m["esc"]))
        ms = self.base[1]
        if kind == "space":
            ms += self.rng.uniform(*self.m["space"])
        return self.vt.now + ms / 1000

    def _source(self, opening, _at, _t):
        """涤墨：开局动画里印章条还没露出来，先按费用条估。没有印章条的关（m["cost"]）从第 0 帧起就数费用条。"""
        return "cost_bar" if self.m.get("cost") else "costbar_fallback" if opening else "orange_seal"

    def latest(self):
        now = self.vt.now
        while self.cap_next <= now:
            t = self.cap_next
            self.cap_next += self.rng.uniform(*self.m["sample"]) / 1000
            self.cap.append((t + self.rng.uniform(7, 12) / 1000, t))
        while self.cap and self.cap[0][0] <= now:
            t = self.cap.pop(0)[1]
            seen = t - self.rng.uniform(*self.m["show"]) / 1000
            if seen < self.t0 + 1.0:
                self.last = Reading(None, False, False, "idle", t, "out_of_battle")
            else:
                f, p = self._frame_at(seen)
                opening = seen < self.t0 + 2.5 + 1 / 30
                self.last = Reading(int(f), p or (opening and f < 1), True, self._source(opening, seen, t), t,
                                    "seal_not_seen_yet" if opening else "synced_advance")
        return self.last


class SimInput(I.NullInput):
    def __init__(self, g):
        super().__init__(None)
        self.g = g
        self.down_at = {}

    def _send(self, name, hold):
        T = 1 / self.g.m["hz"]
        if hold < T and self.g.rng.random() > hold / T:       # 按下和松开落在同一个渲染帧里：游戏看不到
            self.g.lost += 1
            return
        self.g.toggle(self.g.press("esc" if name == "esc" else "space"))

    def key(self, name, hold_ms=30, force=False):
        if name in self.pause_keys:
            late = self.g.m.get("release") and name != "esc"
            if late:
                self.g.vt.sleep(hold_ms / 1000)
            self._send(name, 1.0 if late else hold_ms / 1000)
            if not late:
                self.g.vt.sleep(hold_ms / 1000)

    def key_down(self, name, tap=False, force=False):
        if name in self.held:
            return
        self.held.add(name)
        if name in self.pause_keys:
            at = self.g.press("esc" if name == "esc" else "space")
            wait = self.g.m.get("release") and name != "esc"
            self.down_at[name] = None if wait else self.g.toggle(at), at - self.g.vt.now

    def key_up(self, name):
        super().key_up(name)
        te, delay = self.down_at.pop(name, (None, None))
        if delay is not None and te is None:                  # 松开才生效的
            self.g.toggle(self.g.vt.now + delay)
        if te is not None and name != "esc" and self.g.vt.now + delay < te:      # 松开了游戏还没画下一帧：这一下它看不到
            self.g.hist = [h for h in self.g.hist if h[0] != te]
            self.g.lost += 1

    def touch_tap(self, x, y, toggles_pause=False, force=False):
        if toggles_pause:
            self.g.toggle(self.g.vt.now)

    def jump(self, points, gap_ms=16):
        self.g.vt.sleep(gap_ms / 1000 * len(points))

    def drag_to(self, a, b, ms=300, steps=20):
        self.g.vt.sleep(ms / 1000)

    def drag(self, a, b, ms=300, steps=20):
        self.g.vt.sleep(ms / 1000)


MAX_CATCH_UP_S = 1 / 3              # 游戏卡住多久都好，卡完一口气最多补这么多游戏时间（客户端的 maximumAllowedTimestep）
MENU_RATE = 0.2                     # 单位菜单开着、拿着卡：游戏按 0.2 倍走（真机 2026-12-18）
LIVE = dict(pics=True)              # 加在哪台电脑上都行：时钟像新的 SealClock 那样给画面时刻（img_t）和倍速键（speed）


class LiveGame(Game):
    """加上三样：游戏会卡（stalls）、时钟知道画面是什么时候画的、看得到右上角倍速键；还有单位菜单、选朝向这些状态。

    卡住（stalls = 每隔几秒卡一次（平均）、卡多久（范围，秒））：这段时间里不画新画面、不看输入；卡完先把欠的游戏时间一口气补上
    （最多 MAX_CATCH_UP_S），再看这段时间里收到的输入（客户端机器码：FixedUpdate 在 Update 前面）。所以卡住时按下又松开的键就漏了，
    继续跑着的时候卡一下会多走几帧，这几帧收不回来。
    not_ready = {第几次按技能: 差几帧才好}：那一次技力不够，菜单不关，走够帧数再按才放得出来。
    stamp：画面上屏的时刻比游戏画它晚几毫秒（不写就是 show 里小的那个）；show 比它大的部分是截图晚到。
    still_pause：停着时不画新画面；button_covered：菜单开着时暂停键被盖住，费用尺一直说停着。"""

    def __init__(self, vt, m, rng):
        super().__init__(vt, m, rng)
        r2 = random.Random(rng.random())
        self.stalls, t = [], self.t0 + 3.0
        gap, span = m.get("stalls") or (None, None)
        while gap and t < self.t0 + 400:
            t += r2.uniform(0.3, 1.7) * gap
            self.stalls.append((t, t + r2.uniform(*span)))
            t = self.stalls[-1][1]
        self.hist = [(vt.now, 0.0, False, 1.0)]
        self.views = [(vt.now, "plain")]
        self.speeds = [(vt.now, m["speed"])]
        self.not_ready = dict(m.get("not_ready") or {})
        self.skills = self.fired = 0
        self.fired_at = []
        self.ready_at = None
        self.lost_what = []
        try:
            from arkautoplay.clock import Pictures
        except ImportError:                                   # 拿旧代码来比
            return
        game = self

        class Live(Pictures):                                 # 真机上时钟在另一条线程里跑，按着键时照样进新画面
            def last(self):
                game.latest()
                return super().last()
        self.pictures = Live()

    def _stall(self, t):
        return next(((a, b) for a, b in self.stalls if a < t < b), None)

    def _render(self, t):
        te = super()._render(t)
        st = self._stall(te) or self._stall(t)
        return max(te, st[1]) if st else te

    def _drawn(self, t):
        """t 以前最近画的那一帧是什么时候。"""
        T = 1 / self.m["hz"]
        te = self.t0 + self.phase + math.floor((t - self.t0 - self.phase) / T) * T
        st = self._stall(te)
        return st[0] if st else te

    def _game_s(self, a, b):
        """a 到 b 游戏走了多少秒：卡住的时候不走，卡完补上，最多补 MAX_CATCH_UP_S。"""
        s = b - a
        for x, y in self.stalls:
            lo, hi = max(a, x), min(b, y)
            if hi > lo:
                s -= (hi - lo) if b < y else max(0.0, (hi - lo) - MAX_CATCH_UP_S)
        return max(0.0, s)

    def _now(self, seq, t):
        i = len(seq) - 1
        while i > 0 and seq[i][0] > t:
            i -= 1
        return seq[i]

    def _frame_at(self, t):
        t1, f, p, rate = self._now(self.hist, t)
        if p:
            return f, True
        a = max(t1, self.t0 + 2.5)
        return f + (self._game_s(a, t) * 30.0 * rate if t > a else 0.0), False

    def view_at(self, t):
        return self._now(self.views, t)[1]

    def speed_at(self, t):
        return self._now(self.speeds, t)[1]

    def _rate(self, t):
        return MENU_RATE if self.view_at(t) != "plain" else float(self.speed_at(t))

    def _mark(self, te):
        """te 时刻快慢变了（菜单开关、倍速）：之后按新的走。"""
        f, p = self._frame_at(te)
        self.hist.append((te, f, p, self._rate(te)))

    def toggle(self, at):
        te = max(self._render(at), self.hist[-1][0] + 1e-9)
        if self.deaf and te < self.t0 + 2.5:
            return None
        f, p = self._frame_at(te)
        self.hist.append((te, f, not p, self._rate(te)))
        return te

    def see(self, at, view):
        te = max(self._render(at), self.hist[-1][0] + 1e-9)
        self.views.append((te, view))
        self._mark(te)
        return te

    def key_seen(self, name, at):
        """技能、撤退、倍速键：at 收到，下一次看输入时生效。"""
        te = max(self._render(at), self.hist[-1][0] + 1e-9)
        view = self.view_at(te)
        if name == "f" and view == "plain":
            self.speeds.append((te, 3 - self.speed_at(te)))
            self._mark(te)
        elif name in ("e", "q") and view == "menu":
            if name == "e":
                if self.ready_at is None:
                    self.skills += 1
                    self.ready_at = self._frame_at(te)[0] + self.not_ready.get(self.skills, 0)
                if self._frame_at(te)[0] < self.ready_at:
                    return
                self.fired += 1
                self.fired_at.append(int(self._frame_at(te)[0]))
            self.ready_at = None
            self.see(at, "plain")

    def latest(self):
        now = self.vt.now
        while self.cap_next <= now:
            t = self.cap_next
            self.cap_next += self.rng.uniform(*self.m["sample"]) / 1000
            self.cap.append((t + self.rng.uniform(7, 12) / 1000, t))
        while self.cap and self.cap[0][0] <= now:
            t = self.cap.pop(0)[1]
            show = self.rng.uniform(*self.m["show"]) / 1000
            at = self._drawn(t - show)
            if self.m.get("still_pause") and self._frame_at(at)[1]:
                at = max(self._now(self.hist, at)[0], self._now(self.views, at)[0])
            if at < self.t0 + 1.0:
                self.last = Reading(None, False, False, "idle", t, "out_of_battle")
                continue
            f, p = self._frame_at(at)
            opening = at < self.t0 + 2.5 + 1 / 30
            shift = self.m.get("shift", 0)                    # 时差调整（费用尺的计时平移）
            self.last = Reading(int(f) + shift, p or (opening and f < 1), True, self._source(opening, at, t), t,
                                "seal_not_seen_yet" if opening else "synced_advance", shift=shift)
            if self.m.get("button_covered") and self.view_at(at) == "menu":
                self.last.paused = True
            if hasattr(self, "pictures"):
                self.last.speed = "hidden" if opening or self.view_at(at) != "plain" else self.speed_at(at)
                self.last.img_t = at + self.m.get("stamp", self.m["show"][0]) / 1000
                self.pictures.note(self.last)
        return self.last

    def wait_new(self, t, timeout):
        """像 SealClock.wait_new：读数一出来就醒。"""
        end = self.vt.now + timeout
        while self.latest().t == t and self.vt.now < end:
            nxt = min([c[0] for c in self.cap] + [self.cap_next, end])
            self.vt.now = max(self.vt.now + 1e-5, min(end, nxt))


class LiveInput(SimInput):
    """按下到松开之间游戏一次输入都没看（一个渲染帧以内，或者整个落在卡住那一段里），这一下就漏了。"""

    def key(self, name, hold_ms=30, force=False):
        self.key_down(name)
        self.g.vt.sleep(hold_ms / 1000)
        self.key_up(name)

    def key_down(self, name, tap=False, force=False):
        if name in self.held:
            return
        self.held.add(name)
        self.g.latest()
        if name in self.pause_keys:
            at = self.g.press("esc" if name == "esc" else "space")
            n = len(self.g.hist)
            self.down_at[name] = at, at - self.g.vt.now, self.g.toggle(at), n
        else:
            self.down_at[name] = self.g.vt.now, 0.0, None, None

    def key_up(self, name):
        I.NullInput.key_up(self, name)
        if name not in self.down_at:
            return
        at, delay, te, n = self.down_at.pop(name)
        lost = self.g.vt.now + delay < (te or self.g._render(at))        # 松开了游戏还没再看过输入
        if lost:
            self.g.lost += 1
            self.g.lost_what.append(name)
        if te is None:
            if not lost and name not in self.pause_keys:
                self.g.key_seen(name, at)
        elif lost:
            del self.g.hist[n:]                               # 这一下不算；还按着的另一个键重新算
            for k, (at2, d2, _, n2) in list(self.down_at.items()):
                if n2 is not None and n2 > n:
                    m = len(self.g.hist)
                    self.down_at[k] = at2, d2, self.g.toggle(at2), m

    def touch_tap(self, x, y, toggles_pause=False, force=False):
        if toggles_pause:
            self.g.toggle(self.g.vt.now)
        elif self.g.rng.random() < (0.5 if self.g._stall(self.g.vt.now) else self.g.m.get("lose", 0)):   # 卡住时三下落在一起，点单位那一下认不认说不准
            self.g.lost_what.append("点单位")
        else:
            self.g.see(self.g.vt.now, "menu")

    def down(self, x, y, force=False):
        self.g.see(self.g.vt.now, "drag")

    def up(self, x, y):
        self.g.see(self.g.vt.now, "dir")

    def click(self, x, y, hold_ms=40):
        self.g.ready_at = None
        self.g.see(self.g.vt.now, "plain")

    def drag(self, a, b, ms=300, steps=20):
        t = self.g.vt.now
        self.g.vt.sleep(ms / 1000)
        st = self.g._stall(t)
        if st and st[1] >= self.g.vt.now or self.g.rng.random() < self.g.m.get("lose", 0):   # 整下都落在卡住那一段里
            self.g.lost_what.append("划朝向")
        elif self.g.view_at(self.g._render(t)) == "dir":
            self.g.see(self.g.vt.now, "plain")


def one(path, m, seed, lags=None, hold=None):
    names = Names.default()
    ax = AX.load(path, names)
    stage = load_stage(ax.level_id)
    errs, _ = check_axis(ax, stage, names)
    if errs:
        return {"result": "轴检查没过：" + errs[0], "groups": []}, None, []
    vt = VT()
    E.time = I.time = vt
    logs = []
    try:
        g = (LiveGame if m.get("pics") else Game)(vt, m, random.Random(seed))
        s = E.Settings(fast_drag=True, min_gap_ms=max(9.0, math.ceil(1000 / min(m.get("think", m["hz"]), 120))), save_shots=False,
                       **m.get("settings", {}))
        ex = E.Executor(ax, stage, g, (LiveInput if m.get("pics") else SimInput)(g), None, s, names, logs.append, size=(1920, 1080),
                        info={"game_settings": {"server": "模拟", "fps": m.get("think", m["hz"]), "vsync": False}})
        if lags and hasattr(ex, "use_lags"):
            ex.use_lags(lags)
        if hold and hasattr(ex, "use_hold"):
            ex.use_hold(hold)
        step, wrong = ex._step_to, []

        def checked(target, cur):
            f = step(target, cur)
            vt.sleep(0.3)                                     # 画面、按键都落定以后游戏真正停在第几帧
            real, p = g._frame_at(vt.now)
            if int(real) != f or not p:
                wrong.append((target, f, int(real), p))
            return f
        ex._step_to = checked
        rep = ex.run()
        rep["wrong"] = wrong
        return rep, ex, logs
    finally:
        E.time = I.time = REAL
