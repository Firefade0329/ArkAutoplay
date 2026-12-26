"""涤墨实战检查点。只认画面，发不发输入由执行器决定。"""
from __future__ import annotations

import re
import time

import numpy as np

from arkautoplay.hud import Hud
from arkautoplay.inputs import Abort
from arkautoplay.logtext import Detail
from arkautoplay.paths import setup_ruler_path

setup_ruler_path()

DIMO = "level_crisis_v2_05-01"
MENU_WAIT_S = 4.0  # 打开菜单后最多等这么久认出重开菜单。真机按 V 后菜单 1～2 秒才出来，原来的 1.8 秒等不到（2026-12-20）


def parse_groups(text, count):
    """组号从 1 开始。空白表示不开，不能把非法值静默改成别的点。"""
    if not text.strip():
        return ()
    if not re.fullmatch(r"\s*[0-9]+(?:(?:\s*[,，、]\s*|\s+)[0-9]+)*\s*", text):
        raise ValueError("检查点填组号，多个用逗号隔开，例如 25，56")
    groups = tuple(int(x) for x in re.findall(r"[0-9]+", text))
    if not (1 <= groups[0] and groups[-1] <= count) or any(a >= b for a, b in zip(groups, groups[1:])):
        raise ValueError(f"检查点要从小到大填 1 到 {count} 的组号，不能重复")
    return groups


class LossBadge:
    """掉耐久时画面上方、耐久数字右边的红标（盾牌、叉、−N）。只看固定几行的颜色，不认数字（用户 2026-12-24）。
    826 张实机截图：有红标的 20 张底色都是 (164, 0, 0)，没有红标的一张都不像。录像里红标出来以后一直挂着，没见它消失。每张画面都看，看到过就记住。"""

    RED = (164, 0, 0)
    # 参考单位：红标里的上、中、下三行，和贴着它外面的上下两行。红标上边有一道半透明的边（21～22.5），数字从 24.5 左右开始，
    # 最上面那行要落在这中间：原来的 22.6 在 1080p、缩放 100% 正好压着边，认不出来（拿 1440p 真录像缩出来量的）
    ROWS = (23.6, 31.6, 41.2, 14.5, 49.5)
    NEED = 2                                                  # 连着几张不同的画面都像才算，一闪而过的不算

    def __init__(self, w, h, ui):
        from ark_costruler.types import Rect

        self.size, self.ui = (w, h), ui
        k = Hud(w, h, ui).k
        x0 = w // 2 + round(290 * k)
        self.rows = tuple(Rect(x0, int(y * k), round(70 * k), 1) for y in self.ROWS)
        self.hits, self._last = 0, (None, False)              # _last：上一次看的是哪张画面、像不像
        self.first_frame = None                               # 连着看到红标的第一张图对应的轴上时钟读数
        self.lost = False                                     # 时钟线程写，执行器线程读

    def sample(self, frame, drawn=None, at=None):
        """时钟的同一张画面，只读小块。切换 UI 缩放时上一张缓存可能没有这些行：不算。
        drawn：这张画面是什么时候画的（WGC 的 last_new_s）。游戏没画新的时截图给的还是上一张，同一张不算第二次（Dot 2026-12-25）。"""
        from ark_costruler.core.color import extract_row_rgb

        if drawn and drawn == self._last[0]:
            return self._last[1]
        seen = False
        if (frame.width, frame.height) == self.size:
            rows = [extract_row_rgb(frame, roi) for roi in self.rows]
            seen = all(len(row) == self.rows[0].width for row in rows) and self._badge(rows)
        self.hits, self._last = self.hits + 1 if seen else 0, (drawn, seen)
        if self.hits == 1 and not self.lost:
            self.first_frame = at
        if self.hits >= self.NEED:
            self.lost = True
        return seen

    def read(self, img):
        if img is None or img.shape[:2] != self.size[::-1]:
            return False
        return self._badge([img[r.y, r.x:r.right] for r in self.rows])

    def _badge(self, rows):
        px = np.asarray([list(row) for row in rows], dtype=np.int32)
        red = (abs(px - self.RED) <= (30, 40, 40)).all(axis=2).mean(axis=1)
        white = (px[1].min(axis=1) > 200).mean()              # 中间那行压着白色的盾牌和数字
        # 上下两行几乎全红、中间红底白字，外面两行不红（整片发红的特效不算）
        return bool(min(red[0], red[2]) >= 0.7 and red[1] >= 0.3 and white >= 0.03 and red[3:].max() <= 0.1)


def gear_point(img, ui):
    k = Hud(img.shape[1], img.shape[0], ui).k
    return round(119*k), round(79*k)


def gear_visible(img, ui):
    """战斗左上角齿轮，有灰白的外圈、暗的中心和背景。"""
    k = Hud(img.shape[1], img.shape[0], ui).k
    x, y = gear_point(img, ui)
    a = np.arange(12) * np.pi / 6
    def ring(radius):
        return img[y + np.rint(radius*k*np.sin(a)).astype(int), x + np.rint(radius*k*np.cos(a)).astype(int)]
    rim = ring(23).astype(int)
    return (np.count_nonzero((rim.min(axis=1) > 98) & (np.ptp(rim, axis=1) < 40)) >= 8
            and ring(7).mean() + 41 < rim.mean() and ring(46).mean() + 35 < rim.mean())


def restart_point(img, ui):
    h, w = img.shape[:2]
    return w//2, round(h/2 - 40 * Hud(w, h, ui).k)


def restart_visible(img, ui):
    """只认三个图标齐全的暂停菜单。中间双分隔线对称，继续在左，重开居中，退出在右。"""
    h, w = img.shape[:2]
    k = Hud(w, h, ui).k
    def box(x1, y1, x2, y2):
        return img[h//2+round(y1*k):h//2+round(y2*k), w//2+round(x1*k):w//2+round(x2*k)]

    for pos in (-130, 130):
        strip = box(pos-5, -94, pos+5, 65)
        if (strip.min(axis=2) > 130).mean(axis=0).max() < 0.87:
            return False
    for pos in (-191, -92, 92, 191):
        if box(pos-10, -85, pos+10, 32).mean() > 95:
            return False
    def bright(x, y):
        return box(x-4, y-4, x+4, y+4).min(axis=2).mean() > 133
    # 鼠标可能盖住一小块，但不可以只有两边的图标。
    return (bright(-322, -40) and bright(-284, -40) and not bright(-284, -82)
            and bright(265, -40) and bright(265, -72)
            and sum(bright(x, y) for x, y in ((-12, -80), (-50, -43), (-20, -3), (39, -48))) >= 3)


class Checkpoints:
    """一次实战一份。最后一个检查点以前看到掉耐久的红标就停下重开：和按 Delete 一样，执行器每次查急停时顺便看（check），
    停下以后由面板点“重新开始”（restart.key_restart）。"""

    def __init__(self, ex, allowed, notify, attempt):
        self.ex, self.allowed, self.notify = ex, allowed, notify
        self.last = ex.s.checkpoints[-1]
        self.until = ex.target_of(ex.groups[self.last - 1][0])
        self.probe = None
        self.detail = ex.info["checkpoints"] = dict(attempt=attempt, until=self.until, reached=[])

    def _watch(self):
        self.probe = self.ex.clock.life_probe = LossBadge(*self.ex._wh(), self.ex.s.ui_percent)

    def start(self, start):
        if start >= self.last:
            self.ex.log("已过最后一个检查点，本局不再主动重开")
            return
        self._watch()
        self.ex.log(f"第 {self.detail['attempt']} 局，第 {self.last} 组前监看掉耐久（画面上方的红标）")

    def stop(self):
        if self.probe is not None and self.ex.clock.life_probe is self.probe:
            self.ex.clock.life_probe = None
        self.probe = None

    def reached(self, group, frame):
        if group not in self.ex.s.checkpoints:
            return
        final = group == self.last
        if final:
            self.check()                                      # 最后一次读钟时可能才确认前一帧的红标
            self.stop()
        self.detail["reached"].append(dict(group=group, frame=frame))
        msg = f"第 {self.detail['attempt']} 局，已到第 {group} 组"
        if final:
            msg += "。本局不再主动重开，继续照轴打"
        self.ex.log(msg)
        self.notify(msg)

    def check(self):
        """看到过红标就停下，结束码 life_restart。许可没了（窗口、轴变了）只记一句，不再监看。"""
        if self.probe is None:
            return
        if self.probe.ui != self.ex.s.ui_percent:
            self._watch()
            return
        if not self.probe.lost:
            return
        at = self.probe.first_frame
        if at is None:
            at = self.ex.clock.latest().frame
        if at is not None and at >= self.until:               # 已经到点，可能还在确认暂停，reached 尚未调用
            self.stop()
            return
        if not self.allowed():
            self.stop()
            self.ex.log("看到掉耐久，可许可已失效（窗口、前台或轴设置变了），不重开")
            return
        self.detail["loss_at"] = at
        self.stop()
        raise Abort(f"掉耐久（时钟第 {at} 帧）：重开这一关", "life_restart")

    def explains(self, wait_s=0.3):
        """时钟倒退停下时：是不是掉耐久闹的。掉耐久那一下上方整条闪红，碰上印章条走到底，时钟会错读一张
        （真机 2026-12-24：660 → 165），而红标可能晚一两张画面才看得出。最多等 wait_s 秒，急停不等。"""
        end = time.perf_counter() + wait_s
        while self.probe is not None and not self.ex.stop_event.is_set():
            try:
                self.check()
            except Abort as e:
                return e
            if time.perf_counter() >= end:
                break
            time.sleep(0.01)
        return None


def click_restart(ex, ui, size, allowed):
    # 系统菜单切掉了战斗时钟，只有这一次菜单点击以连续两张菜单图代替战斗读数。
    # 每次移动、按下、松开仍由 PcInput 检查前台与急停，失败绝不连点或点继续。
    t0 = time.perf_counter()
    deadline = t0 + MENU_WAIT_S
    seen = None
    # 没确认时要知道看到了什么（2026-12-20 真机一次没确认，日志里什么都没有）：每张图记一笔，最后一张存下来
    tally = {"shots": 0, "no_image": 0, "menu": 0, "battle": 0, "stale": 0, "not_idle": 0}
    last = {}
    img = None
    why = "超时"
    while time.perf_counter() < deadline:
        ex._sleep(65)
        t = time.perf_counter()
        if not allowed():
            why = "许可失效（窗口、前台或轴设置变了）"
            break
        img = ex.grab_menu() if ex.grab_menu else ex._shot()
        if img is None and ex.grab_menu:
            tally["no_image"] += 1
            seen = None
            continue
        if img is None or img.shape[:2] != size[::-1]:
            why = "截图为空或画面大小变了"
            break
        tally["shots"] += 1
        # 还在战斗、钟没有继续刷新时，不能只凭一张像菜单的截图往屏幕中央点。
        r = ex.clock.latest()
        age = time.perf_counter() - r.t
        menu = bool(restart_visible(img, ui))                 # numpy 的真假写进明细会变成文字
        tally["menu"] += menu
        tally["battle"] += bool(r.in_battle)
        tally["stale"] += age > ex.s.fresh_s
        tally["not_idle"] += r.source != "idle"
        last = {"menu": menu, "in_battle": r.in_battle, "source": r.source, "frame": r.frame, "age_s": round(age, 2),
                "at_s": round(t - t0, 2)}
        matches = not r.in_battle and r.source == "idle" and age <= ex.s.fresh_s and menu
        if seen is not None and matches and r.t > seen:
            ex._check_stop()
            if not allowed() or time.perf_counter() > min(deadline, min(t, r.t) + ex.s.fresh_s):
                why = "确认后许可失效或读数过期"
                break
            ex.inp.click(*restart_point(img, ui))
            ex.info["restart_menu"] = dict(tally, confirmed_s=round(t - t0, 2))
            ex.log(Detail(f"  {t - t0:.1f} 秒后连续两张图认出重开菜单"))
            return
        seen = r.t if matches else None
    ex.info["restart_menu"] = dict(tally, why=why, last=last, waited_s=round(time.perf_counter() - t0, 2))
    ex.log(f"  没确认重开菜单（{why}，等了 {time.perf_counter() - t0:.1f} 秒）：截图 {tally['shots']} 张、拿不到新图 {tally['no_image']} 次，"
           f"认出菜单 {tally['menu']} 张，时钟说在战斗 {tally['battle']} 次、来源不是 idle {tally['not_idle']} 次、读数过期 {tally['stale']} 次；"
           f"最后一张：菜单{'认出' if last.get('menu') else '没认出'}，时钟 {last.get('source')}（在战斗 {last.get('in_battle')}，"
           f"第 {last.get('frame')} 帧，{last.get('age_s')} 秒前）")
    if img is not None:
        ex._save(img, "restart_menu")
    raise Abort("未能确认重开菜单或许可已失效，没有点重新开始，请手动核对", "step")
