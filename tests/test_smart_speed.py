"""智能倍速和等下一组时时钟跳动自动核对（用户 2026-12-22）。整局模拟（sim_game.py）里加上倍速键：按下以后下一个渲染帧起切 1X / 2X，
右上角倍速键（Executor._speed_icon）显示游戏这一刻的倍速。"""
import math
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sim_game as S  # noqa: E402
from test_whole_runs import long_axis  # noqa: E402

from arkautoplay import axis as AX  # noqa: E402
from arkautoplay.cli import load_stage  # noqa: E402
from arkautoplay.names import Names  # noqa: E402


class SpeedGame(S.Game):
    """倍速键切换 1X / 2X。开局是机器给的倍速（二倍速那台从 2X 开局），之后只听倍速键。deaf_speed：游戏不理倍速键。"""
    deaf_speed = False
    icon_hidden = False                                       # 右上角倍速键一直不显示（像一直在侧视）

    def __init__(self, vt, m, rng):
        super().__init__(vt, m, rng)
        self.spd_ev = []                                      # 倍速切换生效的时刻

    def toggle_speed(self, at):
        if not self.deaf_speed:
            self.spd_ev.append(self._render(at))

    def icon(self):
        return ("hidden" if self.icon_hidden else self.speed_at(self.vt.now)), None

    def speed_at(self, t):
        return self.m["speed"] if sum(1 for x in self.spd_ev if x <= t) % 2 == 0 else 3 - self.m["speed"]

    def _frame_at(self, t):
        i = len(self.hist) - 1
        while i > 0 and self.hist[i][0] > t:
            i -= 1
        t1, f, p = self.hist[i]
        if p:
            return f, True
        a = max(t1, self.t0 + 2.5)
        if t <= a:
            return f, False
        cuts = [a] + sorted(x for x in self.spd_ev if a < x < t) + [t]
        for x, y in zip(cuts, cuts[1:]):
            f += (y - x) * 30.0 * self.speed_at(x)
        return f, False


class SpeedInput(S.SimInput):
    def key(self, name, hold_ms=30, force=False):
        if name == "f":
            self.records.append(("key", name))
            self.g.toggle_speed(self.g.press("esc"))
            self.g.vt.sleep(hold_ms / 1000)
            return
        super().key(name, hold_ms, force)


class JumpOnce(SpeedGame):
    """到第 at 帧附近，有一张读数多读 jump 帧（真机：特效盖住印章条时对到别的数字上）。"""
    at, jump, done = 0, 40, False

    def latest(self):
        r = super().latest()
        if not self.done and r.frame is not None and self.at <= r.frame < self.at + 5 and r.paused is False:
            self.done = True
            r = r._replace(frame=r.frame + self.jump) if hasattr(r, "_replace") else type(r)(
                r.frame + self.jump, r.paused, r.in_battle, r.source, r.t, r.note)
            self.last = r
        return r


class JumpStays(SpeedGame):
    """到第 at 帧起，读数一直多 jump 帧、不再回来（真机 2026-12-13：2111 → 2129、3845 → 3867，跳之前数的是对的）。"""
    at, jump = 0, 18

    def latest(self):
        r = super().latest()
        if r.frame is None or r.frame < self.at or r.t == getattr(self, "seen", None):
            return r
        self.seen = r.t
        self.last = type(r)(r.frame + self.jump, r.paused, r.in_battle, r.source, r.t, r.note)
        return self.last


class Stuck(SpeedGame):
    """第 at～at+40 帧之间一直读成第 at 帧（印章条被挡住、费用条也没动），之后一下追上来：追上来的是对的。"""
    at = 0

    def latest(self):
        r = super().latest()
        if r.frame is not None and self.at < r.frame < self.at + 40:
            self.last = r = type(r)(self.at, r.paused, r.in_battle, r.source, r.t, r.note)
        return r


def play(path, m, seed, game=SpeedGame, **kw):
    """sim_game.one 的样子，多了倍速键。返回 (明细, 执行器, 日志, 游戏, 每次停住时游戏的倍速)。"""
    names = Names.default()
    ax = AX.load(path, names)
    stage = load_stage(ax.level_id)
    vt = S.VT()
    S.E.time = S.I.time = vt
    logs = []
    try:
        g = game(vt, m, random.Random(seed))
        s = S.E.Settings(fast_drag=True, min_gap_ms=max(9.0, math.ceil(1000 / min(m["hz"], 120))), save_shots=False, **kw)
        ex = S.E.Executor(ax, stage, g, SpeedInput(g), None, s, names, logs.append, size=(1920, 1080),
                          info={"game_settings": {"server": "模拟", "fps": m["hz"], "vsync": False}})
        step, wrong, speeds = ex._step_to, [], []

        def checked(target, cur):
            speeds.append(g.speed_at(vt.now))
            f = step(target, cur)
            vt.sleep(0.3)
            real, p = g._frame_at(vt.now)
            if int(real) != f or not p:
                wrong.append((target, f, int(real), p))
            return f
        ex._step_to = checked
        ex._speed_icon = g.icon
        t0 = vt.now
        rep = ex.run()
        rep["wrong"], rep["seconds_sim"] = wrong, vt.now - t0
        return rep, ex, logs, g, speeds
    finally:
        S.E.time = S.I.time = S.REAL


class SmartSpeed(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.axis = Path(d.name) / "长轴.txt"
        self.axis.write_text(long_axis(), encoding="utf-8")

    def test_runs_faster_and_every_stop_is_at_1x(self):
        """每台电脑：照样打完、停的帧和不开时一样准；每次按暂停时游戏都在 1X；切上去的都切回来了；整局用的时间少了。"""
        for name, m in S.MACHINES.items():
            if name.startswith("极端"):
                continue
            for seed in (1, 2, 3):
                with self.subTest(name=name, seed=seed):
                    base = None
                    if m["speed"] == 1:
                        base = play(self.axis, m, seed)[0]
                    rep, ex, logs, g, speeds = play(self.axis, m, seed, smart_speed=True)
                    self.assertEqual(rep["result"], "完成", (rep["result"], logs[-6:]))
                    self.assertEqual(rep["wrong"], [])
                    late = [x["at"] - x["target"] for x in rep["groups"]]
                    self.assertLessEqual(max(late), 2)
                    if name.startswith("1-2-4"):
                        self.assertEqual(set(late), {0})
                    self.assertEqual(set(speeds), {1}, "按暂停时还在 2X")
                    sw = rep["info"]["speed_switches"]
                    self.assertTrue(sw)
                    self.assertTrue(all("confirmed" in x for x in sw), sw)
                    self.assertIsNone(ex.speed_off)
                    if base is not None:
                        self.assertLess(rep["seconds_sim"], base["seconds_sim"] - 10)

    def test_game_ignores_the_key_presses_a_few_times_then_gives_up(self):
        """按了倍速键，右上角一直清清楚楚是 1X：最多按 3 下（那一下可能没认到），还不行这一局不再切，照样打完。"""
        m = S.MACHINES["1-2-4 普通 120 帧"]

        class Deaf(SpeedGame):
            deaf_speed = True
        rep, ex, logs, g, speeds = play(self.axis, m, 1, game=Deaf, smart_speed=True)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertEqual(len(rep["info"]["speed_switches"]), 1)
        self.assertEqual(rep["info"]["speed_switches"][0]["presses"], 3)
        self.assertEqual(ex.inp.records.count(("key", "f")), 3)
        self.assertIn("没看到切到 2X", ex.speed_off)
        self.assertTrue(any("不再自动切倍速" in str(x) for x in logs))

    def test_speed_comes_from_the_button_not_the_clock(self):
        """用户 2026-12-22：倍速只看右上角。把按帧速判二倍速的线调到不可能达到：照样切、照样确认，步进按看到的倍速走。"""
        from unittest import mock
        for name in ("1-2-4 普通 120 帧", "5 普通 180 帧，前半局二倍速"):
            m = S.MACHINES[name]
            with self.subTest(name=name), mock.patch.object(S.E, "FAST_SEGMENT_FPS", 1e9):
                rep, ex, logs, g, speeds = play(self.axis, m, 1, smart_speed=True)
                self.assertEqual(rep["result"], "完成", rep["result"])
                self.assertEqual(rep["wrong"], [])
                self.assertEqual(set(speeds), {1})
                self.assertTrue(all("confirmed" in x for x in rep["info"]["speed_switches"]))

    def test_side_view_hides_the_button_so_nothing_is_pressed(self):
        """倍速键不显示（侧视）：不按、不判，也不算切失败。"""
        class Side(SpeedGame):
            icon_hidden = True
        rep, ex, logs, g, speeds = play(self.axis, S.MACHINES["1-2-4 普通 120 帧"], 1, game=Side, smart_speed=True)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertNotIn("speed_switches", rep["info"])
        self.assertIsNone(ex.speed_off)
        self.assertEqual(g.spd_ev, [])

    def test_unread_button_falls_back_to_the_clock_for_stepping(self):
        """倍速键一直认不出（或者按了没反应、这一局不再切）而人自己开着 2X：步进照旧按帧速当二倍速，不能当成 1X。"""
        name = "5 普通 180 帧，前半局二倍速"

        class Unread(SpeedGame):
            def icon(self):
                return None, (0, 0)
        rep, ex, logs, g, speeds = play(self.axis, S.MACHINES[name], 1, game=Unread, smart_speed=True)
        self.assertNotIn("speed_switches", rep["info"])
        self.assertEqual(set(speeds), {2})
        self.assertTrue(any(x.get("fast") for x in rep["groups"]), rep["groups"][-1])

    def test_off_by_default(self):
        rep, ex, logs, g, speeds = play(self.axis, S.MACHINES["1-2-4 普通 120 帧"], 1)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertNotIn("speed_switches", rep["info"])
        self.assertEqual(g.spd_ev, [])

    def test_frames_must_leave_room(self):
        s = S.E.Settings(smart_speed=True, speed_up_frames=60, speed_back_frames=29)
        self.assertIn("至少 30", S.E.speed_problem(s))
        s = S.E.Settings(smart_speed=True, speed_up_frames=59, speed_back_frames=45)
        self.assertIn("多 15 帧", S.E.speed_problem(s))
        self.assertIsNone(S.E.speed_problem(S.E.Settings(smart_speed=True)))
        self.assertIsNone(S.E.speed_problem(S.E.Settings(speed_back_frames=1)))


class ClockJumpWhileWaiting(unittest.TestCase):
    """等下一组时时钟往前跳：以前直接停；现在暂停核对，停住的帧离下一组远就自动继续，近就直接步进（用户 2026-12-22）。"""

    def test_jump_far_from_the_next_group_goes_on(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "跳帧.txt"
            p.write_text("卡栏: 伊内丝 望\n200 部署 伊内丝 D5 右\n600 部署 望 E4 上\n700 技能 D5\n", encoding="utf-8")
            for name, m in S.MACHINES.items():
                if name.startswith("极端"):
                    continue
                for seed in range(1, 6):
                    with self.subTest(name=name, seed=seed):
                        game = type("J", (JumpOnce,), {"at": 400})
                        rep, ex, logs, g, _ = play(p, m, seed, game=game)
                        self.assertEqual(rep["result"], "完成", (rep["result"], logs[-6:]))
                        self.assertEqual(rep["wrong"], [])
                        jumps = rep["info"]["clock_jump_pauses"]
                        self.assertEqual(len(jumps), 1)
                        self.assertTrue(any("时钟跳了" in str(x) and "自动继续" in str(x) for x in logs))
                        self.assertLessEqual(max(x["at"] - x["target"] for x in rep["groups"]), 2)

    def far_axis(self, d):
        p = Path(d) / "跳帧.txt"
        p.write_text("卡栏: 伊内丝 望\n200 部署 伊内丝 D5 右\n600 部署 望 E4 上\n700 技能 D5\n", encoding="utf-8")
        return p

    def test_jump_that_never_comes_back_stops(self):
        """真机记录里的跳都是跳完一直错：暂停核对还是跳过去的帧就停下，不能照错的时间把后面每一组都早做十几帧。"""
        with tempfile.TemporaryDirectory() as d:
            p = self.far_axis(d)
            for name, m in S.MACHINES.items():
                if name.startswith("极端"):                    # 这台自己就会超帧停下，走不到跳的那里
                    continue
                for jump in (18, 22, 40):
                    for seed in (1, 2, 3):
                        with self.subTest(name=name, jump=jump, seed=seed):
                            game = type("J", (JumpStays,), {"at": 400, "jump": jump})
                            rep, ex, logs, g, _ = play(p, m, seed, game=game)
                            self.assertIn("时钟帧跳了", rep["result"], logs[-6:])
                            self.assertEqual([x.get("at") is None for x in rep["groups"]], [False, True])   # 第 2 组没做
                            self.assertTrue(g._frame_at(g.vt.now)[1])                                  # 游戏留在暂停

    def test_clock_that_stood_still_and_caught_up_goes_on(self):
        with tempfile.TemporaryDirectory() as d:
            p = self.far_axis(d)
            for name in ("1-2-4 普通 120 帧", "5 普通 180 帧，前半局二倍速"):
                with self.subTest(name=name):
                    rep, ex, logs, g, _ = play(p, S.MACHINES[name], 1, game=type("J", (Stuck,), {"at": 400}))
                    self.assertEqual((rep["result"], rep["wrong"]), ("完成", []), logs[-6:])
                    self.assertEqual(len(rep["info"]["clock_jump_pauses"]), 1)

    def test_jump_while_stepping_still_stops(self):
        """不在等下一组的时候（步进、选中、暂停中）跳帧照旧停。"""
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "跳帧.txt"
            p.write_text("卡栏: 伊内丝\n200 部署 伊内丝 D5 右\n", encoding="utf-8")
            vt = S.VT()
            S.E.time = S.I.time = vt
            try:
                g = SpeedGame(vt, S.MACHINES["1-2-4 普通 120 帧"], random.Random(1))
                ex = S.E.Executor(AX.load(p, Names.default()), load_stage("level_crisis_v2_05-01"), g, SpeedInput(g), None,
                                  S.E.Settings(), Names.default(), [].append, size=(1920, 1080))
                ex._armed, ex._last = True, (100, vt.now - 0.02)
                g.last = S.Reading(160, True, True, "orange_seal", vt.now, "")
                g.cap_next = vt.now + 10
                with self.assertRaises(S.E.Abort):
                    ex._read()
            finally:
                S.E.time = S.I.time = S.REAL


class Settings(unittest.TestCase):
    def game(self, speed):
        return {"server": "测试", "keys": {"pauseBattle": "space", "releaseSkill": "e", "retreatChar": "q", "changeSpeed": speed},
                "keys_from_game": True, "all_keys": {}, "fps": 120, "vsync": False, "notes": []}

    def apply(self, speed, smart=True):
        from unittest import mock
        from arkautoplay import cli, gamesettings
        s = S.E.Settings(smart_speed=smart)
        with mock.patch.object(gamesettings, "read", lambda hwnd=None, server="auto": self.game(speed)):
            cli.apply_game_settings(s, None, lambda *_: None)
        return s

    def test_speed_key_comes_from_the_game(self):
        self.assertEqual(self.apply("g").speed_key, "g")
        for bad, why in (("", "没有绑定"), (None, "认不出"), ("e", "同一个键"), ("esc", "同一个键")):
            with self.subTest(bad=bad), self.assertRaises(SystemExit) as cm:
                self.apply(bad)
            self.assertIn(why, str(cm.exception))
        self.assertEqual(self.apply("", smart=False).speed_key, "f")     # 不开智能倍速：倍速键没绑也照样跑

    def test_command_line(self):
        from unittest import mock
        from arkautoplay import cli
        with mock.patch.object(cli, "cmd_run") as run:
            cli.main(["run", "t.txt", "--live", "--smart-speed", "--speed-up", "90", "--speed-back", "50"])
            s = cli.settings_from(run.call_args.args[0])
            self.assertEqual((s.smart_speed, s.speed_up_frames, s.speed_back_frames), (True, 90, 50))
            cli.main(["run", "t.txt", "--live"])
            self.assertFalse(cli.settings_from(run.call_args.args[0]).smart_speed)
            for argv in (["--dry", "--smart-speed"], ["--live", "--smart-speed", "--speed-back", "20"],
                         ["--live", "--smart-speed", "--speed-up", "50"]):
                cli.main(["run", "t.txt", *argv])
                with self.subTest(argv=argv), self.assertRaises(SystemExit):
                    cli.settings_from(run.call_args.args[0])


class SessionSide(unittest.TestCase):
    """绿格自动标定过的侧视位姿，本次程序的下一局接着用（用户 2026-12-22）。"""

    def tearDown(self):
        from arkautoplay import cli
        cli.forget_session_side()

    def ex(self, calibrated, ui=90):
        from types import SimpleNamespace
        return SimpleNamespace(side_calibrated=calibrated, side_pose="pose", size=(1920, 1080),
                               axis=SimpleNamespace(level_id="L"), s=SimpleNamespace(ui_percent=ui))

    def test_kept_only_after_a_calibration_and_only_for_the_same_view(self):
        from arkautoplay import cli
        cli.keep_session_side(self.ex(False))
        self.assertIsNone(cli.session_side_pose("L", 1920, 1080, 90, [].append))
        cli.keep_session_side(self.ex(True))
        self.assertEqual(cli.session_side_pose("L", 1920, 1080, 90, [].append), "pose")
        for other in (("M", 1920, 1080, 90), ("L", 2560, 1440, 90), ("L", 1920, 1080, 100)):
            self.assertIsNone(cli.session_side_pose(*other, [].append), other)
        cli.forget_session_side()
        self.assertIsNone(cli.session_side_pose("L", 1920, 1080, 90, [].append))

    def test_a_calibration_in_the_run_marks_it(self):
        from unittest import mock
        from arkautoplay import sidecal
        vt = S.VT()
        g = SpeedGame(vt, S.MACHINES["1-2-4 普通 120 帧"], random.Random(1))
        names = Names.default()
        stage = load_stage("level_crisis_v2_05-01")
        ex = S.E.Executor(AX.Axis([]), stage, g, SpeedInput(g), lambda: __import__("numpy").zeros((1080, 1920, 3), "uint8"),
                          S.E.Settings(), names, [].append, size=(1920, 1080))
        ex.names = mock.Mock(position=lambda cid: "MELEE")
        ref = S.E.CAM.side_pose_guesses(stage, 1920, 1080)[0]
        with mock.patch.object(sidecal, "auto_calibrate", return_value={"ok": True, "pose": ref, "recall": 1, "matched": 9}), \
                mock.patch.object(sidecal, "pose_shift_tiles", return_value=0.1):
            ex._side("x")
        self.assertTrue(ex.side_calibrated)


class SpeedButton(unittest.TestCase):
    """右上角倍速键认 1X / 2X / 不显示：真机截图（1920×1080、界面缩放 90%）里倍速键那一块，贴回同一位置。"""

    def shot(self, name):
        import numpy as np
        from arkautoplay import imgio
        from arkautoplay.hud import Hud
        hud = Hud(1920, 1080, 90)
        crop = imgio.read_png(Path(__file__).parent / "data" / f"speed_{name}_1080p90.png")
        img = np.zeros((1080, 1920, 3), np.uint8)
        cx, cy = map(int, hud.speed_button)
        h = crop.shape[0] // 2
        img[cy - h:cy + h, cx - h:cx + h] = crop[..., :3]
        return img, hud

    def test_real_buttons(self):
        from arkautoplay import vision as V
        for name, want in (("1x", 1), ("2x", 2), ("side", "hidden")):
            with self.subTest(name=name):
                self.assertEqual(V.speed_state(*self.shot(name))[0], want)

    def test_covered_button_is_not_guessed(self):
        from arkautoplay import vision as V
        img, hud = self.shot("1x")
        cx, cy = map(int, hud.speed_button)
        img[cy:cy + 20, cx - 30:cx + 30] = 255                # 白色特效盖住箭头
        self.assertIsNone(V.speed_state(img, hud)[0])


if __name__ == "__main__":
    unittest.main()
