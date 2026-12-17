"""费用条读取器外面包的那一层（clock.guarded_costbar）。

队友真机（build-9af4f14，2026-12-09，1920×1080，界面缩放 100%）：暂停中部署，收尾时画面暗了约半秒，印章条和费用条
都读不到；恢复后两条和之前一模一样，费用尺却把“费用条从 0 变回几像素”当成走了 1 帧，程序停在“继续前游戏不在暂停”。
这里用合成画面走一遍同样的过程（数值照他的时钟记录：印章条 400 像素、费用条 5 像素）。"""
import json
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


class GuardedCostBar(unittest.TestCase):
    def test_vanish_and_return_unchanged_is_not_a_step(self):
        widths = [5, 5, 0, 0, 0, 5, 5]
        self.assertEqual(steps(CostBarFallback(ROI), widths), [0, 0, 0, 0, 0, 1, 0])   # 费用尺原来的读法：回来那一下算走了 1 帧
        self.assertEqual(steps(C.guarded_costbar(ROI), widths), [0, 0, 0, 0, 0, 0, 0])

    def test_everything_else_reads_the_same(self):
        for widths in ([5, 6, 8, 9],                          # 正常往前走
                       [5, 0, 0, 8, 9],                       # 消失期间真的走了：回来时更长，照原样
                       [150, 0, 3, 9],                        # 接近满的地方回零（一点费用到手），再接着涨
                       [40, 0, 0, 40, 46],                    # 长的时候消失再回来：费用尺自己就不认
                       [0, 0, 2, 4]):                         # 开局从 0 涨起来
            self.assertEqual(steps(C.guarded_costbar(ROI), widths), steps(CostBarFallback(ROI), widths), widths)

    def test_reset_forgets_the_vanish(self):
        g = C.guarded_costbar(ROI)
        steps(g, [5, 0])
        g.reset()
        self.assertEqual(steps(g, [0, 5]), steps(CostBarFallback(ROI), [0, 5]))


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
        plain = self.run_clock(lambda roi: CostBarFallback(roi, frames_per_dp=30))
        self.assertEqual(plain[59][3:], (400, 5))                                   # 消失前：印章条 400、费用条 5
        self.assertEqual(plain[70][2], "transient_full_occlusion")
        self.assertEqual(plain[-1][3:], (400, 5))                                   # 回来后一模一样
        self.assertEqual(plain[-1][0], plain[59][0] + 1)                            # 费用尺原来的读法：多数了 1 帧
        self.assertIn("costbar_assist_occlusion", [x[2] for x in plain])
        guarded = self.run_clock(lambda roi: C.guarded_costbar(roi, frames_per_dp=30))
        self.assertEqual(guarded[59], plain[59])
        self.assertEqual(guarded[-1][0], guarded[59][0])                            # 包了一层以后：帧不变
        self.assertEqual(guarded[-1][1], "orange_seal")                             # 而且回到了正常读印章条
        self.assertNotIn("costbar_assist_occlusion", [x[2] for x in guarded])


def plain_clock(profile, lut, alt):
    return OrangeClock(profile, lut=lut, alt_lut=alt, costbar=C.guarded_costbar(profile.cost_bar_roi))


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


class SealBarCovered(unittest.TestCase):
    """印章条被挡住时（clock.guarded_clock）。读数是真机时钟记录里剪下来的（tests/data/clock_scenes.json）：
    digits_*：2560×1440，2026-12-13，橙色伤害数字盖在印章条上，费用尺对到数字上、帧一下多了 18 / 22，程序停在“时钟帧跳了”；
    blast_*：两台电脑的第 3713 帧，爆炸盖住印章条、程序正在一步一步走，费用尺少数了 2 帧。"""

    def setUp(self):
        self.scenes = json.loads((Path(__file__).parent / "data" / "clock_scenes.json").read_text(encoding="utf-8"))

    def play(self, name, make):
        sc = self.scenes[name]
        out = feed(sc["rows"], sc["height"], make, sc["cycle"], sc["direction"])
        recorded = [r[6] for r in sc["rows"] for _ in range(r[2])]
        return out, recorded

    @staticmethod
    def biggest_jump(out):
        return max(b[0] - a[0] for a, b in zip(out, out[1:]))

    def test_replay_gives_what_the_ruler_read_on_that_computer(self):
        for name in ("digits_a", "digits_b", "blast_1440p", "blast_1080p"):
            out, recorded = self.play(name, plain_clock)
            self.assertEqual([x[0] for x in out], recorded, name)      # 回放没走样：不包的时候和真机读到的逐点一样

    def test_drifting_damage_numbers_are_not_taken_for_the_seal_bar(self):
        for name, wrong, end in (("digits_a", 18, 2124), ("digits_b", 22, 3857)):
            self.assertEqual(self.biggest_jump(self.play(name, plain_clock)[0]), wrong)
            out, _ = self.play(name, C.guarded_clock)
            self.assertLessEqual(self.biggest_jump(out), 2, name)
            self.assertEqual(out[-1][0], end)
            back = [i for i, x in enumerate(out) if x[1] == "reanchor_confirmed"][-1]
            self.assertIn("synced_advance", [x[1] for x in out[back:]])   # 最后对回了真的印章条，接着正常读

    def test_the_frame_that_ends_in_a_pause_is_counted(self):
        for name in ("blast_1440p", "blast_1080p"):
            plain, guarded = self.play(name, plain_clock)[0], self.play(name, C.guarded_clock)[0]
            i = [k for k, x in enumerate(plain) if x[1] == "reanchor_confirmed"][-1]
            self.assertEqual(plain[i][0] - plain[i - 1][0], 3, name)       # 费用尺原来：印章条露出来时才发现落后了
            self.assertEqual(guarded[i][0], plain[i][0], name)             # 印章条露出来以后两边一样
            self.assertEqual(guarded[i][0] - guarded[i - 1][0], 1, name)   # 包了一层：露出来之前就是对的（这 1 帧是这次取样真走的）

    @staticmethod
    def bar(profile_height, frames_ahead):
        """从印章条第 600 帧（一圈里的位置）往后第几帧 → 填充像素。"""
        profile = resolve_profile("pc_1440p" if profile_height == 1440 else "pc_1080p", None)
        lut, _ = RulerEngine._load_profile_luts(profile)
        want = 600 + frames_ahead
        return min(range(1, lut.full_px), key=lambda px: abs(lut.lookup(px, Direction.RISING) - want))

    def rows(self, seconds, cands, cost, start=0.0):
        """每秒 60 次取样、游戏每秒 30 帧在跑。cands(第几帧) 给候选像素，cost(第几帧) 给费用条像素。"""
        return [(start + i / 60.0, start + i / 60.0, 1, 0, cost(i // 2), cands(i // 2)) for i in range(int(seconds * 60))]

    def test_the_cost_bar_wrapping_to_zero_as_the_game_stops_is_one_frame(self):
        """外部审计 2026-12-13 A06：步进停住的那一下，费用条正好攒满、从头来过（读成 0 像素），以前少数这一帧，程序多步进一次。
        消失前离满还远的、或者回来还是原来那么长的，是整条闪没了，不算。"""
        for height, scale in ((1080, False), (1080, True), (1440, False), (1440, True)):
            profile = resolve_profile("pc_1440p" if height == 1440 else "pc_1080p", None)
            full = (profile.alt_ui_scale.cost_bar_roi if scale else profile.cost_bar_roi).width

            def make(p, lut, alt, scale=scale):
                ck = C.guarded_clock(p, lut, alt)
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

    def test_a_position_seen_only_now_and_then_is_not_a_second_of_support(self):
        """外部审计 2026-12-13 A16：超前的位置中间断了 0.6 秒，以前照样算“一直在”，凑够 1 秒就认。"""
        def rows(gap):
            return self.rows(4.0, lambda f: [self.bar(1080, f)] if f < 3 else ([] if f < 12 or 31 <= f < 31 + gap else [self.bar(1080, f + 30)]),
                             lambda f: 10 + f)

        def jump(out):
            return next(i for i, (a, b) in enumerate(zip(out, out[1:])) if b[0] - a[0] > 10)
        steady, broken = (jump(feed(rows(g), 1080, C.guarded_clock)) for g in (0, 19))
        self.assertGreater(broken, steady + 50)               # 断过：从再看见的时候重新看 1 秒

    def test_a_position_that_stays_ahead_is_accepted_in_the_end(self):
        # 费用条真的少数了很多（没见过，防万一）：超前的位置一直在、一直跟着走，1 秒多以后照费用尺的认，不会永远落后
        rows = self.rows(4.0, lambda f: [self.bar(1080, f)] if f < 3 else ([] if f < 12 else [self.bar(1080, f + 30)]), lambda f: 10 + f)
        plain, guarded = feed(rows, 1080, plain_clock), feed(rows, 1080, C.guarded_clock)
        self.assertEqual(guarded[-1][0], plain[-1][0])
        at = [next(i for i, (a, b) in enumerate(zip(o, o[1:])) if b[0] - a[0] > 10) for o in (plain, guarded)]
        self.assertGreater(at[1] - at[0], 50)                              # 不包时一找到就认；包了以后多看 1 秒左右
        self.assertLess(at[1] - at[0], 120)

    def test_cost_bar_not_moving_leaves_the_ruler_alone(self):
        # 费用满了、费用条不走：被挡住多久全靠印章条回来才知道，照原样一回来就认
        rows = self.rows(4.0, lambda f: [self.bar(1080, f)] if f < 3 or f >= 60 else [], lambda f: 10)
        plain, guarded = feed(rows, 1080, plain_clock), feed(rows, 1080, C.guarded_clock)
        self.assertEqual(guarded, plain)
        self.assertGreater(self.biggest_jump(guarded), 50)


class CardDraggedOverTheCostBar(unittest.TestCase):
    """停着拖卡盖住费用条（clock.guarded_clock 第 3 条）。读数剪自队友真机 2026-12-17 的停下时钟记录（1920×1080）：
    pause_drag_*：三局都在第 3216 帧停住、部署最右边那张卡，费用条被拖着的卡盖住又露出来，费用尺补成 3217，程序停在
    “部署前游戏不在暂停”；step_pause_assist：同一天另一局，步进停住的那一下（停住后 0.016 秒）费用尺补的 1 帧是真的。"""

    def setUp(self):
        self.scenes = json.loads((Path(__file__).parent / "data" / "clock_scenes.json").read_text(encoding="utf-8"))

    def play(self, name, make):
        sc = self.scenes[name]
        return feed(sc["rows"], sc["height"], make, sc["cycle"], sc["direction"]), [r[6] for r in sc["rows"] for _ in range(r[2])]

    def test_a_card_dragged_over_the_cost_bar_while_paused_is_not_a_frame(self):
        for name in ("pause_drag_a", "pause_drag_b", "pause_drag_c"):
            plain, recorded = self.play(name, plain_clock)
            self.assertEqual([x[0] for x in plain], recorded, name)              # 回放没走样：和真机读到的逐点一样
            self.assertEqual(recorded[-1], 3217, name)
            guarded = [x[0] for x in self.play(name, C.guarded_clock)[0]]
            self.assertEqual(guarded[-1], 3216, name)                            # 包了一层：还停在 3216
            self.assertEqual(guarded, [min(f, 3216) for f in recorded], name)    # 别的地方一帧不差
            self.assertIn("costbar_plateau_paused_ignored", [x[1] for x in self.play(name, C.guarded_clock)[0]], name)

    def test_the_frame_a_step_ends_on_is_still_counted(self):
        plain, recorded = self.play("step_pause_assist", plain_clock)
        self.assertEqual([x[0] for x in plain], recorded)
        guarded, _ = self.play("step_pause_assist", C.guarded_clock)
        self.assertEqual([x[0] for x in guarded], recorded)
        self.assertIn("costbar_assist_plateau", [x[1] for x in guarded])        # 停住那一下费用尺补的 1 帧照留


class SealClockUsesTheGuard(unittest.TestCase):
    def test_build_swaps_in_the_guarded_reader(self):
        class Backend:
            name = "dummy"

            def start(self):
                pass

            def stop(self):
                pass

        for fpd in (None, 30):
            with mock.patch("ark_costruler.capture.registry.create_backend", return_value=Backend()):
                _profile, _backend, engine = C.SealClock(profile="pc_1080p", frames_per_dp=fpd, log=lambda *_: None)._build()
            self.assertEqual(type(engine.clock).__name__, "GuardedClock")
            self.assertEqual(type(engine.clock.solver).__name__, "GuardedSolver")
            self.assertEqual(type(engine.clock.costbar).__name__, "GuardedCostBar")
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
