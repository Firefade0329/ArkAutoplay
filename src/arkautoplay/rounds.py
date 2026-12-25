"""从时钟读数里认“新的一局开始了”，和“暂停菜单关掉了、还是原来那一局”。报轴（caller.py）和面板的“重开自动接上”共用。

依据是真机上存下来的时钟记录（2026-12-09、12-12、12-13，都是 1080p 的开局），加上队友录像里的一次 1440p 重开：
- 打开暂停菜单、作战失败、重开：费用尺先退回费用条读大约 0.17 秒（帧变成“费用 × 30”，比如 3928 → 840），然后说不在战斗；
- 真的新一局（8 次）：不在战斗 6 秒左右（最短 5.78），然后停在第 0 帧至少 1.42 秒（开局动画），再开始走。有一次第 0 帧先站了
  0.50 秒、断了 0.2 秒，再站住 2.7 秒。1440p 那次（从录像上量的）不在战斗只有 4.5 秒左右，第 0 帧站了 1.6 秒左右；
- 同一局里中断了又接上（3 次，推断两次是开关暂停菜单）：第 0 帧最多闪 0.18 秒，马上变成印章条的位置。印章条 1200 帧（40 秒）
  一圈，菜单打开时费用尺把圈数忘了，所以读到的是“原来的帧除以 1200 的余数”。
所以认新的一局看“第 0 帧站住了”，不看“帧变小了”：看帧变小会把关菜单当成重开。

有一种情况从读数上分不出来：原来那一局正好停在 1200 的整数倍附近，关掉菜单读到的也是第 0 帧。这时照新的一局报，但 sure = False；
实战只在 sure 时才自动开始（外部审计 2026-12-13 A04：拿不准的一律只当提示，不当许可）。
"""
from __future__ import annotations

from arkautoplay.clock import MAIN, SURE

CYCLE = 1200                        # 印章条一圈多少帧
OUT_S = 3.0                         # 费用尺明确说不在战斗、一直这么久，才可能是新的一局
ZERO_FRAMES = 2                     # 第 0～2 帧都算“在开局”
ZERO_S = 0.8                        # 开局要一直站住这么久（真的开局至少 1.42 秒，剩下的时间够程序开始跑；断开过的那次先站了 0.50 秒）
READY_S = 3.0                       # 离开“不在战斗”以后这么久还没站住第 0 帧，就不等了
OTHER_S = 0.2                       # 读到别的帧超过这么久：是战斗中途，不是开局（加载时会一闪而过别的数，最长 0.1 秒）
GAP_S = 0.5                         # 两次读数隔得比这久：中间发生了什么不知道，从头看起
SETTLE_S = 0.6                      # 接回原来那一局：读数连续这么久才算数（刚读回来可能差几帧：真机 455 → 462）
SETTLE_LONG_S = 3.0                 # 只有费用条可读、或者和原来的帧对不上时要等更久：开关菜单、结算画面上会短暂读出假的帧（最长一次 1.6 秒）
BACK_SLACK = 10                     # 接回时允许比原来少几帧（同上）
NEAR_CYCLE = 12                     # 离整圈这么多帧以内，“关菜单”和“新的一局”分不开
SHORT_LOST_S = 3.0                  # 读不准的时间比这短：来不及重开（见过最快的不在战斗 4.5 秒），也走不满一圈
BLINK_S = 1.0                       # 只是读不到帧、这么久以内又在对得上的地方读到了：当没断过，不用再等站稳
MAX_SPEED = 2.5                     # 时钟最快每秒涨 30 × 这个数，再快就当读错


class RoundWatch:
    """一直喂读数；新的一局开始时 feed 返回一次 True。只认费用尺明确说的“不在战斗”（idle）：
    截图出错、读数过期、战斗里读不到帧都不算，碰到就从头看起。"""

    def __init__(self):
        self._t = None                                        # 上一次读数的时刻
        self._clear()

    def _clear(self):
        self._out = None                                      # 从什么时候起不在战斗
        self._ready = None                                    # 不在战斗够久了；最近一次还不在战斗是什么时候
        self._zero = None                                     # 从什么时候起停在第 0 帧
        self._other = None                                    # 从什么时候起读到别的帧

    def feed(self, r):
        if r.t == self._t:
            return False                                      # 还是上一次那个读数
        if self._t is not None and r.t - self._t > GAP_S:
            self._clear()
        self._t = r.t
        if not r.in_battle and r.source == "idle":
            self._zero = self._other = None
            if self._out is None:
                self._out = r.t
            if r.t - self._out >= OUT_S:
                self._ready = r.t
            return False
        if r.frame is None:
            self._clear()
            return False
        self._out = None
        if not 0 <= r.frame <= ZERO_FRAMES:
            self._zero = None
            if self._other is None:
                self._other = r.t
            if r.t - self._other >= OTHER_S:
                self._ready = None
            return False
        self._other = None
        if self._zero is None:
            self._zero = r.t
        if self._ready is None or r.t - self._zero < ZERO_S:
            return False
        fresh = self._zero - self._ready <= READY_S
        self._ready = None
        return fresh


class FrameTrack:
    """给人看的帧：重开就从 0 数，开过暂停菜单就接回原来的位置，读不准的时候给 None。

    feed 返回 (帧, 事件)。事件：new 看着它开局的新一局；guess 没看到开局，可帧和原来那一局怎么也对不上（多半是新的一局，也可能是结算
    画面上假的数，sure 总是 False）；back 接回原来那一局；join 第一次接上（半路开始看）；lost 刚刚读不准了；"" 没事。
    sure：这次接上有没有把握。False 时帧可能差整圈（40 秒的倍数），或者分不清是不是新的一局。
    cycle：关掉暂停菜单以后，费用尺读到的帧和原来的差几圈，一圈多少帧。没有印章条的关是 None：那边的时钟自己记着帧，
    菜单关掉以后接着数，是不是新的一局也由它分（费用尺 core/cost_clock.py 的 goes_on）。"""

    def __init__(self, cycle=CYCLE):
        self.cycle = cycle
        self.rounds = RoundWatch()
        self.frame = None                                     # 最后一次读准的帧
        self.t = None
        self.base = 0                                         # 费用尺忘掉的圈数 × 1200
        self.synced = False
        self.sure = True
        self._at_start = False
        self._blink = False                                   # 断了以后只是读不到，没读出过对不上的帧
        self._cand = None                                     # (第一次读到的时刻, 第一次的帧, 最近的帧, 最近的时刻)

    def feed(self, r):
        if self.rounds.feed(r):
            # 第一次开局就停在 0～2 帧时，关菜单回原帧也满足开局判据。
            near = self.cycle and self.frame is not None and self.frame >= self.cycle - NEAR_CYCLE and \
                min(self.frame % self.cycle, -self.frame % self.cycle) <= NEAR_CYCLE
            return self._sync(r, 0, "new", not (near or self._at_start))
        ok = r.in_battle and r.frame is not None and r.frame >= 0
        if ok and r.source in SURE and r.frame > ZERO_FRAMES:
            self._at_start = False                            # 看过后面的印章帧，不能拿上次开局的 0 当结束帧
        fits = ok and self.frame is not None and self.frame - 1 <= r.frame + self.base <= self._reach(self.frame, self.t, r.t)
        if fits and (self.synced or self._blink and r.t - self.t <= BLINK_S):
            self.synced, self.frame, self.t = True, r.frame + self.base, r.t
            return self.frame, ""
        if self.synced:
            self.synced, self._blink, self._cand = False, not ok, None
            return None, "lost"
        self._blink = self._blink and not ok
        if not ok:
            self._cand = None
            return None, ""
        c = self._cand
        if c is None or not c[2] - 1 <= r.frame <= self._reach(c[2], c[3], r.t):
            c = (r.t, r.frame, r.frame, r.t)
        self._cand = c = (c[0], c[1], r.frame, r.t)
        held = r.t - c[0]
        # 从第 0 帧附近开始的多等一会儿：让 RoundWatch 先认是不是新的一局
        need = SETTLE_LONG_S if r.source not in MAIN else max(SETTLE_S, ZERO_S + 0.2 if c[1] <= ZERO_FRAMES else 0)
        if r.source != "fake" and held < need:
            return None, ""
        if self.frame is None:
            return self._sync(r, 0, "join", r.source == "fake" or (r.frame <= self.cycle // 2 if self.cycle else not r.flaky))
        # 加几圈才不比原来的帧小
        base = max(0, -((r.frame + BACK_SLACK - self.frame) // self.cycle)) * self.cycle if self.cycle else 0
        if (self.cycle or c[1] >= self.frame - BACK_SLACK) and r.frame + base <= self._reach(self.frame, self.t, r.t):
            still = c[1] + base - self.frame <= BACK_SLACK    # 一读回来就是原来停着的位置：开关菜单就是这样
            return self._sync(r, base, "back", still or c[0] - self.t <= SHORT_LOST_S)
        # 加圈以后快得不可能：没看到开局的新一局
        return self._sync(r, 0, "guess", False) if held >= SETTLE_LONG_S else (None, "")

    @staticmethod
    def _reach(frame, t, now):
        return frame + (now - t) * 30.0 * MAX_SPEED + 15

    def _sync(self, r, base, what, sure):
        self.base, self.synced, self._cand, self.sure = base, True, None, sure
        self.frame, self.t = r.frame + base, r.t
        self._at_start = self.frame <= ZERO_FRAMES
        return self.frame, what
