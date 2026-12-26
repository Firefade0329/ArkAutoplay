"""执行器离线演练：模拟时钟 + 只记录的输入，检查暂停步进、同帧顺序、近距离不取消暂停、中途开始、急停、找不到卡。"""
import dataclasses
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from arkautoplay import axis as AX  # noqa: E402
from arkautoplay import vision as V  # noqa: E402
from arkautoplay.bar import BarTracker  # noqa: E402
from arkautoplay.cli import check_axis, load_stage  # noqa: E402
from arkautoplay.clock import FakeClock, Reading  # noqa: E402
from arkautoplay.executor import Executor, Settings  # noqa: E402
from arkautoplay.hud import Hud  # noqa: E402
from arkautoplay.inputs import NullInput  # noqa: E402
from arkautoplay.names import Names  # noqa: E402

# 模拟时钟多是 6 倍速：同样的暂停延迟按帧算是真机的 6 倍、忽大忽小，所以别的测试固定用 20 帧提前量；自动调在 AutoLead 里测
FAST = dict(hold_wait_ms=0, swipe_wait_ms=0, after_deploy_ms=0, select_wait_ms=0, action_gap_ms=0, step_gap_ms=0,
            lead=20, auto_lead=False)


def make_axis(text):
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "a.txt"
        p.write_text(text, encoding="utf-8")
        return AX.load(p, Names.default())


def run(text, speed=6.0, start_frame=0, stop_after=None, paused=False, inp_cls=NullInput, clock=None, **kw):
    ax = make_axis(text)
    ck = clock or FakeClock(speed=speed, start_frame=start_frame, paused=paused)
    inp = inp_cls(ck)
    logs = []
    stop = threading.Event()
    ex = Executor(ax, load_stage(ax.level_id), ck, inp, None, Settings(**{**FAST, **kw}), Names.default(), logs.append,
                  stop_event=stop, size=(1920, 1080))
    if stop_after is not None:
        threading.Timer(stop_after, stop.set).start()
    rep = ex.run()
    return rep, inp, ck, logs


class DryRun(unittest.TestCase):
    AX1 = "卡栏: 伊内丝 可露希尔 望\n召唤: 指挥中心=可露希尔:1\n40 部署 伊内丝 D5 右\n同帧 部署 可露希尔 D4 上\n同帧 部署 指挥中心 G3\n52 技能 D5\n120 撤退 D4\n"

    def test_frames_and_order(self):
        rep, inp, ck, _ = run(self.AX1)
        self.assertEqual(rep["result"], "完成")
        self.assertEqual([g["at"] for g in rep["groups"]], [40, 52, 120])
        g0 = [s["step"] for s in rep["groups"][0]["steps"]]
        self.assertEqual(g0, ["部署 伊内丝 (4,3) 右", "部署 可露希尔 (3,3) 上", "部署 指挥中心 (2,6)"])
        # 指挥中心 0 费：出现在最左（望的左边），右数第 2 张（客户端开局排序，见 bar.py）
        self.assertEqual(rep["groups"][0]["steps"][2]["card_slot"], 1)
        # 第 52 帧离第 40 帧不到提前量 20：中间不取消暂停，直接步进 12 次
        self.assertEqual(rep["groups"][1]["steps_taken"], 12)
        self.assertEqual(inp.records.count(("key", "e")), 1)
        self.assertEqual(inp.records.count(("key", "q")), 1)
        pauses = [e for e in ck.events]
        self.assertEqual(pauses[-1][0], "pause")                     # 最后一组做完不按继续：游戏留在暂停再报完成（用户 2026-12-16）
        self.assertTrue(ck.latest().paused)
        self.assertEqual(ck.latest().frame, 120)

    def test_overshoot_logged_when_late(self):
        rep, _, _, logs = run("卡栏: 伊内丝\n10 部署 伊内丝 D5 右\n", start_frame=0, lead=0, speed=30.0)
        at = rep["groups"][0]["at"]
        self.assertGreaterEqual(at, 10)
        if at > 10:
            self.assertTrue(any("超了" in s for s in logs))

    def test_start_after_the_first_group_does_not_play(self):
        """错过第 1 组就不打，等重开（真机 58 局里 8 局跳着开始，没有一局往下打）。指定了从第几组就照打。"""
        rep, inp, _, _ = run(self.AX1, start_frame=60)
        self.assertEqual((rep["end"], rep["groups"]), ("missed", []), rep["result"])
        self.assertIn("开始晚了", rep["result"])
        self.assertEqual(inp.records, [])
        rep, _, _, _ = run(self.AX1, start_frame=60, start_group=2)
        self.assertEqual((rep["result"], [g["axis_frame"] for g in rep["groups"]]), ("完成", [120]))

    def test_emergency_stop(self):
        rep, _, _, _ = run("卡栏: 伊内丝\n900 部署 伊内丝 D5 右\n", speed=1.0, stop_after=0.3)
        self.assertTrue(rep["result"].startswith("停止"))

    def test_missing_card_stops_paused(self):
        rep, inp, ck, _ = run("卡栏: 伊内丝\n召唤: 棋子=望:9\n30 部署 棋子 E5\n")
        self.assertTrue(rep["result"].startswith("出错停下"))
        self.assertEqual(ck.events[-1][0], "pause")                  # 游戏留在暂停

    def test_check_finds_problems(self):
        names = Names.default()
        ax = make_axis("卡栏: 伊内丝\n30 部署 望 4,3 上\n40 部署 伊内丝 20,3 右\n50 部署 伊内丝 3,2 右\n")
        errs, warns = check_axis(ax, load_stage(ax.level_id), names)
        self.assertTrue(any("不在“卡栏:”" in e for e in errs))
        self.assertTrue(any("地图外" in e for e in errs))
        self.assertTrue(any("不能放近战位" in w for w in warns))

    def test_written_slot_is_dragged_as_written(self):
        """轴里写了“卡位N”：照写的拖，记账算的不一样只写日志；没写卡位的步照旧找卡。"""
        rep, _, _, logs = run("卡栏: 伊内丝 可露希尔 望\n召唤: 指挥中心=可露希尔:1\n"
                              "40 部署 伊内丝 D5 右 卡位1\n同帧 部署 可露希尔 D4 上\n同帧 部署 指挥中心 G3 卡位2\n")
        self.assertEqual(rep["result"], "完成")
        steps = rep["groups"][0]["steps"]
        self.assertEqual([s["card_slot"] for s in steps], [0, 1, 1])                 # 报告里是右数第几张、从 0 数
        self.assertEqual([s["card_how"] for s in steps], ["轴里写的卡位 1", "记账", "轴里写的卡位 2"])
        self.assertGreater(steps[0]["card_at"][0], steps[1]["card_at"][0])           # 卡位 1 在最右，按下点比右数第 2 张靠右
        self.assertEqual(steps[1]["card_at"], steps[2]["card_at"])
        # 伊内丝按记账在右数第 3 张，轴里写的是卡位 1：照写的，日志说明；指挥中心写的和记账一样，不多话
        self.assertEqual(sum("轴里写的是卡位" in s for s in logs), 1, logs)
        self.assertTrue(any("轴里写的是卡位 1" in s and "记账算的是右数第 3 张" in s for s in logs), logs)

    def test_written_slot_with_screenshot(self):
        """有截图时：卡位在画面外就停（还没按卡）；在画面里就照写的，不看模板认成什么。"""
        from arkautoplay.executor import StepError
        ax = make_axis("卡栏: 伊内丝\n40 部署 伊内丝 D5 右 卡位30\n")
        ck = FakeClock()
        logs = []
        ex = Executor(ax, load_stage(ax.level_id), ck, NullInput(ck), None, Settings(**FAST), Names.default(), logs.append,
                      size=(1920, 1080))
        img = np.zeros((1080, 1920, 3), np.uint8)
        with self.assertRaises(StepError) as cm:
            ex._written_slot(ax.steps[0], img)
        self.assertIn("画面外", str(cm.exception))
        ax.steps[0].slot = 1
        slot, cw, how = ex._written_slot(ax.steps[0], img)
        self.assertEqual((slot, how), (1, "轴里写的卡位 2"))
        self.assertIsNotNone(cw)

    def test_written_slot_thirteen_with_a_fractional_border(self):
        from arkautoplay.executor import StepError
        ax = make_axis("关卡: 7-18\n60 部署 障碍物 B3 卡位13\n")
        ck = FakeClock()
        ex = Executor(ax, load_stage(ax.level_id), ck, NullInput(ck), None, Settings(simple=True))
        img = np.zeros((1080, 1920, 3), np.uint8)
        with mock.patch.object(ex.cards, "width", return_value=147.72):
            self.assertEqual(ex._written_slot(ax.steps[0], img)[0], 12)
            ax.steps[0].slot = 13
            with self.assertRaisesRegex(StepError, "画面外"):
                ex._written_slot(ax.steps[0], img)

    def test_dry_run_uses_a_compressed_bar_for_names_and_written_slots(self):
        # 7-18 全息，凛御银灰上场后多出风雪之眼，仍有 13 张。演练没有截图可量宽度。
        text = ("关卡: 7-18\n卡栏: 甲 乙 凛御银灰 丙 丁 戊 己 庚 辛 壬 癸 子 障碍物\n"
                "召唤: 障碍物=关卡:15\n60 部署 凛御银灰 B3 右\n同帧 部署 障碍物 B4 卡位13\n")
        rep, _, _, _ = run(text, start_frame=60, paused=True)
        self.assertEqual(rep["result"], "完成")
        first, last = rep["groups"][0]["steps"]
        self.assertEqual([s["card_at"][0] for s in (first, last)], [369, 74])
        rep, _, _, _ = run(text.replace("卡位13", "卡位14"), start_frame=60, paused=True)
        self.assertIn("画面外", rep["result"])

    def test_check_hints_when_slot_differs_from_bookkeeping(self):
        ax = make_axis("卡栏: 伊内丝 可露希尔\n40 部署 伊内丝 D5 右 卡位1\n50 部署 可露希尔 D4 上 卡位1\n")
        errs, warns = check_axis(ax, load_stage(ax.level_id), Names.default())
        self.assertEqual(errs, [])
        hints = [w for w in warns if "轴里写的是卡位" in w]
        self.assertEqual(len(hints), 1, warns)                                       # 第一步记账是右数第 2 张；第二步一致，不提示
        self.assertIn("它在右数第 2 张", hints[0])
        self.assertIn("伊内丝 可露希尔", hints[0])


class SimpleMode(unittest.TestCase):
    """简易模式（用户 2026-12-09 要的“完全听话”的内置简化版）：照轴执行，每个部署步写卡位；不认卡、不比对。"""
    AX = "40 部署 伊内丝 D5 右 卡位1\n同帧 部署 可露希尔 D4 上 卡位3\n200 技能 D5\n"      # 没有“卡栏:”“召唤:”

    def test_runs_an_axis_with_no_bar_line_and_never_compares(self):
        rep, inp, _, logs = run(self.AX, simple=True)
        self.assertEqual(rep["result"], "完成", rep["result"])
        steps = rep["groups"][0]["steps"]
        self.assertEqual([s["card_slot"] for s in steps], [0, 2])
        self.assertEqual([s["card_how"] for s in steps], ["轴里写的卡位 1", "轴里写的卡位 3"])
        self.assertTrue(rep["info"].get("simple"))
        self.assertTrue(any(ln.startswith("简易模式：照轴执行") for ln in logs), logs)
        self.assertFalse(any("记账" in ln or "帧（最近" in ln for ln in logs), logs)      # 不比对、不自动调提前量
        self.assertEqual(inp.records.count(("key", "e")), 1)
        s = rep["settings"]
        self.assertEqual((s["auto_lead"], s["menu_check"], s["max_late"]), (False, "off", -1))

    def test_same_axis_is_refused_by_the_normal_check_but_passes_the_simple_one(self):
        ax = make_axis(self.AX)
        stage = load_stage(ax.level_id)
        errs, _ = check_axis(ax, stage, Names.default())
        self.assertTrue(any("卡栏" in e for e in errs), errs)                             # 普通模式：没写卡栏不行
        errs, warns = check_axis(ax, stage, Names.default(), simple=True)
        self.assertEqual(errs, [])
        self.assertFalse([w for w in warns if "记账" in w], warns)

    def test_every_deploy_needs_a_slot(self):
        ax = make_axis("卡栏: 伊内丝 可露希尔\n40 部署 伊内丝 D5 右 卡位2\n60 部署 可露希尔 D4 上\n")
        errs, _ = check_axis(ax, load_stage(ax.level_id), Names.default(), simple=True)
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("简易模式要每个部署步都写卡位", errs[0])
        self.assertIn("可露希尔", errs[0])
        rep, inp, _, _ = run("卡栏: 伊内丝 可露希尔\n40 部署 伊内丝 D5 右 卡位2\n60 部署 可露希尔 D4 上\n", simple=True)
        self.assertIn("简易模式要每个部署步都写卡位", rep["result"])                      # 绕过检查直接跑：到那一步停，不去猜
        self.assertEqual(sum(r[0] == "down" for r in inp.records), 2)                    # 只拖了第一张（按卡、划朝向各按下一次）

    def test_slot_is_not_compared_with_bookkeeping_or_templates(self):
        text = "卡栏: 伊内丝 可露希尔\n40 部署 伊内丝 D5 右 卡位1\n"                      # 记账算的是右数第 2 张
        _, _, _, logs = run(text)
        self.assertTrue(any("轴里写的是卡位 1" in s for s in logs), logs)                 # 普通模式：照写的拖，但会说一句
        _, _, _, logs = run(text, simple=True)
        self.assertFalse(any("轴里写的是卡位" in s for s in logs), logs)                  # 简易模式：一句都不说
        ax = make_axis(text)
        ck = FakeClock()
        ex = Executor(ax, load_stage(ax.level_id), ck, NullInput(ck), None, Settings(**FAST, simple=True), Names.default(),
                      lambda *_: None, size=(1920, 1080))
        img = np.zeros((1080, 1920, 3), np.uint8)
        from unittest import mock
        with mock.patch.object(ex.cards, "best_at", side_effect=AssertionError("简易模式不该拿模板比")):
            slot, cw, how = ex._written_slot(ax.steps[0], img)
        self.assertEqual((slot, how), (0, "轴里写的卡位 1"))
        self.assertIsNotNone(cw)


class StepGap(unittest.TestCase):
    """步进间隔：25 毫秒，比一个逻辑帧（33.33）短，一步最多走 1 帧，宁可空一步也不超（第二次全量审计按真机日志
    重算：间隔越短越不超；以前“空一步就加长”正是越调越超的原因）。空一步不加长；只往短调（连着两次一步两帧）。"""

    def stepper(self, frames, states=None, **kw):
        """_step_to 用假的“按一下”和假的读数跑：frames = 每走一步以后时钟读到的帧；states = 每次确认到的状态。"""
        from unittest import mock
        ax = make_axis("卡栏: 伊内丝\n900 部署 伊内丝 D5 右\n")
        ck = FakeClock()
        inp = NullInput(ck)
        ex = Executor(ax, load_stage(ax.level_id), ck, inp, None, Settings(**kw), Names.default(), lambda *_: None,
                      size=(1920, 1080))
        it, st = iter(frames), iter(states or ["paused"] * len(frames))
        gaps = []

        def settle(_t, **_k):
            gaps.append(round(ex.gap, 2))                      # 这一步用的间隔
            return next(it), next(st)
        with mock.patch.object(ex, "_gate", lambda what, paused_at=None: ck.latest()), \
                mock.patch.object(ex, "_tap_step", lambda: None), mock.patch.object(ex, "_settle", settle), \
                mock.patch.object(inp, "key", lambda *a, **k: None):
            end = ex._step_to(frames[-1], 100)
        return ex, end, gaps

    def test_an_empty_step_does_not_lengthen_the_gap(self):
        # 100 →(空) 100 → 101 →(空) 101 →(空) 101 → 102 →(两帧) 104
        ex, end, gaps = self.stepper([100, 101, 101, 101, 102, 104])
        self.assertEqual(end, 104)
        self.assertEqual(set(gaps), {25.0})
        self.assertEqual(ex.gap, 25.0)

    def test_four_empty_steps_in_a_row_lengthen_it_and_it_comes_back(self):
        # 连着空 5 步（游戏卡了）：第 4、5 步各加 3；之后走了就回来，走两帧一下回到 25
        ex, _, gaps = self.stepper([100, 100, 100, 100, 100, 101, 102, 104])
        self.assertEqual(gaps, [25.0, 25.0, 25.0, 25.0, 28.0, 31.0, 28.0, 25.0])
        self.assertEqual(ex.gap, 25.0)
        ex, _, gaps = self.stepper([100, 100, 100, 100, 100, 102, 103])
        self.assertEqual(gaps[-1], 25.0)                                               # 31 时走了两帧：下一步直接 25

    def test_a_missed_pause_tap_leaves_the_gap_alone(self):
        """步进后游戏在跑 = 暂停那一下游戏没认到，补按一次。间隔不动——以前一律加 8 毫秒，对两个键的按法没用，还更容易一步两帧。"""
        ex, end, gaps = self.stepper([101, 104, 105], states=["running", "paused", "paused"])
        self.assertEqual(end, 105)
        self.assertEqual(gaps, [25.0, 25.0, 25.0])
        self.assertEqual((ex.gap, ex.hold), (25.0, 30.0))

    def test_same_key_mode_still_lengthens_the_gap_too(self):
        """同一个键按两下：两下还可能挨得太近被并成一下，间隔照旧加 8，之后每正常走一步收回 3（审计 C14）。"""
        ex, end, gaps = self.stepper([101, 104, 105], states=["running", "paused", "paused"], step_mode="same_key")
        self.assertEqual(gaps, [25.0, 25.0, 33.0])
        self.assertEqual(ex.gap, 30.0)
        self.assertEqual(ex.hold, 15.5 + 9.0)

    def test_the_short_hold_is_a_frame_and_a_half_plus_two(self):
        """改短时按多久跟着渲染帧走（min_gap_ms 是一个渲染帧）：比一帧短游戏可能看不到，所以一个半帧再加 2 毫秒；
        最多 30 毫秒；key_hold_ms 是下限。"""
        def hold(**kw):
            return self.stepper([101], **kw)[0]._hold_short
        self.assertEqual(hold(), 15.5)                                                 # 120 / 144 帧：一帧按 9 毫秒算
        self.assertEqual(hold(min_gap_ms=17.0), 27.5)                                  # 60 帧，或读不到帧率
        self.assertEqual(hold(min_gap_ms=34.0), 30.0)                                  # 30 帧：封顶
        self.assertEqual(hold(key_hold_ms=20), 20.0)

    def test_two_double_steps_in_a_row_shorten_the_gap(self):
        """真机 2026-12-12（第三台机器，144 帧垂直同步）：平时的间隔下一步走两帧（57 次里 47 次），一半的组超 1 帧。
        连着两次才收短 8 毫秒；只有一次不动（可能只是卡了一下）。"""
        ex, end, gaps = self.stepper([102, 104, 105, 107, 108])                         # +2、+2 → 收短；+1；+2（只一次）；+1
        self.assertEqual(end, 108)
        self.assertEqual(gaps, [25.0, 25.0, 17.0, 17.0, 17.0])
        self.assertEqual(ex.gap, 17.0)

    def test_an_empty_step_between_two_doubles_breaks_the_run(self):
        """Dot 2026-12-11 B2：+2、空、+2 不算连着两次。间隔真偏长时一步只会走 1 或 2 帧、不会空；空步和两帧混着出是卡顿。"""
        ex, _, gaps = self.stepper([102, 102, 104, 105])
        self.assertEqual(gaps, [25.0, 25.0, 25.0, 25.0])
        self.assertEqual(ex.gap, 25.0)

    def test_shortening_stops_at_the_floor(self):
        ex, _, gaps = self.stepper([102, 104, 106, 108, 110, 112])                      # 一直一步两帧：25 → 17 → 9，到下限不再减
        self.assertEqual(gaps, [25.0, 25.0, 17.0, 17.0, 9.0, 9.0])
        self.assertEqual(ex.gap, 9.0)

    def test_after_shortening_a_lengthened_gap_comes_back_to_the_short_one(self):
        # 收短到 17 以后连着空 5 步（第 4、5 步各加 3），再走起来：回到 17，不回 25
        ex, _, gaps = self.stepper([102, 104, 104, 104, 104, 104, 104, 105, 106])
        self.assertEqual(gaps, [25.0, 25.0, 17.0, 17.0, 17.0, 17.0, 20.0, 23.0, 20.0])
        self.assertEqual(ex.gap, 17.0)

    def test_a_gap_already_below_the_floor_is_left_alone(self):
        ex, _, gaps = self.stepper([102, 104], step_gap_ms=0)                           # 测试用的极短间隔：不往上拉
        self.assertEqual(set(gaps), {9.0})
        self.assertEqual(ex.gap, 9.0)


class PauseKeyHold(unittest.TestCase):
    """步进时暂停键按多久：默认 30 毫秒，不看读到的帧率（日服国际服设 120、实际没画到，真机 2026-12-18 三局都漏在这里）。
    按久了一步走两帧的电脑改短并记住；按短了漏过的再也不改短。"""
    def setUp(self):
        from arkautoplay import cli
        self.cli = cli
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.file = Path(d.name) / "lead.json"
        p = mock.patch.object(cli, "work_dir", lambda *_a: Path(d.name))
        p.start()
        self.addCleanup(p.stop)
        self.ax = make_axis("卡栏: 伊内丝\n282 部署 伊内丝 D5 右\n")
        self.logs = []

    def new(self, **kw):
        """和 build_run 一样开一局：读上次记下的。"""
        ex = Executor(self.ax, None, FakeClock(), NullInput(), settings=Settings(**kw), log=self.logs.append, size=(1920, 1080))
        ex.use_lags(self.cli.load_lags())
        ex.use_hold(self.cli.load_hold())
        return ex

    def steps(self, ex, target, *replies):
        """从第 280 帧步进到 target：每次确认读到什么照 replies 来。返回每一步暂停键按了多久，跑完存下学到的。"""
        it = iter(replies)
        ex._gate = lambda *_a, **_k: Reading(280, True, True, "orange_seal", time.perf_counter())
        ex._settle = lambda *_a, **_k: next(it)
        with mock.patch("arkautoplay.executor.precise_sleep") as wait:
            ex._step_to(target, 280)
        self.cli.save_learned(ex)
        return [a.args[0] for a in wait.call_args_list][1::2]

    def test_long_by_default_whatever_frame_rate_was_read(self):
        for gap in (9.0, 17.0):
            ex = self.new(min_gap_ms=gap)
            self.assertEqual(self.steps(ex, 282, (281, "paused"), (281, "paused"), (282, "paused")), [30, 30, 30])
        self.assertFalse(self.file.exists())                   # 正常步进什么都不记

    def test_short_and_remembered_where_a_long_press_means_two_frames(self):
        ex = self.new()
        held = self.steps(ex, 286, (282, "paused"), (284, "paused"), (285, "paused"), (286, "paused"))
        self.assertEqual(held, [30, 30, 15.5, 15.5])           # 连着两次一步两帧就改短
        self.assertEqual(ex._base_gap, 17)                     # 间隔照旧也收短
        for _ in range(3):
            ex = self.new()
            self.assertEqual(self.steps(ex, 281, (281, "paused")), [15.5])
            self.assertEqual(ex.info["hold_kind"], "short")

    def test_once_short_was_missed_it_stays_long(self):
        self.file.write_text('{"lags": [2, 2], "hold": "short"}', encoding="utf-8")
        ex = self.new()
        self.assertEqual(self.steps(ex, 282, (280, "paused"), (287, "running"), (288, "paused")), [15.5, 15.5])
        self.assertEqual((ex.last_advs, ex.last_rescue["running_at"], ex.last_rescue["hold_ms"]), ([0, 8], 287, 15.5))
        ex = self.new()
        self.assertEqual(self.steps(ex, 284, (282, "paused"), (284, "paused")), [30, 30])   # 又连着两次一步两帧：不再改短
        self.assertEqual((self.new().hold, self.cli.load_hold(), self.cli.load_lags()), (30, "long", [2, 2]))

    def test_a_miss_while_already_long_teaches_nothing(self):
        ex = self.new()                                        # 卡一下谁都可能漏；不能因此认定这台电脑是哪一种
        self.steps(ex, 282, (287, "running"), (288, "paused"))
        self.assertEqual((ex.hold, ex.hold_new, self.file.exists()), (30, None, False))
        self.assertTrue(any("没认到" in (getattr(x, "brief", None) or "") for x in self.logs))

    def test_same_key_stepping_keeps_the_short_press(self):
        self.file.write_text('{"hold": "long"}', encoding="utf-8")
        ex = self.new(step_mode="same_key")                    # 第一下按住的时间算进游戏跑的时间里
        self.assertEqual((ex.hold, ex.hold_kind), (15.5, None))
        with mock.patch("arkautoplay.executor.precise_sleep"):
            it = iter(((282, "paused"), (284, "paused")))
            ex._gate = lambda *_a, **_k: Reading(280, True, True, "orange_seal", time.perf_counter())
            ex._settle = lambda *_a, **_k: next(it)
            ex._step_to(284, 280)
        self.assertIsNone(ex.hold_new)

    def test_junk_and_the_old_format_are_ignored(self):
        for junk in ("[]", '{"hold": 24.5}', '{"hold": {"ms": 24.5, "for": ["繁中服", 120, false, "space", "two_keys"]}}', '{"hold": "medium"}', '{"hold": ["long"]}'):
            with self.subTest(junk=junk):
                self.file.write_text(junk, encoding="utf-8")
                self.assertEqual((self.new().hold, self.cli.load_hold()), (30, None))


class NearGroups(unittest.TestCase):
    """“下一组很近就不取消暂停、直接步进过去”的界限单独管（near_frames，默认 8：真机上按继续到确认在跑要走掉
    2–4 帧，离 7、8 帧时取消暂停再暂停来不及）。"""

    def test_next_group_within_eight_frames_is_stepped_to(self):
        rep, _, ck, _ = run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n48 技能 D5\n", lead=2)
        self.assertEqual(rep["result"], "完成", rep["result"])
        g = rep["groups"]
        self.assertNotIn("paused_at", g[1])                                            # 没有取消暂停再暂停
        self.assertEqual(g[1]["at"] - g[0]["at"], g[1]["steps_taken"])

    def test_farther_group_resumes_and_pauses_again(self):
        rep, _, _, _ = run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n80 技能 D5\n", lead=2, max_late=-1)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertIn("paused_at", rep["groups"][1])


class PlayerPause(unittest.TestCase):
    """轴里的“暂停”（用户 2026-12-16）：到点停在那一帧，程序不按继续，等玩家自己继续了才接着打。"""

    def player(self, ck, at, hold_s, seen):
        """假玩家：看到游戏停在第 at 帧以后，确认它一直停着 hold_s 秒（程序没自己继续），再自己按继续。"""
        t_end = time.time() + 20
        while time.time() < t_end:
            r = ck.latest()
            if r.paused and r.frame == at:
                break
            time.sleep(0.003)
        t0 = time.time()
        while time.time() - t0 < hold_s:
            r = ck.latest()
            if not (r.paused and r.frame == at):
                seen.append(r)
                return
            time.sleep(0.01)
        ck.toggle_pause()

    def test_waits_for_the_player_then_goes_on(self):
        ck, seen = FakeClock(speed=6.0), []
        threading.Thread(target=self.player, args=(ck, 60, 0.6, seen), daemon=True).start()
        rep, _, _, logs = run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n60 暂停  # 看一眼血量\n120 技能 D5\n", clock=ck)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertEqual(seen, [], "玩家继续之前游戏就不在第 60 帧停着了")
        self.assertEqual([g["at"] for g in rep["groups"]], [40, 60, 120])
        g = rep["groups"][1]
        self.assertEqual(g["steps"][0]["result"], "停在这一帧，等玩家继续")
        self.assertGreaterEqual(g["player_pause"]["waited_s"], 0.5)
        i = logs.index("  [3] 60 - 暂停")
        self.assertEqual(logs[i + 1], "    备注：看一眼血量")
        self.assertIn("已暂停在第 60 帧", logs[i + 2])

    def test_dry_run_plays_the_player(self):
        """离线演练没有玩家：停一会儿以后装作玩家继续，接着打完。"""
        rep, _, _, logs = run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n60 暂停\n120 技能 D5\n")
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertGreaterEqual(rep["groups"][1]["player_pause"]["waited_s"], 1.4)
        self.assertEqual(sum("装作玩家" in s for s in logs), 1)

    def test_status_says_when_the_pause_is_the_players(self):
        """面板顶上的〔主动暂停〕靠状态里的 player_pause：轴里的暂停、玩家半路自己暂停都是 True；
        程序自己暂停着步进、做事的时候不是。"""
        ax = make_axis("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n60 暂停\n200 技能 D5\n")
        ck, seen = FakeClock(speed=6.0), []

        def player_pauses_midway():                   # 玩家继续以后跑到第 100 帧，自己暂停 1 秒再继续
            t_end = time.time() + 30
            while time.time() < t_end:
                r = ck.latest()
                if not r.paused and r.frame >= 100:
                    ck.toggle_pause()
                    time.sleep(1.0)
                    ck.toggle_pause()
                    return
                time.sleep(0.002)
        threading.Thread(target=player_pauses_midway, daemon=True).start()
        ex = Executor(ax, load_stage(ax.level_id), ck, NullInput(ck), None, Settings(**FAST), Names.default(), lambda _s: None,
                      lambda d: seen.append(d), stop_event=threading.Event(), size=(1920, 1080))
        rep = ex.run()
        self.assertEqual(rep["result"], "完成", rep["result"])
        mine = [d for d in seen if d.get("player_pause")]
        self.assertTrue(any(d["state"] == "暂停中" for d in mine))                      # 轴里的暂停
        self.assertTrue(any(d["state"] == "等待" and 100 <= d["frame"] < 200 for d in mine))  # 玩家半路自己暂停
        self.assertFalse(any(d["state"] == "执行" for d in mine))                       # 程序自己停着做事的时候不标

    def test_how_long_the_player_paused_goes_to_the_file_only(self):
        """玩家自己暂停着、程序在等：每 10 秒那句“时钟停在第 N 帧已经 X 秒”只写日志文件（Detail），视窗不刷；
        时钟没说暂停、帧却不动（读数卡住）的那句照旧给人看。"""
        from arkautoplay import executor as E
        from arkautoplay.logtext import Detail
        for paused, hidden in ((True, True), (False, False)):
            ax = make_axis("卡栏: 伊内丝\n400 部署 伊内丝 D5 右\n")
            logs, now = [], [0.0]
            ex = Executor(ax, load_stage(ax.level_id), FakeClock(), None, None, Settings(**FAST), Names.default(), logs.append,
                          stop_event=threading.Event(), size=(1920, 1080))
            reads = iter([Reading(50, paused, True, "orange_seal", 0.0)] * 40 + [Reading(400, False, True, "orange_seal", 0.0)])
            ex._read = lambda: next(reads)
            fake_time = SimpleNamespace(perf_counter=lambda: now.__setitem__(0, now[0] + 1.0) or now[0], sleep=lambda _s: None)
            with mock.patch.object(E, "time", fake_time):
                self.assertEqual(ex._wait_until(400), 400)
            said = [s for s in logs if "时钟停在第 50 帧" in s]
            self.assertGreaterEqual(len(said), 2)
            self.assertTrue(all(isinstance(s, Detail) == hidden for s in said), (paused, said))

    def test_traditional_spelling_and_last_group_does_not_wait(self):
        rep, _, ck, _ = run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n60 暫停\n")
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertNotIn("player_pause", rep["groups"][1])
        self.assertTrue(ck.latest().paused)                                            # 最后一组：游戏留在暂停

    def test_stop_key_works_while_waiting(self):
        ax = make_axis("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n60 暂停\n120 技能 D5\n")
        ck, stop = FakeClock(speed=6.0), threading.Event()
        ex = Executor(ax, load_stage(ax.level_id), ck, NullInput(ck), None, Settings(**FAST), Names.default(), lambda _s: None,
                      stop_event=stop, size=(1920, 1080))

        def press_stop_while_waiting():
            t_end = time.time() + 20
            while ex.state != "暂停中" and time.time() < t_end:
                time.sleep(0.005)
            time.sleep(0.3)
            stop.set()
        threading.Thread(target=press_stop_while_waiting, daemon=True).start()
        rep = ex.run()
        self.assertIn("急停", rep["result"])
        self.assertEqual(len(rep["groups"]), 2)
        self.assertEqual(ck.latest().frame, 60)                                        # 等的时候没发输入：游戏还停在那一帧


class LastPause(unittest.TestCase):
    """打轴途中停下（急停也算）：截图和时钟都说在跑才按一次暂停；越过急停和甩角，不越过前台。"""

    def stop_while_waiting(self, button="running", *, code="", blocked=None, paused=False,
                           interrupted=False, stop_on_shot=False, recovered=False, no_image=False, jumped=False, pressed_p=False):
        from arkautoplay.inputs import Abort
        ax = make_axis("卡栏: 伊内丝\n300 部署 伊内丝 D5 右\n")
        clock = FakeClock(start_frame=20)
        inp = NullInput(clock)
        # 和 PcInput.blocked 一样：force 越过急停和甩角，不越过前台
        inp.blocked = lambda force=False: blocked if blocked == "失焦" or not force else None
        img = np.zeros((1080, 1920, 3), np.uint8)

        def shot():
            inp.records.append(("shot",))
            if stop_on_shot:
                ex.stop_event.set()
            return None if no_image else img

        ex = Executor(ax, load_stage(ax.level_id), clock, inp, shot, Settings(**FAST), Names.default(),
                      lambda *_: None, size=(1920, 1080))
        ex._wait_battle = lambda: 20
        ex._choose_start = lambda _: 0

        def fail(_target):
            if paused:
                clock.toggle_pause()
            if recovered:
                with mock.patch.object(ex, "_settle", return_value=(20, "running")):
                    ex._pause_if_running()
                clock.toggle_pause()  # 模拟补键没有生效
            if interrupted:
                raise KeyboardInterrupt
            if pressed_p:
                ex.stop_event.set()
            if jumped:                                        # 时钟帧跳了：_read 会一直报同一个错
                ex._read = mock.Mock(side_effect=Abort("时钟帧跳了"))
                ex._read()
            raise Abort("停止", code)

        ex._wait_until = fail
        with mock.patch.object(V, "pause_state", return_value=(button, 600.0)):
            if interrupted:
                with self.assertRaises(KeyboardInterrupt):
                    ex.run()
            else:
                ex.run()
        return inp.records, ex.info

    def test_running_at_the_stop_gets_one_press_and_no_check(self):
        rec, info = self.stop_while_waiting()
        self.assertEqual(rec, [("shot",), ("key", "space")])
        self.assertTrue(info["stop_pause_pressed"])

    def test_manual_stop_and_crash_also_leave_the_game_paused(self):
        press = [("shot",), ("key", "space")]
        self.assertEqual(self.stop_while_waiting(code="user", blocked="急停", pressed_p=True)[0], press)
        self.assertEqual(self.stop_while_waiting(code="user", blocked="鼠标甩到了屏幕左上角")[0], press)
        self.assertEqual(self.stop_while_waiting(stop_on_shot=True)[0], press)
        self.assertEqual(self.stop_while_waiting(interrupted=True)[0], press)

    def test_a_clock_jump_still_gets_the_press(self):
        rec, info = self.stop_while_waiting(jumped=True)
        self.assertEqual(rec, [("shot",), ("key", "space")])
        self.assertTrue(info["stop_pause_pressed"])

    def test_no_press_without_a_battle_or_the_window(self):
        for code in ("focus", "input", "missed", "battle_over"):
            with self.subTest(code=code):
                self.assertEqual(self.stop_while_waiting(code=code)[0], [("shot",)])

    def test_one_hint_alone_is_not_enough(self):
        for reason in [dict(paused=True), dict(blocked="失焦"), dict(blocked="失焦", code="user"),
                       dict(paused=True, code="user", pressed_p=True),       # 人按完急停自己又按了暂停
                       dict(button="unknown"), dict(button="paused"), dict(no_image=True)]:
            with self.subTest(**reason):
                self.assertEqual(self.stop_while_waiting(**reason)[0], [("shot",)])

    def test_never_press_twice_during_error_recovery(self):
        rec, _ = self.stop_while_waiting(recovered=True)
        self.assertEqual(rec, [("key", "space"), ("shot",)])


class DimClock(FakeClock):
    """拿着卡 / 单位的子弹时间：游戏在跑，时钟却说“暂停”（印章条变暗），帧走得慢。dim 由 TakeInput 开关。"""
    dim = False

    def latest(self):
        r = super().latest()
        if self.dim and not self._paused:
            return Reading(r.frame, True, r.in_battle, r.source, r.t, r.note)
        return r


class TakeInput(NullInput):
    """点一下卡（原地 down+up）、点住单位（触摸点格子）就进子弹时间。出来（用户 2026-12-17 实测）：拿着卡要在原处再点
    一下那张卡，点空白处没用；点住单位的点空白处（click）或按技能 / 撤退键。拖卡部署（down 和 up 不在一处）不算。"""
    _held = None                                              # "card" / "unit" / None
    _card = None
    shifted = False                                           # 拿着期间卡栏变了：拿卡的位置换成了别的卡（点一下变成拿着它）
    stuck = False                                             # 怎么点都放不下

    def _slow(self, on):
        self.fake.dim = on
        self.fake.speed = 1.5 if on else 6.0                 # 子弹时间走得慢

    def _release(self, x, y):
        self._held = self._card = None
        self._slow(False)
        self.records.append(("released_at", round(x), round(y)))

    def down(self, x, y, force=False):
        super().down(x, y, force)
        self._at = (round(x), round(y))

    def up(self, x, y):
        super().up(x, y)
        at = (round(x), round(y))
        if getattr(self, "_at", None) == at and not getattr(self, "_clicking", False):
            if self._held == "card" and self._card == at:
                if self.stuck:
                    return
                if self.shifted:                              # 这个位置现在是别的卡：换成拿着它，还在侧视
                    self.shifted = False
                    return
                self._release(x, y)
            else:
                self._held, self._card = "card", at
                self._slow(True)

    def touch_tap(self, x, y, toggles_pause=False, force=False):
        super().touch_tap(x, y, toggles_pause, force)
        if not toggles_pause:
            self._held = "unit"
            self._slow(True)

    def key(self, name, hold_ms=30, force=False):
        super().key(name, hold_ms, force)
        if name in ("e", "q"):
            self._held = self._card = None
            self._slow(False)

    def click(self, x, y, hold_ms=40):
        held, self._at = self._held, None
        self._clicking = True                                # NullInput.click 走 down / up：别当成点卡
        try:
            super().click(x, y, hold_ms)
        finally:
            self._clicking = False
        self._held = held
        if held == "unit":
            self._release(x, y)


class Take(unittest.TestCase):
    """拿取（用户 2026-12-16）：到点拿起卡 / 点住单位，继续进子弹时间；到下一组先暂停、放下（卡再点一下卡，单位点空白处），再做下一组。"""

    def go(self, text, shifted=False, stuck=False, **kw):
        ck = DimClock(speed=6.0)

        class Inp(TakeInput):
            pass
        Inp.shifted, Inp.stuck = shifted, stuck
        with mock.patch.object(Executor, "_side_view", lambda ex: bool(ex.clock.dim)):   # 倍速键不显示 = 侧视
            return run(text, clock=ck, inp_cls=Inp, **kw)

    def release_point(self, ex_settings=None):
        from arkautoplay.executor import take_release_point
        from arkautoplay.hud import Hud
        x, y = take_release_point(Hud(1920, 1080, Settings(**FAST).ui_percent))
        return ("released_at", round(x), round(y))

    def test_card_is_taken_held_in_bullet_time_and_released_before_the_next_step(self):
        rep, inp, ck, logs = self.go("卡栏: 伊内丝 可露希尔\n40 拿取 伊内丝\n160 部署 伊内丝 D5 右\n")
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertEqual([g["at"] for g in rep["groups"]], [40, 160])
        take = rep["groups"][0]["steps"][0]
        self.assertEqual((take["take"], take["card_slot"]), ("card", 1))               # 伊内丝在右数第 2 张
        rec = inp.records
        i = rec.index(("released_at", *take["card_at"]))                               # 再点一下同一张卡放下（用户 2026-12-17）
        self.assertGreater(i, rec.index(("down", *take["card_at"])))                    # 先拿卡
        self.assertLess(i, max(k for k, r in enumerate(rec) if r[0] == "down"))        # 放下以后才拖卡部署
        self.assertTrue(any("[2] 40 - 拿取 伊内丝" in s for s in logs))
        self.assertFalse(ck.dim)
        g = rep["groups"][1]                                                            # 拿着在侧视里步进到帧，到了才放下
        self.assertTrue(g.get("stepped_while_holding"))
        self.assertGreater(g["steps_taken"], 0)
        steps_at = [k for k, r in enumerate(rec) if r[0] == "key_down" and k > rec.index(("down", *take["card_at"]))]
        self.assertTrue(steps_at and max(steps_at) < i, (steps_at[-3:], i))           # 步进的键都在放下之前
        enter = [k for k, t in enumerate(logs) if "进入子弹时间" in t]                   # 只有拿取才进子弹时间，下一步做完才说解除
        leave = [k for k, t in enumerate(logs) if "解除子弹时间" in t]
        deploy = [k for k, t in enumerate(logs) if "160 - 部署 伊内丝" in t]
        self.assertEqual((len(enter), len(leave)), (1, 1), logs)
        self.assertTrue(deploy and enter[0] < deploy[0] < leave[0], logs)

    def test_card_bar_changed_while_holding_taps_twice(self):
        rep, inp, ck, _ = self.go("卡栏: 伊内丝 可露希尔\n40 拿取 伊内丝\n160 部署 伊内丝 D5 右\n", shifted=True)
        self.assertEqual(rep["result"], "完成", rep["result"])
        at = tuple(rep["groups"][0]["steps"][0]["card_at"])
        self.assertEqual(inp.records.count(("up", *at)), 3)                             # 拿一下、点一下换卡、再点一下放下
        self.assertIn(("released_at", *at), inp.records)
        self.assertFalse(ck.dim)

    def test_still_held_after_release_stops_paused(self):
        rep, inp, ck, _ = self.go("卡栏: 伊内丝 可露希尔\n40 拿取 伊内丝\n160 部署 伊内丝 D5 右\n", stuck=True)
        self.assertIn("没放下", rep["result"])
        self.assertTrue(rep["result"].startswith("出错停下"), rep["result"])
        at = tuple(rep["groups"][0]["steps"][0]["card_at"])
        self.assertEqual(inp.records.count(("up", *at)), 3)                             # 点两下就不再点
        self.assertNotIn("steps", [k for k, v in rep["groups"][1].items() if v])         # 下一组没做
        self.assertTrue(ck._paused)

    def test_take_not_seen_is_only_a_warning(self):
        with mock.patch.object(Executor, "_side_view", lambda ex: False):
            rep, inp, ck, logs = run("卡栏: 伊内丝\n40 拿取 伊内丝\n160 部署 伊内丝 D5 右\n", clock=DimClock(speed=6.0), inp_cls=TakeInput)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertTrue(any("可能没拿起来" in t for t in logs), logs)

    def test_speed_button_tells_side_view(self):
        from arkautoplay import vision as V
        from arkautoplay.hud import Hud
        for ui in (90, 100):
            hud = Hud(1920, 1080, ui)
            img = np.zeros((1080, 1920, 3), np.uint8)
            self.assertEqual(V.speed_shown(img, hud), (False, 0))                      # 侧视：倍速键不显示
            cx, cy = (round(v) for v in hud.speed_button)
            img[cy - 15:cy + 15, cx - 25:cx + 25] = 255                                 # 1X 图标（真机截图约 770 亮像素）
            self.assertTrue(V.speed_shown(img, hud)[0])

    def test_last_step_take_stays_held_and_paused(self):
        rep, inp, ck, _ = self.go("卡栏: 伊内丝\n40 拿取 卡位1\n")
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertTrue(ck.latest().paused and ck._paused)
        self.assertTrue(ck.dim)                                                         # 还拿着
        self.assertFalse([r for r in inp.records if r[0] == "released_at"])
        self.assertFalse(any("解除子弹时间" in t for t in _), _)

    def test_next_step_near_releases_without_resuming(self):
        rep, inp, ck, _ = self.go("卡栏: 伊内丝\n40 拿取 伊内丝\n44 部署 伊内丝 D5 右\n", lead=2)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertIn(("released_at", *rep["groups"][0]["steps"][0]["card_at"]), inp.records)
        self.assertEqual(rep["groups"][1]["at"], 44)
        self.assertNotIn("paused_at", rep["groups"][1])                                 # 没继续再暂停

    def test_take_then_pause_waits_for_the_player_after_releasing(self):
        rep, inp, ck, logs = self.go("卡栏: 伊内丝\n40 拿取 伊内丝\n160 暂停\n220 部署 伊内丝 D5 右\n")
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertIn(("released_at", *rep["groups"][0]["steps"][0]["card_at"]), inp.records)
        self.assertIn("player_pause", rep["groups"][1])
        self.assertEqual([g["at"] for g in rep["groups"]], [40, 160, 220])

    def test_unit_on_a_tile(self):
        rep, inp, _, _ = self.go("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n100 拿取 D5\n200 撤退 D5\n")
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertEqual(rep["groups"][1]["steps"][0]["take"], "tile")
        self.assertIn(self.release_point(), inp.records)                               # 场上单位：点空白处
        self.assertEqual(inp.records.count(("key", "q")), 1)

    def test_check_wants_take_last_in_its_frame(self):
        ax = make_axis("卡栏: 伊内丝\n40 拿取 伊内丝\n同帧 部署 伊内丝 D5 右\n")
        errs, _ = check_axis(ax, load_stage(ax.level_id), Names.default())
        self.assertTrue(any("拿取要是这一帧的最后一步" in e for e in errs), errs)
        ax = make_axis("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n同帧 拿取 D5\n")
        self.assertEqual(check_axis(ax, load_stage(ax.level_id), Names.default())[0], [])


class DroppedKeys(NullInput):
    def __init__(self, ck):
        super().__init__(ck, drop_keys=True)


class MergedTapOnce(NullInput):
    """第一次步进里“再暂停”那一下被游戏吞掉（两下落进同一渲染帧）。"""

    def __init__(self, ck):
        super().__init__(ck)
        self.taps = 0

    def key_down(self, name, tap=False, force=False):
        if tap:
            self.taps += 1
            if self.taps == 2:
                self.held.add(name)
                self.records.append(("key_down", name + "-dropped"))
                return
        super().key_down(name, tap)


class StaysRunning(MergedTapOnce):
    """步进里“再暂停”那一下没认到，补按的那一下也没认到；再按一下才停。"""
    keys = 0

    def key(self, name, hold_ms=30, force=False):
        self.keys += 1
        if self.keys != 2:
            super().key(name, hold_ms, force)


class TouchFailsMidway(NullInput):
    """第一下触摸（取消暂停）生效了，第二下系统报错：游戏这时在跑。"""

    def touch_tap(self, x, y, toggles_pause=False, force=False):
        if any(r[0] == "touch" for r in self.records):
            raise OSError("InjectTouchInput 失败（测试）")
        super().touch_tap(x, y, toggles_pause)


class JumpClock(FakeClock):
    """跑到第 60 帧以后读数往回跳 1200 帧之外（时钟重新锁定错了圈）。"""

    def latest(self):
        r = super().latest()
        if r.frame is not None and r.frame >= 60:
            r.frame -= 50
        return r


class StepBackClock(FakeClock):
    """第 40～59 帧读数多 4 帧，第 60 帧起改正回来：读数往回退 4 帧一次（费用尺改正读数）。"""

    def latest(self):
        r = super().latest()
        if r.frame is not None and 40 <= r.frame < 60:
            r.frame += 4
        return r


class LatePauseClock(FakeClock):
    """普通按空格暂停时，游戏多走 10 帧才停（模拟暂停落晚）。"""

    def toggle_pause(self, tap=False):
        if not self._paused and not tap:
            with self._lock:
                self._advance()
                self._frame += 10
        super().toggle_pause(tap)


class AutoLead(unittest.TestCase):
    """提前量按实测的暂停延迟自动调（2026-12-08 队友：提前 20 帧就开始一帧一帧步进，画面一直闪）。"""
    AX = "卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n200 技能 D5\n300 撤退 D5\n"

    def test_default_is_small_and_auto(self):
        s = Settings()
        self.assertEqual((s.lead, s.lead_min, s.lead_margin), (3, 3, 1))   # 真机 152 次暂停：提前 2 帧有 2 次一停就超，3 帧 0 次
        self.assertTrue(s.auto_lead)
        self.assertEqual(s.step_gap_ms, 25.0)                              # 步进间隔比一个逻辑帧（33.33）短：宁可空一步，不超
        self.assertEqual(s.near_frames, 8)

    def ex(self, **kw):
        ax = make_axis(self.AX)
        logs = []
        ck = FakeClock()
        return Executor(ax, load_stage(ax.level_id), ck, NullInput(ck), None, Settings(**kw), Names.default(), logs.append,
                        size=(1920, 1080)), logs

    def test_timer_shift_is_taken_off_only_when_telling_the_opening(self):
        """时差调整（费用尺的计时平移，用户 2026-12-22）：执行照平移后的帧；认开局（第 0～3 帧）、认重开（退到头一秒）先扣掉。"""
        from arkautoplay.clock import Reading
        from arkautoplay.inputs import Abort
        ex, _ = self.ex()
        ex._note_seal(Reading(52, True, True, "orange_seal", 0.0, shift=50))
        self.assertEqual(ex._seal_first, 2)
        ex._wait_opening()                                                 # 平移后是第 52 帧，扣掉是第 2 帧：是开局
        ex._seal_first = 52
        with self.assertRaises(Abort):
            ex._wait_opening()

    def test_starts_from_what_this_computer_needed_last_time(self):
        ex, logs = self.ex()
        ex.use_lags([2, 3, 3, 4, 2])
        self.assertEqual(ex.lead, 5)                                       # 最近 5 次里最大的 4，加 1
        self.assertTrue(any("从 5 帧开始" in s for s in logs), logs)
        ex._note_lag(2)                                                    # 接着同一串往下数：4 还在最近 5 次里
        self.assertEqual((ex.lead, ex._lags, ex.lags_new), (5, [3, 3, 4, 2, 2], 1))
        ex, _ = self.ex(lead=6)
        ex.use_lags([1, 1])
        self.assertEqual(ex.lead, 6)                                       # 自己填的更大，听自己填的
        ex, _ = self.ex()
        ex.use_lags([1, 25, 1])
        self.assertEqual(ex.lead, 8)                                       # 偶尔卡了一下：开头不超过 near_frames
        for bad in (None, [], ["x", -3]):
            ex, _ = self.ex()
            ex.use_lags(bad)
            self.assertEqual((ex.lead, ex._lags), (3, []))
        ex, _ = self.ex(auto_lead=False)                                   # 关了自动调（简易模式也是）：只用填的数
        ex.use_lags([4, 4])
        self.assertEqual((ex.lead, ex._lags), (3, []))

    def test_one_hiccup_is_not_carried_into_the_next_run(self):
        # 上一局最后一次暂停卡了 30 帧：下一局开头和后面几组都不跟着提前 30 帧
        ex, _ = self.ex()
        ex.use_lags([0, 0, 0, 0, 30])
        leads = [ex.lead]
        for _ in range(5):
            ex._note_lag(1)
            leads.append(ex.lead)
        self.assertEqual(leads, [8, 8, 8, 8, 8, 3])

    def test_invalid_lag_history_is_not_a_seed(self):
        from arkautoplay import cli
        with tempfile.TemporaryDirectory() as d, mock.patch.object(cli, "work_dir", lambda: Path(d)):
            for value in ('"999"', '{"8": 1}', '[1e999]', '[true]', '[2.5]'):
                with self.subTest(value=value):
                    (Path(d) / "lead.json").write_text('{"lags":' + value + '}', encoding="utf-8")
                    self.assertEqual(cli.load_lags(), [])

    def test_lags_are_kept_between_runs(self):
        from arkautoplay import cli
        with tempfile.TemporaryDirectory() as d, mock.patch.object(cli, "work_dir", lambda *_a: Path(d)):
            self.assertEqual(cli.load_lags(), [])
            ex, _ = self.ex()
            cli.save_learned(ex)                                           # 一次都没量到：不写文件
            self.assertFalse((Path(d) / "lead.json").exists())
            for lag in (2, 2, 4):
                ex._note_lag(lag)
            cli.save_learned(ex)
            self.assertEqual(cli.load_lags(), [2, 2, 4])
            for junk in ("", "[]", '{"lags": 3}', '{"lags": ["a"]}'):      # 文件坏了当没有
                (Path(d) / "lead.json").write_text(junk, encoding="utf-8")
                self.assertEqual(cli.load_lags(), [], junk)

    def test_lead_below_one_is_raised_to_one(self):
        ax = make_axis("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n")
        ck = FakeClock()
        for lead in (0, -3):
            ex = Executor(ax, load_stage(ax.level_id), ck, NullInput(ck), None, Settings(lead=lead), Names.default(),
                          lambda *_: None, size=(1920, 1080))
            self.assertEqual(ex.lead, 1)                                   # 0 或负数等于到点才按暂停，一定晚

    def test_grows_after_late_pause(self):
        # 暂停多走 10 帧：第一组按 6 帧提前量会超；量到延迟后提前量变成 延迟 + 1，后面两组不再超
        rep, _, _, logs = run(self.AX, clock=LatePauseClock(speed=6.0), max_late=-1, lead=6, auto_lead=True)
        self.assertEqual(rep["result"], "完成", rep["result"])
        g = rep["groups"]
        self.assertEqual(g[0]["lead"], 6)
        self.assertGreater(g[0]["at"], 40)
        self.assertGreaterEqual(g[1]["lead"], 11)
        self.assertEqual([g[1]["at"], g[2]["at"]], [200, 300])
        self.assertTrue(any("提前量 6 →" in s for s in logs), logs)

    def test_fixed_lead_stays(self):
        rep, _, _, logs = run(self.AX, clock=LatePauseClock(speed=6.0), max_late=-1, lead=8, auto_lead=False)
        self.assertEqual([x["lead"] for x in rep["groups"]], [8, 8, 8])
        self.assertGreater(rep["groups"][1]["at"], 200)
        self.assertFalse(any("提前量" in s for s in logs))

    def test_shrinks_when_pause_is_quick(self):
        # 暂停几乎不延迟：从 20 帧降到下限附近，步进次数跟着变少
        rep, _, _, _ = run(self.AX, lead=20, auto_lead=True)
        g = rep["groups"]
        self.assertEqual(g[0]["lead"], 20)
        self.assertLess(g[1]["lead"], 20)                                   # 降下来就行，降到几帧看机器忙不忙（审计 F09）
        self.assertLess(g[1]["steps_taken"], g[0]["steps_taken"])


class FastDrag(unittest.TestCase):
    """快速拖卡（参考 AI 打图录像：按卡后光标一两帧就到目标格，停约 0.2 秒松手，2–3 帧划完朝向）。"""
    AX = "卡栏: 伊内丝 望\n40 部署 伊内丝 D5 右\n60 部署 望 E3 上\n"

    def test_stop_after_release_warns_before_resuming(self):
        from arkautoplay.inputs import Abort

        class StopAtSwipe(NullInput):
            def drag(self, a, b, ms=300, steps=20):
                raise Abort("急停", "user")

        rep, inp, _, logs = run(self.AX, paused=True, start_frame=40, inp_cls=StopAtSwipe)
        step = rep["groups"][0]["steps"][0]
        self.assertEqual(rep["end"], "user")
        self.assertEqual(step["drag_phase"], "released")
        self.assertTrue(step.get("maybe_committed"))
        self.assertTrue(any("朝向" in line and "核对" in line for line in logs))

    def test_slow_drag_still_works(self):
        rep, inp, _, _ = run(self.AX, fast_drag=False)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertFalse(any(r[0] == "jump" for r in inp.records))
        self.assertFalse(any(s["fast"] for g in rep["groups"] for s in g["steps"]))

    def test_jumps_instead_of_dragging(self):
        self.assertTrue(Settings().fast_drag)                                # 默认就是快速（用户 2026-12-13 定）
        rep, inp, _, _ = run(self.AX)
        self.assertEqual(rep["result"], "完成", rep["result"])
        kinds = [r[0] for r in inp.records if r[0] in ("down", "up", "drag", "jump")]
        # 每次部署：按卡 → 跳（提一下、目标格）→ 松手；再划朝向：按下 → 划 → 松手
        self.assertEqual(kinds, ["down", "jump", "up", "down", "drag", "up"] * 2)
        jumps = [r for r in inp.records if r[0] == "jump"]
        self.assertTrue(all(len(r) == 3 for r in jumps))                    # 两个点
        steps = [s for g in rep["groups"] for s in g["steps"]]
        self.assertTrue(all(s["fast"] for s in steps))
        self.assertIn("快速拖卡", steps[0]["side"]["how"])

    def test_first_deploy_calibrates_then_fast(self):
        """有截图、开着自动标定、还没有标定好的侧视：第一次照常提卡、截图标定（没过也算试过），之后都走快速。"""
        from unittest import mock
        from arkautoplay import camera as CAM
        ax = make_axis("卡栏: 伊内丝 望\n40 部署 伊内丝 D5\n60 部署 望 E3\n")
        ck = FakeClock(paused=True, start_frame=40)
        inp = NullInput(ck)
        ex = Executor(ax, load_stage(ax.level_id), ck, inp, None, Settings(**{**FAST, "fast_drag": True}), Names.default(),
                      lambda *_: None, size=(1920, 1080))
        ex.grab = object()                                                   # 当作有截图
        ex._cur = ex._target = 40
        img = np.zeros((1080, 1920, 3), np.uint8)
        pr = CAM.Projector(ex.stage, 1920, 1080, CAM.side_pose_guesses(ex.stage, 1920, 1080)[0])
        side = mock.Mock(return_value=(pr, {"how": "默认侧视模型", "fail": "测试：没认出绿格"}))
        with mock.patch.object(ex, "_shot", return_value=img), \
                mock.patch.object(ex, "_find_card", return_value=(0, 100.0, "记账")), \
                mock.patch.object(ex, "_side", side):
            r1, r2 = {}, {}
            ex._deploy(ax.steps[0], r1)
            ex._deploy(ax.steps[1], r2)
        self.assertEqual((r1["fast"], r2["fast"]), (False, True))
        self.assertEqual(side.call_count, 1)
        kinds = [r[0] for r in inp.records if r[0] in ("down", "up", "drag", "jump")]
        self.assertEqual(kinds, ["down", "drag", "drag", "up", "down", "jump", "up"])


class LateScreenClock(FakeClock):
    """画面晚 lag 秒才看得到（真机 2026-12-14 那台：按下暂停约 0.11～0.13 秒画面才停）。"""
    lag = 0.115

    def __init__(self, *a, **kw):
        self._seen = []
        super().__init__(*a, **kw)

    def _note(self):
        r = super().latest()
        self._seen.append((time.perf_counter(), r))
        return r

    def toggle_pause(self, tap=False):
        self._note()
        super().toggle_pause(tap)
        self._note()

    def latest(self):
        now = time.perf_counter()
        self._note()
        old = [r for t, r in self._seen if t <= now - self.lag] or [self._seen[0][1]]
        self._seen = self._seen[-400:]
        return dataclasses.replace(old[-1], t=now)


class StartRightAfterClosingTheMenu(unittest.TestCase):
    """真机 2026-12-12 两次：刚关掉暂停菜单就点“开始”。时钟先闪一下第 0 帧，再读 458、一张张爬回 462；以前锁在第 0 帧上，
    停在“时钟帧跳了（0 → 458）”。"""

    def lock(self, rows, again=False):
        now = [0.0]
        ax = make_axis("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n")

        class Clock(FakeClock):
            def latest(self):
                i = max((k for k, r in enumerate(rows) if r[0] <= now[0] * 1000), default=0)
                last = i == len(rows) - 1
                t = now[0] if last else rows[i][0] / 1000
                f, paused, src = rows[i][1:]
                return Reading(f, bool(paused), f is not None, src, t, "")
        ex = Executor(ax, load_stage(ax.level_id), Clock(), NullInput(None), None, Settings(again=again), Names.default(), lambda *_: None,
                      size=(1920, 1080))
        fake = SimpleNamespace(perf_counter=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
        with mock.patch("arkautoplay.executor.time", fake):
            f = ex._wait_battle()
            t = now[0]
            for _ in range(100):                               # 锁定以后接着读：不能报倒退、跳变
                now[0] += 0.005
                ex._read()
        return f, t

    def test_recorded_scene(self):
        rows = json.loads((Path(__file__).parent / "data" / "menu_closed_scene.json").read_text(encoding="utf-8"))
        self.assertIn(0, [r[1] for r in rows])
        self.assertEqual(self.lock(rows)[0], 462)

    def test_normal_opening_is_locked_at_frame_zero(self):
        rows = [[0, None, 0, "idle"]] + [[300 + 17 * i, 0, 1, "costbar_fallback"] for i in range(85)]
        f, t = self.lock(rows)
        self.assertEqual(f, 0)
        self.assertLess(t, 0.9)                                # 开局第 0 帧站 1.4 秒以上，等半秒不耽误
        self.assertLess(self.lock(rows, again=True)[1], 0.35)  # 自动接上的那一局面板已经看过了，不再等

    def test_already_running(self):
        rows = [[17 * i, 100 + int(i * 0.51), 0, "orange_seal"] for i in range(80)]
        self.assertLess(self.lock(rows)[1], 0.2)


class ScreenShowsThePauseLate(unittest.TestCase):
    """真机 2026-12-14，build-3246c7c：三次运行都停在“补按空格后游戏还没停下”。那一步其实停住了，只是画面晚到；程序看到
    停住以前的一张“在跑”就补按，反而把游戏放开。"""
    AX = "卡栏: 伊内丝 望\n40 部署 伊内丝 D5 右\n60 部署 望 E3 上\n"

    def settle(self, rows, after_ms):
        """把 [毫秒, 帧, 停着] 喂给真的 _settle；记录完了以后画面一直是最后那张。"""
        now = [after_ms / 1000]

        def read():
            t = now[0] * 1000 - 12                             # 截到以后 12 毫秒才读得到
            i = max((k for k, r in enumerate(rows) if r[0] <= t), default=0)
            stamp = rows[i][0] if i < len(rows) - 1 else max(rows[i][0], t - t % 17)
            return Reading(rows[i][1], bool(rows[i][2]), True, "orange_seal", stamp / 1000)
        ex = Executor.__new__(Executor)
        ex.s, ex._check_stop, ex._read = Settings(), lambda: None, read
        fake = SimpleNamespace(perf_counter=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
        with mock.patch("arkautoplay.executor.time", fake):
            return ex._settle(now[0])

    def test_stopped_sample_clears_the_running_baseline(self):
        # 最后走了一帧才停住，随后有一张暂停图标误读。不能把停住前的一帧算到停住后。
        rows = [[180, 100, 0], [197, 101, 1], [214, 101, 0], [231, 101, 1]]
        self.assertEqual(self.settle(rows, 0.0), (101, "paused"))

    def test_recorded_steps_are_seen_as_stopped(self):
        scenes = json.loads((Path(__file__).parent / "data" / "settle_scenes.json").read_text(encoding="utf-8"))
        self.assertEqual(len(scenes), 3)
        for name, sc in scenes.items():
            for lag in range(20, 125, 5):                      # 记录里没有按键时刻：按下到画面开始跑，20～120 毫秒都试
                for hold in (15.5, 30):                        # 松开以后才开始看：按短、按久都要认得出停住了
                    self.assertEqual(self.settle(sc["rows"], sc["gap_ms"] + hold - lag), (sc["to"], "paused"), (name, lag, hold))

    def test_a_game_that_really_keeps_running_is_still_noticed(self):
        rows = [[i * 17.0, 100 + int(i * 17 / 33.3), 0] for i in range(60)]
        f, st = self.settle(rows, 60.0)
        self.assertEqual(st, "running")
        self.assertLessEqual(f, 100 + (60 + 260) / 33.3)        # 按完 0.26 秒以内要看出来

    def test_old_picture_after_continuing_is_not_still_paused(self):
        """按了继续，画面 0.15 秒以后才动：不能当成没继续。"""
        rows = [[i * 17.0, 100, 1] for i in range(9)] + [[150 + i * 17.0, 100 + i // 2, 0] for i in range(20)]
        with mock.patch.object(Executor, "_settle", lambda ex, after, _o=Executor._settle, **kw: _o(ex, after, resumed=True)):
            self.assertEqual(self.settle(rows, 0.0)[1], "running")
        self.assertEqual(self.settle([[i * 17.0, 100, 1] for i in range(60)], 0.0), (100, "paused"))

    def test_whole_run_on_a_late_screen(self):
        rep, _, ck, logs = run(self.AX, clock=LateScreenClock(speed=1.0, start_frame=20), step_gap_ms=25, lead=8, max_late=-1)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertFalse(any("补按" in s for s in logs), logs)

    def test_group_that_stops_midway_keeps_its_steps(self):
        rep, _, ck, logs = run(self.AX, inp_cls=StaysRunning, speed=1.0, start_frame=20)
        self.assertIn("还没停下", rep["result"])
        self.assertTrue(ck.latest().paused, logs)              # 停下以前再按一次，不把游戏留在跑着的状态
        g = rep["groups"][-1]
        self.assertEqual(len(g["step_keys"]), len(g["step_gap"]))
        self.assertGreaterEqual(len(g["step_keys"]), 1)
        a, b = g["step_keys"][-1]
        self.assertGreaterEqual((b - a) * 1000, g["step_gap"][-1] - 0.2)
        self.assertNotIn("at", g)


class AuditRuntime(unittest.TestCase):
    """2026-12-08 外部审计报的执行问题（A3、A4、A5、B2）。"""

    def test_already_paused_is_not_unpaused(self):
        rep, inp, ck, _ = run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n", start_frame=25, paused=True)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertEqual(rep["groups"][0]["at"], 40)
        self.assertEqual(ck.events[0], ("resume", 25))           # 第一下空格是步进，不是“暂停”把游戏放开
        self.assertEqual(ck.events[-1][0], "pause")                # 轴做完游戏留在暂停（用户 2026-12-16）
        self.assertTrue(ck.latest().paused)

    def test_dropped_keys_stop(self):
        rep, _, _, _ = run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n", inp_cls=DroppedKeys)
        self.assertTrue(rep["result"].startswith("停止") and "没显示暂停" in rep["result"], rep["result"])

    def test_late_pause_stops(self):
        rep, inp, _, _ = run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n", clock=LatePauseClock(speed=6.0), lead=2)
        self.assertTrue(rep["result"].startswith("停止") and "超了" in rep["result"], rep["result"])
        self.assertFalse(any(r[0] == "down" for r in inp.records))   # 没去部署

    def test_merged_taps_recovered(self):
        rep, _, _, logs = run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n", speed=6.0)
        self.assertEqual(rep["result"], "完成")
        rep, inp, _, logs = run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n", inp_cls=MergedTapOnce, speed=1.0, max_late=-1)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertTrue(any("只算了一下" in s for s in logs), logs)

    def test_midway_needs_group(self):
        text = "卡栏: 伊内丝 望\n700 部署 伊内丝 D5 右\n900 部署 望 F7 下\n1000 技能 D5\n"
        rep, _, _, _ = run(text, start_frame=800)
        self.assertIn("从中间接着跑", rep["result"])
        rep, _, _, logs = run(text, start_frame=800, start_group=1)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertEqual([g["group"] for g in rep["groups"]], [2, 3])
        rep, _, _, _ = run(text, start_frame=800, start_group=2)
        self.assertIn("1200", rep["result"])

    def test_select_modes(self):
        text = "卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n45 技能 D5\n50 撤退 D5\n"
        # 默认 touch：触摸点暂停键左半 → 点单位 → 点暂停键右半，然后按 E
        rep, inp, ck, _ = run(text)
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertEqual([g["at"] for g in rep["groups"]], [40, 45, 50])
        sel = [s for g in rep["groups"] for s in g["steps"] if "select_frame" in s]
        self.assertEqual([s["select_frame"] for s in sel], [45, 50])     # 选中那一瞬间没走帧
        i = inp.records.index(("key", "e"))
        three = inp.records[i - 3:i]
        self.assertEqual([r[0] for r in three], ["touch", "touch", "touch"])
        hud = Hud(1920, 1080, 90)
        px, py = hud.pause_button
        self.assertLess(three[0][1], px)
        self.assertGreater(three[2][1], px)
        self.assertTrue(abs(three[0][2] - py) <= 1 and abs(three[2][2] - py) <= 1)
        # mouse：ESC 按下 → 鼠标按下 → 暂停键按下
        rep, inp, _, _ = run(text, select_mode="mouse")
        self.assertEqual(rep["result"], "完成", rep["result"])
        seq = [r for r in inp.records if r[0] in ("key_down", "down", "key")]
        i = seq.index(("key", "e"))
        self.assertEqual([r[0] + ":" + str(r[1]) for r in seq[i - 3:i]][0], "key_down:esc")
        self.assertEqual(seq[i - 2][0], "down")
        self.assertEqual(seq[i - 1], ("key_down", "space"))
        # click：直接点，不碰暂停
        rep, inp, _, _ = run(text, select_mode="click", step_mode="same_key")
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertFalse(any(r == ("key_down", "esc") or r[0] == "touch" for r in inp.records))

    def test_touch_failure_leaves_game_paused(self):
        rep, inp, ck, _ = run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n45 技能 D5\n", inp_cls=TouchFailsMidway)
        self.assertIn("触摸注入失败", rep["result"])
        self.assertIn("--select mouse", rep["result"])
        self.assertTrue(ck.latest().paused)

    def test_no_swipe_for_cards_without_direction(self):
        text = "卡栏: 望\n召唤: 棋子=望:9\n30 部署 望 E3 上\n40 部署 棋子 E5 上\n"
        rep, inp, _, logs = run(text)
        self.assertEqual(rep["result"], "完成", rep["result"])
        steps = [s for g in rep["groups"] for s in g["steps"]]
        self.assertIsNotNone(steps[0]["swipe_to"])                      # 望要选朝向
        self.assertIsNone(steps[1]["swipe_to"])                         # 棋子游戏直接朝左
        self.assertIn("direction_skipped", steps[1])

    def test_custom_keys(self):
        rep, inp, _, _ = run("卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n45 技能 D5\n", skill_key="r", inp_cls=lambda ck: NullInput(ck, pause_keys=("p", "esc")),
                             pause_key="p")
        self.assertEqual(rep["result"], "完成", rep["result"])
        self.assertIn(("key", "r"), inp.records)

    def test_clock_jump_stops(self):
        ck = JumpClock(speed=6.0)
        rep, _, _, _ = run("卡栏: 伊内丝\n100 部署 伊内丝 D5 右\n", clock=ck)
        self.assertIn("倒退", rep["result"])

    def test_small_clock_step_back_pauses_and_goes_on(self):
        """用户 2026-12-20：费用尺改正读数时帧往回退几帧（真机 3880 → 3876），只暂停游戏，不停程序。
        用户 2026-12-22：暂停核对以后不等人，自动继续。"""
        ck = StepBackClock(speed=6.0)
        rep, inp, _, logs = run("卡栏: 伊内丝\n100 部署 伊内丝 D5 右\n", clock=ck)
        self.assertEqual(rep["result"], "完成", rep["result"])
        backs = rep["info"]["clock_back_pauses"]
        self.assertEqual(len(backs), 1)
        self.assertIn(backs[0]["from"] - backs[0]["to"], (2, 3, 4))      # 快时钟两次读数之间可能已走过一两帧
        self.assertTrue(any("时钟倒退了（" in str(x) and "自动继续" in str(x) for x in logs))
        self.assertFalse(any("玩家继续了" in str(x) for x in logs))


class Bar(unittest.TestCase):
    def test_tracker(self):
        b = BarTracker(["a", "b", "c"], {"t": {"owner": "b", "stock": 2}, "k": {"owner": "", "stock": 1}})
        self.assertEqual(b.visible, ["a", "b", "c", "k"])
        b.deploy("b", (1, 1))
        self.assertEqual(b.visible, ["t", "a", "c", "k"])        # 召唤物（费用不知道当 0 费）在干员前、关卡卡在最后（见 bar.py）
        b.deploy("t", (2, 2))
        b.deploy("t", (3, 3))
        self.assertNotIn("t", b.visible)
        b.retreat((1, 1))
        self.assertEqual(b.visible, ["a", "b", "c", "k"])
        b.deploy("a", (4, 4))
        self.assertEqual(b.slot_if_returned("a"), 3)                 # 被打倒后回到最左
        b.deploy("a", (5, 5))                                        # 没写撤退又部署：当它回来过
        self.assertEqual(list(b.on_tile.values()).count("a"), 1)

    def test_retreat_order_deterministic(self):
        b = BarTracker(["a", "b"], {"t1": {"owner": "a", "stock": 1}, "t2": {"owner": "a", "stock": 1}})
        b.deploy("a", (1, 1))
        b.deploy("b", (2, 2))
        self.assertEqual(b.visible, ["t1", "t2"])
        b.retreat((2, 2))
        self.assertEqual(b.visible, ["t1", "t2", "b"])


class SideShift(unittest.TestCase):
    def test_pose_shift(self):
        from arkautoplay import camera as CAM
        from arkautoplay import sidecal
        st = load_stage("level_crisis_v2_05-01")
        a = CAM.side_pose_guesses(st, 1920, 1080)[0]
        self.assertAlmostEqual(sidecal.pose_shift_tiles(st, 1920, 1080, a, a), 0.0, places=6)
        b = CAM.Pose(a.x + 1.0, a.y, a.z, a.yaw, a.pitch, a.roll)
        d = sidecal.pose_shift_tiles(st, 1920, 1080, b, a)
        self.assertTrue(0.7 < d < 1.3, d)


class Cards(unittest.TestCase):
    def test_probe_labels_the_leftmost_card_on_a_full_bar(self):
        from arkautoplay import draw
        img = np.zeros((1080, 1920, 3), np.uint8)
        with mock.patch.object(V, "card_width", return_value=147.72), mock.patch.object(draw.IO, "text") as label:
            draw.probe(img, Hud(1920, 1080, 90))
        slots = [c.args[3] for c in label.call_args_list if c.args[3].startswith("#")]
        self.assertEqual(slots, [f"#{i}" for i in range(1, 14)])

    def test_compressed_bar_widens_but_portraits_do_not_stretch(self):
        ax = make_axis("关卡: 7-18\n卡栏: 甲 乙 丙 丁 戊 己 庚 辛 壬 癸 子 丑 障碍物\n60 部署 甲 B3 右\n")
        ck, hud = FakeClock(), Hud(1920, 1080, 90)
        ex = Executor(ax, load_stage(ax.level_id), ck, NullInput(ck), None, Settings(), Names.default(), lambda *_: None)
        rng = np.random.default_rng(18)
        faces = {c: rng.integers(0, 255, (132, 110, 3), dtype=np.uint8) for c in ax.bar}

        def paint(cards, width):
            img = np.zeros((1080, 1920, 3), np.uint8)
            for slot, c in enumerate(reversed(cards)):
                x = round(hud.card_center(slot, width)[0])
                img[934:1066, x-55:x+55] = faces[c]
            return img

        after = ["障碍物"] + ax.bar[1:-1]
        with mock.patch.object(V, "card_width", return_value=1920/13):
            ex.cards.learn(paint(ax.bar, 1920/13), hud, ax.bar)
        with mock.patch.object(V, "card_width", return_value=160.0):
            image = paint(after, 160.0)
            for i, card in enumerate(reversed(after)):
                self.assertEqual(ex.cards.locate(image, hud, card, n=12)[0], i, card)

    def test_leftmost_card_is_visible_even_if_its_border_rounds_off_screen(self):
        # 7-18，13 张卡量到 147.72 像素，最左边框算在 x=-0.36，头像其实整个在画面里。
        hud, cw = Hud(1920, 1080, 90), 147.72
        a = np.zeros((1080, 1920, 3), np.uint8)
        a[988:1020, 56:78] = 210
        cards = V.CardBar()
        with mock.patch.object(V, "card_width", return_value=cw):
            cards.learn(a, hud, ["障碍物"] + list(range(12)))
            self.assertEqual(cards.locate(a, hud, "障碍物", n=13)[0], 12)
            self.assertEqual(cards.best_at(a, hud, 12, cw)[0], "障碍物")
            self.assertEqual(cards.best_at(a, hud, 13, cw), (None, -1.0))

    def test_learn_and_find_new_card(self):
        rng = np.random.default_rng(1)
        hud = Hud(1920, 1080, 90)
        img = np.full((1080, 1920, 3), 30, np.uint8)
        cw = hud.card_width_ref * hud.k
        faces = [rng.integers(0, 255, (8, 8, 3)).astype(np.uint8) for _ in range(4)]

        def paint(order):
            im = img.copy()
            n = len(order)
            for i, fi in enumerate(order):
                x0, y0, x1, y1 = (int(v) for v in hud.card_box(n - 1 - i, cw))
                face = np.kron(faces[fi], np.ones((int((y1 - y0) / 8) + 1, int((x1 - x0) / 8) + 1, 1), np.uint8))
                im[y0:y1, x0 + 2:x1 - 2] = face[: y1 - y0, : x1 - x0 - 4]
                im[y0:y0 + 3, x0:x1] = 250                                     # 卡顶亮边，给量卡宽用
            return im

        cb = V.CardBar()
        cb.learn(paint([0, 1, 2]), hud, ["a", "b", "c"])
        slot, score, _ = cb.locate(paint([0, 2]), hud, "c")
        self.assertEqual(slot, 0)
        slot, cwid, how = cb.learn_new(paint([0, 2, 3]), hud, "t", 3)
        self.assertEqual(slot, 0, how)
        self.assertIn("t", cb.templates)


class Resort(unittest.TestCase):
    def setUp(self):
        self.ax = make_axis("关卡: 7-18\n卡栏: 甲 乙 凛御银灰 丙 丁 戊 己 庚 辛 壬 癸 子 障碍物\n"
                            "召唤: 障碍物=关卡:15\n60 部署 凛御银灰 B3 右\n同帧 部署 障碍物 B4\n")
        ck = FakeClock()
        self.stage = load_stage(self.ax.level_id)
        self.ex = Executor(self.ax, self.stage, ck, NullInput(ck), lambda: self.img,
                           Settings(), Names.default(), lambda *_: None, size=(1920, 1080))
        self.cw = 1920 / 13
        self.enterContext(mock.patch.object(V, "card_width", return_value=self.cw))
        rng = np.random.default_rng(718)
        self.faces = {c: rng.integers(0, 255, (106, 110, 3), dtype=np.uint8) for c in self.ax.bar + ["风雪之眼"]}
        self.img = self.paint(self.ax.bar)
        self.order = "甲 障碍物 乙 丙 丁 风雪之眼 戊 己 庚 辛 壬 癸 子".split()

    def paint(self, cards):
        img = np.zeros((1080, 1920, 3), np.uint8)
        for i, c in enumerate(cards):
            x = round((i + 0.5) * self.cw)
            if c in self.faces:
                img[949:1055, x-55:x+55] = self.faces[c]
        return img

    def test_the_current_bar_decides_both_the_obstacle_and_the_new_token(self):
        ex = self.ex
        ex._learn_cards()
        self.assertEqual(ex.bar.visible, self.ax.bar)
        ex.bar.deploy("凛御银灰", (2, 1))
        self.assertEqual(ex.bar.count, 13)              # 本人已部署，风雪之眼进卡栏
        # 同一次暂停里障碍物最左，走起来又换到第二张。技能、费用变化后不能沿用上一次的顺序。
        for front in (["障碍物", "甲"], ["甲", "障碍物"]):
            order = front + self.order[2:]
            img = self.paint(order)
            self.assertEqual(ex._find_card("障碍物", img)[0], 12 - front.index("障碍物"))
            self.assertEqual(ex.bar.visible, order)
            self.assertEqual(ex.bar.copy().visible, order)
        self.assertEqual(ex._find_card("风雪之眼", img)[0], 7)
        ex.bar.retreat((2, 1))
        back = "甲 障碍物 乙 凛御银灰 丙 丁 戊 己 庚 辛 壬 癸 子".split()
        self.assertEqual(ex._find_card("丙", self.paint(back))[0], 8)
        self.assertEqual(ex.bar.visible, back)

    def test_no_deployment_at_the_default_width_when_the_capture_fails(self):
        from arkautoplay.executor import StepError
        ex = self.ex
        ex.grab = lambda: None
        ex.clock = FakeClock(start_frame=60, paused=True)
        ex.inp = NullInput(ex.clock)
        ex._cur = 60
        ex._sleep = lambda ms: None
        ex._fast_ready = True
        for slot in (None, 10):
            self.ax.steps[0].slot = slot
            with self.assertRaisesRegex(StepError, "没截到卡栏"):
                ex._deploy(self.ax.steps[0], {})
            self.assertEqual(ex.inp.records, [])

    def test_no_old_slot_when_two_cards_cannot_be_told_apart(self):
        from arkautoplay.executor import StepError
        self.ex._learn_cards()
        self.ex.bar.deploy("凛御银灰", (2, 1))
        img = self.paint([None if c == "乙" else c for c in self.order])
        with self.assertRaisesRegex(StepError, "卡位"):
            self.ex._find_card("乙", img)
        self.assertEqual(self.ex._find_card("丙", img)[0], 9)   # 仍能认出的卡不受影响
        self.ax.steps[-1].slot = 11
        self.assertEqual(self.ex._written_slot(self.ax.steps[-1], img)[0], 11)

    def test_dim_background_is_not_an_extra_card(self):
        cards = self.ex.cards
        cards.learn(self.img, Hud(1920, 1080, 90), self.ax.bar)
        # 记账的卡栏外只剩很淡的明暗变化。归一化以前就应当排除。
        self.assertEqual(cards.best_at(self.img // 16, Hud(1920, 1080, 90), 0, self.cw), (None, -1.0))

    def test_starting_midway_cannot_label_a_sorted_bar_from_the_opening(self):
        from arkautoplay.executor import StepError
        self.ex.bar.deploy("凛御银灰", (2, 1))
        self.img = self.paint(self.order)
        self.ex._learn_cards()
        self.assertEqual(len(self.ex.cards.templates), 0)
        with self.assertRaisesRegex(StepError, "卡位"):
            self.ex._find_card("障碍物", self.img)

    def test_demo_does_not_draw_the_obstacle_in_its_opening_slot(self):
        from arkautoplay.draw import demo
        hud = Hud(1920, 1080, 90)
        _, moves, lines = demo(self.img, self.ax, self.stage, hud, Names.default())
        self.assertEqual([r["card_slot"] for r in moves], [11, None])
        self.assertIn("重排", lines[-1])
        self.ax.steps[-1].frame += 20
        self.ax.steps[-1].slot = 11
        _, moves, lines = demo(self.img, self.ax, self.stage, hud, Names.default(), first=1)
        self.assertEqual(moves[0]["card_slot"], 12)
        self.assertNotIn("#1 障碍物", lines[0])
        self.assertIn("重排", lines[0])

    def test_eye_listed_in_the_opening_bar_cannot_precede_its_owner(self):
        # 轴把召唤物误写进开局卡栏，只有记账补出的主人，轴里没有对应的“召唤”行。
        ax = make_axis("关卡: 7-18\n卡栏: 凛御银灰 风雪之眼 障碍物\n60 部署 风雪之眼 B3\n")
        errors, _ = check_axis(ax, self.stage, Names.default())
        self.assertTrue(any("主人 凛御银灰" in message for message in errors), errors)

    def test_traditional_spelling_still_tracks_the_deck_aura(self):
        for name in ("凜御銀灰", "凛御銀灰", "凜御银灰"):
            b = BarTracker([name, "障礙物"])
            b.deploy(name, (1, 0))
            self.assertTrue(b.reordered, name)
            self.assertCountEqual(b.visible, ["风雪之眼", "障礙物"])
            b = BarTracker([name, "障礙物"], {"風雪之眼": {"owner": name, "stock": 1}})
            b.deploy(name, (1, 0))
            self.assertCountEqual(b.visible, ["風雪之眼", "障礙物"])

    def test_no_reordering_for_an_ordinary_deployment_or_duplicate_token(self):
        b = BarTracker(self.ax.bar, {"眼": {"owner": "凛御银灰", "stock": 1}})
        b.deploy("甲", (1, 1))
        self.assertEqual(b.visible, self.ax.bar[1:])
        b.deploy("凛御银灰", (2, 1))
        self.assertEqual(b.count, 12)
        self.assertIn("眼", b.visible)
        b = BarTracker(["char_1045_svash2", "trap_001_crate"])
        b.deploy("char_1045_svash2", (2, 1))
        self.assertEqual(b.count, 2)
        from arkautoplay.names import TOKEN_OWNERS
        for skill in (1, 2, 3):
            self.assertEqual(TOKEN_OWNERS[f"token_10057_svash2_eagle{skill}"], "char_1045_svash2")
        trace = {}
        errors, warnings = check_axis(self.ax, self.stage, Names.default(), trace)
        self.assertFalse(errors)
        self.assertTrue(any("重排" in w for w in warnings))
        self.assertNotIn(self.ax.steps[-1].line, trace)


class Opening(FakeClock):
    """假的开局：前 bar 帧只有费用条可读，然后印章条露出来。seal=None：印章条一直不露。"""
    bar, seal = 1, 1

    def latest(self):
        r = super().latest()
        seen = self.seal is not None and r.frame >= self.seal
        return Reading(r.frame, r.paused, True, "orange_seal" if seen else "costbar_fallback", r.t, "" if seen else "seal_not_seen_yet")


class NoSeal(Opening):
    seal = None


class LateSeal(Opening):
    seal = 9


class NextRound(unittest.TestCase):
    AXIS = "卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n90 技能 D5\n"

    def test_nothing_is_sent_before_the_seal_bar_is_seen_from_the_start(self):
        """外部审计 2026-12-13 A04：自动接上的那一局，只有费用条可读（原来那一局看不清时也是第 0 帧）就不发输入。"""
        for make in (NoSeal, LateSeal):
            rep, inp, _, _ = run(self.AXIS, clock=make(speed=1.0), again=True)
            self.assertIn("自动接上以后", rep["result"], make.__name__)
            self.assertEqual((inp.records, rep["groups"][0]["steps"], rep["end"]), ([], [], ""), make.__name__)
        rep, inp, _, _ = run(self.AXIS, clock=Opening(speed=1.0), again=True)
        self.assertEqual((rep["result"], rep["end"]), ("完成", "done"))
        rep, inp, _, _ = run(self.AXIS, clock=NoSeal(speed=1.0))                # 人点的“开始”不受影响
        self.assertTrue(inp.records)

    def test_automatic_start_never_skips_the_first_group(self):
        """面板“重开自动接上”开始的那次（Settings.again）：错过了第 1 组也不打，接着等下一局（GO_ON 里有 missed）。"""
        rep, _, _, _ = run(self.AXIS, start_frame=60, again=True)
        self.assertEqual((rep["groups"], rep["end"]), ([], "missed"), rep["result"])


class WhyItEnded(unittest.TestCase):
    """每种结束方式的内部代码（外部审计 2026-12-13 A02）：面板只认 GO_ON 里的几种，别的一律不自动接下一局。"""
    AXIS = "卡栏: 伊内丝\n40 部署 伊内丝 D5 右\n45 技能 D5\n"

    def end(self, inp_cls=NullInput, clock=None, **kw):
        rep, _, _, _ = run(self.AXIS, inp_cls=inp_cls, clock=clock, **kw)
        return rep["end"]

    def test_input_trouble_and_people_stopping_it_are_told_apart(self):
        from arkautoplay.executor import GO_ON
        from arkautoplay.inputs import NOT_FRONT, PcInput

        class NoTouch(NullInput):
            def prepare_touch(self):
                raise OSError("拒绝")

        class KeyDenied(NullInput):
            def key_down(self, *a, **k):
                raise OSError("拒绝")

        class Guarded(NullInput):                             # 真的 PcInput 的检查：执行线程自己先看到甩角、失焦
            why = None

            def key_down(self, *a, **k):
                if self.why:
                    PcInput._guard(SimpleNamespace(blocked=lambda force=False: self.why, _release=lambda: None))
                super().key_down(*a, **k)

        class Corner(Guarded):
            why = "鼠标甩到了屏幕左上角"

        class Lost(Guarded):
            why = NOT_FRONT
        got = {"完成": self.end(), "触摸初始化": self.end(NoTouch), "按键被拒": self.end(KeyDenied), "甩角": self.end(Corner),
               "失焦": self.end(Lost), "急停": self.end(stop_after=0.05, speed=1.0), "触摸中途": self.end(TouchFailsMidway),
               "帧倒退": self.end(clock=JumpBack(speed=6.0))}
        self.assertEqual(got, {"完成": "done", "触摸初始化": "input", "按键被拒": "input", "甩角": "user", "失焦": "focus", "急停": "user",
                               "触摸中途": "input", "帧倒退": "battle_over"})
        self.assertEqual({k for k, v in got.items() if v in GO_ON}, {"完成", "帧倒退"})


class JumpBack(FakeClock):
    """第 20 帧以后读数变成第 3 帧：这一局没了。"""

    def latest(self):
        r = super().latest()
        return Reading(3, r.paused, True, r.source, r.t) if r.frame > 20 else r


class StepTestCommand(unittest.TestCase):
    def test_a_missed_pause_does_not_break_the_summary(self):
        """Dot 2026-12-13 第 2 条：step-test 里有一次暂停键没认到（补按了），以前“两下只算了一下”这几个字和帧数混在一列，
        最后汇总时拿字和数字比大小，报 TypeError。"""
        import argparse
        import contextlib
        import io
        import json
        from types import SimpleNamespace
        from unittest import mock

        from arkautoplay import cli, inputs, winapi

        class DropOne(NullInput):                         # 第 2 次步进时，暂停那一下游戏没认到
            taps = 0

            def key_down(self, name, tap=False, force=False):
                if name == "space":
                    self.taps += 1
                    if self.taps == 2:
                        self.held.add(name)
                        return
                super().key_down(name, tap=tap, force=force)

        ck = FakeClock(speed=1.0, start_frame=100)
        a = argparse.Namespace(live=True, step_mode="two_keys", stop_key="p", server="tc", clock="seal", fpd=None,
                               gaps=[20, 55], taps=3)
        buf = io.StringIO()
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(cli, "_find_window", return_value=1), \
                mock.patch.object(cli, "apply_game_settings"), \
                mock.patch.object(cli, "start_stop_watcher", return_value=SimpleNamespace(stop=lambda: None)), \
                mock.patch.object(cli, "make_clock", return_value=ck), \
                mock.patch.object(cli, "work_dir", return_value=Path(d)), \
                mock.patch.object(inputs, "PcInput", lambda *_a, **_k: DropOne(ck)), \
                mock.patch.object(winapi, "bring_to_front"), contextlib.redirect_stdout(buf):
            self.assertEqual(cli.cmd_step_test(a), 0)
            rec = json.loads(next(Path(d).glob("step-test-*.json")).read_text(encoding="utf-8"))
        out = buf.getvalue()
        self.assertEqual([(r["gap_ms"], r["advance"], r["missed"]) for r in rec["rows"]], [(20, [1, 1], 1), (55, [1, 1, 1], 0)])
        self.assertIn("有 1 次暂停键游戏没认到", out)
        self.assertIn("每次正好走 1 帧的间隔：[55]", out)         # 没认到过的那一档不算“每次正好走 1 帧”


if __name__ == "__main__":
    unittest.main()
