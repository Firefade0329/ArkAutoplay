"""从时钟读数里认“新的一局开始了”，和“暂停菜单关掉了、还是原来那一局”。报轴（caller.py）和面板的“重开自动接上”共用。

依据是真机上存下来的时钟记录（2026-12-09、12-12、12-13，几台电脑）：
- 打开暂停菜单、作战失败、重开：费用尺先退回费用条读大约 0.17 秒（帧变成“费用 × 30”，比如 3928 → 840），然后说不在战斗；
- 真的新一局（8 次）：不在战斗 6 秒左右（最短 5.78），然后停在第 0 帧至少 1.42 秒（开局动画），再开始走；
- 同一局里中断了又接上（3 次，推断两次是开关暂停菜单）：第 0 帧最多闪 0.18 秒，马上变成印章条的位置。印章条 1200 帧（40 秒）一圈，菜单打开时费用尺把圈数忘了，
  所以读到的是“原来的帧除以 1200 的余数”。
所以认新的一局看“第 0 帧站住了 0.5 秒”，不看“帧变小了”：看帧变小会把关菜单当成重开，实战里就从第 1 组乱打了。
"""
from __future__ import annotations

CYCLE = 1200                        # 印章条一圈多少帧
OUT_S = 1.0                         # 不在战斗至少这么久，才可能是新的一局
ZERO_FRAMES = 2                     # 第 0～2 帧都算“在开局”
ZERO_S = 0.5                        # 开局要站住这么久（关菜单最多闪 0.18 秒；真的开局至少 1.4 秒，剩下的时间够程序开始跑）
SETTLE_S = 0.6                      # 接回原来那一局：读数连续这么久才算数（刚读回来可能差几帧：真机 455 → 462）。比 ZERO_S 长：新的一局先认
SETTLE_LONG_S = 3.0                 # 只有费用条可读、或者和原来的帧对不上时要等更久：开关菜单、结算画面上会短暂读出假的帧（最长一次 1.6 秒）
BACK_SLACK = 10                     # 接回时允许比原来少几帧（同上）
MAX_SPEED = 2.5                     # 时钟最快每秒涨 30 × 这个数，再快就当读错


class RoundWatch:
    """一直喂读数；新的一局开始时 feed 返回一次 True。"""

    def __init__(self):
        self._out = None                                      # 从什么时候起不在战斗
        self._ready = False                                   # 不在战斗够久了，等第 0 帧
        self._zero = None                                     # 从什么时候起停在第 0 帧

    def feed(self, r):
        if not r.in_battle or r.frame is None:
            self._zero = None
            if self._out is None:
                self._out = r.t
            if r.t - self._out >= OUT_S:
                self._ready = True
            return False
        self._out = None
        if not 0 <= r.frame <= ZERO_FRAMES:
            self._zero = None
            return False
        if self._zero is None:
            self._zero = r.t
        if self._ready and r.t - self._zero >= ZERO_S:
            self._ready = False
            return True
        return False


class FrameTrack:
    """给人看的帧：重开就从 0 数，开过暂停菜单就接回原来的位置，读不准的时候给 None。

    feed 返回 (帧, 事件)。事件：new 新的一局；back 接回原来那一局；join 第一次接上（半路开始看）；lost 刚刚读不准了；"" 没事。"""

    def __init__(self):
        self.rounds = RoundWatch()
        self.frame = None                                     # 最后一次读准的帧
        self.t = None
        self.base = 0                                         # 费用尺忘掉的圈数 × 1200
        self.synced = False
        self._cand = None                                     # (第一次读到的时刻, 最近的帧, 最近的时刻)

    def feed(self, r):
        if self.rounds.feed(r):
            return self._sync(r, 0, "new")
        ok = r.in_battle and r.frame is not None and r.frame >= 0
        if self.synced:
            if ok and self.frame - 1 <= r.frame + self.base <= self._reach(self.frame, self.t, r.t):
                self.frame, self.t = r.frame + self.base, r.t
                return self.frame, ""
            self.synced, self._cand = False, None
            return None, "lost"
        if not ok:
            self._cand = None
            return None, ""
        c = self._cand
        if c is None or not c[1] - 1 <= r.frame <= self._reach(c[1], c[2], r.t):
            c = (r.t, r.frame, r.t)
        self._cand = (c[0], r.frame, r.t)
        held = r.t - c[0]
        if r.source != "fake" and held < (SETTLE_S if r.source.startswith("orange") else SETTLE_LONG_S):
            return None, ""
        if self.frame is None:
            return self._sync(r, 0, "join")
        base = max(0, -((r.frame + BACK_SLACK - self.frame) // CYCLE)) * CYCLE       # 加几圈才不比原来的帧小
        if r.frame + base <= self._reach(self.frame, self.t, r.t):
            return self._sync(r, base, "back")
        return self._sync(r, 0, "new") if held >= SETTLE_LONG_S else (None, "")      # 加圈以后快得不可能：没看到开局的新一局

    @staticmethod
    def _reach(frame, t, now):
        return frame + (now - t) * 30.0 * MAX_SPEED + 15

    def _sync(self, r, base, what):
        self.base, self.synced, self._cand = base, True, None
        self.frame, self.t = r.frame + base, r.t
        return self.frame, what
