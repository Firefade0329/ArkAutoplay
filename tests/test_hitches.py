"""游戏卡顿、漏键时程序自己补救。整局模拟（sim_game.LiveGame）里让游戏正好在按键前后卡住、
漏掉点单位 / 划朝向 / 技能差几帧才好，看整局打不打得完、停的帧对不对。卡住时多跑的那几帧收不回来，这里不要求。"""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ark-dimo-costruler" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sim_game as S  # noqa: E402
from test_whole_runs import long_axis  # noqa: E402

from arkautoplay import clock as C  # noqa: E402
from arkautoplay import executor as E  # noqa: E402

NORMAL = dict(next(iter(S.MACHINES.values())), **S.LIVE)
DOUBLE = dict(next(v for v in S.MACHINES.values() if v["speed"] == 2), **S.LIVE)
SHORT = "卡栏: 伊内丝 望\n90 部署 伊内丝 D5 右\n150 部署 望 E4 上\n300 技能 D5\n420 技能 E4\n500 撤退 D5\n560 技能 E4\n"


class StallOnKey(S.LiveInput):
    """每隔几次按 key，按下 delay 秒以后游戏卡 length 秒。"""
    keys, every, delay, length, n = ("space",), 3, 0.004, 0.06, 0

    def key_down(self, name, **kw):
        if name in self.keys and name not in self.held:
            StallOnKey.n += 1
            if StallOnKey.n % self.every == 0:
                a = self.g.vt.now + self.delay
                self.g.stalls = sorted(self.g.stalls + [(a, a + self.length)])
        super().key_down(name, **kw)


class Whole(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def play(self, text, m, seed=1, inp=None):
        p = self.dir / "轴.txt"
        p.write_text(text, encoding="utf-8")
        with mock.patch.object(S, "LiveInput", inp or S.LiveInput):
            rep, ex, logs = S.one(p, m, seed)
        late = [g["at"] - g["target"] for g in rep["groups"] if g.get("at") is not None]
        return SimpleNamespace(rep=rep, ex=ex, g=ex.clock, logs=[str(x) for x in logs], late=late, text="\n".join(map(str, logs)))

    def done(self, r, late=0):
        self.assertEqual((r.rep["result"], r.rep["wrong"]), ("完成", []), r.text[-900:])
        self.assertLessEqual(max(r.late), late, r.late)
        self.assertEqual(r.g.view_at(r.g.vt.now), "plain")   # 最后没有开着的菜单、拿着的卡


class StallsDoNotEatKeys(Whole):
    """暂停键按下前后游戏卡一下：按下和松开都落在卡住的那一帧里就漏了。要看到新画面才松，一下都不能漏。"""

    def test_a_stall_right_around_the_pause_key(self):
        for name, m in (("普通", NORMAL), ("二倍速", DOUBLE)):
            for delay in (-0.02, 0.0005, 0.004, 0.012, 0.025):
                with self.subTest(name, delay=delay), mock.patch.multiple(StallOnKey, delay=delay, n=0):
                    r = self.play(SHORT, dict(m, settings=dict(max_late=-1)), inp=StallOnKey)
                    self.assertEqual((r.rep["result"], r.g.lost_what, r.rep["wrong"]), ("完成", [], []), r.text[-900:])

    def test_random_stalls_through_whole_runs(self):
        """平均 30 秒卡一次、每次 50～200 毫秒：普通电脑每局都要打完。"""
        axis = long_axis()
        for seed in range(1, 7):
            with self.subTest(seed=seed):
                r = self.play(axis, dict(NORMAL, stalls=(30, (0.05, 0.2))), seed)
                self.done(r, late=2)
                self.assertEqual(r.g.lost, 0)

    def test_late_because_of_a_stall_says_so(self):
        """卡住时多跑的几帧收不回来：照旧停，日志里写明是游戏卡了一下，不是按键的问题。"""
        with mock.patch.multiple(StallOnKey, delay=-0.02, length=0.3, every=1, n=0):
            r = self.play(SHORT, NORMAL, inp=StallOnKey)
        self.assertRegex(r.rep["result"], r"超了 \d+ 帧（上限 2，游戏卡了一下")
        self.assertTrue(r.rep["groups"][-1]["hitched"])
        r = self.play(SHORT, dict(NORMAL, show=(150, 160)), 2)       # 画面晚很多、可是没卡
        self.assertNotIn("卡了一下", r.text)

    def test_nothing_changes_when_the_game_does_not_stall(self):
        for m in (NORMAL, DOUBLE):
            r = self.play(long_axis(), m, 3)
            self.done(r)
            self.assertNotIn("held_through_stall", r.ex.info)

    def test_catching_up_after_a_stall_is_not_a_clock_jump(self):
        """二倍速下卡 0.4 秒，卡完一口气走 20 帧：不是时钟读错，不停。"""
        class Once(S.LiveGame):
            def __init__(self, vt, m, rng):
                super().__init__(vt, m, rng)
                self.stalls = [(self.t0 + 2.5 + x, self.t0 + 2.9 + x) for x in (0.4, 0.95)]
        with mock.patch.object(S, "LiveGame", Once):
            r = self.play("卡栏: 伊内丝 望\n100 部署 伊内丝 D5 右\n150 部署 望 E4 上\n", dict(DOUBLE, settings=dict(max_late=-1)))
        self.assertEqual(r.rep["result"], "完成", r.text[-900:])
        self.assertNotIn("时钟帧跳了", r.text)


class OtherComputers(Whole):
    """不一样的电脑不能被当成一直在卡（审查 2026-12-22 用模拟找出来的）。"""

    def test_pictures_that_always_come_late_are_not_a_stall(self):
        """画面一直晚七八十毫秒才截得到：以前打得完，现在也要打得完。"""
        for show in ((50, 60), (65, 75), (75, 85)):
            with self.subTest(show=show):
                r = self.play(long_axis(), dict(NORMAL, show=show, stamp=20), 1)
                self.assertEqual((r.rep["result"], r.rep["wrong"]), ("完成", []), r.text[-600:])
                self.assertLessEqual(max(r.late), 2)

    def test_a_computer_that_does_not_draw_while_paused_still_learns(self):
        """停着时不画新画面：分不出步进时卡没卡，照旧学间隔和按键长短，也不说是卡的。"""
        m = dict(S.ON_RELEASE, release=False, esc=(30, 60), space=(10, 40), **S.LIVE)
        a, b = (self.play(long_axis(), dict(m, **x), 2) for x in ({}, dict(still_pause=True)))
        for r in (a, b):
            self.assertEqual(r.rep["result"], "完成", r.text[-600:])
            self.assertNotIn("stalled_steps", r.ex.info)
            self.assertNotIn("卡了一下", r.text)
        self.assertIs(b.g.pictures.in_pause, False)


class RefusedRelease(Whole):
    """系统拒绝松开按键：先再试几次；还松不开就停下，不能按着接着打（下一次按它游戏认不到）。"""

    def refuse(self, times):
        class In(S.LiveInput):
            left = times

            def key_up(self, name):
                if name == "space" and In.left:
                    In.left -= 1
                    raise OSError("拒绝")
                super().key_up(name)

            def _release(self):
                for _ in range(3):
                    for k in list(self.held):
                        try:
                            self.key_up(k)
                        except OSError:
                            pass
                return sorted(self.held)
        return In

    def test_once(self):
        r = self.play(SHORT, NORMAL, inp=self.refuse(1))
        self.done(r)
        self.assertEqual(r.g.fired, 3)

    def test_every_time(self):
        r = self.play(SHORT, NORMAL, inp=self.refuse(10 ** 6))
        self.assertIn("系统拒绝了输入", r.rep["result"])
        self.assertIn("没松开成", r.text)


class PressAgain(Whole):
    """按键真的漏了（不管为什么）：看得清楚游戏没变，就再按一次，不让整局断在这里。"""

    def drop(self, key, nth):
        class Drop(S.LiveInput):
            n = 0

            def key_down(self, name, **kw):
                if name == key and name not in self.held:
                    Drop.n += 1
                    if Drop.n in nth:
                        self.held.add(name)                   # 游戏没收到
                        return
                super().key_down(name, **kw)
        return Drop

    def test_the_pause_that_did_not_take(self):
        """真机 2026-12-18 16:10：暂停按了，游戏还在跑，整局停在这里。"""
        r = self.play("卡栏: 伊内丝 望\n90 部署 伊内丝 D5 右\n", dict(NORMAL, settings=dict(max_late=-1)), inp=self.drop("space", (1,)))
        self.assertEqual((r.rep["result"], r.ex.info.get("pause_again"), r.rep["wrong"]), ("完成", 1, []), r.text[-900:])
        self.assertLess(r.late[0], 12)
        self.assertNotIn(8, r.ex._lags)                       # 漏掉的那一次不拿来算提前量

    def test_the_resume_that_did_not_take(self):
        n = []

        class Count(S.LiveInput):
            def key_down(self, name, **kw):
                n.append((name, self.g._frame_at(self.g.vt.now)[1]))
                super().key_down(name, **kw)
        self.done(self.play(SHORT, NORMAL, inp=Count))
        spaces = [paused for name, paused in n if name == "space"]
        resume = next(i for i, paused in enumerate(spaces) if paused) + 1        # 第一次“停着的时候按空格” = 第一次继续
        r = self.play(SHORT, NORMAL, inp=self.drop("space", (resume,)))
        self.done(r)
        self.assertEqual(r.ex.info.get("resume_again"), 1)

    def test_a_unit_that_was_not_selected_is_tapped_again(self):
        class Miss(S.LiveInput):
            n = 0

            def touch_tap(self, x, y, toggles_pause=False, force=False):
                if not toggles_pause:
                    Miss.n += 1
                    if Miss.n == 1:
                        return
                super().touch_tap(x, y, toggles_pause, force)
        r = self.play(SHORT, NORMAL, inp=Miss)
        self.done(r)
        self.assertEqual((r.g.fired, r.text.count("再点一次")), (3, 1))

    def test_a_direction_that_was_not_swiped_is_swiped_again(self):
        class Miss(S.LiveInput):
            n = 0

            def drag(self, a, b, ms=300, steps=20):
                Miss.n += 1
                if Miss.n == 1:
                    self.g.vt.sleep(ms / 1000)
                    return
                super().drag(a, b, ms, steps)
        r = self.play(SHORT, NORMAL, inp=Miss)
        self.done(r)
        self.assertEqual(r.text.count("再划一次"), 1)

    def test_the_skill_key_that_did_not_take(self):
        r = self.play(SHORT, NORMAL, inp=self.drop("e", (1,)))
        self.done(r)
        self.assertEqual((r.g.fired, "再按一次好了" in r.text, "技能晚了" in r.text), (3, True, False))


class SkillNotReady(Whole):
    """真机 2026-12-09、12-18：凯尔希的技能差一点技力，按了没放出来，菜单开着，整局断在这里。"""

    def test_waits_for_it_a_little(self):
        r = self.play(SHORT, dict(NORMAL, not_ready={1: 2}))
        self.done(r)
        self.assertEqual(r.g.fired, 3)
        self.assertRegex(r.text, "技能晚了 [23] 帧放出来")

    def test_gives_up_closes_the_menu_and_goes_on(self):
        r = self.play(SHORT, dict(NORMAL, not_ready={1: 400}))
        self.done(r)
        self.assertEqual(r.g.fired, 2)
        self.assertIn("没做成", r.text)
        self.assertLessEqual(r.g.vt.now - r.g.t0, 55)         # 不会没完没了地等（技能好着的话整局 30.6 秒，这样是 48.4 秒）

    def test_does_not_run_past_the_next_group(self):
        r = self.play(SHORT.replace("420 技能 E4", "305 技能 E4"), dict(NORMAL, not_ready={1: 400}))
        self.done(r, late=2)
        self.assertEqual(r.g.fired, 2)

    def test_other_steps_in_the_same_frame_do_not_wait_for_it(self):
        """同一帧还有别的步：最多让它们晚允许的那 2 帧。"""
        for short in (1, 25):
            r = self.play(SHORT.replace("420 技能 E4", "300 技能 E4"), dict(NORMAL, not_ready={1: short}))
            with self.subTest(short=short):
                self.assertEqual(r.rep["result"], "完成", r.text[-600:])
                self.assertEqual(len(r.g.fired_at), 3 if short == 1 else 2)
                self.assertLessEqual(r.g.fired_at[-2], 302)
                self.assertEqual("同一帧后面的步也晚了" in r.text, short == 1)

    def test_a_pause_lost_while_the_menu_covers_the_button(self):
        """菜单开着时费用尺可能一直说停着，一帧又要 0.18 秒：要等得比一帧久才知道停没停住。"""
        class Drop(S.LiveInput):
            left = 1

            def key_down(self, name, **kw):
                if name == "space" and Drop.left and self.g.view_at(self.g.vt.now) == "menu":
                    Drop.left = 0
                    self.held.add(name)
                    return
                super().key_down(name, **kw)
        r = self.play(SHORT, dict(NORMAL, not_ready={1: 6}, button_covered=True), inp=Drop)
        self.done(r)
        self.assertEqual((Drop.left, r.g.fired), (0, 3))

    def test_waiting_that_ran_too_far_stops_before_the_next_step(self):
        """等技能时暂停漏了，一下走到第 306 帧，超过允许的 2 帧：同一帧剩下的步不能照发，和超帧一样停下、等下一局（Dot 2026-12-23）。"""
        class Drop(S.LiveInput):
            left = 1

            def key_down(self, name, **kw):
                if name == "space" and Drop.left and self.g.view_at(self.g.vt.now) == "menu":
                    Drop.left = 0
                    self.held.add(name)
                    return
                super().key_down(name, **kw)
        axis = SHORT.replace("420 技能 E4", "300 技能 E4")
        for short, fired in ((1, 1), (400, 0)):               # 多走以后技能好了、没好，都一样
            with self.subTest(short=short):
                Drop.left = 1
                r = self.play(axis, dict(NORMAL, not_ready={1: short}, button_covered=True), inp=Drop)
                self.assertRegex(r.rep["result"], r"超了 [3-9] 帧（上限 2），同一帧剩下的 1 步不做")
                self.assertEqual((r.rep["end"], r.g.fired, r.rep["wrong"]), ("late", fired, []))
                self.assertEqual(r.g.view_at(r.g.vt.now), "plain")
                self.assertTrue(r.g._frame_at(r.g.vt.now)[1])
                self.assertNotIn("同一帧后面的步也晚了", r.text)
        Drop.left = 1                                          # 不限超帧的（简易模式那种）：照做
        r = self.play(axis, dict(NORMAL, not_ready={1: 1}, button_covered=True, settings=dict(max_late=-1)), inp=Drop)
        self.assertEqual(r.rep["result"], "完成")

    def test_a_direction_still_being_chosen_is_not_an_open_menu(self):
        """朝向怎么也划不上：倍速键一直藏着，下一个技能看不出菜单开没开，不能当成技能没好一直等。"""
        class Never(S.LiveInput):
            def drag(self, a, b, ms=300, steps=20):
                self.g.vt.sleep(ms / 1000)

            def touch_tap(self, x, y, toggles_pause=False, force=False):
                if toggles_pause:
                    super().touch_tap(x, y, toggles_pause, force)
        r = self.play(SHORT, dict(NORMAL, settings=dict(max_late=-1)), inp=Never)
        self.assertNotIn("技能还没好", r.text)
        self.assertNotIn("技能没放出来", r.text)

    def test_stop_mode_still_stops(self):
        r = self.play(SHORT, dict(NORMAL, not_ready={1: 400}, settings=dict(menu_check="stop")))
        self.assertIn("没做成", r.rep["result"])
        self.assertTrue(r.g._frame_at(r.g.vt.now)[1])

    def test_off_mode_looks_at_nothing(self):
        r = self.play(SHORT, dict(NORMAL, not_ready={1: 400}, settings=dict(menu_check="off")))
        self.assertNotIn("没做成", r.text)


class SmartSpeedInPause(Whole):
    """从 2X 开局、第一组就在第 10 帧，跑着时按的那一下又没认到：停下来以后切回 1X 再步进。"""
    AXIS = "卡栏: 伊内丝 望\n10 部署 伊内丝 D5 右\n600 部署 望 E4 上\n"

    def run_it(self, works_in_pause):
        class Game(S.LiveGame):
            seen = 0

            def key_seen(self, name, at):
                Game.seen += name == "f"
                if name != "f" or Game.seen > 1 and (works_in_pause or not self._frame_at(at)[1]):
                    super().key_seen(name, at)
        with mock.patch.object(S, "LiveGame", Game):
            return self.play(self.AXIS, dict(NORMAL, speed=2, settings=dict(smart_speed=True, max_late=-1)))

    def test_switches_back_while_paused(self):
        r = self.run_it(True)
        self.done(r)
        self.assertEqual(r.ex.info.get("speed_in_pause"), 1)

    def test_a_game_that_does_not_take_it_in_pause_is_stepped_as_double_speed(self):
        r = self.run_it(False)
        self.assertEqual((r.rep["result"], r.ex.info.get("speed_in_pause"), r.rep["wrong"]), ("完成", "没用", []), r.text[-900:])
        self.assertIn("间隔 12.5 毫秒", r.text)


def reading(t, frame=100, paused=True, img=None, source="orange_seal", speed=None, same=0.0):
    return C.Reading(frame, paused, True, source, t, "", None, False, 0, speed, img, same)


class PictureTimes(unittest.TestCase):
    """时钟记着游戏最近几张新画面是什么时候画的。"""

    def feed(self, p, n, t=10.0, step=0.017, still=False, **kw):
        for i in range(n):
            p.note(reading(t, img=10.0 if still else t - 0.02, **kw))
            t += step
        return t

    def test_a_computer_that_keeps_drawing_while_paused(self):
        p = C.Pictures()
        self.feed(p, 8)
        self.assertIsNone(p.in_pause)                         # 刚停下，还没看够
        t = self.feed(p, 40, 10.136)
        self.assertTrue(p.in_pause)
        self.assertTrue(p.flowing(t))
        self.assertFalse(p.flowing(t + 5))                    # 很久没有新画面：窗口最小化之类，不是卡一下

    def test_how_long_the_same_picture_has_been_there(self):
        p, out = C.Pictures(), []
        for t, img in ((10.0, 9.9), (10.02, 9.92), (10.04, 9.92), (10.09, 9.92), (10.11, 10.01)):
            r = reading(t, img=img)
            p.note(r)
            out.append(round(r.same_s, 2))
        self.assertEqual(out, [0.0, 0.0, 0.02, 0.07, 0.0])

    def test_a_computer_that_does_not_draw_while_paused_never_counts_as_stalled(self):
        p = C.Pictures()
        t = self.feed(p, 20, paused=False)
        self.feed(p, 60, t, still=True)
        self.assertIs(p.in_pause, False)

    def test_looking_while_the_clock_thread_adds_pictures(self):
        import threading
        p, stop, wrong = C.Pictures(), threading.Event(), []

        def feed():
            t = 10.0
            while not stop.is_set():
                t += 0.017
                p.note(reading(t, img=t))

        def look():
            try:
                for _ in range(20000):
                    p.stalled(0.0), p.flowing(p.last()), p.in_pause
            except RuntimeError as e:
                wrong.append(e)
        th = threading.Thread(target=feed)
        old = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)
        try:
            th.start()
            look()
        finally:
            sys.setswitchinterval(old)
            stop.set()
            th.join()
        self.assertEqual(wrong, [])

    def test_old_picture_needs_a_computer_that_draws_while_paused(self):
        ex = E.Executor.__new__(E.Executor)
        p = C.Pictures()
        ex.clock = SimpleNamespace(pictures=p)
        t = self.feed(p, 60)
        with mock.patch.object(E.time, "perf_counter", lambda: t):
            self.assertFalse(ex._old_picture(reading(t, img=t - 0.02)))
            self.assertTrue(ex._old_picture(reading(t, img=t - 0.2, same=0.18)))
            self.assertFalse(ex._old_picture(reading(t, img=t - 0.2)))      # 截得晚，可每次都是新的：不是卡住
            ex.clock = SimpleNamespace(pictures=C.Pictures())
            self.assertFalse(ex._old_picture(reading(t, img=t - 0.2, same=0.18)))
            p = C.Pictures()                                  # 还没暂停过：画面上在跑，可 0.2 秒没画新的，就是卡住了
            ex.clock = SimpleNamespace(pictures=p)
            self.feed(p, 20, t - 0.34, paused=False)
            self.assertTrue(ex._old_picture(reading(t, img=t - 0.2, paused=False, same=0.18)))
            self.assertFalse(ex._old_picture(reading(t, img=t - 0.2, same=0.18)))
            ex.clock = SimpleNamespace()                      # 别的时钟（离线演练、模拟器）：没有画面时刻
            self.assertFalse(ex._old_picture(reading(t)))


class SpeedFromTheClock(unittest.TestCase):
    """时钟的截图里带着右上角倍速键那一块：和整张截图认出来的一样。"""

    def test_same_answer_as_the_whole_screenshot(self):
        from ark_costruler.config import resolve_profile
        from ark_costruler.types import Frame

        from arkautoplay import vision as V
        from arkautoplay import imgio
        look = C.SpeedLook(resolve_profile("pc_1080p"))
        hud = look.at[0.9][0]
        cx, cy = map(int, hud.speed_button)
        for name, want in (("1x", 1), ("2x", 2), ("side", "hidden")):
            crop = imgio.read_png(Path(__file__).parent / "data" / f"speed_{name}_1080p90.png")
            h = crop.shape[0] // 2
            img = np.zeros((1080, 1920, 3), dtype=np.uint8)
            img[cy - h:cy + h, cx - h:cx + h] = crop[..., :3]
            frame = Frame(width=1920, height=1080, pixels=img, timestamp_s=0.0)
            with self.subTest(name):
                self.assertEqual((look.read(frame, 0.9), V.speed_state(img, hud)[0]), (want, want))
                self.assertIsNone(look.read(frame, 0.77))     # 没见过的界面缩放：不猜
        self.assertEqual({r.height for r in look.rows}, {1})


class ClockThread(unittest.TestCase):
    """SealClock 的后台线程，截图和费用尺是假的。"""

    def run_clock(self, snaps, hz=None, ck=None, at={}, backend=None, cost=None):
        """snaps：每次截图费用尺给的 (来源, 帧, 停着)。at：第几次截图时做什么。返回 (每次截图的时刻, 时钟, 告诉费用尺的关卡)。"""
        import time

        from ark_costruler.config import resolve_profile
        ck = ck or C.SealClock(log=lambda _: None)
        ck.hz = hz
        times, backend, engine = [], backend or mock.Mock(rois=()), mock.Mock()
        backend.last_new_s = 5.0

        def grab():
            times.append(time.perf_counter())
            backend.last_new_s += 1.0
            at.get(len(times), lambda: None)()
            if len(times) >= len(snaps):
                ck._stop.set()
            return SimpleNamespace(width=1920, height=1080)

        def step(_frame):
            src, frame, paused = snaps[len(times) - 1]
            return SimpleNamespace(reading=SimpleNamespace(source=src, in_battle=src != "idle", is_paused=paused, note="", total_frame=frame),
                                   adjusted_total_frame=frame)
        backend.grab_frame.side_effect, engine.step_frame.side_effect = grab, step
        engine.clock.active_ui_scaler, engine.clock.cost = 0.9, cost
        engine.needs_direction_rows = False
        ck._build = lambda: (resolve_profile("pc_1080p", None), backend, engine)
        with mock.patch.object(C.SpeedLook, "read", lambda _s, _f, scale: 2 if scale == 0.9 else None):
            ck._run()
        return times, ck, [c.args for c in engine.clock.use_costbar_only.call_args_list]

    def test_reading_carries_speed_and_picture_time(self):
        times, ck, _ = self.run_clock([("orange_seal", 50, True)] * 3, hz=1000)
        self.assertEqual((ck.error, ck.latest().speed, ck.latest().img_t), (None, 2, 8.0))
        self.assertEqual(ck.pictures.last(), 8.0)

    def test_the_stage_is_told_to_the_ruler_on_the_clock_thread(self):
        """换轴时在界面线程改，时钟线程下一张图起照新的读；没变就不去打扰费用尺（换了会清掉这一局数的帧）。"""
        ck = C.SealClock(log=lambda _: None, seal_bar=False, ui=1.0)
        told = self.run_clock([("costbar_fallback", 1, False)] * 9, hz=1000, ck=ck,
                              at={3: lambda: ck.set_stage(False, 1.0), 6: lambda: ck.set_stage(True)})[2]
        self.assertEqual(told, [(True, 1.0), (False, None)])
        self.assertEqual(self.run_clock([("orange_seal", 1, False)] * 3, hz=1000)[2], [])      # 涤墨：什么都不用说

    def test_a_slow_contract_is_said_once(self):
        """没写明每费几帧时，费用尺认出来是多少，日志说一次；平常的 30 不说，写明了也不说。"""
        cost = SimpleNamespace(frames_per_dp=None)

        def is_now(n):
            return lambda: setattr(cost, "frames_per_dp", n)
        for given, want in ((None, ["时钟：这一局 120 帧回 1 费（回费减慢了）", "时钟：这一局 30 帧回 1 费"]), (120, [])):
            said = []
            ck = C.SealClock(log=lambda m: said.append(str(m)), seal_bar=False, ui=0.9, frames_per_dp=given)
            self.run_clock([("cost_bar", 1, False)] * 12, hz=1000, ck=ck, cost=cost,
                           at={2: is_now(30), 4: is_now(120), 7: is_now(None), 8: is_now(120), 10: is_now(30)})
            self.assertEqual((ck.error, [m for m in said if "回 1 费" in m]), (None, want))

    def test_the_cost_rows_are_captured_only_without_a_seal_bar(self):
        from ark_costruler.capture.registry import cost_clock_rois
        from ark_costruler.config import resolve_profile
        prof = resolve_profile("pc_1080p", None)
        want = set(cost_clock_rois(prof))
        for seal in (False, True):
            ck = C.SealClock(log=lambda _: None, seal_bar=seal, ui=0.9)
            backend = mock.Mock(rois=(prof.seal_bar_roi,))
            self.run_clock([("cost_bar", 1, False)] * 3, hz=1000, ck=ck, backend=backend)
            self.assertIsNone(ck.error)
            self.assertEqual((want <= set(backend.rois), want.isdisjoint(backend.rois)), (not seal, seal))
        self.assertEqual(ck.engine.clock.game_speed, 2)                           # 费用满着的时候没东西能数帧，按倍速推

    def test_outside_battle_it_looks_less_often(self):
        """不在战斗（主界面、编队、结算）一秒以后放慢到每秒 20 次；一进战斗马上恢复。"""
        with mock.patch.object(C, "IDLE_AFTER_S", 0.05):
            times, _, _ = self.run_clock([("idle", None, False)] * 14 + [("orange_seal", 1, False)] * 12)
        gaps = [b - a for a, b in zip(times, times[1:])]
        self.assertGreater(sorted(gaps[8:12])[1], 0.045)
        self.assertLess(sorted(gaps[-8:])[3], 0.04)

    def test_waiting_for_a_new_reading_wakes_up_at_once(self):
        import threading
        import time
        ck = C.SealClock(log=lambda _: None)
        old = ck.latest()

        def push():
            time.sleep(0.03)
            with ck._lock:
                ck._latest = reading(1.0)
                ck._lock.notify_all()
        threading.Thread(target=push).start()
        t = time.perf_counter()
        ck.wait_new(old.t, 1.0)
        self.assertEqual(ck.latest().t, 1.0)
        self.assertLess(time.perf_counter() - t, 0.5)
        t = time.perf_counter()
        ck.wait_new(1.0, 0.02)                                # 一直没有新的：到时间就回来
        self.assertLess(time.perf_counter() - t, 0.3)


class ShiftedTimer(Whole):
    def test_opening_is_told_without_the_shift(self):
        """时差调过 +50 帧、第一步在第 56 帧：开局动画里读到“第 50 帧、停着”，不是游戏停在离目标 6 帧的地方，不能就去步进。"""
        for deaf in (False, True):
            r = self.play("卡栏: 伊内丝 望\n56 部署 伊内丝 D5 右\n150 部署 望 E4 上\n", dict(NORMAL, shift=50, deaf=deaf))
            groups = [(g["target"], g["at"]) for g in r.rep["groups"]]
            self.assertEqual((r.rep["result"], groups), ("完成", [(56, 56), (150, 150)]), r.text[-900:])
            opening = r.g.t0 + 2.5
            self.assertFalse([h for h in r.g.hist[1:] if h[0] < opening], "开局动画里按了键")


if __name__ == "__main__":
    unittest.main()
