"""费用尺时钟读真机出过错的情况（回归）。2026-12-18 起程序直接用费用尺的时钟，外面不再包一层；这里的毛病都在费用尺里修了。

队友真机（build-9af4f14，2026-12-09，1920×1080，界面缩放 100%）：暂停中部署，收尾时画面暗了约半秒，印章条和费用条
都读不到；恢复后两条和之前一模一样，当时费用尺把“费用条从 0 变回几像素”当成走了 1 帧，程序停在“继续前游戏不在暂停”。
这里用合成画面走一遍同样的过程（数值照他的时钟记录：印章条 400 像素、费用条 5 像素）。"""
import json
import os as _os, tempfile as _tf; _os.environ["ARK_COSTRULER_SETTINGS"] = _os.path.join(_tf.mkdtemp(prefix="arkautoplay-tests-"), "settings.json")  # noqa: E401,E702  不碰这台电脑真的费用尺设置（区服）
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from arkautoplay import clock as C  # noqa: E402

from ark_costruler.config import resolve_profile  # noqa: E402
from ark_costruler.core import clock as RC  # noqa: E402
from ark_costruler.core.clock import OrangeClock  # noqa: E402
from ark_costruler.core.costbar import CostBarFallback  # noqa: E402
from ark_costruler.core.engine import RulerEngine  # noqa: E402
from ark_costruler.types import Direction, Frame, Rect  # noqa: E402

WHITE, BLACK = (255, 255, 255), (0, 0, 0)
ROI = Rect(x=0, y=0, width=162, height=5)


def bar_frame(white_px, t):
    """只有一条费用条的假画面：左边 white_px 个白像素。"""
    return Frame(width=162, height=5, timestamp_s=t, row_sampler=lambda _roi: [WHITE] * white_px + [BLACK] * (162 - white_px))


def steps(reader, widths):
    return [reader.observe_step(bar_frame(w, i / 60.0)).step_frames for i, w in enumerate(widths)]


class CostBarVanishing(unittest.TestCase):
    def test_vanish_and_return_unchanged_is_not_a_step(self):
        self.assertEqual(steps(CostBarFallback(ROI), [5, 5, 0, 0, 0, 5, 5]), [0, 0, 0, 0, 0, 0, 0])

    def test_everything_else_still_moves(self):
        for widths, want in (([5, 6, 8, 9], [0, 1, 1, 1]),                # 正常往前走
                             ([5, 0, 0, 8, 9], [0, 0, 0, 1, 1]),          # 消失期间真的走了：回来时更长
                             ([150, 0, 3, 9], [0, 1, 1, 1]),              # 接近满的地方回零（一点费用到手），再接着涨
                             ([40, 0, 0, 40, 46], [0, 0, 0, 0, 1]),       # 长的时候消失再回来
                             ([0, 0, 2, 4], [0, 0, 1, 1])):               # 开局从 0 涨起来
            self.assertEqual(steps(CostBarFallback(ROI), widths), want, widths)


class HudBlinkWhilePaused(unittest.TestCase):
    """整套时钟走一遍：暂停着 → 印章条和费用条都读不到 26 次 → 原样回来。"""

    def run_clock(self, make_costbar):
        profile = resolve_profile("pc_1080p", None)
        lut, alt = RulerEngine._load_profile_luts(profile)
        seal, cost = profile.alt_ui_scale.seal_bar_roi, profile.alt_ui_scale.cost_bar_roi   # 界面缩放 100% 的那一套位置
        img = np.zeros((1080, 1920, 3), np.uint8)
        img[:, :] = (7, 16, 18)
        img[seal.y:seal.y + seal.height, seal.x:seal.x + 398] = (126, 41, 8)           # 暂停时变暗的橙色填充
        img[seal.y:seal.y + seal.height, seal.x + 398:seal.x + 401] = (127, 127, 127)   # 游标
        img[cost.y:cost.y + cost.height, cost.x:cost.x + 5] = (187, 187, 187)           # 费用条 5 像素
        dark = np.zeros_like(img)
        meta = {"in_battle": True, "is_paused": True}
        clock = OrangeClock(profile, lut=lut, alt_lut=alt, costbar=make_costbar(profile.cost_bar_roi))
        out = []
        for i, pic in enumerate([img] * 60 + [dark] * 26 + [img] * 60):
            r = clock.tick(Frame(width=1920, height=1080, timestamp_s=100.0 + i / 60.0, pixels=pic, pixel_format="rgb", metadata=dict(meta)))
            out.append((r.total_frame, r.source.value, r.note, r.selected_px, r.costbar_px))
        return out

    def test_frame_does_not_change_across_the_blink(self):
        out = self.run_clock(lambda roi: CostBarFallback(roi, frames_per_dp=30))
        self.assertEqual(out[59][3:], (400, 5))                                     # 消失前：印章条 400、费用条 5
        self.assertEqual(out[70][2], "transient_full_occlusion")
        self.assertEqual(out[-1][3:], (400, 5))                                     # 回来后一模一样
        self.assertEqual(out[-1][0], out[59][0])                                    # 帧不变
        self.assertEqual(out[-1][1], "orange_seal")
        self.assertNotIn("costbar_assist_occlusion", [x[2] for x in out])


def plain_clock(profile, lut, alt):
    return OrangeClock(profile, lut=lut, alt_lut=alt, costbar=CostBarFallback(profile.cost_bar_roi))


def feed(rows, height, make, cycle=0, direction="rising"):
    """把一串原始读数喂给时钟，返回每次取样后的 (帧, 标注)。一行：(第一次, 最后一次取样的秒数, 次数, 暂停, 费用条像素, 候选像素, …)。
    第一行当作已经对准的起点。"""
    profile = resolve_profile("pc_1440p" if height == 1440 else "pc_1080p", None)
    lut, alt = RulerEngine._load_profile_luts(profile)
    clock = make(profile, lut, alt)
    cur, total, out = {}, clock.active_cost_roi.width, []
    clock.costbar._measure_white_px = lambda _f: (cur["r"][4], total)
    clock.battle_detector = SimpleNamespace(detect=lambda *_a, **_k: SimpleNamespace(in_battle=True, is_paused=bool(cur["r"][3])))
    clock.cursor_subpixel = SimpleNamespace(reset=lambda: None, observe_plateau=lambda *_a, **_k: SimpleNamespace(
        shifted_right=bool(cur["r"][7]) if len(cur["r"]) > 7 else False))
    with mock.patch.object(RC, "extract_row_rgb", lambda *_a, **_k: []), \
            mock.patch.object(RC, "extract_candidates", lambda *_a, **_k: list(cur["r"][5])):
        for i, r in enumerate(rows):
            for k in range(r[2]):
                cur["r"] = r
                t = r[0] + (r[1] - r[0]) * (k / (r[2] - 1) if r[2] > 1 else 0.0)
                if not out:
                    d, s = Direction(direction), clock.solver
                    s.fsm.direction, s.fsm.cycle, s.fsm.last_fill_px = d, cycle, r[5][0]
                    s._commit(s._make_solution(r[5][0], d, cycle))
                    clock.latest_frame = clock._last_master_frame = s.current_total_frame
                    clock._seen_valid_fill_this_battle = clock._was_in_battle = True
                    clock._last_timestamp_s, clock.costbar._last_white_px = t, r[4]
                    out.append((clock.latest_frame, "start"))
                    continue
                x = clock.tick(Frame(width=height * 16 // 9, height=height, timestamp_s=t, row_sampler=lambda _roi: []))
                out.append((x.total_frame, x.note))
    return out


class RealReadings(unittest.TestCase):
    """费用尺读真机原始读数（tests/data/clock_scenes.json）。这几段以前出过错，费用尺 2026-12-18
    修好后同步过来（外面包的几层都拿掉了，认不认、数不数全照费用尺自己的）。recorded 是当时电脑上读到的：
    digits_*：2560×1440，2026-12-13，橙色伤害数字盖在印章条上，当时对到数字上、帧一下多了 18 / 22，程序停在“时钟帧跳了”；
    blast_*：两台电脑的第 3713 帧，爆炸盖住印章条、程序正在一步一步走，当时停住那一下没数，印章条露出来才一次补 3；
    pause_drag_*：1920×1080，2026-12-17，三局都在第 3216 帧停住、部署最右边那张卡，费用条被拖着的卡盖住又露出来，当时读成
    3217，程序停在“部署前游戏不在暂停”；step_pause_assist：同一天另一局，步进停住那一下（停住后 0.016 秒）补的 1 帧是真的；
    reanchor_2x：国际服二倍速，1920×1080、界面缩放 90%，当时包着 GuardedSolver，真的印章条被挡了 7 秒，帧少算 70 后一下跳回。"""

    def setUp(self):
        self.scenes = json.loads((Path(__file__).parent / "data" / "clock_scenes.json").read_text(encoding="utf-8"))

    def play(self, name):
        sc = self.scenes[name]
        out = [x[0] for x in feed(sc["rows"], sc["height"], plain_clock, sc["cycle"], sc["direction"])]
        return out, [r[6] for r in sc["rows"] for _ in range(r[2])]

    @staticmethod
    def biggest_jump(frames):
        return max(b - a for a, b in zip(frames, frames[1:]))

    def test_drifting_damage_numbers_are_not_taken_for_the_seal_bar(self):
        for name, wrong, end in (("digits_a", 18, 2124), ("digits_b", 22, 3857)):
            out, recorded = self.play(name)
            self.assertEqual(self.biggest_jump(recorded), wrong, name)
            self.assertLessEqual(self.biggest_jump(out), 2, name)
            self.assertEqual(out[-1], end, name)                           # 印章条本身推出来的帧

    def test_each_step_under_an_explosion_is_one_frame(self):
        for name in ("blast_1440p", "blast_1080p"):
            out, recorded = self.play(name)
            self.assertEqual(self.biggest_jump(recorded), 3, name)
            self.assertEqual(self.biggest_jump(out), 1, name)
            self.assertEqual(out[-1], recorded[-1], name)

    def test_a_card_dragged_over_the_cost_bar_while_paused_is_not_a_frame(self):
        for name in ("pause_drag_a", "pause_drag_b", "pause_drag_c"):
            out, recorded = self.play(name)
            self.assertEqual(recorded[-1], 3217, name)
            self.assertEqual(out, [min(f, 3216) for f in recorded], name)  # 停在 3216，别的地方一帧不差

    def test_the_frame_a_step_ends_on_is_still_counted(self):
        out, recorded = self.play("step_pause_assist")
        self.assertEqual(out, recorded)

    def test_the_seal_bar_is_taken_back_at_double_speed_without_a_stop(self):
        out, recorded = self.play("reanchor_2x")
        self.assertEqual(self.biggest_jump(recorded), 70)
        self.assertEqual(out[-1], recorded[-1])
        self.assertLessEqual(self.biggest_jump(out), 15)                   # 17 毫秒内跳过约 16 帧程序才停（这段一开始就被挡，是 +10）

    def test_the_cost_bar_wrapping_to_zero_as_the_game_stops_is_one_frame(self):
        """外部审计 2026-12-13 A06：步进停住的那一下，费用条正好攒满、从头来过（读成 0 像素），要数这一帧。
        回来还是原来那么长、或者消失前离满还远的，是整条闪没了，不算。"""
        for height, scale in ((1080, False), (1080, True), (1440, False), (1440, True)):
            profile = resolve_profile("pc_1440p" if height == 1440 else "pc_1080p", None)
            full = (profile.alt_ui_scale.cost_bar_roi if scale else profile.cost_bar_roi).width

            def make(p, lut, alt, scale=scale):
                ck = plain_clock(p, lut, alt)
                if scale:
                    ck._apply_ui_scale(True)
                return ck
            px = self.bar_scaled(height, scale)

            def play(*stop, before=full - 4):
                rows = [(0.0, 0.1, 6, 0, before, [px]), (0.12, 0.2, 5, 0, before, [])]
                rows += [(0.22 + 0.1 * i, 0.3 + 0.1 * i, 5, 1, cb, []) for i, cb in enumerate(stop)]
                return [x[0] for x in feed(rows, height, make)]
            start = play(full - 4)[0]
            where = (height, scale)
            self.assertEqual(play(0)[-1], start + 1, where)                  # 真的回零：走了一帧
            self.assertEqual(play(1)[-1], start + 1, where)
            self.assertEqual(play(0, 0)[-1], start + 1, where)               # 一直停着：不再多数
            self.assertEqual(play(0, full - 4)[-1], start, where)            # 回来还是那么长：刚才是闪没了，退回去
            self.assertEqual(play(0, before=int(full * 0.83))[-1], start, where)   # 离满还远就没了：不是攒满

    @staticmethod
    def bar_scaled(height, scale):
        profile = resolve_profile("pc_1440p" if height == 1440 else "pc_1080p", None)
        lut, alt = RulerEngine._load_profile_luts(profile)
        lut = alt if scale else lut
        return min(range(1, lut.full_px), key=lambda px: abs(lut.lookup(px, Direction.RISING) - 600))


class SealClockUsesTheRulersClock(unittest.TestCase):
    def test_build_uses_the_rulers_own_clock(self):
        class Backend:
            name = "dummy"

            def start(self):
                pass

            def stop(self):
                pass

        for fpd in (None, 30):
            with mock.patch("ark_costruler.capture.registry.create_backend", return_value=Backend()):
                _profile, _backend, engine = C.SealClock(profile="pc_1080p", frames_per_dp=fpd, log=lambda *_: None)._build()
            self.assertEqual(type(engine.clock).__name__, "OrangeClock")                # 费用尺自己的时钟（2026-12-18）
            self.assertEqual(type(engine.clock.solver).__name__, "MonotonicSolver")
            if fpd is None:
                self.assertIs(type(engine.clock.costbar), CostBarFallback)
            else:
                self.assertIsInstance(engine.clock.costbar, CostBarFallback)
                # --fpd 只校准备用读数，印章主钟仍要用费用尺自己的计步。
                self.assertIs(type(engine.clock.costbar).observe_step, CostBarFallback.observe_step)
            self.assertEqual(engine.clock.costbar.frames_per_dp, 30)
            self.assertEqual(engine.clock.costbar.cost_bar_roi, engine.clock.active_cost_roi)

    def test_jp_window_title_reaches_the_ruler_backend(self):
        """日服客户端标题是“アークナイツ”（用户 2026-12-17）：费用尺的截图后端给了 hwnd 也按标题筛窗口，要把它传进去；
        profile 按窗口大小挑，不靠费用尺按标题找窗口。"""
        class Backend:
            name = "dummy"

            def start(self):
                pass

            def stop(self):
                pass

        with mock.patch("ark_costruler.capture.registry.create_backend", return_value=Backend()) as cb, \
                mock.patch("arkautoplay.winapi.client_rect", return_value=(0, 0, 2560, 1440)):
            profile, _backend, _engine = C.SealClock(hwnd=1234, log=lambda *_: None)._build()
        kw = cb.call_args.kwargs
        self.assertEqual(kw["hwnd"], 1234)
        self.assertIn("アークナイツ", kw["title_patterns"])
        self.assertIn("明日方舟", kw["title_patterns"])
        self.assertEqual(profile.name, "pc_1440p")
        from arkautoplay import capture
        self.assertIn("アークナイツ", capture.TITLES)


if __name__ == "__main__":
    unittest.main()
