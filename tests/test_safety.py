"""第二、三轮审计（2026-12-08：Opus 子代理、Dot、研究项目的代码审计）和主会话“菜单慢动作”要求的回归测试。
不发任何真输入：PcInput 里的 winapi 换成只记录的假对象，时钟用 FakeClock。假对象记下每个输入发出时的前台窗口，
只有前台是游戏时，输入才会到达假游戏（切换暂停）。"""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from arkautoplay import axis as AX  # noqa: E402
from arkautoplay import gamesettings as G  # noqa: E402
from arkautoplay import inputs, winapi  # noqa: E402
from arkautoplay.cli import load_stage  # noqa: E402
from arkautoplay.clock import FakeClock, Reading  # noqa: E402
from arkautoplay import vision as V  # noqa: E402
from arkautoplay.executor import Executor, Settings, StepError, menu_diff  # noqa: E402
from arkautoplay.hud import Hud  # noqa: E402
from arkautoplay.names import Names  # noqa: E402

# 模拟时钟多是 6 倍速：暂停延迟按帧算放大 6 倍、忽大忽小，所以固定用 20 帧提前量（自动调在 test_executor.AutoLead 里测）
FAST = dict(hold_wait_ms=0, swipe_wait_ms=0, after_deploy_ms=0, select_wait_ms=0, action_gap_ms=0, step_gap_ms=0,
            lead=20, auto_lead=False)
AXIS = "卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n45 技能 D5\n"
GAME = 1
PRESS = ("down", "key", "touch", "mouse_down", "mouse_up", "mouse_move")      # 新输入（松开键、原地松开鼠标不算）


def make_axis(text):
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "a.txt"
        p.write_text(text, encoding="utf-8")
        return AX.load(p, Names.default())


class FakeW:
    """替 PcInput 发输入的假 winapi。sent 里每条是 (发出时的前台窗口, 事件, ...)；只有前台是游戏时，
    暂停键 / ESC / 点暂停键位置的触摸才会切换 FakeClock。drop 设成 n 时，游戏丢掉接下来第 n 次切换。
    trigger(事件) 在每次发输入后调用，模拟中途出事。"""

    def __init__(self, ck, hwnd=GAME):
        self.ck, self.hwnd, self.fg, self.corner = ck, hwnd, hwnd, False
        self.sent = []
        self.trigger = None
        self.down_keys = set()
        self.drop = 0
        self.drop_first_touch = False
        self.pause_xy = Hud(1920, 1080, 90).pause_button

    def _toggle(self, tap=True):
        if self.fg != self.hwnd:
            return
        if self.drop:
            self.drop -= 1
            if self.drop == 0:
                return
        self.ck.toggle_pause(tap=tap)

    def _after(self, *ev):
        self.sent.append((self.fg,) + ev)
        if self.trigger:
            self.trigger(ev)

    def new_inputs_to(self, win):
        return [e for e in self.sent if e[0] == win and e[1] in PRESS]

    def foreground(self):
        return self.fg

    def cursor_in_corner(self, px=5):
        return self.corner

    def key_down(self, name):
        if name in ("space", "esc") and name not in self.down_keys:
            self._toggle()
        self.down_keys.add(name)
        self._after("down", name)

    def key_up(self, name):
        self.down_keys.discard(name)
        self._after("up", name)

    def key(self, name, hold_ms=30):
        if name in ("space", "esc"):
            self._toggle(tap=hold_ms < 30)
        self._after("key", name)

    def touch_tap_client(self, hwnd, x, y):
        if abs(y - self.pause_xy[1]) < 5 and abs(x - self.pause_xy[0]) < 80:
            if self.drop_first_touch:
                self.drop_first_touch = False                # 游戏丢掉这一下
            else:
                self._toggle()
        self._after("touch", round(x), round(y))

    def touch_init(self):
        return True

    def mouse(self, hwnd, x, y, what):
        self._after("mouse_" + what, round(x), round(y))

    def mouse_up_here(self):
        self._after("mouse_up_here")


def live_run(text=AXIS, trigger=None, grab=None, clock=None, deploy=None, drop=0, drop_first_touch=False, **kw):
    ax = make_axis(text)
    ck = clock or FakeClock(speed=6.0)
    stop = threading.Event()
    inp = inputs.PcInput(GAME, armed=True, stop_event=stop)
    fw = FakeW(ck)
    fw.drop = drop
    fw.drop_first_touch = drop_first_touch
    inp.w = fw
    if trigger:
        fw.trigger = lambda ev: trigger(ev, fw, stop)
    logs = []
    ex = Executor(ax, load_stage(ax.level_id), ck, inp, grab, Settings(**{**FAST, **kw}), Names.default(), logs.append,
                  stop_event=stop, size=(1920, 1080))
    ex.learned = True
    with mock.patch.object(Executor, "_deploy", deploy or (lambda self, st, rec: None)), \
            mock.patch.object(winapi, "foreground", lambda: fw.fg):
        rep = ex.run()
    return rep, fw, ck, logs


class PairedActions(unittest.TestCase):
    """成对动作做到一半出事（第三轮审计第 1 条）：失焦后不再发任何新输入；急停 / 甩角后不发后半，
    只在游戏还在前台、读数新鲜、明确在跑时补按一次暂停。"""

    def test_stop_during_step_gap(self):
        def trig(ev, fw, stop):
            if ev == ("down", "esc"):
                stop.set()                                   # ESC 已经按下、暂停键还没按时按了急停
        rep, fw, ck, logs = live_run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n", trigger=trig)
        self.assertIn("急停", rep["result"])
        self.assertNotIn((GAME, "down", "space"), fw.sent)                # 后半没照发
        self.assertIn((GAME, "key", "space"), fw.sent)                    # 核对过在跑以后补按了一次
        self.assertTrue(ck.latest().paused)
        self.assertTrue(any("补按了一次" in s for s in logs), logs)

    def test_focus_lost_during_step_gap(self):
        def trig(ev, fw, stop):
            if ev == ("down", "esc"):
                fw.fg = 99
        rep, fw, ck, logs = live_run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n", trigger=trig)
        self.assertIn("游戏窗口不在前台", rep["result"])
        self.assertEqual(fw.new_inputs_to(99), [])                        # 新的前台窗口什么新输入都没收到
        self.assertTrue(any("没补按暂停" in s for s in logs), logs)        # 日志如实说游戏可能还在跑
        self.assertFalse(ck.latest().paused)

    def test_focus_lost_after_first_touch(self):
        def trig(ev, fw, stop):
            if ev[0] == "touch" and fw.fg == GAME:
                fw.fg = 99
        rep, fw, ck, logs = live_run(trigger=trig)
        self.assertIn("游戏窗口不在前台", rep["result"])
        self.assertEqual([e[1] for e in fw.sent].count("touch"), 1)
        self.assertEqual(fw.new_inputs_to(99), [])

    def test_corner_after_first_touch(self):
        def trig(ev, fw, stop):
            if ev[0] == "touch":
                fw.corner = True
        rep, fw, ck, logs = live_run(trigger=trig)
        self.assertIn("左上角", rep["result"])
        self.assertEqual([e[1] for e in fw.sent].count("touch"), 1)       # 后两下不发
        self.assertTrue(ck.latest().paused)                                # 补按的暂停把游戏停住了

    def test_stop_and_focus_together(self):
        def trig(ev, fw, stop):
            if ev == ("down", "esc"):
                stop.set()
                fw.fg = 99
        rep, fw, ck, logs = live_run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n", trigger=trig)
        self.assertEqual(fw.new_inputs_to(99), [])

    def test_stop_during_mouse_select(self):
        state = {"go": False}

        def trig(ev, fw, stop):
            if ev[0] == "mouse_move":
                state["go"] = True
            if state["go"] and ev == ("down", "esc"):
                stop.set()
        rep, fw, ck, _ = live_run(trigger=trig, select_mode="mouse")
        self.assertIn("急停", rep["result"])
        self.assertFalse(any(e[1] == "mouse_down" for e in fw.sent))      # 急停以后没点单位
        self.assertTrue(ck.latest().paused)

    def test_first_toggle_dropped_in_step(self):
        """第一次步进的 ESC 被游戏丢掉：暂停键那一下反而让游戏跑起来，程序看到在跑就补按暂停，照样走到目标帧。"""
        rep, fw, ck, logs = live_run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n", drop=2, clock=FakeClock(speed=1.0))   # 第 1 次切换是开局暂停，第 2 次是步进的 ESC
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertTrue(any("两下只算了一下" in s for s in logs), logs)

    def test_first_touch_dropped_in_select(self):
        """选中时第一下触摸被游戏丢掉：点单位落在暂停中，第三下反而让游戏跑起来；程序看到在跑就补按暂停。"""
        rep, fw, ck, logs = live_run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n45 技能 D5\n", drop_first_touch=True)
        self.assertTrue(any("选中后游戏在跑" in s for s in logs), logs)
        self.assertIn("超过目标帧", rep["result"])                        # 模拟时钟 6 倍速，停住时已经超帧：不按技能键
        self.assertNotIn((GAME, "key", "e"), fw.sent)
        self.assertTrue(ck.latest().paused)

    def test_mouse_select_when_pause_key_is_esc(self):
        rep, fw, ck, _ = live_run(select_mode="mouse", pause_key="esc", step_mode="same_key")
        self.assertEqual(rep["result"], "完成", rep["result"])
        i = [e[1:] for e in fw.sent].index(("mouse_down", *[e for e in fw.sent if e[1] == "mouse_down"][0][2:]))
        seq = [e[1:] for e in fw.sent][i + 2: i + 4]
        self.assertEqual(seq, [("up", "esc"), ("down", "esc")])           # 同一个键：先松开再按


class Cleanup(unittest.TestCase):
    """清理只松开、不移动（第三轮审计第 2 条）。"""

    def pc(self):
        ck = FakeClock()
        inp = inputs.PcInput(GAME, armed=True, stop_event=threading.Event())
        inp.w = FakeW(ck)
        return inp

    def test_stop_while_dragging_releases_in_place(self):
        inp = self.pc()
        inp.down(400, 500)
        inp.stop_event.set()
        with self.assertRaises(inputs.Abort):
            inp.up(900, 300)                               # 本来要放到目标格
        evs = [e[1] for e in inp.w.sent]
        self.assertEqual(evs, ["mouse_down", "mouse_up_here"])          # 原地松开，没有带坐标的移动 / 松开

    def test_click_cleanup_after_focus_lost(self):
        inp = self.pc()
        w = inp.w

        def trig(ev):
            if ev[0] == "mouse_down":
                w.fg = 99
                inp.stop_event.set()
        w.trigger = trig
        with mock.patch.object(inputs, "time", mock.Mock(sleep=lambda s: None)):
            with self.assertRaises(inputs.Abort):
                inp.click(400, 500)
        self.assertEqual([e[1] for e in w.sent if e[0] == 99], ["mouse_up_here"])

    def test_abort_at_target_is_logged_as_maybe_committed(self):
        def dep(self, st, rec):
            rec["drag_phase"] = "at_target"
            raise inputs.Abort("急停")
        rep, fw, ck, logs = live_run(deploy=dep)
        self.assertTrue(any("可能已经放下" in s for s in logs), logs)
        self.assertTrue(rep["groups"][0]["steps"][0].get("maybe_committed"))


class StubClock:
    def __init__(self, reading):
        self.reading = reading
        self.error = None

    def latest(self):
        return self.reading

    def start(self):
        pass

    def stop(self):
        pass


class Gate(unittest.TestCase):
    """发新输入前的状态门槛（第三轮审计第 3 条）。"""

    def ex_with(self, clock):
        inp = inputs.PcInput(GAME, armed=True, stop_event=threading.Event())
        fw = FakeW(FakeClock())
        inp.w = fw
        ex = Executor(make_axis(AXIS), load_stage("level_crisis_v2_05-01"), clock, inp, None, Settings(**FAST),
                      Names.default(), lambda *_: None, size=(1920, 1080))
        return ex, fw

    def test_no_pause_key_when_clock_lost(self):
        ex, fw = self.ex_with(StubClock(Reading(None, None, False, "idle", time.perf_counter())))
        with self.assertRaises(inputs.Abort):
            ex._pause_now()
        self.assertEqual(fw.sent, [])

    def test_no_input_on_stale_reading(self):
        ex, fw = self.ex_with(StubClock(Reading(100, True, True, "orange_seal", time.perf_counter() - 0.8)))
        ex._cur = 100
        with self.assertRaises(inputs.Abort):
            ex._resume()
        self.assertEqual(fw.sent, [])

    def test_resume_after_menu_warning_does_not_say_the_game_is_still(self):
        # 4302 帧按技能，画面没恢复。继续后时钟仍报暂停，但已经读到 4303。
        for steps, menu in (([{"menu_after_diff": 0.573}], True),
                            ([{"menu_after_diff": 0.009}], False),
                            ([{"menu_after_diff": 0.573}, {}], False)):
            with self.subTest(steps=steps):
                ex, fw = self.ex_with(LiveStub(4302, True, "orange_seal"))
                ex._cur = 4302
                ex.report.append({"steps": steps})
                ex._settle = lambda *a, **kw: (4303, "paused")
                with self.assertRaises(inputs.Abort) as caught:
                    ex._resume()
                self.assertEqual(fw.sent, [(GAME, "key", "space")])
                self.assertEqual("单位菜单" in str(caught.exception), menu)
                self.assertIn("4303", str(caught.exception))
                self.assertNotIn("没在走", str(caught.exception))

    def test_no_resume_when_already_running(self):
        ex, fw = self.ex_with(StubClock(Reading(100, False, True, "orange_seal", time.perf_counter())))
        ex._cur = 100
        with self.assertRaises(inputs.Abort):
            ex._resume()
        self.assertEqual(fw.sent, [])

    def test_source_fallback_stops(self):
        ex, fw = self.ex_with(StubClock(Reading(100, True, True, "costbar_fallback", time.perf_counter())))
        ex._src0 = "orange_seal"
        with self.assertRaises(inputs.Abort) as cm:
            ex._gate("测试")
        self.assertIn("费用条", str(cm.exception))

    def test_state_change_between_steps(self):
        """同一组两步之间游戏被放开了：第二步不发。"""
        def dep(self, st, rec):
            self.clock.toggle_pause()                      # 有人手动继续了游戏
        rep, fw, ck, logs = live_run(deploy=dep, **{})
        self.assertIn("不在暂停", rep["result"])
        self.assertFalse(any(e[1] == "touch" for e in fw.sent))


class SimpleModeGate(unittest.TestCase):
    """简易模式（用户 2026-12-09）：帧对不上、按了继续没看到时钟在走，只记日志照做；硬条件照旧会停。"""

    def simple_ex(self, clock):
        from arkautoplay.executor import simple_mode
        ex, fw = Gate.ex_with(self, clock)
        simple_mode(ex.s)
        logs = []
        ex.log = logs.append
        return ex, fw, logs

    def test_frame_mismatch_is_logged_not_fatal(self):
        """真机两次误停都在这一条上（时钟多数 1 帧）：普通模式停，简易模式记一笔照做，之后按时钟现在的帧算。"""
        reading = Reading(9, True, True, "orange_seal", time.perf_counter())
        ex, _ = Gate.ex_with(self, StubClock(reading))
        with self.assertRaises(inputs.Abort):
            ex._gate("继续", paused_at=8)
        ex, fw, logs = self.simple_ex(StubClock(reading))
        ex._cur = 8
        self.assertEqual(ex._gate("继续", paused_at=8).frame, 9)
        self.assertEqual(ex._cur, 9)
        self.assertTrue(any("简易模式" in ln and "第 9 帧" in ln and "第 8 帧" in ln for ln in logs), logs)
        self.assertEqual(fw.sent, [])

    def test_hard_stops_remain(self):
        ex, _, _ = self.simple_ex(StubClock(Reading(None, None, False, "idle", time.perf_counter())))
        with self.assertRaises(inputs.Abort):                              # 时钟读不到
            ex._gate("继续", paused_at=8)
        ex, _, _ = self.simple_ex(StubClock(Reading(100, True, True, "costbar_fallback", time.perf_counter())))
        ex._src0 = "orange_seal"
        with self.assertRaises(inputs.Abort):                              # 从印章条退回了费用条
            ex._gate("测试")
        ex, fw, _ = self.simple_ex(StubClock(Reading(100, True, True, "orange_seal", time.perf_counter())))
        fw.fg = 999
        with self.assertRaises(inputs.Abort):                              # 游戏窗口不在前台
            ex.inp.key("space")
        ex, fw, _ = self.simple_ex(StubClock(Reading(100, True, True, "orange_seal", time.perf_counter())))
        ex.inp.stop_event.set()
        with self.assertRaises(inputs.Abort):                              # 急停
            ex.inp.key("space")
        self.assertEqual(fw.sent, [])

    def test_a_running_game_still_stops(self):
        """第二次全量审计 C03：简易模式只放过“还停着、帧对不上”。该停着的时候游戏明确在跑，照样停、什么都不发——
        这时发操作帧全是乱的，选中单位那一下还会把暂停按反。印章条、费用条两种来源都一样。"""
        for src in ("orange_seal", "costbar_fallback"):
            ex, fw, _ = self.simple_ex(StubClock(Reading(100, False, True, src, time.perf_counter())))
            ex._cur = 100
            with self.assertRaises(inputs.Abort, msg=src):
                ex._resume()
            with self.assertRaises(inputs.Abort, msg=src):
                ex._step_to(102, 100)
            self.assertEqual(fw.sent, [], src)

    def test_running_guess_while_the_seal_is_covered_is_not_trusted(self):
        """印章条被挡住时“在跑”是看暂停图标猜的（100% 界面缩放下会猜错）：简易模式不因为它停。"""
        ex, _, logs = self.simple_ex(StubClock(Reading(9, False, True, "orange_frozen", time.perf_counter())))
        ex._cur = 8
        with mock.patch.object(ex, "_settle", lambda *a, **k: (9, "running")):
            self.assertEqual(ex._gate("技能", paused_at=8).frame, 9)
        self.assertTrue(any("简易模式" in ln for ln in logs), logs)

    def test_full_dp_running_past_the_pause_does_not_allow_another_toggle(self):
        # 费用满了也是 cost_covered，图标说在跑、按时间推的帧也在涨，不能再按一次“继续”。
        now = time.perf_counter()
        reading = Reading(129, False, True, "cost_covered", now, "dp_full", flaky=True)
        ex, fw, _ = self.simple_ex(StubClock(reading))
        ex._cur = 123
        with mock.patch.object(ex, "_settle", return_value=(129, "running")):
            with self.assertRaisesRegex(inputs.Abort, "游戏不在暂停"):
                ex._resume()
        self.assertEqual(fw.sent, [])

        ex, _, logs = self.simple_ex(StubClock(Reading(129, True, True, "cost_covered", now, "dp_full", flaky=True)))
        self.assertEqual(ex._gate("继续", paused_at=128).frame, 129)
        self.assertTrue(any("简易模式" in ln for ln in logs), logs)

    def test_resume_not_confirmed_keeps_going(self):
        """按了继续，时钟一直读成停着：普通模式停下，简易模式记一笔、接着等下一组。"""
        ex, fw = Gate.ex_with(self, LiveStub(100, True, "orange_seal"))
        ex._cur = 100
        with self.assertRaises(inputs.Abort):
            ex._resume()
        ex, fw, logs = self.simple_ex(LiveStub(100, True, "orange_seal"))
        ex._cur = 100
        ex._resume()
        self.assertIn((GAME, "key", "space"), fw.sent)
        self.assertTrue(any("简易模式" in ln and "不停" in ln for ln in logs), logs)

    def test_whole_run_with_slots_and_no_bar_line(self):
        rep, fw, _ck, logs = live_run(text="30 部署 伊内丝 4,3 右 卡位7\n60 技能 4,3\n", simple=True)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertTrue(any(ln.startswith("简易模式：照轴执行") for ln in logs), logs)


class ClickSelect(unittest.TestCase):
    """“暂停中直接点”（click）：游戏目前不支持（用户 2026-12-09）。面板不再列；命令行留着，选了开跑时提醒。"""

    def test_panel_no_longer_offers_it(self):
        from arkautoplay import panel
        self.assertEqual([k for k, _ in panel.SELECT_MODES], ["touch", "mouse"])

    def test_cli_keeps_it_and_the_run_warns(self):
        from arkautoplay import cli
        self.assertIn("click", cli.SELECT_CHOICES)
        self.assertIn("游戏目前不支持", cli.SELECT_HELP)
        _rep, _fw, _ck, logs = live_run(select_mode="click")
        self.assertTrue(any("暂停中直接点" in ln and "游戏目前不支持" in ln for ln in logs), logs)
        _rep, _fw, _ck, logs = live_run()
        self.assertFalse(any("暂停中直接点" in ln for ln in logs), logs)


class LiveStub:
    """每次读都给新时间戳的固定读数；frames=True 时帧每读一次加 1（真的在跑）。"""

    def __init__(self, frame, paused, source, frames=False):
        self.frame, self.paused, self.source, self.frames = frame, paused, source, frames
        self.error = None

    def latest(self):
        if self.frames:
            self.frame += 1
        return Reading(self.frame, self.paused, True, self.source, time.perf_counter())

    def start(self):
        pass

    def stop(self):
        pass


class SelectOccluded(unittest.TestCase):
    """队友真机（c7a3dd3）：选中凯尔希后时钟读数来源 orange_frozen（印章条被挡住，帧停在 842），暂停图标说在跑，
    程序补按了一次暂停键后停下。现在被挡住时不看图标、只看帧（队友费用尺这时按费用条的走动推帧）：
    帧不动 = 停着，接着做；帧在涨 = 真在跑，才补按暂停。"""

    ex_with = Gate.ex_with

    @staticmethod
    def pause_keys(fw):
        return [e for e in fw.sent if e[1] in ("key", "down", "tap") and len(e) > 2 and e[2] in ("space", "esc")]

    def test_occluded_still_counts_as_paused(self):
        ex, fw = self.ex_with(LiveStub(842, False, "orange_frozen"))
        ex._cur = 842
        self.assertEqual(ex._select_unit((600.0, 400.0)), 842)
        self.assertEqual(self.pause_keys(fw), [], fw.sent)
        self.assertEqual([e[1] for e in fw.sent], ["touch", "touch", "touch"])            # 只有选中的三下
        self.assertEqual(ex._gate("按 E", paused_at=842).frame, 842)                      # 按技能键前的门槛也放行

    def test_occluded_moving_repauses_once(self):
        ex, fw = self.ex_with(LiveStub(842, False, "orange_frozen", frames=True))       # 费用条在走
        ex._cur = 842
        with self.assertRaises(inputs.Abort) as cm:
            ex._select_unit((600.0, 400.0))
        self.assertIn("没停住", str(cm.exception))
        self.assertEqual(len(self.pause_keys(fw)), 1, fw.sent)

    def test_gate_confirms_still_on_the_spot(self):
        """没经过选中后的确认（同组下一步、click 方式、按完技能键以后）：门槛当场按费用条看帧动没动（第四轮审计 F04）。
        帧不动才放行；帧在涨就停下。都不按暂停键。"""
        ex, fw = self.ex_with(LiveStub(842, False, "orange_frozen"))
        self.assertEqual(ex._gate("按 E", paused_at=842).frame, 842)
        self.assertEqual(ex._occl_still_at, 842)
        ex, fw = self.ex_with(LiveStub(842, False, "orange_frozen", frames=True))
        with self.assertRaises(inputs.Abort):
            ex._gate("按 E", paused_at=842)
        self.assertEqual(self.pause_keys(fw), [], fw.sent)

    def test_step_does_not_trust_the_icon_alone(self):
        """被挡住、帧不动、只有图标说在跑：步进不补按暂停，停下（第四轮审计 F04）。"""
        ex, fw = self.ex_with(LiveStub(842, False, "orange_frozen"))
        ex._occl_still_at = 842
        with self.assertRaises(inputs.Abort) as cm:
            ex._step_to(843, 842)
        self.assertIn("只有暂停图标说在跑", str(cm.exception))
        self.assertEqual([e for e in self.pause_keys(fw) if e[1] == "key"], [], fw.sent)   # 没有补按

    def test_resume_while_occluded_waits_and_does_not_stop(self):
        """继续也不把图标当证据，但不再因此停下。真机 2026-12-12：按继续那一下爆炸特效盖在印章条上，程序停了，
        时钟记录里 0.09 秒后印章条就读回来、帧一直在走。现在最多等 1 秒；还是看不出来只记一笔，接着等下一组，
        除了那一下继续不再按任何键。"""
        ex, fw = self.ex_with(LiveStub(842, False, "orange_frozen"))
        ex._cur = ex._occl_still_at = 842
        logs = []
        ex.log = logs.append
        t = time.perf_counter()
        ex._resume()                                                                     # 不抛 Abort
        self.assertGreaterEqual(time.perf_counter() - t, 0.9)                            # 等满了才放弃
        self.assertTrue(any("没法确认游戏跑起来了" in s for s in logs), logs)
        self.assertEqual(len(self.pause_keys(fw)), 1, fw.sent)                           # 只有继续那一下

    def test_resume_while_occluded_sees_the_seal_come_back(self):
        class CoveredThenBack(LiveStub):
            """按继续前：印章条看得见、停着；之后 0.3 秒：被挡住、帧不动、图标说在跑；再之后：印章条回来，帧在走。"""
            def __init__(self, frame):
                super().__init__(frame, True, "orange_seal")
                self.t0 = None

            def latest(self):
                now = time.perf_counter()
                if self.t0 is None:
                    return Reading(self.frame, True, True, "orange_seal", now)
                if now - self.t0 < 0.3:
                    return Reading(self.frame, False, True, "orange_frozen", now)
                return Reading(self.frame + 1 + int((now - self.t0 - 0.3) * 30), False, True, "orange_seal", now)

        ck = CoveredThenBack(3712)
        ex, fw = self.ex_with(ck)
        ex._cur = 3712
        fw.trigger = lambda ev: setattr(ck, "t0", time.perf_counter()) if ev[-1] == "space" and ck.t0 is None else None
        logs = []
        ex.log = logs.append
        t = time.perf_counter()
        ex._resume()
        self.assertLess(time.perf_counter() - t, 0.8)                                    # 印章条一回来就放行，不用等满
        self.assertFalse(any("没法确认" in s for s in logs), logs)
        self.assertEqual(len(self.pause_keys(fw)), 1, fw.sent)

    def test_seal_visible_at_first_then_covered_by_the_unit_panel(self):
        """队友真机 2026-12-09（他自己改的版本，门槛还是第四轮审计之前的写法）：触摸选中凯尔希，头一百多毫秒印章条还看得见、
        读数是停着，选中后的确认就这样过了；随后单位面板滑进来把印章条盖住（那时印章条填充只有 140 像素，全在面板底下），
        费用尺退回看暂停图标，界面缩放 100% 时那一行亮度 115、界限 110，读成“在跑”，按 E 前被拦下。
        现在的门槛当场按费用条确认帧没动就放行，不按暂停键。"""
        class SealThenCovered(LiveStub):
            def __init__(self, frame, visible_s):
                super().__init__(frame, True, "orange_seal")
                self.visible_s, self.t0 = visible_s, None

            def latest(self):
                now = time.perf_counter()
                if self.t0 is None or now - self.t0 < self.visible_s:
                    return Reading(self.frame, True, True, "orange_seal", now)
                return Reading(self.frame, False, True, "orange_frozen", now)

        ck = SealThenCovered(851, 0.25)
        ex, fw = self.ex_with(ck)
        ex._cur = 851
        ck.t0 = time.perf_counter()
        self.assertEqual(ex._select_unit((600.0, 400.0)), 851)
        self.assertIsNone(ex._occl_still_at)                                             # 选中后的确认看到的是没被挡住的印章条
        time.sleep(0.3)                                                                  # 相当于 select_wait_ms：面板已经盖上
        r = ex._gate("按 E", paused_at=851)
        self.assertEqual((r.frame, r.source), (851, "orange_frozen"))
        self.assertEqual(ex._occl_still_at, 851)
        self.assertEqual(self.pause_keys(fw), [], fw.sent)

    def test_really_running_still_repauses(self):
        ex, fw = self.ex_with(LiveStub(842, False, "orange_seal", frames=True))
        ex._cur = 842
        with self.assertRaises(inputs.Abort) as cm:
            ex._select_unit((600.0, 400.0))
        self.assertIn("orange_seal", str(cm.exception))
        self.assertEqual(len(self.pause_keys(fw)), 1, fw.sent)                           # 真在跑：照旧补按一次


class TeamBookkeeping(unittest.TestCase):
    """队友真机（c7a3dd3）：撤过一次的指挥中心、书刀和财字后面被记账拦下 / 误报。"""

    TEXT = ("卡栏: 可露希尔 酒神 书刀\n"
            "召唤: 指挥中心=可露希尔:1 财字=关卡:1\n"
            "439 部署 可露希尔 3,3 上\n同帧 部署 指挥中心 3,6\n632 撤退 3,6\n1750 撤退 指挥中心 3,6\n"
            "1800 部署 酒神 3,5 右\n2309 部署 书刀 1,6\n2766 部署 财字 4,5\n3543 部署 书刀 1,1\n"
            "4450 部署 财字 10,1\n4722 撤退 迷狂牢笼 5,6\n4795 撤退 5,6\n7740 部署 书刀 7,6\n")

    def check(self, text):
        from arkautoplay.cli import check_axis
        ax = make_axis(text)
        return ax, check_axis(ax, load_stage(ax.level_id), Names.default())

    def test_teammate_axis_checks(self):
        ax, (errs, warns) = self.check(self.TEXT)
        self.assertEqual(errs, [])
        self.assertFalse([w for w in warns if "(3,6)" in w or "财字" in w or "书刀" in w], warns)
        self.assertEqual([w.split("行")[0] for w in warns], ["第 13 "])          # 只剩没写名字的那次撤牢笼
        self.assertIn("迷狂牢笼", warns[0])

    def test_command_center_stays_on_tile(self):
        from arkautoplay.bar import BarTracker
        ax = make_axis(self.TEXT)
        b = BarTracker(ax.bar, ax.tokens, ax.steps)
        b.deploy("char_4228_closur", (3, 3))
        b.deploy("token_10066_closur_ourbase", (3, 6))
        for _ in range(4):
            self.assertEqual(b.retreat((3, 6)), "token_10066_closur_ourbase")
        self.assertIn((3, 6), b.on_tile)

    def test_book_knife_grants_dig_card(self):
        from arkautoplay.bar import BarTracker
        ax = make_axis(self.TEXT)
        b = BarTracker(ax.bar, ax.tokens, ax.steps)
        zc, sd = "trap_289_zicai", "trap_286_tjgsd"
        line = {(st.frame, st.card): st.line for st in ax.steps}
        self.assertIsNone(b.slot_of(zc))                                           # 开局 0 张，不显示
        self.assertIsNotNone(b.slot_of(sd))
        b.deploy(sd, (1, 6), line=line[(2309, sd)])
        self.assertIsNotNone(b.slot_of(zc))
        self.assertIsNotNone(b.slot_of(sd))                                        # 书刀卡回卡栏冷却
        self.assertNotIn((1, 6), b.on_tile)                                        # 挖完自己离场
        b.deploy(zc, (4, 5))
        self.assertIsNone(b.slot_of(zc))
        self.assertNotIn((4, 5), b.on_tile)
        n = b.count
        b.deploy(sd, (7, 6), line=line[(7740, sd)])                                # 轴里后面没用字卡：多一张不知道是哪张的卡
        self.assertEqual(b.count, n + 1)

    def test_card_order_follows_deck(self):
        """队友真机两轮：以为召唤物在最右（最右其实是书刀）；改成右数第 2 张也不对。客户端机器码（研究项目读的）：
        开局按（是否关卡卡、费用、职业、卡键）排好，屏幕从左往右只摆可见的卡；召唤物要主人在场、还有张数才显示。
        下面三个读点是报告第 3 节的 7457 轴实例（引擎回放）。"""
        from arkautoplay.bar import BarTracker
        ines, wang, clo, kal, man, pha, sd = ("char_4087_ines", "char_2027_wang", "char_4228_closur", "char_1052_kalts2",
                                              "char_4204_mantra", "char_1042_phatm2", "trap_286_tjgsd")
        cc, piece, zc = "token_10066_closur_ourbase", "token_10064_wang_stone1", "trap_289_zicai"
        b = BarTracker([ines, wang, clo, kal, man, pha, sd],
                       {cc: {"owner": clo, "stock": 1}, piece: {"owner": wang, "stock": 30}, zc: {"owner": "", "stock": 0}})
        self.assertEqual(b.visible, [ines, wang, clo, kal, man, pha, sd])        # 开局
        b.deploy(ines, (4, 3))
        b.deploy(clo, (3, 3))
        self.assertEqual(b.visible, [cc, wang, kal, man, pha, sd])               # 439 帧放下可露希尔后：指挥中心在最左
        self.assertEqual(b.slot_of(cc), 5)
        b.deploy(cc, (3, 6))
        self.assertEqual(b.visible, [wang, kal, man, pha, sd])                   # 指挥中心用完（剩 0 张）不显示
        for c, t in ((kal, (2, 5)), (man, (3, 4)), (pha, (3, 5)), (wang, (2, 4))):
            b.deploy(c, t)
        b.grant_at = {50: zc}
        b.deploy(sd, (1, 6), line=50)
        self.assertEqual(b.visible, [piece, zc, sd])                             # 2370 帧：棋子 → 财字 → 书刀（冷却中）
        self.assertEqual((b.slot_of(piece), b.slot_of(zc), b.slot_of(sd)), (2, 1, 0))
        b.retreat((2, 4))
        self.assertEqual(b.visible, [wang, zc, sd])                              # 望撤了：棋子不显示（主人不在场），望回来
        b.deploy(sd, (7, 6), line=99)                                            # 轴里没用到的字卡：0 费关卡卡，排在书刀左边
        self.assertEqual(b.visible, [wang, zc, "<字卡?>", sd])

    KNIFE_OWNER = ("关卡: level_crisis_v2_05-01\n"
                   "卡栏: 伊内丝 望 凯尔希 真言 酒神 可露希尔 书刀\n"
                   "召唤: 指挥中心=可露希尔:1 棋子=望:99 财字={o} 兵字={o}\n"
                   "30 部署 伊内丝 4,3 右 卡位7\n428 部署 可露希尔 2,4 上 卡位2\n同帧 部署 指挥中心 2,6 卡位6\n"
                   "633 部署 凯尔希 2,5 右 卡位4\n888 部署 真言 3,3 上 卡位3\n1523 部署 酒神 3,5 右 卡位2\n"
                   "1524 部署 望 3,4 上 卡位2\n同帧 部署 棋子 8,5 卡位2\n2617 部署 书刀 1,6 卡位1\n"
                   "2630 部署 棋子 4,6 卡位1\n2740 部署 财字 7,6 卡位2\n3079 部署 书刀 10,1 卡位1\n"
                   "3216 部署 棋子 6,6 卡位3\n3713 部署 兵字 4,5 卡位2\n3790 部署 棋子 3,6 卡位2\n")

    def test_dig_card_owned_by_knife_sorts_as_level_card(self):
        """队友真机（9af4f14，2026-12-09）：轴里“召唤”写 财字=书刀:1 兵字=书刀:1，记账把字卡当成书刀的召唤物、按 0 费
        排到棋子左边（“以为财字在最左”）；截图（第 3297 帧）上是 棋子 → 兵字 → 书刀。卡位是他照游戏里看到的手写的。
        现在主人写书刀和写关卡一样排。"""
        from arkautoplay.bar import BarTracker
        wang, sd = "char_2027_wang", "trap_286_tjgsd"
        piece, zc, zb = "token_10064_wang_stone1", "trap_289_zicai", "trap_291_zibin"
        orders = []
        for owner in (sd, ""):
            b = BarTracker([wang, sd], {piece: {"owner": wang, "stock": 99}, zc: {"owner": owner, "stock": 1},
                                        zb: {"owner": owner, "stock": 1}})
            b.deploy(wang, (3, 4), frame=1524)
            b.grant_at = {7: zc, 9: zb}
            b.deploy(sd, (1, 6), line=7, frame=2617)
            b.at(2740)
            orders.append(list(b.visible))
            self.assertEqual(b.visible, [piece, zc, sd])                         # 2740 帧：棋子 → 财字 → 书刀
            b.deploy(zc, (7, 6), frame=2740)
            b.deploy(sd, (10, 1), line=9, frame=3079)
            b.at(3297)
            self.assertEqual(b.visible, [piece, zb, sd])                         # 3297 帧的截图：棋子 → 兵字 → 书刀
        self.assertEqual(orders[0], orders[1])
        for o in ("书刀:1", "书刀:0", "关卡:0"):                                    # 整条轴：手写的卡位和记账一处都不差
            _, (errs, warns) = self.check(self.KNIFE_OWNER.format(o=o))
            self.assertEqual(errs, [], o)
            self.assertFalse([w for w in warns if "卡位" in w], (o, warns))

    def test_card_order_matches_footage(self):
        """录像核对（2026-12-08，攻略组七人 920 录像，编队多一个麦哲伦）：指挥中心出现在最左；书刀挖出财字后
        无人机 → 棋子 → 可露希尔（冷却）→ 财字 → 书刀（冷却）。“召唤物紧跟主人”的记法在这几处都对不上。"""
        from arkautoplay.bar import BarTracker
        ines, wang, clo, kal, man, mgl, pha, sd = ("char_4087_ines", "char_2027_wang", "char_4228_closur",
                                                   "char_1052_kalts2", "char_4204_mantra", "char_248_mgllan",
                                                   "char_1042_phatm2", "trap_286_tjgsd")
        cc, piece, drone, zc = ("token_10066_closur_ourbase", "token_10064_wang_stone1", "token_10005_mgllan_drone1",
                                "trap_289_zicai")
        b = BarTracker([ines, wang, clo, kal, man, mgl, pha, sd],
                       {cc: {"owner": clo, "stock": 1}, piece: {"owner": wang, "stock": 30},
                        drone: {"owner": mgl, "stock": 30}, zc: {"owner": "", "stock": 0}})
        b.deploy(ines, (4, 3), frame=6)
        self.assertEqual(b.visible, [wang, clo, kal, man, mgl, pha, sd])         # 试打录像开局（伊内丝已上场）
        b.deploy(clo, (3, 3), frame=437)
        self.assertEqual(b.visible, [cc, wang, kal, man, mgl, pha, sd])          # 计时 00:14:17：指挥中心在最左
        b.deploy(cc, (2, 6), frame=437)
        for c, t, f in ((kal, (2, 5), 632), (man, (3, 4), 914), (mgl, (1, 4), 1000), (pha, (3, 5), 1500),
                        (wang, (2, 4), 1500)):
            b.deploy(c, t, frame=f)
        b.retreat((3, 3), frame=2000)
        b.grant_at = {50: zc}
        b.deploy(sd, (1, 6), line=50, frame=2833)
        b.at(2863 + 2)
        self.assertEqual(b.visible, [drone, piece, clo, zc, sd])                 # 计时 01:35:13 起

    def test_book_knife_off_bar_while_digging(self):
        """书刀挖字期间卡不在卡栏上、字卡也没出来；挖完两张同一帧出现（引擎 32 帧，试打录像约 30 帧）。"""
        from arkautoplay.bar import DIG_FRAMES, BarTracker
        wang, sd, zc, piece = "char_2027_wang", "trap_286_tjgsd", "trap_289_zicai", "token_10064_wang_stone1"
        b = BarTracker([wang, sd], {piece: {"owner": wang, "stock": 30}, zc: {"owner": "", "stock": 0}})
        b.deploy(wang, (2, 4), frame=1500)
        b.grant_at = {7: zc}
        b.deploy(sd, (1, 6), line=7, frame=2309)
        b.at(2309 + DIG_FRAMES - 1)
        self.assertEqual(b.visible, [piece])                                     # 挖字中：书刀在场，财字还没给
        self.assertEqual(b.slot_of(piece), 0)
        self.assertIsNone(b.slot_of(sd))
        b.at(2309 + DIG_FRAMES)
        self.assertEqual(b.visible, [piece, zc, sd])
        self.assertEqual(b.slot_of(piece), 2)
        c = BarTracker([wang, sd], {piece: {"owner": wang, "stock": 30}, zc: {"owner": "", "stock": 0}})
        c.grant_at = {7: zc}
        c.deploy(sd, (1, 6), line=7)                                              # 不给帧：当场挖完（旧行为）
        self.assertEqual(c.visible, [wang, zc, sd])

    def test_new_token_card_trusts_screenshot(self):
        """召唤物卡第一次出现：截图里唯一一张新卡的位置和记账不一致时信截图；干员卡照旧信记账。"""
        from arkautoplay.inputs import NullInput
        ax = make_axis(self.TEXT)
        ck = FakeClock()
        ex = Executor(ax, load_stage(ax.level_id), ck, NullInput(ck), None, Settings(**FAST), Names.default(),
                      lambda *_: None, size=(1920, 1080))
        ex.learned = True
        img = np.zeros((1080, 1920, 3), np.uint8)
        ex.bar.deploy("char_4228_closur", (3, 3))
        exp = ex.bar.slot_of("token_10066_closur_ourbase")
        with mock.patch.object(ex.cards, "learn_new", return_value=(exp + 2, 80.0, "新卡")):
            self.assertEqual(ex._find_card("token_10066_closur_ourbase", img)[0], exp + 2)
        exp_op = ex.bar.slot_of("char_1042_phatm2")
        with mock.patch.object(ex.cards, "learn_new", return_value=(exp_op + 1, 80.0, "新卡")):
            self.assertEqual(ex._find_card("char_1042_phatm2", img)[0], exp_op)

    def test_dig_card_without_knife_warns_not_error(self):
        _, (errs, warns) = self.check("卡栏: 书刀\n召唤: 财字=关卡:0\n100 部署 财字 4,5\n")
        self.assertEqual(errs, [])
        self.assertTrue(any("书刀" in w and "财字" in w for w in warns), warns)

    def test_token_before_owner_is_error(self):
        _, (errs, _w) = self.check("卡栏: 可露希尔\n召唤: 指挥中心=可露希尔:1\n100 部署 指挥中心 3,6\n200 部署 可露希尔 3,3 上\n")
        self.assertTrue(any("主人" in e and "可露希尔" in e for e in errs), errs)

    def test_executor_occupied_keeps_command_center(self):
        from arkautoplay.inputs import NullInput
        ax = make_axis(self.TEXT)
        ck = FakeClock()
        ex = Executor(ax, load_stage(ax.level_id), ck, NullInput(ck), None, Settings(**FAST), Names.default(),
                      lambda *_: None, size=(1920, 1080))
        ex._replay(len(ex.groups))
        self.assertIn((3, 6), ex.occupied)
        self.assertNotIn((1, 6), ex.occupied)
        self.assertNotIn((4, 5), ex.occupied)

    def test_convert_draft_sorts_by_cost(self):
        """转换器的“卡栏:”草稿按客户端开局排序：干员费用从低到高（内置费用表），关卡卡在后；有干员不在表里就照出场顺序。"""
        import contextlib
        import io
        from arkautoplay import cli

        def draft(ops):
            with tempfile.TemporaryDirectory() as d:
                src = fixture(d, {"ops": ops})
                out = Path(d) / "o.txt"
                with contextlib.redirect_stdout(io.StringIO()):
                    cli.main(["convert", str(src), "-o", str(out)])
                return AX.load(out, Names.default()).bar

        sp = lambda i, card: {"id": f"s{i}", "op": "spawn", "frame": 10 * i, "col": 1, "row": 1, "card": card}  # noqa: E731
        self.assertEqual(draft([sp(1, "char_4204_mantra"), sp(2, "trap_286_tjgsd"), sp(3, "char_4087_ines"), sp(4, "char_2027_wang")]),
                         ["char_4087_ines", "char_2027_wang", "char_4204_mantra", "trap_286_tjgsd"])
        self.assertEqual(draft([sp(1, "char_4204_mantra"), sp(2, "char_002_amiya"), sp(3, "char_4087_ines")]),
                         ["char_4204_mantra", "char_002_amiya", "char_4087_ines"])

    def test_support_operator_sorts_last_among_operators(self):
        """助战（用户 2026-12-09；客户端开局排序第二键“是否助战”）：排在自己的干员、召唤物后面，关卡卡前面，不看费用。"""
        import contextlib
        import io
        from arkautoplay import bar as B
        from arkautoplay import cli
        ines, wang, mantra, pha, sd = "char_4087_ines", "char_2027_wang", "char_4204_mantra", "char_1042_phatm2", "trap_286_tjgsd"
        sp = lambda i, card: {"id": f"s{i}", "op": "spawn", "frame": 10 * i, "col": 1, "row": 1, "card": card}  # noqa: E731
        with tempfile.TemporaryDirectory() as d:                                         # 转换器：--support 真言 → 真言 19 费也排到酒神 28 后面
            src = fixture(d, {"ops": [sp(1, mantra), sp(2, sd), sp(3, pha), sp(4, ines)]})
            out = Path(d) / "o.txt"
            with contextlib.redirect_stdout(io.StringIO()):
                cli.main(["convert", str(src), "-o", str(out), "--support", "真言"])
            ax = AX.load(out, Names.default())
            self.assertEqual(ax.bar, [ines, pha, mantra, sd])
            self.assertEqual(ax.support, mantra)
            self.assertIn("助战: 真言", out.read_text(encoding="utf-8"))
        _, (errs, warns) = self.check("卡栏: 伊内丝 酒神 真言 书刀\n助战: 真言\n10 部署 伊内丝 4,3 右\n")
        self.assertEqual((errs, [w for w in warns if "助战" in w]), ([], []))                   # 写对了：不多话
        _, (errs, warns) = self.check("卡栏: 伊内丝 真言 酒神 书刀\n助战: 真言\n10 部署 伊内丝 4,3 右\n")
        self.assertEqual(errs, [])
        self.assertEqual(len([w for w in warns if "助战" in w and "酒神" in w]), 1, warns)       # 助战没排在干员最后：提示
        _, (errs, _w) = self.check("卡栏: 伊内丝 酒神 书刀\n助战: 真言\n10 部署 伊内丝 4,3 右\n")
        self.assertTrue(any("助战" in e and "不在" in e for e in errs), errs)
        tok = {"token_x": {"owner": wang, "stock": 3}}                                   # 自己的召唤物再贵也在助战左边
        with mock.patch.dict(B.DECK_COST, {"token_x": 30}):
            self.assertEqual(B.BarTracker([ines, wang, mantra, sd], tok).deck, [ines, wang, mantra, "token_x", sd])
            self.assertEqual(B.BarTracker([ines, wang, mantra, sd], tok, support=mantra).deck, [ines, wang, "token_x", mantra, sd])

    def test_check_trace_gives_the_inferred_bar(self):
        """check --list 用：每个部署步之前推算的卡栏和这张卡右数第几张。"""
        from arkautoplay.cli import check_axis
        ax = make_axis(self.TEXT)
        trace = {}
        check_axis(ax, load_stage(ax.level_id), Names.default(), trace)
        by_frame = {s.frame: s.line for s in ax.steps if s.op == "deploy" and s.card == "trap_289_zicai"}
        slot, vis = trace[by_frame[2766]]
        self.assertEqual((slot, vis), (1, ["trap_289_zicai", "trap_286_tjgsd"]))           # 财字在书刀左边，右数第 2 张
        self.assertEqual(sorted(trace), sorted(s.line for s in ax.steps if s.op == "deploy"))

    def test_convert_draft_hides_dig_cards(self):
        import contextlib
        import io
        from arkautoplay import cli
        ops = [{"id": "K", "op": "spawn", "frame": 100, "col": 1, "row": 6, "card": "trap_286_tjgsd"},
               {"id": "Z", "op": "spawn", "frame": 200, "col": 4, "row": 5, "card": "trap_289_zicai"}]
        with tempfile.TemporaryDirectory() as d:
            src = fixture(d, {"ops": ops})
            out = Path(d) / "o.txt"
            with contextlib.redirect_stdout(io.StringIO()):
                cli.main(["convert", str(src), "-o", str(out)])
            text = out.read_text(encoding="utf-8")
            ax = AX.load(out, Names.default())
        self.assertIn("trap_286_tjgsd", ax.bar)
        self.assertNotIn("trap_289_zicai", ax.bar)
        self.assertEqual(ax.tokens["trap_289_zicai"]["stock"], 0)
        self.assertIn("财字=关卡:0", text)


class MenuCheck(unittest.TestCase):
    """选中后截图看菜单开 / 关：默认只记日志（第三轮审计第 5 条），stop 才停，off 不截图。"""

    A = np.zeros((1080, 1920, 3), np.uint8)
    B = A.copy()
    B[:, :900] = 200                                         # 菜单开着：左边弹出面板、镜头转了

    def run_with(self, opens=True, closes=True, **kw):
        st = {"open": False, "grabs": 0}

        def trig(ev, fw, stop):
            if ev[0] == "touch" and abs(ev[2] - fw.pause_xy[1]) >= 5 and opens:
                st["open"] = True
            if ev == ("key", "e") and closes:
                st["open"] = False

        def grab():
            st["grabs"] += 1
            return self.B if st["open"] else self.A
        out = live_run(trigger=trig, grab=grab, **kw)
        return out + (st,)

    def test_default_is_warn(self):
        self.assertEqual(Settings().menu_check, "warn")
        rep, fw, ck, logs, st = self.run_with(closes=False)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertTrue(any("菜单可能还开着" in s for s in logs))

    def test_menu_opens_and_closes(self):
        rep, *_ = self.run_with()
        step = rep["groups"][1]["steps"][0]
        self.assertGreater(step["menu_open_diff"], 0.3)
        self.assertLess(step["menu_after_diff"], 0.05)

    def test_stop_mode(self):
        rep, *_ = self.run_with(opens=False, menu_check="stop")
        self.assertIn("可能没选中单位", rep["result"])
        rep, fw, ck, logs, st = self.run_with(closes=False, menu_check="stop")
        self.assertIn("菜单可能还开着", rep["result"])
        self.assertTrue(ck.latest().paused)

    def test_off_takes_no_screenshots_for_menu(self):
        rep, fw, ck, logs, st = self.run_with(menu_check="off")
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertEqual(st["grabs"], 0)

    def test_diff_numbers(self):
        self.assertEqual(menu_diff(self.A, self.A), 0.0)
        self.assertGreater(menu_diff(self.A, self.B), 0.3)
        self.assertIsNone(menu_diff(self.A, self.A[:500]))


class SlowClock(FakeClock):
    def set_speed(self, v):
        with self._lock:
            self._advance()
            self.speed = v


class RunSegments(unittest.TestCase):
    """恢复运行后的帧速只记日志，不据此停或按键（第三轮审计第 6 条）。"""

    def test_slow_segment_logged_not_acted_on(self):
        ck = SlowClock(speed=6.0)

        def trig(ev, fw, stop):
            if ev == ("key", "e"):
                ck.set_speed(2.0)                            # 按了技能键以后变慢
        text = "卡栏: 伊内丝\n200 部署 伊内丝 D5 右\n205 技能 D5\n260 撤退 D5\n"
        rep, fw, _, _ = live_run(text, trigger=trig, clock=ck)
        self.assertEqual(rep["result"], "完成", rep["result"])
        segs = rep["info"]["run_segments"]
        self.assertTrue(segs and segs[0]["fps"] < 100, segs)              # 记下了慢的那一段（6 倍速是 180）
        self.assertEqual(segs[0]["source"], "fake")


class ReleaseOnError(unittest.TestCase):
    """按下以后中途出错也要松开（Dot 第 3 条、第二轮审计第 16、17 条）；触摸包暂时被拒时有限重试（第三轮第 7 条）。"""

    def test_key_released_on_interrupt(self):
        ev = []

        def boom(ms):
            raise KeyboardInterrupt
        with mock.patch.object(winapi, "_key_event", lambda n, up: ev.append((n, up))), \
                mock.patch.object(winapi, "precise_sleep", boom):
            with self.assertRaises(KeyboardInterrupt):
                winapi.key("e", 30)
        self.assertEqual(ev, [("e", False), ("e", True)])

    def touch_with(self, script):
        """script：每个包按顺序给 None（成功）或错误码。返回发出的包（flags 列表）。"""
        ev = []
        it = iter(script)

        def fake(sx, sy, flags):
            ev.append(flags)
            code = next(it, None)
            if code is not None:
                raise OSError(code, "测试")
        with mock.patch.object(winapi, "_touch", fake), mock.patch.object(winapi, "touch_init", lambda: True):
            try:
                winapi.touch_tap(10, 10)
                return ev, None
            except OSError as e:
                return ev, e

    def names(self, ev):
        return ["DOWN" if f & winapi.PF_DOWN else "UPDATE" if f & winapi.PF_UPDATE else "UP" for f in ev]

    def test_not_ready_is_retried(self):
        ev, err = self.touch_with([21, 21, None, 21, None, None])
        self.assertIsNone(err)
        self.assertEqual(self.names(ev), ["DOWN", "DOWN", "DOWN", "UPDATE", "UPDATE", "UP"])

    def test_update_fails_then_up_is_retried(self):
        ev, err = self.touch_with([None, 5, 21, 21, None])
        self.assertEqual(err.errno, 5)
        self.assertEqual(self.names(ev), ["DOWN", "UPDATE", "UP", "UP", "UP"])

    def test_down_fails_no_up(self):
        ev, err = self.touch_with([5])
        self.assertEqual(self.names(ev), ["DOWN"])                         # 没按下就不抬

    def pc_with_failing_release(self, fails):
        """fails：接下来多少次松开（键、鼠标都算）被系统拒绝；None = 一直拒绝。"""
        inp = inputs.PcInput(GAME, armed=True)
        fw = FakeW(FakeClock())
        inp.w = fw
        left = {"n": fails}
        ok_key_up, ok_mouse_up = fw.key_up, fw.mouse_up_here

        def refuse():
            if left["n"] is None:
                return True
            if left["n"] > 0:
                left["n"] -= 1
                return True
            return False

        def key_up(name):
            if refuse():
                raise OSError(5, "测试：系统拒绝")
            ok_key_up(name)

        def mouse_up_here():
            if refuse():
                raise OSError(5, "测试：系统拒绝")
            ok_mouse_up()
        fw.key_up, fw.mouse_up_here = key_up, mouse_up_here
        return inp, fw

    def test_failed_key_up_is_remembered_and_retried(self):
        """Dot 2026-12-09 第 1 条：第一次松键被系统拒绝，以前内部已经当它松开了，之后清理不再去松。
        现在发成了才算松开；清理时再试，成了才忘掉。"""
        inp, fw = self.pc_with_failing_release(1)
        with mock.patch.object(winapi, "foreground", lambda: GAME):
            inp.key_down("esc")
        with self.assertRaises(OSError):
            inp.key_up("esc")
        self.assertEqual(inp.stuck(), ["esc"])                             # 还记着它可能按着
        self.assertNotIn((GAME, "up", "esc"), fw.sent)
        self.assertEqual(inp._release(), [])                               # 清理：再试一次，成了
        self.assertIn((GAME, "up", "esc"), fw.sent)
        self.assertEqual(inp.stuck(), [])

    def test_release_that_keeps_failing_is_reported_not_forgotten(self):
        inp, fw = self.pc_with_failing_release(None)
        with mock.patch.object(winapi, "foreground", lambda: GAME):
            inp.key_down("esc")
            inp.down(100, 100)
        self.assertEqual(inp._release(), ["鼠标左键", "esc"])               # 两样都没松开成：说出来
        self.assertEqual(inp.stuck(), ["鼠标左键", "esc"])                  # 而且还记着
        fw.key_up = lambda name: fw._after("up", name)                     # 系统恢复了
        fw.mouse_up_here = lambda: fw._after("mouse_up_here")
        self.assertEqual(inp._release(), [])
        self.assertEqual(inp.stuck(), [])
        self.assertIn((GAME, "up", "esc"), fw.sent)
        self.assertIn((GAME, "mouse_up_here"), fw.sent)

    def test_run_ends_by_reporting_keys_it_could_not_release(self):
        """整次运行：步进按下 ESC 以后系统开始拒绝松键，同时急停。结束时日志和明细都要写明 ESC 可能还按着。"""
        def trig(ev, fw, stop):
            if ev == ("down", "esc") and not stop.is_set():
                def refused(name):
                    raise OSError(5, "测试：系统拒绝")
                fw.key_up = refused
                stop.set()
        rep, fw, _ck, logs = live_run(trigger=trig)
        self.assertTrue(rep["result"].startswith("停止"), rep["result"])
        self.assertEqual(rep["info"].get("stuck_inputs"), ["esc"])
        self.assertTrue(any("没松开成" in ln and "esc" in ln for ln in logs), logs)
        self.assertTrue(any(ln.startswith("注意：结束时") and "esc" in ln for ln in logs), logs)

    def test_report_names_the_build_and_the_axis_hash(self):
        """Dot 2026-12-09 第 3、4 条：每次运行的明细自己记是哪一版程序、读入的轴文件的哈希。"""
        rep, _fw, _ck, _logs = live_run()
        self.assertTrue(rep["build"].startswith("0.1.0"), rep["build"])
        self.assertRegex(rep["axis_sha256"], r"^[0-9a-f]{64}$")

    def test_pcinput_does_not_release_unpressed_keys(self):
        ck = FakeClock()
        inp = inputs.PcInput(GAME, armed=True)
        inp.w = FakeW(ck)
        inp.key_up("space")
        self.assertEqual(inp.w.sent, [])


class SwipeShort(unittest.TestCase):
    """朝向手势被画面边缘截得太短：划之前就停（第三轮审计第 8 条）。"""

    def test_stop_before_short_swipe(self):
        from arkautoplay.inputs import NullInput

        class Edge:
            def tile(self, col, row, z=None):
                return (10.0 + col, 500.0)                 # 贴着画面左边：往左划会被夹得很短
        ax = make_axis("卡栏: 伊内丝\n40 部署 伊内丝 D5 左\n")
        ck = FakeClock(speed=6.0)
        inp = NullInput(ck)
        ex = Executor(ax, load_stage(ax.level_id), ck, inp, None, Settings(**FAST, fast_drag=False), Names.default(), lambda *_: None,
                      size=(1920, 1080))
        ex.learned = True
        with mock.patch.object(Executor, "_side", lambda self, card: (Edge(), {"how": "测试"})):
            rep = ex.run()
        self.assertIn("太短", rep["result"])
        self.assertEqual([r[0] for r in inp.records].count("down"), 1)     # 只有拿卡那一下，没划


class HighlandSwipe(unittest.TestCase):
    """朝向手势（队友真机：可露希尔等高台干员朝向拖不动，伊内丝正常）。投影用涤墨关卡数据：高台 z = −0.4。
    joystick_pick 照客户端摇杆的判法（见 executor 里摇杆常量的注释）：偏移 = 取整(当前 − 按下)，屏幕 y 向上，
    超过半径按半径截，除以半径，先看 x 超没超 ±0.5，再看 y。"""

    MAP_VEC = {"up": (0.0, 1.0), "right": (1.0, 0.0), "down": (0.0, -1.0), "left": (-1.0, 0.0)}
    TEAM = ((3, 3, "up"), (4, 3, "right"), (2, 5, "right"), (3, 5, "right"), (2, 4, "up"), (3, 4, "up"))
    # 六人轴里的格（列, 行）和朝向：可露希尔、伊内丝（地面）、凯尔希·思衡托、酒神、望、真言

    def setUp(self):
        from arkautoplay import camera as CAM
        self.CAM = CAM
        self.stage = load_stage("level_crisis_v2_05-01")

    def proj(self, w=1920, h=1080):
        return self.CAM.Projector(self.stage, w, h, self.CAM.side_pose_guesses(self.stage, w, h)[0])

    def swipe(self, col, row, d, w=1920, h=1080, pr=None):
        from arkautoplay.executor import Settings, direction_swipe
        return direction_swipe(pr or self.proj(w, h), col, row, d, Settings().swipe_px, w, h)

    @staticmethod
    def joystick_pick(b, e, steps=8):
        """照 inp.drag 的 8 步移动，逐步算客户端摇杆悬停的方向，返回松手时的那个（None = 没选上）。"""
        import math
        from arkautoplay.executor import JOY_RADIUS_PX as R
        hover = None
        for i in range(1, steps + 1):
            x, y = b[0] + (e[0] - b[0]) * i / steps, b[1] + (e[1] - b[1]) * i / steps
            dx, dy = math.floor(x - b[0]), math.floor(-(y - b[1]))
            m = math.hypot(dx, dy)
            if m > R:
                dx, dy = dx / m * R, dy / m * R
            vx, vy = dx / R, dy / R
            hover = "right" if vx > 0.5 else "left" if vx < -0.5 else "up" if vy > 0.5 else "down" if vy < -0.5 else None
        return hover

    def test_client_threshold_constants(self):
        from arkautoplay.executor import JOY_PICK_PX, JOY_RADIUS_PX, SWIPE_MIN_PX, Settings
        self.assertEqual(JOY_RADIUS_PX, 426 * 0.5)                                   # 预制体 joystick sizeDelta.x × 0.5
        self.assertEqual(JOY_PICK_PX, 106.5)
        self.assertGreater(SWIPE_MIN_PX, JOY_PICK_PX)
        self.assertGreater(Settings().swipe_px, JOY_RADIUS_PX)                       # 划过半径：主方向的值到 1

    def test_highland_drop_uses_real_height(self):
        self.assertIn((9, 4), self.stage.highland)
        b, _ = self.swipe(9, 4, "up")
        self.assertEqual((round(b[0]), round(b[1])), (1496, 372))                  # 和 selftest 的侧视已知值一致
        ground = self.proj().tile(9, 4, 0.0)
        self.assertGreater(abs(ground[1] - b[1]), 10)                               # 按地面高度投会差十几像素以上

    def test_team_tiles_highland_and_projection(self):
        """六人轴的格：五个高台、伊内丝 (4,3) 地面；按下点按各自高度投，手势沿屏幕轴线、长度 = swipe_px。"""
        from arkautoplay.executor import Settings
        L = Settings().swipe_px
        hl = {(c, r) for c, r, _ in self.TEAM if (c, r) in self.stage.highland}
        self.assertEqual(hl, {(3, 3), (2, 5), (3, 5), (2, 4), (3, 4)})
        pr = self.proj()
        for col, row, d in self.TEAM:
            b, e = self.swipe(col, row, d, pr=pr)
            want = pr.tile(col, row, -0.4 if (col, row) in hl else 0.0)
            self.assertAlmostEqual(b[0], want[0], places=6)
            self.assertAlmostEqual(b[1], want[1], places=6)
            vx, vy = e[0] - b[0], e[1] - b[1]
            if d in ("left", "right"):
                self.assertEqual((abs(vx), vy), (L, 0.0), (col, row, d))
            else:
                self.assertEqual((vx, abs(vy)), (0.0, L), (col, row, d))
            self.assertEqual(self.joystick_pick(b, e), d, (col, row, d))

    def test_old_tile_gestures_too_short_at_720p(self):
        """原因（推断）：按格算的手势在屏幕上随窗口缩小。1280×720 下 1ea436c 的 1.5 格：可露希尔往上过不了 106.5 像素，
        伊内丝往右过得了（和队友的反馈一致）；望、真言往上也过不了。新手势都过。"""
        pr = self.proj(1280, 720)
        old = {}
        for col, row, d in self.TEAM:
            b = pr.tile(col, row)
            mx, my = self.MAP_VEC[d]
            oe = pr.tile(col + mx * 1.5, row + my * 1.5)
            old[(col, row)] = self.joystick_pick(b, oe)
            _, e = self.swipe(col, row, d, 1280, 720, pr=pr)
            self.assertEqual(self.joystick_pick(b, e), d, (col, row, d))
        self.assertIsNone(old[(3, 3)])
        self.assertEqual(old[(4, 3)], "right")
        self.assertIsNone(old[(2, 4)])
        self.assertIsNone(old[(3, 4)])

    def test_every_tile_every_direction_both_sizes(self):
        """所有能放的格、四个方向，1920×1080 和 1280×720：手势不被画面边缘截到 SWIPE_MIN_PX 以下，客户端判法选中的就是要的方向。"""
        import math
        from arkautoplay.executor import SWIPE_MIN_PX
        tiles = self.stage.deploy_tiles("ALL")
        self.assertGreater(len(tiles), 40)
        for w, h in ((1920, 1080), (1280, 720)):
            pr = self.proj(w, h)
            for col, row in tiles:
                for d in ("up", "down", "left", "right"):
                    b, e = self.swipe(col, row, d, w, h, pr=pr)
                    self.assertGreaterEqual(math.hypot(e[0] - b[0], e[1] - b[1]), SWIPE_MIN_PX, (w, col, row, d))
                    self.assertEqual(self.joystick_pick(b, e), d, (w, col, row, d))

    def test_swipe_screenshot_marked(self):
        from arkautoplay.executor import mark_swipe
        img = np.zeros((1080, 1920, 3), np.uint8)
        out = mark_swipe(img, (100, 100), (300, 100))
        self.assertTrue(out[100, 100].any() and out[100, 300].any())
        self.assertFalse(img.any())


def fixture(tmp, payload, name="e.json"):
    p = Path(tmp) / name
    p.write_text(json.dumps(payload), encoding="utf-8")
    return p


class EngineImport(unittest.TestCase):
    """计划表和执行报告分开导入（第三轮审计第 4 条）。"""

    A = {"id": "A", "op": "spawn", "frame": 100, "col": 4, "row": 3, "card": "char_4087_ines", "direction": 1, "retry": 30}
    B = {"id": "B", "op": "spawn", "frame": 103, "col": 5, "row": 3, "card": "char_2027_wang", "direction": 0}
    C = {"id": "C", "op": "skill", "frame": 120, "col": 4, "row": 3}
    D = {"id": "D", "op": "retreat", "frame": 200, "col": 5, "row": 3}

    def row(self, op, req, actual, ok, tries=1):
        return {"op": op, "id": op["id"], "requested_frame": req, "actual_frame": actual, "last_attempt_frame": actual,
                "attempts": tries, "ok": ok, "description": None if ok else "上面有人", "first_failure": None, "reason": None}

    def test_trace_with_attempt_log(self):
        rep = {"settled": [self.row(self.A, 100, 103, True, 4), self.row(self.B, 103, 103, True),
                           self.row(self.C, 120, 125, False, 6)],
               "pending": [{"op": self.D, "id": "D", "requested_frame": None, "actual_frame": None, "ok": None}],
               "attempt_log": [
                   {"frame": 100, "op": "spawn", "id": "A", "ok": False, "row": 3, "col": 4, "card": "char_4087_ines", "direction": 1},
                   {"frame": 103, "op": "spawn", "id": "B", "ok": True, "row": 3, "col": 5, "card": "char_2027_wang", "direction": 0},
                   {"frame": 103, "op": "spawn", "id": "A", "ok": True, "row": 3, "col": 4, "card": "char_4087_ines", "direction": 1},
                   {"frame": 125, "op": "skill", "id": "C", "ok": False, "row": 3, "col": 4}]}
        with tempfile.TemporaryDirectory() as d:
            ax = AX.load_engine_json(fixture(d, rep))
        self.assertEqual(ax.kind, "trace")
        self.assertEqual([(s.frame, s.note) for s in ax.steps], [(103, "B"), (103, "A")])   # 按实际帧和发生先后
        text = "\n".join(ax.diagnostics)
        self.assertIn("没做成", text)
        self.assertIn("还没执行", text)
        self.assertNotIn(AX.TODO_MARK, " ".join(s.note for s in ax.steps))

    def test_trace_without_log_uses_ok_only(self):
        rep = {"settled": [self.row(self.A, 100, 103, True, 4), self.row(self.C, 120, 125, False, 6)], "pending": []}
        with tempfile.TemporaryDirectory() as d:
            ax = AX.load_engine_json(fixture(d, rep))
        self.assertEqual([(s.frame, s.note) for s in ax.steps], [(103, "A")])          # 失败的 C 有 actual_frame 也不转

    def test_plan_marks(self):
        ops = [dict(self.A), dict(self.C, after_prev=True), dict(self.B, actual_frame=110),
               {"id": "E", "op": "spawn", "frame": 130, "col": 6, "row": 3, "card": "char_4087_ines", "direction": 7},
               {"id": "S", "op": "slow_on", "frame": 140, "reason": 1}]
        with tempfile.TemporaryDirectory() as d:
            ax = AX.load_engine_json(fixture(d, {"ops": ops}))
        self.assertEqual(ax.kind, "plan")
        marks = {s.note.split()[0]: AX.TODO_MARK in s.note for s in ax.steps}
        self.assertEqual(marks, {"A": True, "C": True, "B": True, "E": True})
        self.assertTrue(any("slow_on" in d for d in ax.diagnostics))

    def test_after_prev_same_frame_plain(self):
        """只带 after_prev、紧跟同一帧且自己不带条件的上一步：不标【待改】（六人轴分享包里可露希尔 + 指挥中心那种）。
        上一步带条件、不同帧、上一步客户端里没有、自己还带别的条件：照样标。"""
        P = {"id": "P", "op": "spawn", "frame": 439, "col": 3, "row": 3, "card": "char_4228_closur", "direction": 0, "retry": 0}
        Q = {"id": "Q", "op": "spawn", "frame": 439, "col": 3, "row": 6, "card": "token_10066_closur_ourbase", "after_prev": True}
        cases = [
            ([P, Q], False),
            ([dict(P, retry=5), Q], True),
            ([dict(P, frame=430), Q], True),
            ([{"id": "S", "op": "slow_on", "frame": 439}, Q], True),
            ([P, dict(Q, retry=3)], True),
            ([P, dict(Q, actual_frame=441)], True),
        ]
        for ops, flagged in cases:
            with tempfile.TemporaryDirectory() as d:
                ax = AX.load_engine_json(fixture(d, {"ops": ops}))
            q = [st for st in ax.steps if st.note.split()[0] == "Q"][0]
            self.assertEqual(AX.TODO_MARK in q.note, flagged, ops)

    def test_convert_lists_non_left_pieces(self):
        import contextlib
        import io
        from arkautoplay import cli
        ops = [{"id": "W", "op": "spawn", "frame": 6, "col": 2, "row": 4, "card": "char_2027_wang", "direction": 0},
               {"id": "P1", "op": "spawn", "frame": 20, "col": 4, "row": 4, "card": "token_10064_wang_stone1", "direction": 2},
               {"id": "P2", "op": "spawn", "frame": 30, "col": 5, "row": 4, "card": "token_10064_wang_stone1", "direction": 3}]
        with tempfile.TemporaryDirectory() as d:
            src = fixture(d, {"ops": ops})
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                cli.main(["convert", str(src), "-o", str(Path(d) / "o.txt")])
        out = buf.getvalue()
        self.assertIn("1 处原表不是朝左", out)
        self.assertIn("原朝下 → 游戏里实际朝左", out)
        self.assertNotIn("(5,4)：原朝", out)                                           # 原来就朝左的不列


class GameKeys(unittest.TestCase):
    def test_key_ids(self):
        self.assertEqual(G.key_name("charSemicolon"), "semicolon")
        self.assertEqual(G.key_name("charExclaim"), "1")
        self.assertEqual(G.key_name("keyShift"), "shift")
        self.assertEqual(G.key_name("keyCapsLock"), "capslock")
        self.assertEqual(G.key_name("keypadPlus"), "numadd")
        for n in ("semicolon", "shift", "capslock", "numadd", "1"):
            self.assertIn(n, winapi.VK)

    def test_field_order_and_broken_json(self):
        text = '{"normalBattle":{"releaseSkill":{"modifier":0,"keyId":"alphaR"},"pauseBattle":{"keyId":"keySpace"}}}'
        self.assertEqual(G.parse_keys(text)["releaseSkill"], "r")            # keyId 不在第一个字段也认得
        self.assertEqual(G.parse_keys('{"pauseBattle":{"keyId":"keySpace"}, oops')["pauseBattle"], "space")

    def test_highest_version_wins(self):
        self.assertEqual(G._version("KEYBOARD_SETTING_V2_h476498874", "KEYBOARD_SETTING_V"), 2)
        self.assertEqual(G._version("KEYBOARD_SETTING_V10_h1", "KEYBOARD_SETTING_V"), 10)

    def fake_winreg(self, data):
        """data：{注册表路径: {值名: 内容}}。"""
        class K:
            def __init__(self, path):
                self.items = list(data[path].items())

        class W:
            HKEY_CURRENT_USER = 0

            @staticmethod
            def OpenKey(_root, path):
                if path not in data:
                    raise OSError
                return K(path)

            @staticmethod
            def EnumValue(k, i):
                if i >= len(k.items):
                    raise OSError
                n, v = k.items[i]
                return n, v.encode("utf-8"), 3

            @staticmethod
            def CloseKey(_k):
                pass
        return W

    def kb(self, pause, skill, retreat):
        return ('{"normalBattle":{"pauseBattle":{"keyId":"%s"},"releaseSkill":{"keyId":"%s"},"retreatChar":{"keyId":"%s"}}}'
                % (pause, skill, retreat))

    def read_with(self, data, server="auto"):
        with mock.patch.dict(sys.modules, {"winreg": self.fake_winreg(data)}):
            return G.read(None, server)

    def test_servers(self):
        cn, jp = G.SERVERS[0][2], G.SERVERS[2][2]
        same = {cn: {"KEYBOARD_SETTING_V2_h1": self.kb("keySpace", "alphaE", "alphaQ")},
                jp: {"KEYBOARD_SETTING_V2_h2": self.kb("keySpace", "alphaE", "alphaQ")}}
        self.assertIsNone(self.read_with(same)["ambiguous"])
        diff = {cn: same[cn], jp: {"KEYBOARD_SETTING_V2_h2": self.kb("keySpace", "alphaR", "alphaQ")}}
        g = self.read_with(diff)
        self.assertEqual([a[0] for a in g["ambiguous"]], ["cn", "jp"])
        g = self.read_with(diff, "jp")
        self.assertEqual((g["id"], g["keys"]["releaseSkill"]), ("jp", "r"))
        old_new = {cn: {"KEYBOARD_SETTING_V1_h1": self.kb("keySpace", "alphaR", "alphaQ"),
                        "KEYBOARD_SETTING_V2_h1": self.kb("keySpace", "alphaE", "alphaQ")}}
        self.assertEqual(self.read_with(old_new)["keys"]["releaseSkill"], "e")

    def apply(self, g):
        from arkautoplay import cli
        s = Settings()
        with mock.patch.object(G, "read", lambda hwnd=None, server="auto": g):
            cli.apply_game_settings(s, None, lambda *_: None)
        return s

    def g(self, pause="space", skill="e", retreat="q", fps=120, ambiguous=None):
        return {"id": "cn", "server": "测试", "keys": {"pauseBattle": pause, "releaseSkill": skill, "retreatChar": retreat,
                                                    "changeSpeed": "f"},
                "source": {}, "keys_from_game": True, "all_keys": {}, "fps": fps, "vsync": False, "notes": [],
                "ambiguous": ambiguous}

    def test_refusals(self):
        for g, word in ((self.g(skill=None), "认不出"), (self.g(retreat="e"), "同一个键"),
                        (self.g(skill="esc"), "取消暂停"), (self.g(pause=""), "没有绑定"),
                        (self.g(ambiguous=[("cn", "国服", ("space", "e", "q")), ("jp", "日服", ("space", "r", "q"))]),
                         "面板的“区服”")):
            with self.assertRaises(SystemExit) as cm:
                self.apply(g)
            self.assertIn(word, str(cm.exception))

    def test_fps_unknown_gap(self):
        self.assertEqual(self.apply(self.g(fps=None)).min_gap_ms, 17.0)
        self.assertEqual(self.apply(self.g(fps=120)).min_gap_ms, 9.0)

    def test_default_other_keys_block_stop_key(self):
        from arkautoplay import cli
        self.assertIsNotNone(cli.stop_key_problem("v", Settings(), cli._game_keys(None)))


class SelectTestTile(unittest.TestCase):
    def test_tile_outside_map_refused(self):
        import contextlib
        import io
        from arkautoplay import cli
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), mock.patch.object(cli, "_find_window", lambda: self.fail("不该找窗口")):
            rc = cli.main(["select-test", "--live", "--tile", "4,13"])
        self.assertEqual(rc, 2)
        self.assertIn("不在地图里", buf.getvalue())



class AuditRound4(unittest.TestCase):
    """第四轮（全量）审计的离线复现，修好后的行为。"""

    def test_card_width_reused_when_few_cards(self):
        """F01：开局量出的是上限宽、现在卡不比开局多：直接用开局的卡宽，不再自相关（卡少时会量成背景纹理的宽度）。"""
        from arkautoplay.hud import Hud
        hud = Hud(1920, 1080, 90)
        bar = V.CardBar()
        bar.cw, bar.n_learned, bar.cw_full = 160.2, 7, True
        with mock.patch.object(V, "card_width", side_effect=AssertionError("不该现量")):
            self.assertEqual(bar.width(None, hud, 2), 160.2)
        bar.cw_full = False                                              # 开局就被压窄的队伍
        with mock.patch.object(V, "card_width", side_effect=AssertionError("卡这么少不该现量")):
            self.assertEqual(bar.width(None, hud, 2), hud.card_width_bounds_px()[1])   # 两三张卡不会被压窄：上限宽（审计 C06）
        with mock.patch.object(V, "card_width", return_value=150.0):
            self.assertEqual(bar.width(None, hud, 13), 150.0)            # 卡多、可能压窄：现量

    def test_card_width_follows_the_card_count(self):
        """第二次全量审计 C06：卡数只用来判断卡栏有没有被压窄。摆得下就用开局量的上限宽；摆不下（压窄了）现量。"""
        from arkautoplay.hud import Hud
        hud = Hud(1920, 1080, 100)
        hi = hud.card_width_bounds_px()[1]
        self.assertAlmostEqual(hi, 178.0, places=1)                      # 真机 1920×1080、界面缩放 100% 量出来的就是它
        bar = V.CardBar()
        bar.cw, bar.n_learned, bar.cw_full = 178.0, 0, True              # 简易模式：不学模板，n_learned 是 0
        with mock.patch.object(V, "card_width", side_effect=AssertionError("摆得下不该现量")):
            self.assertEqual(bar.width(None, hud, 4), 178.0)
            self.assertEqual(bar.width(None, hud, 10), 178.0)            # 10 × 178 = 1780 ≤ 1920
        with mock.patch.object(V, "card_width", return_value=160.0):
            self.assertEqual(bar.width(None, hud, 12), 160.0)            # 12 张摆不下：压窄了，现量

    def test_learn_new_refuses_when_bar_has_more_cards(self):
        """F02：记账最左那张再往左一格截图里是已知的卡：卡栏比记账多，新卡可能在更左边，不认、不学。"""
        from arkautoplay.hud import Hud
        hud = Hud(1920, 1080, 90)
        bar = V.CardBar()
        a, b, x = (np.eye(256)[i] for i in (0, 1, 2))
        bar.templates = {"A": a, "B": b}
        bar.cw, bar.n_learned, bar.cw_full = 160.2, 7, True
        patches = {0: a, 1: x, 2: b}
        with mock.patch.object(V, "card_patch", lambda img, hud, s, cw: patches.get(s)):
            slot, cw, how = bar.learn_new(None, hud, "NEW", 2)
        self.assertIsNone(slot)
        self.assertIn("卡栏比记账多", how)
        self.assertNotIn("NEW", bar.templates)

    def test_bookkeeping_slot_holding_another_card_stops(self):
        """F03：模板没认到、退回记账时，记账那一格截图里明显是另一张已知卡：停下，不拖错卡。"""
        ax = make_axis("卡栏: 可露希尔 望\n40 部署 望 F7 下\n")
        ck = FakeClock()
        ex = Executor(ax, load_stage(ax.level_id), ck, inputs.NullInput(ck), None, Settings(**FAST), Names.default(),
                      lambda *_: None, size=(1920, 1080))
        ex.cards.templates = {"char_2027_wang": np.eye(256)[0], "char_4228_closur": np.eye(256)[1]}
        img = np.zeros((1080, 1920, 3), np.uint8)
        with mock.patch.object(ex.cards, "locate", return_value=(None, 0.1, 160.2)), \
                mock.patch.object(ex.cards, "best_at", return_value=("char_4228_closur", 0.97)):
            with self.assertRaises(StepError) as cm:
                ex._find_card("char_2027_wang", img)
        self.assertIn("记账和卡栏对不上", str(cm.exception))

    def test_http_clock_source_and_freshness(self):
        """F05：外部尺子接口的来源用 sealClock.source；采样序号不变时读数时刻不前进（尺子卡住会被当成过期）。"""
        import io
        import json as _json
        from arkautoplay.clock import HttpClock

        def payload(idx, src="costbar_fallback", state="running", running=True, seal=True):
            d = {"totalElapsedFrames": 900, "battleState": state, "isRunning": running, "sampleIndex": idx,
                 "captureTimestampNs": idx * 1000}
            if seal:
                d["sealClock"] = {"source": src}
            return io.BytesIO(_json.dumps(d).encode("utf-8"))

        ck = HttpClock()
        with mock.patch("urllib.request.urlopen", side_effect=[payload(5), payload(5), payload(6)]):
            r1 = ck.latest()
            time.sleep(0.01)
            r2 = ck.latest()
            time.sleep(0.01)
            r3 = ck.latest()
        self.assertEqual(r1.source, "costbar_fallback")
        self.assertEqual(r1.t, r2.t)
        self.assertGreater(r3.t, r2.t)
        with mock.patch("urllib.request.urlopen", side_effect=[payload(7, src="idle", state="idle", running=False),
                                                               payload(8, seal=False)]):
            self.assertIsNone(ck.latest().frame)
            self.assertEqual(ck.latest().source, "http")

    def test_release_survives_a_failing_mouse_up(self):
        """F07：清理时松鼠标报错，按着的键照样全部松开。鼠标没松开成就还记着、并说出来
        （原来这里要求“鼠标状态也清掉”，Dot 2026-12-09 第 1 条指出这样之后就没人再去松了）。"""
        pc = inputs.PcInput.__new__(inputs.PcInput)
        released = []

        class W:
            def mouse_up_here(self):
                raise OSError("拒绝")

            def key_up(self, k):
                released.append(k)

        pc.w, pc.is_down, pc.held = W(), True, {"esc", "space"}
        self.assertEqual(pc._release(), ["鼠标左键"])
        self.assertEqual((pc.is_down, pc.held, sorted(released)), (True, set(), ["esc", "space"]))
        self.assertEqual(pc.stuck(), ["鼠标左键"])

    def test_dig_card_stock_never_negative(self):
        """F08：没有书刀先挖就用了字卡（check 只提示）：库存不减成负数，后面真挖出来的字卡照样出现。"""
        from arkautoplay.bar import BarTracker
        wang, sd, zc = "char_2027_wang", "trap_286_tjgsd", "trap_289_zicai"
        b = BarTracker([wang, sd], {zc: {"owner": "", "stock": 0}})
        b.deploy(zc, (4, 5), frame=100)
        self.assertEqual(b.stock[zc], 0)
        b.grant_at = {9: zc}
        b.deploy(sd, (1, 6), line=9, frame=200)
        b.at(300)
        self.assertIn(zc, b.visible)

    def test_axis_parsing_edges(self):
        """F11：部署后第一个词是卡（M3 这类简称不当格子）；CSV 分、秒、帧内只写一部分不悄悄沿用上一步；attempt_log 缺帧报轴错误。"""
        import json as _json
        names = Names.default()
        ax = make_axis("卡栏: 伊内丝\n6 部署 M3 D5 右\n")
        self.assertEqual((ax.steps[0].card, ax.steps[0].col, ax.steps[0].row), (names.resolve("M3"), 4, 3))
        with tempfile.TemporaryDirectory() as d:
            c = Path(d) / "a.csv"
            c.write_text("分,秒,帧内,动作,对象,格子\n0,0,6,部署,伊内丝,D5\n1,,15,技能,,D5\n", encoding="utf-8")
            ax = AX.load(c, names)
            self.assertEqual(ax.steps[1].frame, AX.sec_frame(60, 15))
            j = Path(d) / "r.json"
            j.write_text(_json.dumps({"settled": [], "pending": [], "attempt_log": [{"ok": True, "id": "x", "op": "skill",
                                                                                      "col": 4, "row": 3}]}), encoding="utf-8")
            with self.assertRaises(AX.AxisError):
                AX.load(j, names)

    def test_battle_keys_prefer_normal_battle(self):
        """F13：别的玩法同名功能排在前面也先认 normalBattle；那一节绑的别的键也记进“所有绑了的键”。"""
        from arkautoplay import gamesettings as G
        text = ('{"otherMode":{"pauseBattle":{"keyId":"alphaP"}},'
                '"normalBattle":{"pauseBattle":{"keyId":"keySpace"},"releaseSkill":{"keyId":"alphaE"}}}')
        self.assertEqual(G.parse_keys(text)["pauseBattle"], "space")
        allk = G.all_key_names(text)
        self.assertIn("p", allk.values())
        self.assertIn("space", allk.values())

    def test_side_pose_from_another_stage_refused(self):
        """F16：侧视标定是别的关卡的就不用。"""
        from arkautoplay import camera as CAM
        st = load_stage("level_crisis_v2_05-01")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "side_pose.json"
            CAM.save_pose(f, st, 1920, 1080, CAM.side_pose_guesses(st, 1920, 1080)[0])
            CAM.load_pose(f, 1920, 1080, "level_crisis_v2_05-01")
            with self.assertRaises(ValueError):
                CAM.load_pose(f, 1920, 1080, "main_01-07")

    def test_interrupted_mid_drag_flags_maybe_committed(self):
        """F14：卡拖在半路被打断：原地松开可能落在半路的格上，明细标 maybe_committed、日志提示核对。"""
        class AbortMidDrag(inputs.NullInput):
            n = 0

            def drag_to(self, a, b, ms=300, steps=20):
                AbortMidDrag.n += 1
                if AbortMidDrag.n == 2:                                  # 第 1 次是提卡，第 2 次是拖向目标格
                    raise inputs.Abort("急停")
                super().drag_to(a, b, ms, steps)

            def jump(self, points, gap_ms=16):                           # 快速拖卡：跳向目标格那一下
                raise inputs.Abort("急停")

        for fast in (False, True):
            with self.subTest(fast=fast):
                AbortMidDrag.n = 0
                ax = make_axis("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n")
                ck = FakeClock(speed=6.0)
                logs = []
                ex = Executor(ax, load_stage(ax.level_id), ck, AbortMidDrag(ck), None, Settings(**FAST, fast_drag=fast), Names.default(),
                              logs.append, size=(1920, 1080))
                rep = ex.run()
                step = rep["groups"][0]["steps"][0]
                self.assertTrue(step.get("maybe_committed"), step)
                self.assertTrue(any("半路" in s for s in logs), logs)


class SealLateClock(FakeClock):
    """真机上的开局：第 0 帧站一会儿，读数按费用条、写着暂停（印章条还没显示出来），走起来才是印章条，这时才认得出界面缩放（这里认出 100%）。
    fall_at：从这一帧起又退回费用条。never=True：一直读不到印章条。"""

    def __init__(self, fall_at=None, never=False, **kw):
        super().__init__(**kw)
        self.opens, self.fall_at, self.never, self.ui = time.perf_counter() + 0.7, fall_at, never, None

    def ui_scaler(self):
        return self.ui

    def latest(self):
        now = time.perf_counter()
        if now < self.opens:
            self._t = now                                     # 开局动画：不走帧
            return Reading(0, True, True, "costbar_fallback", now, "seal_not_seen_yet")
        r = super().latest()
        if self.never:
            return Reading(r.frame, r.paused, r.in_battle, "costbar_fallback", r.t, "seal_not_seen_yet")
        if self.fall_at is not None and (r.frame or 0) >= self.fall_at:
            return Reading(r.frame, r.paused, r.in_battle, "costbar_fallback", r.t, "")
        self.ui = 1.0
        return Reading(r.frame, r.paused, r.in_battle, "orange_seal", r.t, "")


class AuditFull2(unittest.TestCase):
    """第二次全量审计（2026-12-09，审到 446b1c7）的回归测试。"""

    def test_ui_scale_is_corrected_when_the_seal_shows_up_after_the_lock(self):
        """C01：开局第 0 帧时钟先按费用条锁定（真机 32 次实战里 25 次），印章条随后才读到。界面缩放要在那时纠正，
        以前只在锁定那一下看，填错了就一直错下去。"""
        rep, _fw, _ck, logs = live_run(clock=SealLateClock(speed=6.0), ui_percent=90)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertEqual(rep["settings"]["ui_percent"], 100)
        self.assertEqual(rep["info"]["clock_source"], "orange_seal")
        self.assertEqual(sum("按 100% 算" in ln for ln in logs), 1, logs)
        self.assertTrue(any("开局这一下印章条还没显示出来" in ln for ln in logs), logs)

    def test_falling_back_to_the_cost_bar_stops_even_after_a_cost_bar_opening(self):
        """C01：读到过印章条以后退回费用条就停——以前开局按费用条锁定的话，这一条整局不起作用。"""
        rep, fw, _ck, _logs = live_run(clock=SealLateClock(speed=6.0, fall_at=42))
        self.assertIn("退回了费用条", rep["result"])
        self.assertFalse(any(e[1] == "touch" for e in fw.sent))                       # 第 45 帧的技能没发

    def test_a_battle_that_never_shows_the_seal_is_reported_once(self):
        """C01：一直读不到印章条（分辨率、界面缩放不对）：过了第 90 帧在日志里提醒一次，不停。"""
        rep, _fw, _ck, logs = live_run(text="卡栏: 伊内丝\n150 部署 伊内丝 D5 右\n", clock=SealLateClock(speed=6.0, never=True))
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertEqual(sum("还没读到印章条" in ln for ln in logs), 1, logs)
        _rep, _fw, _ck, logs = live_run(clock=SealLateClock(speed=6.0))               # 正常开局：不提醒
        self.assertFalse(any("还没读到印章条" in ln for ln in logs), logs)

    def test_a_tap_that_cannot_release_is_remembered(self):
        """C02：暂停、继续、技能、撤退用的“按一下”，松开被系统拒绝时要记着这个键、清理时再松。以前这条路不记。"""
        inp = inputs.PcInput(GAME, armed=True, stop_event=threading.Event())
        fw = FakeW(FakeClock())
        inp.w = fw

        def tap_fails_on_release(name, hold_ms=30):
            fw.down_keys.add(name)
            raise OSError(5, "拒绝访问")
        fw.key = tap_fails_on_release
        with self.assertRaises(OSError):
            inp.key("space")
        self.assertEqual(inp.stuck(), ["space"])
        self.assertEqual(inp._release(), [])                                           # 清理时松开成了
        self.assertEqual(inp.stuck(), [])
        self.assertIn((GAME, "up", "space"), fw.sent)

    def test_a_refused_input_ends_the_run_with_a_report(self):
        """C02：系统拒绝输入（OSError）以前直接从 run() 里冒出去，明细不落盘。现在停下、写结果、照常松键。"""
        def refuse(self, name, hold_ms=30):
            raise OSError(5, "拒绝访问")
        with mock.patch.object(FakeW, "key", refuse):
            rep, fw, _ck, logs = live_run()
        self.assertIn("系统拒绝了输入", rep["result"])
        self.assertIn((GAME, "up", "space"), fw.sent)                                 # 收尾时把记着的键松了
        self.assertNotIn("stuck_inputs", rep.get("info", {}))

    def test_save_result_keeps_what_was_already_written(self):
        """C09：Ctrl+C、程序出错时只有一句结果：明细里已经写下的版本、轴、做过的组留着，只改结果。"""
        from arkautoplay.executor import save_report, save_result
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "run.json"
            save_report(p, {"build": "0.1.0（提交 abc）", "axis": "a.txt", "groups": [{"group": 1}], "result": None})
            rep = save_result(p, "Ctrl+C 停止")
            got = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(got, {"build": "0.1.0（提交 abc）", "axis": "a.txt", "groups": [{"group": 1}], "result": "Ctrl+C 停止"})
            self.assertEqual(rep, got)
            self.assertEqual(save_result(Path(d) / "none.json", "没开始"), {"result": "没开始"})

    def test_several_servers_with_the_same_three_keys_are_merged(self):
        """C11：电脑上有几个区服、暂停 / 技能 / 撤退键一样时按第一个读；别的区服绑的键也要算（急停键避开），帧率取最低。"""
        def info(sid, label, fps, extra):
            keys = {"pauseBattle": "space", "releaseSkill": "e", "retreatChar": "q"}
            return {"id": sid, "server": label, "keys": dict(keys), "all_keys": {**keys, **extra}, "fps": fps, "notes": [], "source": {}}
        found = {"cn": info("cn", "国服 / B服", 120, {}), "tc": info("tc", "繁中服", 60, {"speedChange": "p"})}
        with mock.patch.object(G, "_server_info", lambda _w, sid, _l, _p, _h: found.get(sid)):
            g = G.read(None, "auto")
        self.assertEqual(g["id"], "cn")
        self.assertEqual(g["fps"], 60)
        self.assertIn("p", g["all_keys"].values())
        self.assertTrue(any("最保守" in n for n in g["notes"]), g["notes"])


class Dot1211(unittest.TestCase):
    """Dot 2026-12-11 的几条（裁定在 audits/2026-12-11-dot.md）。"""

    ex_with = Gate.ex_with

    def gate_after_reread(self, second, simple=False):
        """门槛第一次读到“印章条被挡住、帧没动、图标说在跑”，当场确认以后重读到 second(现在的时间)。
        返回 (执行器, 假 winapi, 调门槛的函数)。"""
        ck = StubClock(Reading(842, False, True, "orange_frozen", time.perf_counter()))
        ex, fw = self.ex_with(ck)
        ex.s.simple = simple
        ex._src0 = "orange_seal"
        ex._cur = 842

        def settle(_t, **_k):
            ex._settle_info = {"sources": {"orange_frozen"}, "moved": False, "occluded_still": True}
            ck.reading = second(time.perf_counter())
            return 842, "paused"

        def call():
            with mock.patch.object(ex, "_settle", settle):
                return ex._gate("按 E", paused_at=842)
        return ex, fw, call

    def test_gate_rechecks_the_reading_it_took_after_waiting(self):
        """B1：被挡住时门槛等一会儿再读一次，放行用的是第二份读数，它以前没再过硬条件。帧号没变、可读数已经过期、
        离开了战斗、退回了费用条估算，以前都放行。"""
        bad = {"离开战斗": lambda t: Reading(842, True, False, "orange_seal", t),
               "过期": lambda t: Reading(842, True, True, "orange_seal", t - 0.8),
               "退回费用条": lambda t: Reading(842, True, True, "costbar_fallback", t)}
        for name, second in bad.items():
            ex, fw, call = self.gate_after_reread(second)
            with self.assertRaises(inputs.Abort, msg=name):
                call()
            self.assertEqual(fw.sent, [], name)

    def test_simple_mode_does_not_pass_a_reading_without_a_frame(self):
        """B1：简易模式只放过“还停着、帧对不上”。重读时读不到帧，以前记一笔照做，还把当前帧记成了空。"""
        ex, fw, call = self.gate_after_reread(lambda t: Reading(None, None, True, "orange_frozen", t), simple=True)
        with self.assertRaises(inputs.Abort):
            call()
        self.assertEqual(ex._cur, 842)
        self.assertEqual(fw.sent, [])

    def test_a_good_occluded_reading_still_passes(self):
        ex, fw, call = self.gate_after_reread(lambda t: Reading(842, False, True, "orange_frozen", t))
        self.assertEqual(call().frame, 842)
        self.assertEqual(ex._occl_still_at, 842)

    def test_ctrl_c_still_writes_the_details(self):
        """B4：Ctrl+C（或没料到的错）时收尾查到的“键没松开”、被打断那一组，以前只进了文本日志；明细停在上一组存的样子。"""
        from arkautoplay.executor import save_result
        with tempfile.TemporaryDirectory() as d:
            rp = Path(d) / "run.json"
            ax = make_axis("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n")
            ck = FakeClock(speed=6.0)
            inp = inputs.NullInput(ck)
            inp.stuck = lambda: ["esc"]
            ex = Executor(ax, load_stage(ax.level_id), ck, inp, None, Settings(**FAST), Names.default(), lambda *_: None,
                          size=(1920, 1080), report_path=rp)
            ex.learned = True

            def interrupted(self, st, rec):
                raise KeyboardInterrupt
            with mock.patch.object(Executor, "_deploy", interrupted), \
                    mock.patch.object(ex, "_release_inputs", lambda: ["esc"]):
                with self.assertRaises(KeyboardInterrupt):
                    ex.run()
            got = json.loads(rp.read_text(encoding="utf-8"))
            self.assertTrue(got["result"].startswith("中断"), got["result"])
            self.assertEqual(got["info"].get("stuck_inputs"), ["esc"])
            self.assertEqual([g["target"] for g in got["groups"]], [40])
            self.assertIn("at", got["groups"][0])                                       # 被打断那一组走到了哪一帧
            kept = save_result(rp, "Ctrl+C 停止")                                       # 命令行接着只改结果那一句
            self.assertEqual(kept["info"].get("stuck_inputs"), ["esc"])
            self.assertEqual(kept["result"], "Ctrl+C 停止")


class Feedback1212(unittest.TestCase):
    """队友 2026-12-12 发回的三次真机运行（b07be07，第三台机器，繁中服，144 帧垂直同步）。"""

    ex_with = Gate.ex_with

    def test_step_holds_the_pause_key_for_ex_hold(self):
        """步进：ESC 按下 → 等间隔 → 暂停键按下 → 按住 ex.hold 毫秒再松开。按 8、15.5 毫秒都有电脑按不上（比一个渲染帧短），
        默认 30；按 30 毫秒一步走两帧的第三台电脑自己会改短（test_executor.PauseKeyHold）。"""
        import arkautoplay.executor as EX
        ex, fw = self.ex_with(FakeClock(paused=True))
        slept = []
        with mock.patch.object(EX, "precise_sleep", slept.append):
            ex._tap_step()
        self.assertEqual(slept, [ex.gap, ex.hold])
        self.assertEqual(ex.hold, 30)
        self.assertEqual([e[1:] for e in fw.sent], [("down", "esc"), ("down", "space"), ("up", "esc"), ("up", "space")])

    def test_fast_segment_gets_a_note_and_no_input(self):
        """第一次运行中途变成二倍速（时钟记录里每秒 60 帧），后面一组超了 3 帧停下，日志里看不出原因。
        现在这样的一段结束时日志里说一句；不停、不按键。短的一段（误差大）和一倍速不说。"""
        def seg_log(f0, f1, seconds, source="orange_seal"):
            ex, fw = self.ex_with(StubClock(Reading(f1, True, True, source, 0.0)))
            logs = []
            ex.log = logs.append
            ex._seg = (f0, 100.0, source)
            ex._end_segment(Reading(f1, True, True, source, 100.0 + seconds))
            self.assertEqual(fw.sent, [])
            return logs, ex.info["run_segments"][-1]["fps"]

        logs, fps = seg_log(891, 1195, 6.2)                                             # 真机那一段：49 帧/秒
        self.assertEqual(fps, 49.0)
        self.assertTrue(any("二倍速" in s for s in logs), logs)
        self.assertEqual(seg_log(891, 1194, 10.09)[0], [])                              # 一倍速
        self.assertEqual(seg_log(3671, 3678, 0.20)[0], [])                              # 0.2 秒的短段算出 34：不提醒
        self.assertEqual(seg_log(100, 400, 3.0, source="fake")[0], [])                  # 离线演练的假时钟可以加速：不提醒

    def test_double_speed_halves_the_step_gap_until_back_to_normal(self):
        """队友 2026-12-13 故意开着二倍速跑前半段：25 毫秒等于一帧半，47 组里 8 组超。量到二倍速就把步进间隔减半，
        回到一倍速恢复；短的一段不改判断；收短过的间隔减半也不低于一个渲染帧。"""
        import arkautoplay.executor as EX
        ex, fw = self.ex_with(FakeClock(paused=True))
        ex.s.min_gap_ms = 9.0
        ex.gap = ex._base_gap = 25.0
        logs = []
        ex.log = logs.append

        def after(frames, seconds):                       # 跑完这样一段以后，步进一次实际等多久
            ex._seg = (1000, 100.0, "orange_seal")
            ex._end_segment(Reading(1000 + frames, False, True, "orange_seal", 100.0 + seconds))
            slept = []
            with mock.patch.object(EX, "precise_sleep", slept.append):
                ex._tap_step()
            return slept[0]

        self.assertEqual(after(150, 5.0), 25.0)           # 一倍速：和以前一样
        self.assertEqual(logs, [])
        self.assertEqual(after(300, 5.0), 12.5)           # 每秒 60 帧
        self.assertEqual(after(300, 5.0), 12.5)
        self.assertEqual(len(logs), 1, logs)              # 变的时候说一句，不是每段都说
        self.assertEqual(after(7, 0.2), 12.5)             # 太短、量不准：沿用上一次的
        ex.gap = ex._base_gap = 17.0                      # “连着两次一步两帧”收短过
        self.assertEqual(after(300, 5.0), 9.0)
        self.assertEqual(after(150, 5.0), 17.0)           # 切回一倍速
        self.assertEqual(len(logs), 2, logs)
        self.assertIn("按一倍速算", logs[-1])

    def test_panel_and_report_show_the_gap_that_was_really_used(self):
        """外部审计 2026-12-13 A11：二倍速下实际等 12.5 毫秒，面板写 25，明细写的是收短以后下一步要用的 9。"""
        import arkautoplay.executor as EX
        ex, fw = self.ex_with(FakeClock(paused=True))
        ex.s.min_gap_ms = 9.0
        ex.gap = ex._base_gap = 25.0
        ex._fast = True
        shown, slept, at = [], [], [2, 4]
        ex.status_cb = lambda d: shown.append(d["gap"])
        ex._gate = lambda *a, **k: Reading(0, True, True, "orange_seal", 0.0)
        ex._settle = lambda *a, **k: (at.pop(0), "paused")
        with mock.patch.object(EX, "precise_sleep", slept.append):
            ex._step_to(4, 0)
        self.assertEqual((slept[::2], shown, ex.last_gaps, ex.last_advs), ([12.5, 12.5], [12.5, 12.5], [12.5, 12.5], [2, 2]))
        self.assertEqual(ex._gap_now(), 9.0)                  # 连着两次一步两帧：下一步才收短



class Audit1213(unittest.TestCase):
    """外部增量审计（2026-12-13，审到 60dafc6）里和开跑前检查有关的两条。面板、报轴、时钟、步进的在各自的测试文件里。"""

    def test_default_keys_are_never_used_without_a_person_confirming(self):
        """A07：读游戏设置出错时用默认键位照跑；自动接上的那一局没有人确认，不拿默认键位去试。"""
        from arkautoplay import cli, gamesettings
        from arkautoplay.executor import Settings
        with mock.patch.object(gamesettings, "read", side_effect=OSError("注册表读不了")):
            logs = []
            cli.apply_game_settings(Settings(), 1, logs.append)
            self.assertTrue(any("用默认键位" in x for x in logs))
            with self.assertRaises(SystemExit):
                cli.apply_game_settings(Settings(again=True), 1, logs.append)

    def test_an_offset_that_puts_the_first_group_before_the_start_is_refused(self):
        """A17：偏移太大，第 1 组成了负的帧：以前照样开跑，那一组没有提示就没了。"""
        from arkautoplay import cli
        from arkautoplay.executor import Settings
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "轴.txt"
            p.write_text("卡栏: 伊内丝\n偏移: -2\n60 部署 伊内丝 D5 右\n90 技能 D5\n", encoding="utf-8")
            with self.assertRaises(SystemExit) as e:
                cli.build_run(p, "dry", Settings(frame_offset=-60), lambda _s: None)
            self.assertIn("偏移太大", str(e.exception))
            cli.build_run(p, "dry", Settings(frame_offset=-58), lambda _s: None)[1]()


if __name__ == "__main__":
    unittest.main()
