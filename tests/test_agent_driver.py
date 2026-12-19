"""本机实验（Claude 用命令行自动打）：停止文件、关键点（--exit-at-pause / --stop-at）、接着打（--resume）、重开（restart）。"""
import os as _os, tempfile as _tf; _os.environ["ARK_COSTRULER_SETTINGS"] = _os.path.join(_tf.mkdtemp(prefix="arkautoplay-tests-"), "settings.json")  # noqa: E401,E702  不碰这台电脑真的费用尺设置（区服）
import json
import random
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sim_game as S  # noqa: E402
from arkautoplay import axis as AX  # noqa: E402
from arkautoplay import cli  # noqa: E402
from arkautoplay import executor as E  # noqa: E402
from arkautoplay import imgio  # noqa: E402
from arkautoplay import inputs as I  # noqa: E402
from arkautoplay import restart as RS  # noqa: E402
from arkautoplay import winapi  # noqa: E402
from arkautoplay.cli import load_stage  # noqa: E402
from arkautoplay.clock import Reading  # noqa: E402
from arkautoplay.names import Names  # noqa: E402

M = S.MACHINES["1-2-4 普通 120 帧"]


def axis_text():
    """十来组，第 5 组是轴里的暂停，后面还有几组（离暂停有远有近）。"""
    return "\n".join(["卡栏: 伊内丝 望", "90 部署 伊内丝 D5 右", "282 技能 D5", "428 部署 望 E4 上", "622 技能 E4",
                      "700 暂停", "760 技能 D5", "1100 技能 E4", "1105 技能 D5", "1400 技能 E4"]) + "\n"


class Table:
    """同一局游戏上接连跑几次执行器（先停在关键点，再接着打）。"""

    def __init__(self, path, seed=1):
        self.vt = S.VT()
        self.ax_path = path
        self.g = S.Game(self.vt, M, random.Random(seed))

    def run(self, prep=None, resume_file=None, axis_key="k1", **kw):
        names = Names.default()
        ax = AX.load(self.ax_path, names)
        stage = load_stage(ax.level_id)
        E.time = I.time = self.vt
        logs = []
        try:
            s = E.Settings(fast_drag=True, min_gap_ms=9.0, save_shots=False, **kw)
            ex = E.Executor(ax, stage, self.g, S.SimInput(self.g), None, s, names, logs.append, size=(1920, 1080))
            ex.resume_file, ex.axis_key = resume_file, axis_key
            if prep:
                prep(ex)
            rep = ex.run()
        finally:
            E.time = I.time = S.REAL
        return rep, ex, logs

    def frame_now(self):
        return self.g._frame_at(self.vt.now)


class Checkpoints(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / "轴.txt"
        self.path.write_text(axis_text(), encoding="utf-8")

    def test_exit_at_pause_then_resume(self):
        t = Table(self.path)
        rep, _, logs = t.run(exit_at_pause=True)
        self.assertEqual(rep["end"], "checkpoint", (rep["result"], logs[-5:]))
        cp = rep["info"]["checkpoint"]
        self.assertEqual(cp["next_group"], 6)                       # 第 5 组是暂停，下一次从第 6 组打
        f, paused = t.frame_now()
        self.assertTrue(paused)
        self.assertEqual(int(f), cp["frame"])
        self.assertLessEqual(abs(cp["frame"] - 700), 2)
        self.assertIn("--from 6 --resume", rep["result"])
        t.vt.sleep(5)                                               # 回报、等人决定：游戏一直停着
        rep2, _, logs2 = t.run(start_group=5, resume_paused=True)
        self.assertEqual(rep2["result"], "完成", (rep2["result"], logs2[-6:]))
        self.assertTrue(any("按" in x and "继续" in x and "还远" in x for x in logs2))
        self.assertEqual([g["group"] for g in rep2["groups"]], [6, 7, 8, 9])
        self.assertLessEqual(max(g["at"] - g["target"] for g in rep2["groups"]), 2)

    def test_stop_at_a_group_leaves_it_undone(self):
        t = Table(self.path, seed=2)
        rep, _, logs = t.run(stop_at=3)                             # 第 4 组（622）
        self.assertEqual(rep["end"], "checkpoint", (rep["result"], logs[-5:]))
        self.assertEqual(rep["info"]["checkpoint"]["next_group"], 4)
        last = rep["groups"][-1]
        self.assertEqual(last["group"], 4)
        self.assertTrue(last["checkpoint"])
        self.assertEqual(last["steps"], [])                         # 这一组没做
        f, paused = t.frame_now()
        self.assertTrue(paused)
        self.assertLessEqual(abs(int(f) - 622), 2)
        # 停在这一组的帧上：不用按继续，直接做；再往下到轴里的暂停又停
        rep2, _, logs2 = t.run(start_group=3, resume_paused=True, exit_at_pause=True)
        self.assertEqual(rep2["end"], "checkpoint", (rep2["result"], logs2[-6:]))
        self.assertFalse(any("还远" in x for x in logs2))
        self.assertEqual(rep2["groups"][0]["group"], 4)
        self.assertTrue(rep2["groups"][0]["steps"])
        self.assertEqual(rep2["info"]["checkpoint"]["next_group"], 6)

    def test_resume_after_the_seal_wrapped(self):
        """接着打时新开的时钟只知道印章条一圈里的第几帧（真机 2026-12-19：停在 4093，读到 493）：补上整圈再打。"""
        p = self.path.with_name("长.txt")
        p.write_text("卡栏: 伊内丝 望\n90 部署 伊内丝 D5 右\n2500 技能 D5\n2600 暂停\n2700 技能 D5\n3000 部署 望 E4 上\n",
                     encoding="utf-8")
        t = Table(p, seed=4)
        rep, _, logs = t.run(exit_at_pause=True)
        self.assertEqual(rep["info"]["checkpoint"]["next_group"], 4, (rep["result"], logs[-4:]))
        real = t.g.latest

        def wrapped():                                              # 新开的时钟：少了两圈
            r = real()
            return r if r.frame is None else Reading(r.frame - 2400, r.paused, r.in_battle, r.source, r.t, r.note)
        t.g.latest = wrapped
        rep2, ex, logs2 = t.run(start_group=3, resume_paused=True)
        self.assertEqual(rep2["result"], "完成", (rep2["result"], logs2[-6:]))
        self.assertEqual(rep2["info"]["clock_wrap_shift"], 2400)
        f, _ = t.frame_now()
        self.assertLessEqual(abs(int(f) - 3000), 2)                # 真的帧：最后一组做在 3000
        self.assertLessEqual(max(g["at"] - g["target"] for g in rep2["groups"]), 2)

    def test_wrap_is_not_guessed_without_resume(self):
        p = self.path.with_name("长.txt")
        p.write_text("卡栏: 伊内丝 望\n90 部署 伊内丝 D5 右\n2500 技能 D5\n2600 暂停\n2700 技能 D5\n", encoding="utf-8")
        t = Table(p, seed=5)
        t.run(exit_at_pause=True)
        real = t.g.latest
        t.g.latest = lambda: (lambda r: r if r.frame is None else Reading(r.frame - 2400, r.paused, r.in_battle, r.source,
                                                                          r.t, r.note))(real())
        rep2, _, _ = t.run(start_group=3)
        self.assertIn("1200 帧的整数倍", rep2["result"])

    def test_no_skip_stops_when_first_group_passed(self):
        """从头打（--no-skip / --restart-first）：开始时已经过了第 1 组就停下，不跳过（真机 2026-12-19：伊内丝那组被跳过）。"""
        t = Table(self.path, seed=13)
        t.vt.now += 8.0                                             # 开局 2.5 秒后开打，再跑 5.5 秒：过了第 90 帧
        rep, _, logs = t.run(no_skip=True, exit_at_pause=True)
        self.assertEqual(rep["end"], "missed", (rep["result"], logs[-4:]))
        self.assertIn("不跳着打", rep["result"])

    def test_pause_in_axis_still_waits_for_the_player_without_the_flag(self):
        """不加 --exit-at-pause：照旧等玩家继续（这里没人继续，急停把它停下）。"""
        t = Table(self.path, seed=3)
        stop = threading.Event()
        orig = E.Executor._wait_player

        def wait_then_stop(ex, at):
            stop.set()
            return orig(ex, at)
        with mock.patch.object(E.Executor, "_wait_player", wait_then_stop):
            names = Names.default()
            ax = AX.load(self.path, names)
            E.time = I.time = t.vt
            try:
                ex = E.Executor(ax, load_stage(ax.level_id), t.g, S.SimInput(t.g), None,
                                E.Settings(fast_drag=True, min_gap_ms=9.0), names, lambda *_: None, stop_event=stop,
                                size=(1920, 1080))
                rep = ex.run()
            finally:
                E.time = I.time = S.REAL
        self.assertEqual(rep["end"], "user")
        self.assertNotIn("checkpoint", rep["info"])


class CheckpointFile(unittest.TestCase):
    """关键点存档：卡栏模板、侧视位姿、真的帧存下来，--resume 核对后读回（真机 2026-12-19 测试三：接手时重新学模板认错了卡）。"""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.path = self.dir / "长.txt"
        self.path.write_text("卡栏: 伊内丝 望\n90 部署 伊内丝 D5 右\n2500 技能 D5\n2600 暂停\n2700 技能 D5\n3000 部署 望 E4 上\n",
                             encoding="utf-8")
        self.cp = self.dir / "checkpoint.json"
        self.tpl = {"char_a": np.linspace(-1, 1, 256) / 9.0, "char_b": np.cos(np.arange(256)) / 11.0}

    def first(self, t):
        def prep(ex):                                               # 模拟里没有截图：当作开局学过模板、标定过侧视
            ex.cards.templates = dict(self.tpl)
            ex.cards.cw, ex.cards.cw_full, ex.cards.n_learned = 160.1, True, 2
            ex.learned = True
            g = E.CAM.side_pose_guesses(ex.stage, 1920, 1080)[0]       # 真的能用的位姿，yaw 微调一点好认
            ex.side_pose, ex.side_accepted = E.CAM.Pose(g.x, g.y, g.z, g.yaw + 0.25, g.pitch, g.roll), True
            self.pose = ex.side_pose
        rep, _, logs = t.run(prep=prep, resume_file=self.cp, exit_at_pause=True)
        self.assertEqual(rep["info"]["checkpoint"]["next_group"], 4, (rep["result"], logs[-4:]))
        return rep

    def wrap(self, t, laps):
        real = t.g.latest
        t.g.latest = lambda: (lambda r: r if r.frame is None else Reading(r.frame - 1200 * laps, r.paused, r.in_battle,
                                                                          r.source, r.t, r.note))(real())

    def test_saved_then_restored(self):
        t = Table(self.path, seed=6)
        self.first(t)
        d = json.loads(self.cp.read_text(encoding="utf-8"))
        self.assertEqual(d["next_group"], 3)
        self.assertEqual(sorted(d["cards"]["templates"]), ["char_a", "char_b"])
        self.wrap(t, 2)
        rep, ex, logs = t.run(resume_file=self.cp, start_group=3, resume_paused=True)
        self.assertEqual(rep["result"], "完成", (rep["result"], logs[-6:]))
        self.assertEqual(rep["info"]["clock_wrap_shift"], 2400)
        self.assertTrue(ex.learned)
        self.assertTrue(np.allclose(ex.cards.templates["char_a"], self.tpl["char_a"], atol=1e-5))
        self.assertAlmostEqual(ex.cards.cw, 160.1)
        self.assertTrue(ex.side_accepted)
        self.assertAlmostEqual(ex.side_pose.yaw, self.pose.yaw)
        self.assertTrue(any("读回关键点存档" in str(x) for x in logs))
        self.assertLessEqual(max(g["at"] - g["target"] for g in rep["groups"]), 2)

    def test_clock_one_frame_low_while_paused(self):
        """停着时新时钟读的是印章条一格像素里最早的一帧（真机：停在 6001 读到 0）：差 1 帧照整圈读回。"""
        t = Table(self.path, seed=10)
        self.first(t)
        real = t.g.latest
        state = {"n": 0}

        def low():                                                  # 停着那几次少 1 帧，走起来对上
            r = real()
            if r.frame is None:
                return r
            d = 1 if r.paused and state["n"] < 30 else 0
            state["n"] += 1
            return Reading(r.frame - 2400 - d, r.paused, r.in_battle, r.source, r.t, r.note)
        t.g.latest = low
        rep, ex, logs = t.run(resume_file=self.cp, start_group=3, resume_paused=True)
        self.assertEqual(rep["result"], "完成", (rep["result"], logs[-6:]))
        self.assertEqual(rep["info"]["clock_wrap_shift"], 2400)
        self.assertTrue(ex.side_accepted)

    def test_resume_at_lap_start_presses_continue(self):
        """停在整圈上（新时钟读 0）：照样按继续，不当成开局动画干等。"""
        p = self.dir / "整圈.txt"
        p.write_text("卡栏: 伊内丝 望\n90 部署 伊内丝 D5 右\n2300 技能 D5\n2400 暂停\n2700 技能 D5\n", encoding="utf-8")
        t = Table(p, seed=11)
        rep, _, logs = t.run(resume_file=self.cp, exit_at_pause=True)
        self.assertEqual(rep["info"]["checkpoint"]["next_group"], 4, (rep["result"], logs[-4:]))
        f0 = rep["info"]["checkpoint"]["frame"]
        self.wrap(t, f0 // 1200)
        rep2, _, logs2 = t.run(resume_file=self.cp, start_group=3, resume_paused=True)
        self.assertEqual(rep2["result"], "完成", (rep2["result"], logs2[-6:]))
        self.assertTrue(any("按空格继续" in str(x) or "继续" in str(x) and "还远" in str(x) for x in logs2), logs2[:12])

    def test_resume_at_lap_start_near_next_group_steps(self):
        """停在整圈上（新时钟读 0）、下一组就在十几帧后：直接步进过去，不干等（真机 2026-12-19 04:48）。"""
        p = self.dir / "整圈近.txt"
        p.write_text("卡栏: 伊内丝 望\n90 部署 伊内丝 D5 右\n2300 技能 D5\n2400 暂停\n2414 技能 D5\n2700 技能 D5\n", encoding="utf-8")
        t = Table(p, seed=12)
        rep, _, logs = t.run(resume_file=self.cp, exit_at_pause=True)
        f0 = rep["info"]["checkpoint"]["frame"]
        self.assertEqual(f0 % 1200, 0, (rep["result"], logs[-4:]))
        self.wrap(t, f0 // 1200)
        t0 = t.vt.now
        rep2, _, logs2 = t.run(resume_file=self.cp, start_group=3, resume_paused=True)
        self.assertEqual(rep2["result"], "完成", (rep2["result"], logs2[-6:]))
        self.assertLess(rep2["groups"][0]["at"] - rep2["groups"][0]["target"], 1)
        self.assertFalse(any("已经 10 秒" in str(x) for x in logs2), logs2[:12])
        self.assertLess(t.vt.now - t0, 30)

    def test_other_axis_is_not_used(self):
        t = Table(self.path, seed=7)
        self.first(t)
        rep, ex, logs = t.run(resume_file=self.cp, axis_key="k2", start_group=3, resume_paused=True)
        self.assertFalse(ex.side_accepted)
        self.assertTrue(any("别的轴" in str(x) for x in logs))

    def test_moved_game_is_not_used(self):
        t = Table(self.path, seed=8)
        self.first(t)
        real = t.g.latest                                           # 读到的帧和停住的差 37 帧：不是整圈
        t.g.latest = lambda: (lambda r: r if r.frame is None else Reading(r.frame + 37, r.paused, r.in_battle, r.source,
                                                                          r.t, r.note))(real())
        rep, ex, logs = t.run(resume_file=self.cp, start_group=3, resume_paused=True)
        self.assertFalse(ex.side_accepted)
        self.assertTrue(any("游戏可能被动过" in str(x) for x in logs))

    def test_no_file_warns(self):
        t = Table(self.path, seed=9)
        t.run(exit_at_pause=True)
        rep, ex, logs = t.run(resume_file=self.cp, start_group=3, resume_paused=True)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertTrue(any("没有关键点存档" in str(x) for x in logs))


class CommandLine(unittest.TestCase):
    def args(self, argv):
        got = []
        with mock.patch.object(cli, "cmd_run", side_effect=lambda a: got.append(a) or 0):
            cli.main(argv)
        return got[0]

    def test_flags_reach_the_settings(self):
        a = self.args(["run", "x.txt", "--live", "--exit-at-pause", "--resume", "--from", "3", "--stop-at", "9", "--stop-file"])
        s = cli.settings_from(a)
        self.assertTrue(s.exit_at_pause and s.resume_paused)
        self.assertEqual((s.start_group, s.stop_at), (2, 8))
        self.assertEqual(a.stop_file, "")
        with mock.patch.object(cli, "work_dir", lambda *_a: Path("W")):
            self.assertEqual(cli.stop_file_path(a.stop_file), Path("W") / "STOP")
        self.assertIsNone(cli.stop_file_path(None))
        self.assertEqual(cli.stop_file_path("C:/x/stop.txt"), Path("C:/x/stop.txt"))

    def test_defaults_change_nothing(self):
        s = cli.settings_from(self.args(["run", "x.txt"]))
        self.assertEqual((s.exit_at_pause, s.resume_paused, s.stop_at), (False, False, -1))

    def test_stop_at_must_be_after_the_start(self):
        for argv in (["--stop-at", "3", "--from", "3"], ["--stop-at", "1"]):
            with self.subTest(argv=argv), self.assertRaises(SystemExit):
                cli.settings_from(self.args(["run", "x.txt"] + argv))

    def test_checkpoint_exit_code(self):
        rep = {"result": "关键点：…", "end": "checkpoint"}
        fake = SimpleNamespace(s=SimpleNamespace(), run=lambda count=None: rep, inp=SimpleNamespace(hwnd=1))
        with tempfile.TemporaryDirectory() as d, mock.patch.object(cli, "work_dir", lambda *_a: Path(d)), \
                mock.patch.object(cli, "build_run", return_value=(fake, lambda: None)), \
                mock.patch("builtins.print"):
            self.assertEqual(cli.main(["run", "x.txt", "--dry", "--exit-at-pause"]), 3)

    def test_restart_needs_live(self):
        with mock.patch("builtins.print"):
            self.assertEqual(cli.main(["restart"]), 2)


class StopFile(unittest.TestCase):
    def test_file_appearing_is_an_emergency_stop(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(winapi, "cursor_in_corner", return_value=False), \
                mock.patch.object(winapi, "key_pressed", return_value=False):
            f = Path(d) / "STOP"
            w = winapi.StopWatcher(threading.Event(), key="p", stop_file=f)
            self.assertEqual(w.check(), "")
            f.write_text("", encoding="utf-8")
            self.assertIn("停止文件", w.check())
            self.assertEqual(winapi.StopWatcher(threading.Event(), key="p").check(), "")   # 没给路径：不看文件

    def test_stale_file_is_removed_at_start(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(winapi.StopWatcher, "start"), \
                mock.patch.object(winapi, "console_window", return_value=None):
            f = Path(d) / "STOP"
            f.write_text("", encoding="utf-8")
            logs = []
            w = cli.start_stop_watcher(threading.Event(), E.Settings(), 1, logs.append, f)
            self.assertFalse(f.exists())
            self.assertEqual(w.stop_file, f)
            self.assertTrue(any("停止文件" in str(x) or "也会停" in str(x) for x in logs))


def screen(button=False, forbid=False):
    """1920×1080 的假画面：带纹理的底，button / forbid 时在固定位置画上那块图案。"""
    rng = np.random.default_rng(0)
    img = (rng.random((1080, 1920, 3)) * 60).astype(np.uint8)
    if button:
        img[500:560, 860:1060] = BUTTON
    if forbid:
        img[300:340, 700:900] = FORBID
    return img


BUTTON = (np.random.default_rng(1).random((60, 200, 3)) * 255).astype(np.uint8)
FORBID = (np.random.default_rng(2).random((40, 200, 3)) * 255).astype(np.uint8)


def write_config(d, steps, forbid=("sanity",), size=(1920, 1080)):
    imgio.write_png(BUTTON, Path(d) / "restart.png")
    imgio.write_png(FORBID, Path(d) / "sanity.png")
    (Path(d) / RS.CONFIG).write_text(json.dumps({
        "size": list(size),
        "templates": {"restart": {"png": "restart.png", "box": [860, 500, 1060, 560]},
                      "sanity": {"png": "sanity.png", "box": [700, 300, 900, 340]}},
        "forbid": list(forbid), "steps": steps, "battle_wait_s": 10}), encoding="utf-8")
    return RS.load_config(d)


class FakeGame:
    """按了 esc 菜单出来（按钮可见）；点中按钮以后时钟先不在战斗，再从第 0 帧开局。"""

    def __init__(self, forbid=False, button_after_key=True, runs_after_key=False):
        self.t = 0.0
        self.runs = None                                            # 开始跑起来的时刻（按了键游戏没出菜单、反而跑了）
        self.runs_after_key = runs_after_key
        self.menu = not button_after_key
        self.clicked = []
        self.keys = []
        self.forbid = forbid
        self.after = None

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def grab(self):
        return screen(button=self.menu, forbid=self.forbid)

    def key(self, name, hold_ms=30, force=False):
        self.keys.append(name)
        if name == "esc" and self.runs_after_key:
            self.runs = self.t
        elif name == "esc":
            self.menu = True

    def click(self, x, y, hold_ms=40):
        self.clicked.append((x, y))
        if 860 <= x < 1060 and 500 <= y < 560 and self.menu:
            self.after = self.t

    def latest(self):
        if self.after is None and self.runs is not None:
            return Reading(812 + int((self.t - self.runs) * 30), False, True, "orange_seal", self.t, "")
        if self.after is None:
            return Reading(812, True, True, "orange_seal", self.t, "")
        dt = self.t - self.after
        if dt < 1:
            return Reading(None, False, False, "idle", self.t, "out_of_battle")
        return Reading(0, True, True, "costbar_fallback", self.t, "")


STEPS = [{"name": "打开菜单", "do": "key", "key": "esc", "skip_if": "restart"},
         {"name": "重新开始", "do": "click", "see": "restart", "wait_s": 3, "restart": True}]


class Restart(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = d.name

    def make(self, game, cfg=None, **kw):
        cfg = cfg or write_config(self.d, STEPS)
        return RS.Restarter(cfg, game.grab, game, game, threading.Event(), lambda *_: None, sleep=game.sleep, now=game.now,
                            **kw)

    def test_match_finds_the_button_near_its_place(self):
        img = screen(button=False)
        img[507:567, 851:1051] = BUTTON                             # 挪了几个像素
        score, box = RS.match(img, BUTTON, (860, 500, 1060, 560))
        self.assertGreater(score, 0.95)
        self.assertLessEqual(abs(box[0] - 851) + abs(box[1] - 507), 2)
        score, _ = RS.match(screen(), BUTTON, (860, 500, 1060, 560))
        self.assertLess(score, 0.5)

    def test_restart_presses_clicks_and_waits_for_the_new_battle(self):
        g = FakeGame()
        self.assertEqual(self.make(g).run(), 0)
        self.assertEqual(g.keys, ["esc"])
        self.assertEqual(len(g.clicked), 1)
        x, y = g.clicked[0]
        self.assertTrue(abs(x - 960) <= 2 and abs(y - 530) <= 2)

    def test_game_starting_to_run_stops_and_pauses_once(self):
        """开始时停着，按了开菜单的键游戏却跑起来了（真机 2026-12-19 点设置钮就是这样）：停下、补按一次暂停，不点重新开始。"""
        g = FakeGame(runs_after_key=True)
        with self.assertRaises(I.Abort) as cm:
            self.make(g, pause_key="space").run()
        self.assertIn("跑起来了", str(cm.exception))
        self.assertEqual(g.keys, ["esc", "space"])
        self.assertEqual(g.clicked, [])

    def test_menu_already_open_skips_opening_it(self):
        g = FakeGame(button_after_key=False)                       # 菜单已经开着
        self.assertEqual(self.make(g).run(), 0)
        self.assertEqual(g.keys, [])
        self.assertEqual(len(g.clicked), 1)

    def test_screens_and_readings_are_kept(self):
        saved = []
        g = FakeGame()
        rs = self.make(g, trace_dir=self.d, save=lambda img, p: saved.append(p.name))
        rs.run()
        self.assertTrue(saved and saved[0].startswith("000_"))
        self.assertEqual(len(saved), len(rs.trace))
        self.assertEqual(rs.trace[0]["frame"], 812)
        self.assertIn("score", next(x for x in rs.trace if x["tag"] == "restart"))

    def test_forbidden_screen_stops_before_anything(self):
        g = FakeGame(forbid=True)
        with self.assertRaises(I.Abort) as cm:
            self.make(g).run()
        self.assertIn("sanity", str(cm.exception))
        self.assertEqual((g.keys, g.clicked), ([], []))

    def test_button_never_seen_means_no_click(self):
        g = FakeGame()
        cfg = write_config(self.d, [{"do": "click", "see": "restart", "wait_s": 2}])   # 没按 esc，菜单不出来
        with self.assertRaises(I.Abort) as cm:
            self.make(g, cfg).run()
        self.assertIn("没看到 restart", str(cm.exception))
        self.assertEqual(g.clicked, [])

    def test_not_in_battle_does_nothing(self):
        g = FakeGame()
        g.after = -100.0                                            # 时钟读数从一开始就是新的一局第 0 帧以外……
        g.latest = lambda: Reading(None, False, False, "idle", 0.0, "out_of_battle")
        with self.assertRaises(I.Abort):
            self.make(g).run()
        self.assertEqual((g.keys, g.clicked), ([], []))

    def test_menu_closed_without_restart_times_out(self):
        g = FakeGame()
        g.click = lambda x, y, hold_ms=40: g.clicked.append((x, y))   # 点了没反应：一直是原来那一局
        with self.assertRaises(I.Abort) as cm:
            self.make(g).run()
        self.assertIn("没看到新的一局", str(cm.exception))

    def test_window_size_must_match(self):
        g = FakeGame()
        cfg = write_config(self.d, STEPS, size=(2560, 1440))
        with self.assertRaises(I.Abort) as cm:
            self.make(g, cfg).run()
        self.assertIn("1920×1080", str(cm.exception))
        self.assertEqual(g.keys, [])

    def test_config_problems_are_reported(self):
        with self.assertRaises(I.Abort) as cm:
            RS.load_config(self.d)
        self.assertIn("还没有重开的画面设置", str(cm.exception))
        for steps, word in (([{"do": "key", "key": "p"}], "只能按"), ([{"do": "click", "see": "x"}], "没有模板"),
                            ([{"do": "drag"}], "do 只能是"), ([], "没有 steps"),
                            ([{"do": "key", "key": "esc", "skip_if": "x"}], "skip_if")):
            with self.subTest(word=word), self.assertRaises(I.Abort) as cm:
                write_config(self.d, steps)
            self.assertIn(word, str(cm.exception))


if __name__ == "__main__":
    unittest.main()


class AgentFiles(unittest.TestCase):
    """代理：读 agent/ 里的指令文件，照白名单执行，经过写进 events.jsonl。"""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name) / "agent"
        self.axes = self.dir / "axes"
        self.logs = Path(d.name) / "logs"
        self.logs.mkdir()
        self.calls = []

    def agent(self, runner=None):
        from arkautoplay import agent as AG

        def fake(argv):
            self.calls.append(argv)
            (self.logs / f"run-{len(self.calls)}.txt").write_text("x", encoding="utf-8")
            print("12:00:00 结果：关键点：……接着打：--from 46 --resume")
            return 3
        return AG.Agent(self.dir, self.axes, runner or fake, logs=self.logs, log=lambda s: None, sleep=lambda s: None)

    def put(self, cid, obj):
        p = self.dir / f"cmd-{cid}.json"
        p.write_text(obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        return p

    def events(self):
        return [json.loads(x) for x in (self.dir / "events.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_run_command_becomes_whitelisted_argv(self):
        ag = self.agent()
        (self.axes / "七人.txt").write_text("x", encoding="utf-8")
        self.put("0001", {"do": "run", "axis": "七人.txt", "from": 63, "resume": True, "exit_at_pause": True, "slow_drag": True})
        ag.serve(once=True)
        self.assertEqual(self.calls, [["run", str(self.axes / "七人.txt"), "--live", "--stop-file", "--from", "63",
                                       "--resume", "--exit-at-pause", "--slow-drag"]])
        ev = self.events()
        self.assertEqual([e.get("event") for e in ev], ["agent_start", "accepted", "done", "agent_stop"])
        done = ev[2]
        self.assertEqual(done["exit"], 3)
        self.assertIn("接着打：--from 46", done["result"])
        self.assertTrue(done["log"].endswith("run-1.txt"))
        self.assertIn("结果：", Path(done["out"]).read_text(encoding="utf-8"))
        self.assertTrue((self.dir / "cmd-0001.done").exists())
        self.assertFalse((self.dir / "cmd-0001.json").exists())

    def test_restart_shot_clock(self):
        ag = self.agent()
        self.put("1", {"do": "restart"})
        self.put("2", {"do": "shot"})
        self.put("3", {"do": "clock", "seconds": 3})
        ag.serve(once=True)
        self.assertEqual(self.calls[0], ["restart", "--live", "--stop-file"])
        self.assertEqual(self.calls[1], ["shot", "-o", str(self.dir / "shots" / "2.png")])
        self.assertEqual(self.calls[2], ["clock", "--seconds", "3"])

    def test_rejects_anything_else(self):
        ag = self.agent()
        (self.axes / "a.txt").write_text("x", encoding="utf-8")
        outside = self.dir.parent / "外面.txt"
        outside.write_text("x", encoding="utf-8")
        bad = {"1": {"do": "run", "axis": "../外面.txt"}, "2": {"do": "run", "axis": str(outside)},
               "3": {"do": "run", "axis": "a.txt", "offset": 5}, "4": {"do": "run", "axis": "a.txt", "from": "3; del"},
               "5": {"do": "step-test"}, "6": {"do": "restart", "save_shots": True}, "7": "{坏的 JSON",
               "8": {"do": "clock", "seconds": 999}, "9": {"do": "run", "axis": "没有.txt"},
               "10": {"do": "run", "axis": "a.txt", "resume": "yes"}}
        for k, v in bad.items():
            self.put(k, v)
        ag.serve(once=True)
        self.assertEqual(self.calls, [])
        ev = [e for e in self.events() if e.get("id")]
        self.assertEqual(sorted(e["id"] for e in ev if e["event"] == "rejected"), sorted(bad))
        self.assertEqual(len(list(self.dir.glob("*.rejected"))), len(bad))

    def test_quit_file_and_bad_names(self):
        ag = self.agent()
        (self.dir / "cmd-a b.json").write_text('{"do":"shot"}', encoding="utf-8")   # 名字不合规：不理
        (self.dir / "QUIT").write_text("", encoding="utf-8")
        ag.serve(once=True)                                         # 开的时候旧的 QUIT 删掉，照常做一轮
        self.assertEqual(self.calls, [])
        n = {"sleep": 0}

        def sleep(s):                                               # 空等一次以后有人建了 QUIT
            n["sleep"] += 1
            (self.dir / "QUIT").write_text("", encoding="utf-8")
        ag.sleep = sleep
        ag.serve()                                                  # 看到 QUIT 就关
        self.assertEqual(n["sleep"], 1)
        self.assertFalse((self.dir / "QUIT").exists())
        self.assertEqual([e["event"] for e in self.events()][-1], "agent_stop")

    def test_runner_crash_does_not_kill_agent(self):
        def boom(argv):
            raise RuntimeError("坏了")
        ag = self.agent(boom)
        self.put("1", {"do": "shot"})
        ag.serve(once=True)
        done = [e for e in self.events() if e.get("event") == "done"][0]
        self.assertEqual(done["exit"], 1)

    def test_run_from_start_restart_and_no_skip(self):
        ag = self.agent()
        (self.axes / "a.txt").write_text("x", encoding="utf-8")
        self.put("1", {"do": "run", "axis": "a.txt", "restart": True, "exit_at_pause": True})
        self.put("2", {"do": "run", "axis": "a.txt"})
        self.put("3", {"do": "run", "axis": "a.txt", "restart": True, "from": 5})
        ag.serve(once=True)
        self.assertEqual(self.calls[0][-2:], ["--restart-first", "--exit-at-pause"])
        self.assertIn("--no-skip", self.calls[1])
        self.assertEqual(len(self.calls), 2)
        self.assertTrue((self.dir / "cmd-3.rejected").exists())
        a1 = cli.main.__globals__["argparse"]                      # 参数真的认得
        self.assertTrue(a1)

    def test_argv_parses_in_cli(self):
        self.assertEqual(cli.main(["agent"]), 2)                     # 不加 --live 不开
