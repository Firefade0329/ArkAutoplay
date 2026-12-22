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
REVIEW_MARGIN = 12  # 距执行器按暂停的触发点至少留出这些游戏帧。二倍速时 12 帧约 200 毫秒。
REVIEW_GAP_S = 0.25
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


class LifeProbe:
    """耐久红字中心在屏幕中线右约 178 个参考单位。只取几行，遮挡、缺笔不猜。"""

    def __init__(self, w, h, ui):
        from ark_costruler.types import Rect

        self.size, self.ui = (w, h), ui
        k = Hud(w, h, ui).k
        x0 = w // 2 + round(165 * k)
        width = round(27 * k)
        self.rows = tuple(Rect(x0, round(y*k), width, 1) for y in (35, 39, 45, 49, 52, 56))
        self.cols = (np.arange(width) + x0 - w // 2) / k - 178.5

    def sample(self, frame):
        """时钟的同一张画面，只读小块。切换 UI 缩放时上一张缓存可能没有这些行。"""
        from ark_costruler.core.color import extract_row_rgb

        if (frame.width, frame.height) != self.size:
            return None
        rows = [extract_row_rgb(frame, roi) for roi in self.rows]
        if any(len(row) != self.rows[0].width for row in rows):
            return None
        return self._digit(rows)

    def read(self, img):
        if img is None or img.shape[:2] != self.size[::-1]:
            return None
        return self._digit([img[r.y, r.x:r.right] for r in self.rows])

    def _digit(self, rows):
        r, g, b = np.asarray([list(row) for row in rows], dtype=np.int32).transpose(2, 0, 1)
        red = (r > 104) & (100*r > 132*g) & (100*r > 127*b)
        if not red.any(axis=1).all() or red[:, abs(self.cols) > 11].any():
            return None
        # 上下各看一笔，区分 3 的右弧、2 的左下斜笔和 1 的竖线。
        left, mid, right = [red[:, mask].any(axis=1) for mask in
                            (self.cols < -4, abs(self.cols) <= 3.5, self.cols > 4)]
        if left[1] and right[1] and not mid[1] and mid[2] and mid[5]:
            if right[3] and not left[3] and left[4] and right[4] and not mid[4]:
                return 3
            if left[4] and not right[4] and left[5] and right[5] and not right[3]:
                return 2
        if mid.all() and not right.any() and not left[2:].any() and red[2:].sum(axis=1).max() <= len(self.cols)*0.27:
            return 1
        return None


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
    """一次实战一份。只在等待、组间检查，不打断拖卡、选人或步进的成对输入。"""

    def __init__(self, ex, allowed, notify, attempt):
        self.ex, self.allowed, self.notify = ex, allowed, notify
        self.last = ex.s.checkpoints[-1]
        self.until = ex.target_of(ex.groups[self.last - 1][0])
        self.probe = None
        self.full_at = None
        self.last_sample = None
        self.next_review = 0.0
        self._failed_key = None
        self._retry_at = self._retry_gap = 0.0
        self.detail = ex.info["checkpoints"] = dict(attempt=attempt, until=self.until, reached=[])

    def start(self, start):
        ex = self.ex
        if start >= self.last:
            ex.log("已过最后一个检查点，本局不再主动重开")
            return
        self.probe = LifeProbe(*ex._wh(), ex.s.ui_percent)
        ex.clock.life_probe = self.probe
        ex.log(f"第 {self.detail['attempt']} 局，第 {self.last} 组前监看耐久。先要读到 3 才判漏")

    def stop(self):
        if self.probe is not None and self.ex.clock.life_probe is self.probe:
            self.ex.clock.life_probe = None
        self.probe = None

    def reached(self, group, frame):
        if group not in self.ex.s.checkpoints:
            return
        final = group == self.last
        if final:
            self.stop()
        self.detail["reached"].append(dict(group=group, frame=frame))
        msg = f"第 {self.detail['attempt']} 局，已到第 {group} 组"
        if self.full_at is None:
            msg += "，未确认过耐久 3"
        if final:
            msg += "。本局不再主动重开，继续照轴打"
        self.ex.log(msg)
        self.notify(msg)

    def _usable(self, r):
        return (r.in_battle and r.source == "orange_seal" and r.frame is not None
                and 0 <= r.frame < self.until and time.perf_counter() - r.t <= self.ex.s.fresh_s)

    def _room(self, r, trigger):
        # 读数是截图时的。按执行器允许的最高帧速折算已经过去的时间。
        age = max(0.0, time.perf_counter() - r.t)
        return trigger - r.frame > REVIEW_MARGIN + age * 30 * self.ex.s.max_clock_speed

    def observe(self, r, *, trigger=None):
        ex = self.ex
        if self.probe is None or r.t == self.last_sample or not self._usable(r):
            return
        self.last_sample = r.t
        if self.probe.ui != ex.s.ui_percent:
            self.probe = LifeProbe(*ex._wh(), ex.s.ui_percent)
            ex.clock.life_probe = self.probe
            self.full_at = None
            return
        if r.life == 3:
            self._failed_key = None
            if self.full_at is None:
                self.full_at = self.detail["full_at"] = r.frame
                ex.log(f"第 {r.frame} 帧，读到耐久 3，开始判漏")
            return
        if self.full_at is None or r.life not in (1, 2) or r.frame <= self.full_at:
            return
        # 提前量已算进 trigger。临近暂停仍收耐久 3，但不核对轴文件、截整图或点齿轮。
        trigger = self.until if trigger is None else min(trigger, self.until)
        if r.paused is not False or r.t < self.next_review or not self._room(r, trigger):
            return
        key = (trigger, r.life)
        if self._failed_key == key and r.t < self._retry_at:
            return
        t = time.perf_counter()
        self.next_review = t + REVIEW_GAP_S
        if not self.allowed() or not self._room(r, trigger):
            return
        img = ex._shot()
        ui = ex.s.ui_percent
        if self.probe.read(img) != r.life or not gear_visible(img, ui):
            # 同一段一直看不清才降到每秒一次。下一组或耐久又变了只受最小间隔限制。
            self._retry_gap = min(1.0, self._retry_gap * 2) if self._failed_key == key else REVIEW_GAP_S
            self._failed_key = key
            self._retry_at = t + self._retry_gap
            return
        self._failed_key = None
        if not self.allowed():
            return
        current = ex._gate("重开前核对战场")
        if (not self._usable(current) or current.life != r.life or current.paused is not False
                or not self._room(current, trigger)
                or time.perf_counter() - t > ex.s.fresh_s):
            return
        self.detail.update(loss_at=current.frame, life=r.life)
        ex._check_stop()
        ex.inp.click(*gear_point(img, ui))
        ex.log(f"第 {current.frame} 帧，耐久 3 → {r.life}，已点齿轮，核对重开菜单")
        click_restart(ex, ui, self.probe.size, self.allowed)
        self.detail["restart_clicked"] = True
        raise Abort("已点“重新开始”，等待确认下一局", "battle_over")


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
