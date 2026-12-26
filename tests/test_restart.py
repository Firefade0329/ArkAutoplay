"""命令行重开。只有合成画面、假时钟和记录输入。"""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_checkpoints import menu, screenshot
from sim_game import VT
from arkautoplay import cli, executor, checkpoints, winapi
from arkautoplay.axis import Axis
from arkautoplay.clock import Reading
from arkautoplay.inputs import Abort


class Restart(unittest.TestCase):
    def setUp(self):
        self.t = VT()
        for m in (executor, checkpoints):
            self.enterContext(mock.patch.object(m, "time", self.t))
        from arkautoplay import restart
        self.retry = restart.perform
        self.enterContext(mock.patch.object(restart, "time", self.t))
        self.battle, self.menu = screenshot(), menu()
        self.steps = []
        self.old = 1220
        self.idle = 4
        self.new = 2
        self.t_click = None
        self.foreground = self.enterContext(mock.patch.object(winapi, "foreground", return_value=12))
        self.pid = self.enterContext(mock.patch.object(winapi, "window_pid", return_value=81))
        self.enterContext(mock.patch.object(winapi, "client_rect", return_value=(0, 0, 1920, 1080)))
        inp = mock.Mock(hwnd=12)
        inp.click.side_effect = self.click
        inp.key.side_effect = lambda k: self.steps.append(k)
        inp.stuck.return_value = []
        clock = SimpleNamespace(latest=self.latest, ui_scaler=lambda: 0.9)
        self.ex = executor.Executor(Axis([]), None, clock, inp, size=(1920, 1080), log=lambda *_: None)
        self.ex.grab_menu = lambda: self.menu if self.steps else self.battle

    def click(self, x, y):
        if self.steps:
            self.t_click = self.t.now
        self.steps.append((x, y))

    def latest(self):
        now = self.t.now
        if not self.steps:
            return Reading(self.old, True, True, "orange_seal", now)
        if self.t_click is None or now < self.t_click + self.idle:
            return Reading(None, False, False, "idle", now)
        if now < self.t_click + self.idle + 1.2:
            return Reading(0, True, True, "costbar_fallback", now)
        return Reading(self.new, False, True, "orange_seal", now)

    def test_gear_two_fresh_menu_screens_then_new_seal(self):
        self.assertEqual(self.retry(self.ex), 2)
        self.assertEqual(self.steps, [(107, 71), (960, 504)])
        self.assertGreater(self.t.now - self.t_click, 5)

    def test_pointer_leaves_the_centre_before_the_title(self):
        moves = []
        self.ex.inp.move.side_effect = lambda x, y: moves.append((x, y, self.t.now - self.t_click))
        self.ex.grab = lambda: self.battle * (self.t_click is None or self.t.now < self.t_click + 0.2)
        self.assertEqual(self.retry(self.ex), 2)
        (x, y, late), = moves
        self.assertEqual((x, y), (1916, 540))
        self.assertTrue(0.2 <= late < 0.5, late)

    def test_confirmed_v_key_only_once(self):
        self.ex.info["menu_v"] = True
        self.retry(self.ex)
        self.assertEqual(self.steps, ["v", (960, 504)])

    def test_return_to_old_lap_never_qualifies_as_restart(self):
        self.idle = 0
        self.new = 20
        with self.assertRaises(Abort):
            self.retry(self.ex)
        self.assertEqual(len(self.steps), 2)

    def test_too_late_to_verify_opening(self):
        self.new = 22
        with self.assertRaises(Abort):
            self.retry(self.ex)

    def test_ambiguous_old_lap_is_not_restarted(self):
        self.old = 2401
        with self.assertRaises(Abort):
            self.retry(self.ex)
        self.assertFalse(self.steps)

    def test_no_click_with_unrecognised_gear_or_menu(self):
        self.ex.grab_menu = lambda: self.menu
        with self.assertRaises(Abort):
            self.retry(self.ex)
        self.assertFalse(self.steps)
        self.ex.grab_menu = lambda: self.battle
        with self.assertRaises(Abort):
            self.retry(self.ex)
        self.assertEqual(self.steps, [(107, 71)])

    def test_focus_lost_after_gear(self):
        self.ex.inp.click.side_effect = lambda *p: (self.steps.append(p), self.foreground.configure_mock(return_value=22))
        with self.assertRaises(Abort):
            self.retry(self.ex)
        self.assertEqual(len(self.steps), 1)

    def test_stop_while_waiting_never_starts_a_run(self):
        def stop(*p):
            self.click(*p)
            if self.t_click:
                self.ex.stop_event.set()
        self.ex.inp.click.side_effect = stop
        with self.assertRaises(Abort) as e:
            self.retry(self.ex)
        self.assertEqual(e.exception.code, "user")

    def test_interrupted_click_releases_input(self):
        self.ex.inp.click.side_effect = KeyboardInterrupt
        self.ex.inp.stuck.return_value = ["鼠标左键"]
        self.ex.inp._release.return_value = []
        with self.assertRaises(KeyboardInterrupt):
            self.retry(self.ex)
        self.ex.inp._release.assert_called_once()

    def test_recheck_before_opening_when_axis_changes(self):
        with self.assertRaises(Abort):
            self.retry(self.ex, allowed=lambda: False)
        self.assertFalse(self.steps)

    def test_restart_does_not_pollute_the_first_seal_of_new_game(self):
        self.retry(self.ex)
        self.assertFalse(self.ex._seal_seen)
        self.ex.s.again = True
        self.ex._wait_battle()
        self.assertEqual(self.ex._seal_first, self.new)

    def test_lost_new_game_cannot_arm_the_next_one(self):
        self.retry(self.ex)
        self.ex.s.again = True
        self.t_click = self.t.now
        with self.assertRaisesRegex(Abort, "开局"):
            self.ex._wait_battle()

    def test_end_to_end_dispatch_with_no_real_backend(self):
        from arkautoplay import restart
        with tempfile.TemporaryDirectory() as d, mock.patch.object(cli, "work_dir", return_value=Path(d)), \
                mock.patch.object(cli, "chosen_server", return_value="tc"), mock.patch("builtins.print"), \
                mock.patch.object(cli, "_find_window", return_value=12), mock.patch.object(winapi, "bring_to_front"), \
                mock.patch.object(cli, "start_stop_watcher"), mock.patch.object(restart, "perform") as do, \
                mock.patch.object(cli, "build_run", return_value=(self.ex, mock.Mock())), \
                mock.patch.object(self.ex, "run", return_value={"result": "完成"}) as run:
            self.assertEqual(cli.main(["restart", "--live"]), 0)
            run.assert_not_called()
            do.side_effect = Abort("没有确认新局")
            self.assertEqual(cli.main(["run", "x", "--live", "--restart-first"]), 1)
            run.assert_not_called()
            do.side_effect = None
            self.assertEqual(cli.main(["run", "x", "--live", "--restart-first"]), 0)
            run.assert_called_once()


class RestartArgs(unittest.TestCase):
    def test_requires_explicit_live(self):
        with mock.patch.object(cli, "_find_window") as lookup, mock.patch("builtins.print"):
            self.assertEqual(cli.main(["restart"]), 2)
            lookup.assert_not_called()

    def test_reject_conflicting_args(self):
        with mock.patch.object(cli, "cmd_run") as call, mock.patch.object(cli, "chosen_server", return_value="auto"), \
                mock.patch.object(cli, "saved_stop_key", return_value="p"):
            for flags in ([], ["--dry"], ["--live", "--from", "2"], ["--live", "--resume"], ["--live", "--clock", "http"]):
                with self.subTest(flags=flags), self.assertRaisesRegex(SystemExit, "--restart-first"):
                    cli.main(["run", "x", "--restart-first"] + flags)
                    cli.settings_from(call.call_args.args[0])
            cli.main(["run", "x", "--restart-first", "--live"])
            self.assertTrue(cli.settings_from(call.call_args.args[0]).again)


class KeyRestart(unittest.TestCase):
    """面板实战按 Delete（用户 2026-12-23）：暂停、点齿轮、等固定时长、点中间。不认菜单。"""

    def setUp(self):
        from arkautoplay import restart, vision
        self.R = restart
        self.t = VT()
        for m in (executor, restart):
            self.enterContext(mock.patch.object(m, "time", self.t))
        self.button = "running"
        self.enterContext(mock.patch.object(vision, "pause_state", side_effect=lambda img, hud: (self.button, 600)))
        self.steps = []
        inp = mock.Mock(hwnd=12)
        inp.click.side_effect = lambda x, y: self.steps.append((x, y, self.t.now))
        inp.key.side_effect = lambda k: self.steps.append(k)
        inp.stuck.return_value = []
        clock = SimpleNamespace(latest=lambda: Reading(1220, False, True, "orange_seal", self.t.now))
        self.ex = executor.Executor(Axis([]), None, clock, inp, size=(1920, 1080), log=lambda *_: None)
        self.ex.grab = screenshot
        self.settled = []
        self.ex._settle = lambda after, **kw: self.settled.append(after) or (1221, "paused")

    def test_running_game_paused_then_gear_then_centre(self):
        self.R.key_restart(self.ex)
        pause, gear, centre = self.steps
        self.assertEqual(pause, self.ex.s.pause_key)
        self.assertEqual(gear[:2], (107, 71))
        self.assertEqual(centre[:2], (960, 504))
        self.assertAlmostEqual(centre[2] - gear[2], self.R.MENU_OPEN_S, delta=0.05)
        self.assertTrue(self.ex.info["key_restart"]["clicked"])

    def fade(self, black_after):
        """点了中间以后过 black_after 秒画面全黑；moves 记下鼠标挪到哪、什么时候挪的。"""
        moves = []
        self.ex.inp.move.side_effect = lambda x, y: moves.append((x, y, self.t.now))
        def grab():
            clicks = [s for s in self.steps if not isinstance(s, str)]
            return screenshot() * (len(clicks) < 2 or self.t.now < clicks[1][2] + black_after)
        self.ex.grab = grab
        return moves

    def test_pointer_leaves_the_centre_once_the_screen_is_black(self):
        """后期 2026-12-25：重开以后鼠标停在画面正中，挡住开场的关卡名。"""
        moves = self.fade(0.3)
        self.R.key_restart(self.ex)
        (x, y, t), = moves
        self.assertEqual((x, y), (1916, 540))
        self.assertGreaterEqual(t - self.steps[-1][2], 0.3)   # 画面没黑以前不挪：那一下可能还没被游戏收到
        self.assertLess(t - self.steps[-1][2], 0.5)           # 关卡名约 1.2 秒后出来
        self.assertTrue(self.ex.info["key_restart"]["parked"])

    def test_pointer_stays_when_the_screen_never_goes_black(self):
        moves = self.fade(99)
        self.R.key_restart(self.ex)
        self.assertEqual(moves, [])
        self.assertLess(self.t.now - self.steps[-1][2], self.R.PARK_S + 0.1)
        self.assertEqual(self.ex.info["key_restart"]["clicked"], True)
        self.assertEqual(self.ex.info["key_restart"]["parked"], False)

    def test_failing_to_move_the_pointer_does_not_undo_the_restart(self):
        for error in (Abort("急停", "user"), Abort("游戏窗口不在前台", "focus"), OSError("SendInput 失败")):
            with self.subTest(error=error):
                self.steps.clear()
                self.fade(0)
                self.ex.inp.move.side_effect = error
                self.R.key_restart(self.ex)
                self.assertTrue(self.ex.info["key_restart"]["clicked"])

    def test_emergency_stop_after_the_click_moves_nothing(self):
        moves = self.fade(0.3)
        log = self.ex.log
        self.ex.log = lambda m: (log(m), self.ex.stop_event.set() if "已点" in m else None)
        self.R.key_restart(self.ex)
        self.assertEqual(moves, [])
        self.assertTrue(self.ex.info["key_restart"]["clicked"])

    def test_already_paused_by_last_pause_is_not_pressed_again(self):
        self.ex.info["stop_pause_pressed"] = True
        self.R.key_restart(self.ex)
        self.assertEqual([s[:2] for s in self.steps], [(107, 71), (960, 504)])
        self.assertEqual(len(self.settled), 1)

    def test_pause_that_did_not_take_is_pressed_once_more(self):
        """停下时补按的那一下正好碰上游戏卡，漏了：再按一次再重开；还停不住就不点。"""
        self.ex.info["stop_pause_pressed"] = True
        states = ["running", "paused"]
        self.ex._settle = lambda after, **kw: (1221, states.pop(0))
        self.R.key_restart(self.ex)
        self.assertEqual([s if isinstance(s, str) else s[:2] for s in self.steps], [self.ex.s.pause_key, (107, 71), (960, 504)])
        self.steps.clear()
        states[:] = ["running", "running"]
        with self.assertRaises(Abort):
            self.R.key_restart(self.ex)
        self.assertEqual(self.steps, [self.ex.s.pause_key])

    def test_pressing_delete_again_while_the_menu_opens(self):
        """等菜单的 2.5 秒里又按了一下 Delete：不算，照样点中间。"""
        import threading
        from arkautoplay import panel
        ev, grant, pressed = threading.Event(), object(), []
        me = SimpleNamespace(ex=self.ex, grant=grant, restart_event=ev, _not_same=lambda g: "", worker=object(), mode="live",
                             log=pressed.append)
        me._restart_armed = lambda: panel.Panel._restart_armed(me)
        self.ex.restart_event = ev
        self.assertTrue(me._restart_armed())
        ev.set()
        sleep = self.ex._sleep

        def wait(ms):
            sleep(ms / 2)
            if me._restart_armed():                           # 急停看门那条线程就是这样做的
                panel.Panel._restart_pressed(me)
            sleep(ms / 2)
        self.ex._sleep = wait
        rep = panel.Panel._key_restart(me, {"end": "key_restart", "result": "", "info": self.ex.info})
        self.assertEqual((rep["end"], pressed), ("battle_over", []))
        self.assertEqual(len([s for s in self.steps if not isinstance(s, str)]), 2)

    def test_paused_game_needs_no_key(self):
        self.button = "paused"
        self.R.key_restart(self.ex)
        self.assertEqual(len(self.steps), 2)

    def test_no_new_input_if_the_drag_could_not_be_released(self):
        self.ex.info["stuck_inputs"] = ["鼠标左键"]
        with self.assertRaisesRegex(Abort, "松开"):
            self.R.key_restart(self.ex)
        self.assertEqual(self.steps, [])

    def test_not_in_battle_screen_clicks_nothing(self):
        self.button = "unknown"
        with self.assertRaises(Abort):
            self.R.key_restart(self.ex)
        self.assertEqual(self.steps, [])

    def test_pause_not_confirmed_clicks_nothing(self):
        self.ex._settle = lambda after, **kw: (1225, "running")
        with self.assertRaises(Abort):
            self.R.key_restart(self.ex)
        self.assertEqual(self.steps, [self.ex.s.pause_key])

    def test_grant_lost_during_wait_skips_centre(self):
        calls = []
        with self.assertRaises(Abort):
            self.R.key_restart(self.ex, lambda: calls.append(1) or len(calls) < 3)
        self.assertEqual(len(self.steps), 2)              # 暂停键、齿轮；中间那一下没点

    def test_emergency_stop_during_wait_skips_centre(self):
        def sleep(ms):
            self.ex.stop_event.set()
            self.ex._check_stop()
        self.ex._sleep = sleep
        with self.assertRaises(Abort):
            self.R.key_restart(self.ex)
        self.assertEqual(len(self.steps), 2)

    def test_restart_event_stops_executor_like_emergency_stop(self):
        import threading
        self.ex.restart_event = threading.Event()
        self.ex._check_stop()
        self.ex.restart_event.set()
        with self.assertRaises(Abort) as cm:
            self.ex._check_stop()
        self.assertEqual(cm.exception.code, "key_restart")
        self.assertIn("key_restart", executor.LAST_PAUSE)
        self.assertNotIn("key_restart", executor.GO_ON)   # 没点成“重新开始”就不接下一局（面板改写成 battle_over 才接）


class RestartHotkey(unittest.TestCase):
    def test_fires_once_per_press_and_only_when_armed(self):
        import threading
        fired, armed, down = [], [True], [False]
        w = winapi.StopWatcher(threading.Event(), key="p", hot=[("delete", lambda: armed[0], lambda: fired.append(1))])
        with mock.patch.object(winapi, "key_pressed", side_effect=lambda k: down[0]):
            for d in (False, True, True, True, False, True):
                down[0] = d
                w._check_hot()
            self.assertEqual(len(fired), 2)
            armed[0] = False
            for d in (False, True):
                down[0] = d
                w._check_hot()
            self.assertEqual(len(fired), 2)
            w.event.set()                                   # 急停以后不管
            armed[0] = True
            for d in (False, True):
                down[0] = d
                w._check_hot()
            self.assertEqual(len(fired), 2)


class PanelKeyRestart(unittest.TestCase):
    """面板这一边，不开视窗：结束码怎么改写、Auto 认不认得是重开。"""

    def setUp(self):
        import threading
        from arkautoplay import panel
        self.P = panel
        self.ex = SimpleNamespace(info={}, log=lambda *_: None)
        self.grant = object()
        self.me = SimpleNamespace(ex=self.ex, grant=self.grant, restart_event=threading.Event(), _not_same=lambda g: "")
        self.me.restart_event.set()

    def run_with(self, effect):
        from arkautoplay import restart
        with mock.patch.object(restart, "key_restart", side_effect=effect) as kr:
            rep = self.P.Panel._key_restart(self.me, {"end": "key_restart", "result": "停止：按了 Delete", "info": self.ex.info})
        return rep, kr

    def test_clicked_becomes_round_over(self):
        def done(ex, allowed, why):
            self.assertFalse(self.me.restart_event.is_set())
            self.assertTrue(allowed())
            ex.info["key_restart"] = {"clicked": True}
        rep, _ = self.run_with(done)
        self.assertEqual(rep["end"], "battle_over")
        self.assertEqual(self.P._restarting(rep), "key")

    def test_stopped_midway_is_an_error(self):
        def fail(ex, allowed, why):
            ex.info["key_restart"] = {"gear": True}
            raise Abort("截不到图", "step")
        rep, _ = self.run_with(fail)
        self.assertEqual(rep["end"], "step")
        self.assertEqual(self.P._restarting(rep), "")

    def test_losing_the_battle_clock_while_pausing_is_not_a_successful_restart(self):
        rep, _ = self.run_with(Abort("时钟帧倒退了", "battle_over"))
        self.assertNotIn(rep["end"], executor.GO_ON)
        self.assertIn("重开没做完", rep["result"])

    def test_failed_system_input_keeps_the_restart_report(self):
        def fail(ex, allowed, why):
            ex.info["key_restart"] = {"gear": True}
            raise OSError("输入被拒")
        rep, _ = self.run_with(fail)
        self.assertEqual(rep["end"], "input")
        self.assertEqual(rep["info"]["key_restart"], {"gear": True})

    def test_hint_names_delete_only_when_it_works(self):
        P = self.P.Panel
        ev = self.me.restart_event
        me = SimpleNamespace(stop_key="p", worker=object(), mode="live", grant=object(), restart_event=ev,
                             ex=SimpleNamespace(restart_event=ev))
        me._restart_armed = lambda: P._restart_armed(me)
        self.assertEqual(P._stop_hint(me), "离开鼠标键盘，P：终止代理，Delete：自动重启战斗")
        me.worker = None                                      # 在等下一局
        self.assertEqual(P._stop_hint(me), "离开鼠标键盘，P：终止代理")
        me.worker, me.ex.restart_event = object(), None       # Delete 是急停键或游戏键，这一局没装
        self.assertEqual(P._stop_hint(me), "离开鼠标键盘，P：终止代理")

    def test_life_restart_goes_the_same_way(self):
        from arkautoplay import restart
        self.ex.info["checkpoints"] = {"loss_at": 660}
        def done(ex, allowed, why):
            self.assertEqual(why, "掉耐久")
            ex.info["key_restart"] = {"clicked": True}
        with mock.patch.object(restart, "key_restart", side_effect=done):
            self.me.ex.run = lambda: {"end": "life_restart", "result": "停止", "info": self.ex.info}
            self.me._key_restart = lambda rep: self.P.Panel._key_restart(self.me, rep)
            self.me.q = mock.Mock()
            self.P.Panel._work(self.me)
        rep = self.me.q.put.call_args[0][0][1]
        self.assertEqual((rep["end"], self.P._restarting(rep)), ("battle_over", "life"))
        self.assertEqual(self.P._restarting({"end": "done", "info": {"key_restart": {"clicked": True}}}), "")

