"""轴文件：时间写法（第 10 秒 31 帧）、格子写法（D5）、文本 / CSV / 引擎 JSON 三种输入、转回文本。"""
import json
import os as _os, tempfile as _tf; _os.environ["ARK_COSTRULER_SETTINGS"] = _os.path.join(_tf.mkdtemp(prefix="arkautoplay-tests-"), "settings.json")  # noqa: E401,E702  不碰这台电脑真的费用尺设置（区服）
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from arkautoplay import axis as AX  # noqa: E402
from arkautoplay.names import Names  # noqa: E402
from arkautoplay.paths import DATA  # noqa: E402


class TimeTile(unittest.TestCase):
    def test_tenth_second_has_31_frames(self):
        self.assertEqual(AX.parse_time("9秒29帧", None), 299)
        self.assertEqual(AX.parse_time("10秒0帧", None), 300)
        self.assertEqual(AX.parse_time("10秒30帧", None), 330)
        self.assertEqual(AX.parse_time("11秒0帧", None), 331)
        self.assertEqual(AX.parse_time("14s18", None), 439)
        self.assertEqual(AX.fmt_time(439).replace(" ", ""), "14秒18帧")

    def test_forms(self):
        self.assertEqual(AX.parse_time("439", None), 439)
        self.assertEqual(AX.parse_time("439帧", None), 439)
        self.assertEqual(AX.parse_time("f439", None), 439)
        self.assertEqual(AX.parse_time("00:14:18", None), 439)
        self.assertEqual(AX.parse_time("01:00:00", None), AX.parse_time("60秒0帧", None))
        self.assertEqual(AX.parse_time("同帧", 500), 500)
        self.assertEqual(AX.parse_time("+15", 500), 515)
        self.assertEqual(AX.parse_time("+2秒", 500), 560)
        with self.assertRaises(AX.AxisError):
            AX.parse_time("同帧", None)
        with self.assertRaises(AX.AxisError):
            AX.parse_time("十秒", None)

    def test_tiles(self):
        self.assertEqual(AX.parse_tile("4,3"), (4, 3))
        self.assertEqual(AX.parse_tile("(4，3)"), (4, 3))
        self.assertEqual(AX.parse_tile("D5"), (4, 3))
        self.assertEqual(AX.parse_tile("d5"), (4, 3))
        self.assertEqual(AX.parse_tile("G3"), (2, 6))
        self.assertIsNone(AX.parse_tile("伊内丝"))

    def test_grid_mods(self):
        self.assertEqual(AX.parse_tile("3,4", ["行列"]), (4, 3))
        self.assertEqual(AX.parse_tile("5,4", ["从1"]), (4, 3))
        self.assertEqual(AX.parse_tile("4,4", ["从上数"], 8), (4, 3))
        self.assertEqual(AX.parse_tile("E4", ["字母是列"]), (4, 3))
        self.assertEqual(AX.parse_tile("E5", ["字母是列", "从上数"], 8), (4, 3))
        self.assertEqual(AX.parse_tile("E5", ["从上数"], 8), (4, 3))       # 字母 E = 从上数第 5 行 = 行 3


class AuditFixes(unittest.TestCase):
    """2026-12-08 外部审计报的解析问题。"""

    def setUp(self):
        self.names = Names.default()
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def load(self, text, suffix=".txt", enc="utf-8"):
        p = self.d / f"t{suffix}"
        p.write_bytes(text.encode(enc))
        return AX.load(p, self.names)

    def test_time_modes(self):
        self.assertEqual(AX.parse_time("14:18", None, ["纯30帧"]), 438)
        self.assertEqual(AX.parse_time("14:19", None, ["帧从1"]), 439)
        self.assertEqual(AX.parse_time("1分05秒12帧", None), AX.parse_time("65秒12帧", None))
        self.assertEqual(AX.parse_time("10秒30帧", None), 330)
        with self.assertRaises(AX.AxisError):
            AX.parse_time("9秒45帧", None)                       # 秒内帧超范围
        with self.assertRaises(AX.AxisError):
            AX.parse_time("10秒30帧", None, ["纯30帧"])
        with self.assertRaises(AX.AxisError) as cm:
            AX.parse_time("20:18:00", None)                      # 超过 15 分钟
        self.assertIn("Excel", str(cm.exception))
        with self.assertRaises(AX.AxisError) as cm:              # 帧全是 00：Excel 改成了时:分:秒
            self.load("卡栏,伊内丝\n时间,动作,干员,位置,朝向\n6:18:00,部署,伊内丝,D5,右\n9:20:00,技能,,D5,\n14:18:00,技能,,D5,\n", ".csv")
        self.assertIn("Excel", str(cm.exception))
        ax = self.load("时间写法: 纯30帧\n卡栏: 伊内丝\n14:18 部署 伊内丝 D5 右\n")
        self.assertEqual(ax.steps[0].frame, 438)

    def test_settings_order_and_values(self):
        with self.assertRaises(AX.AxisError):
            self.load("卡栏: 伊内丝\n10 部署 伊内丝 D5 右\n格子写法: 从上数\n")
        with self.assertRaises(AX.AxisError):
            self.load("偏移: 1.0\n")
        ax = self.load("卡栏: 伊内丝，望、酒神,真言\n")
        self.assertEqual(len(ax.bar), 4)

    def test_csv_min_sec_frame_columns(self):
        ax = self.load("卡栏,伊内丝\n分,秒,帧,动作,干员,位置,朝向\n0,14,18,部署,伊内丝,D5,右\n", ".csv")
        self.assertEqual(ax.steps[0].frame, 439)
        with self.assertRaises(AX.AxisError) as cm:
            self.load("卡栏,伊内丝\n时间,帧,动作,干员,位置\n439,500,部署,伊内丝,D5\n", ".csv")
        self.assertIn("同一种意思", str(cm.exception))
        with self.assertRaises(AX.AxisError):
            self.load("卡栏,伊内丝\n时间,动作,干员,位置,说明,备注\n439,部署,伊内丝,D5,a,b\n", ".csv")

    def test_engine_conditions_block_check(self):
        from arkautoplay.cli import check_axis, load_stage
        ops = {"ops": [{"frame": 6, "op": "spawn", "card": "char_4087_ines", "row": 3, "col": 4, "direction": 1},
                       {"frame": 290, "op": "skill", "row": 3, "col": 4, "when": {"cost": 14}},
                       {"frame": 300, "op": "skill", "row": 3, "col": 4, "delay": 5}]}
        p = self.d / "e.json"
        p.write_text(json.dumps(ops), encoding="utf-8")
        ax = AX.load(p, self.names)
        self.assertIn(AX.TODO_MARK, ax.steps[1].note)
        self.assertIn(AX.TODO_MARK, ax.steps[2].note)
        ax.bar = ["char_4087_ines"]
        errs, _ = check_axis(ax, load_stage(ax.level_id), self.names)
        self.assertEqual(sum(AX.TODO_MARK in e for e in errs), 2)

    def test_direction_by_client_data(self):
        from arkautoplay.cli import check_axis, load_stage
        self.assertIs(self.names.needs_direction("char_4087_ines"), True)
        for cid in ("token_10064_wang_stone1", "token_10066_closur_ourbase", "trap_286_tjgsd", "trap_289_zicai",
                    "trap_291_zibin", "trap_290_zishi", "trap_292_zishan"):
            self.assertIs(self.names.needs_direction(cid), False, cid)
        self.assertIs(self.names.needs_direction("char_9999_nobody"), True)         # 表外干员也要选朝向
        self.assertIsNone(self.names.needs_direction("token_9999_nobody"))          # 表外召唤物不知道
        ax = self.load("卡栏: 望 伊内丝\n召唤: 棋子=望:9\n10 部署 望 E3 上\n20 部署 棋子 E5 上\n30 部署 棋子 E6\n40 部署 伊内丝 D5\n")
        errs, warns = check_axis(ax, load_stage(ax.level_id), self.names)
        self.assertTrue(any("棋子" in w and "直接朝左" in w for w in warns), warns)      # 写了也会忽略
        self.assertTrue(any("伊内丝" in e and "要选朝向" in e for e in errs), errs)     # 干员没写朝向 = 问题

    def test_convert_drops_impossible_directions(self):
        from arkautoplay import cli
        ops = {"ops": [{"frame": 6, "op": "spawn", "card": "char_2027_wang", "row": 2, "col": 4, "direction": 0},
                       {"frame": 20, "op": "spawn", "card": "token_10064_wang_stone1", "row": 4, "col": 4, "direction": 2},
                       {"frame": 30, "op": "spawn", "card": "trap_286_tjgsd", "row": 1, "col": 1, "direction": 1}]}
        p = self.d / "e.json"
        p.write_text(json.dumps(ops), encoding="utf-8")
        out = self.d / "e.txt"
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli.main(["convert", str(p), "-o", str(out)])
        self.assertIn("棋子 1 处", buf.getvalue())
        ax = AX.load(out, self.names)
        self.assertEqual([s.direction for s in ax.steps], ["up", None, None])


class GridGuess(unittest.TestCase):
    def test_recovers_scrambled_convention(self):
        """把一条真轴的格子改写成“字母是列、行从上数”，grid-guess 应该认出来。"""
        import contextlib
        import io
        from arkautoplay import cli
        names = Names.default()
        src = Path(__file__).resolve().parents[1] / "examples" / "six_7012.txt"
        if not src.exists():
            self.skipTest("没有 examples/six_7012.txt")
        ax = AX.load(src, names)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.csv"
            lines = ["关卡," + ax.level_id, "卡栏," + " ".join(names.display(c) for c in ax.bar),
                     "召唤," + " ".join(f"{names.display(t)}={names.display(v['owner']) if v['owner'] else '关卡'}:{v['stock']}" for t, v in ax.tokens.items()),
                     "帧,操作,干员,格,朝向"]
            for s in ax.steps:
                tile = f"{chr(ord('A') + s.col)}{8 - s.row}"
                lines.append(f"{s.frame},{ {'deploy': '部署', 'skill': '技能', 'retreat': '撤退'}[s.op]},{names.display(s.card) if s.card else ''},{tile},{AX.DIR_CN.get(s.direction, '')}")
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                cli.main(["grid-guess", str(p)])
        out = buf.getvalue()
        self.assertIn("建议在轴文件里写：格子写法: 从上数 字母是列", out, out)


class Files(unittest.TestCase):
    def setUp(self):
        self.names = Names.default()
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_examples_agree(self):
        a = AX.load(DATA / "examples" / "mini.txt", self.names)
        b = AX.load(DATA / "examples" / "mini.csv", self.names)
        key = lambda ax: [(s.frame, s.op, s.col, s.row, s.card, s.direction) for s in ax.steps]  # noqa: E731
        self.assertEqual(key(a), key(b))
        self.assertEqual(a.bar, b.bar)
        self.assertEqual(a.steps[2].frame, 439)
        self.assertEqual(a.steps[3].frame, 439)                       # 同帧
        self.assertEqual(a.steps[3].card, "token_10066_closur_ourbase")
        self.assertEqual(a.tokens["token_10066_closur_ourbase"]["owner"], "char_4228_closur")
        self.assertEqual([len(ss) for _, ss in a.groups()], [1, 1, 2, 1])

    def test_csv_split_columns_gbk(self):
        text = "关卡,level_crisis_v2_05-01\n卡栏,伊内丝 望\n召唤,书刀=关卡:4\n分,秒,帧内,操作,单位,列,行,方向\n0,0,6,部署,伊内丝,4,3,右\n0,14,18,开技能,,4,3,\n,,,撤退,,4,3,\n"
        p = self.d / "t.csv"
        p.write_bytes(text.encode("gbk"))
        ax = AX.load(p, self.names)
        self.assertEqual([(s.frame, s.op) for s in ax.steps], [(6, "deploy"), (439, "skill"), (439, "retreat")])
        self.assertEqual(ax.steps[0].direction, "right")
        self.assertEqual(ax.tokens["trap_286_tjgsd"], {"owner": "", "stock": 4})

    def test_errors_name_the_line(self):
        p = self.d / "bad.txt"
        p.write_text("卡栏: 伊内丝\n100 部署 伊内丝 4,3 右\n90 技能 4,3\n", encoding="utf-8")
        with self.assertRaises(AX.AxisError) as cm:
            AX.load(p, self.names)
        self.assertIn("第 3 行", str(cm.exception))
        self.assertIn("时间倒退", str(cm.exception))

    def test_engine_json_roundtrip(self):
        ops = {"ops": [{"frame": 6, "op": "spawn", "card": "char_4087_ines", "row": 3, "col": 4, "direction": 1, "id": "a"},
                       {"frame": 439, "op": "spawn", "card": "char_4228_closur", "row": 3, "col": 3, "direction": 0, "id": "b"},
                       {"frame": 439, "op": "spawn", "card": "token_10066_closur_ourbase", "row": 6, "col": 2, "id": "c", "after_prev": True},
                       {"frame": 290, "op": "skill", "row": 3, "col": 4, "id": "d", "retry": 120},
                       {"frame": 632, "op": "withdraw", "row": 6, "col": 2, "id": "e"}]}
        p = self.d / "e.json"
        p.write_text(json.dumps(ops), encoding="utf-8")
        ax = AX.load(p, self.names)
        self.assertEqual([s.frame for s in ax.steps], [6, 290, 439, 439, 632])
        self.assertEqual(ax.steps[2].card, "char_4228_closur")       # 同帧保持原顺序
        self.assertIn(AX.TODO_MARK, ax.steps[1].note)
        self.assertNotIn(AX.TODO_MARK, ax.steps[0].note)
        ax.bar = ["char_4087_ines", "char_4228_closur"]
        ax.tokens = {"token_10066_closur_ourbase": {"owner": "char_4228_closur", "stock": 1}}
        t = self.d / "e.txt"
        t.write_text(AX.dump_text(ax, self.names), encoding="utf-8")
        back = AX.load(t, self.names)
        key = lambda a: [(s.frame, s.op, s.col, s.row, s.card, s.direction) for s in a.steps]  # noqa: E731
        self.assertEqual(key(back), key(ax))
        self.assertEqual(back.tokens, ax.tokens)

    def test_pause_action(self):
        """暂停（简体 / 繁体）只写时间；文本、表格都认，报轴提示“暂停”，检查不拿它查格子和卡栏。"""
        from arkautoplay.caller import call_lines
        from arkautoplay.cli import check_axis, load_stage
        p = self.d / "p.txt"
        p.write_text("卡栏: 伊内丝\n6 部署 伊内丝 4,3 右\n10秒0帧 暂停  # 看一眼\n同帧 暫停\n+30 技能 4,3\n", encoding="utf-8")
        ax = AX.load(p, self.names)
        s = ax.steps
        self.assertEqual([x.op for x in s], ["deploy", "pause", "pause", "skill"])
        self.assertEqual((s[1].frame, s[1].col, s[1].note), (300, None, "看一眼"))
        self.assertEqual(s[1].log_line(self.names), "[3] 10秒0帧 - 暂停")
        self.assertEqual(s[2].text(), "暂停")
        self.assertEqual(check_axis(ax, load_stage(ax.level_id), self.names)[0], [])
        self.assertEqual(call_lines(ax, self.names)[1], (300, ["暂停", "暂停"]))
        back = self.d / "back.txt"                                                    # 转回文本再读，一样
        back.write_text(AX.dump_text(ax, self.names), encoding="utf-8")
        self.assertEqual([(x.frame, x.op) for x in AX.load(back, self.names).steps], [(x.frame, x.op) for x in s])
        for bad in ("10 暂停 D5\n", "10 暂停 卡位2\n"):
            p.write_text("卡栏: 伊内丝\n" + bad, encoding="utf-8")
            with self.assertRaises(AX.AxisError):
                AX.load(p, self.names)
        c = self.d / "p.csv"
        c.write_text("卡栏,伊内丝\n时间,动作,干员,位置,朝向,备注\n6,部署,伊内丝,D5,右,\n300,暂停,,,,看一眼\n", encoding="utf-8")
        st = AX.load(c, self.names).steps[1]
        self.assertEqual((st.op, st.frame, st.note, st.log_line()), ("pause", 300, "看一眼", "[4] 300 - 暂停"))
        c.write_text("卡栏,伊内丝\n时间,动作,干员,位置,朝向\n300,暂停,,D5,\n", encoding="utf-8")
        with self.assertRaises(AX.AxisError):
            AX.load(c, self.names)

    def test_take_action(self):
        """拿取 / 抓取：格子、卡位N、干员名三选一；多写、少写、写朝向都报错。文本、表格都认，转回文本一样。"""
        from arkautoplay.caller import call_lines
        p = self.d / "t.txt"
        p.write_text("卡栏: 伊内丝 可露希尔\n6 部署 伊内丝 D5 右\n10 拿取 D5  # 看血\n20 抓取 卡位2\n30 拿取 可露\n",
                     encoding="utf-8")
        ax = AX.load(p, self.names)
        s = ax.steps
        self.assertEqual([x.op for x in s], ["deploy", "take", "take", "take"])
        self.assertEqual([x.take_kind() for x in s[1:]], ["tile", "slot", "card"])
        self.assertEqual((s[1].col, s[1].row, s[1].note), (s[0].col, s[0].row, "看血"))
        self.assertEqual((s[2].slot, s[2].card, s[3].card), (1, None, self.names.resolve("可露希尔")))
        self.assertEqual([x.log_line(self.names) for x in s[1:]],
                         ["[3] 10 - 拿取 D5", "[4] 20 - 拿取 卡位2", "[5] 30 - 拿取 可露"])
        self.assertEqual(s[3].text(self.names), "拿取 可露希尔")
        self.assertEqual([t for _, t in call_lines(ax, self.names)[1:]], [["拿取 D5"], ["拿取 右数第2张"], ["拿取 可露希尔"]])
        back = self.d / "tb.txt"
        back.write_text(AX.dump_text(ax, self.names), encoding="utf-8")
        key = lambda a: [(x.frame, x.op, x.col, x.row, x.slot, x.card) for x in a.steps]  # noqa: E731
        self.assertEqual(key(AX.load(back, self.names)), key(ax))
        for bad in ("10 拿取\n", "10 拿取 伊内丝 卡位2\n", "10 拿取 D5 卡位1\n", "10 拿取 D5 右\n", "10 拿取 伊内丝 可露\n"):
            p.write_text("卡栏: 伊内丝\n" + bad, encoding="utf-8")
            with self.assertRaises(AX.AxisError, msg=bad):
                AX.load(p, self.names)
        c = self.d / "t.csv"
        c.write_text("卡栏,伊内丝\n时间,动作,干员,位置,朝向,卡位\n10,拿取,,D5,,\n20,抓取,,,,2\n30,拿取,伊内丝,,,\n", encoding="utf-8")
        self.assertEqual([x.take_kind() for x in AX.load(c, self.names).steps], ["tile", "slot", "card"])
        for bad in ("10,拿取,伊内丝,D5,,\n", "10,拿取,,,,\n", "10,拿取,,D5,右,\n"):
            c.write_text("卡栏,伊内丝\n时间,动作,干员,位置,朝向,卡位\n" + bad, encoding="utf-8")
            with self.assertRaises(AX.AxisError, msg=bad):
                AX.load(c, self.names)

    def test_log_line(self):
        """执行时的日志行：[行号] 时间原文 - 动作 对象 格子原文 - 朝向（没有的部分不写）。"""
        p = self.d / "l.txt"
        p.write_text("卡栏: 伊内丝 可露希尔\n召唤: 指挥中心=可露希尔:1\n别名: 小伊=伊内丝\n\n6 部署 小伊 4,3 右\n9秒20帧 技能 4,3\n"
                     "00:14:19 部署 可露希尔 D4 上\n同帧 部署 指挥中心 G3\n+15 撤退 G3\n+1 技能 伊内丝 4,3\n", encoding="utf-8")
        s = AX.load(p, self.names).steps
        self.assertEqual(s[0].card, "char_4087_ines")
        self.assertEqual(s[0].log_line(self.names), "[5] 6 - 部署 小伊 4,3 - 右")      # 对象照轴里写的（别名不换成全名）
        self.assertEqual(s[1].log_line(self.names), "[6] 9秒20帧 - 技能 4,3")          # 轴里没写对象：不写
        self.assertEqual(s[2].log_line(self.names), "[7] 00:14:19 - 部署 可露希尔 D4 - 上")
        self.assertEqual(s[3].log_line(self.names), "[8] 同帧 - 部署 指挥中心 G3")
        self.assertEqual(s[4].log_line(self.names), "[9] +15 - 撤退 G3")
        self.assertEqual(s[5].log_line(self.names), "[10] +1 - 技能 伊内丝 4,3")
        c = self.d / "l.csv"                                                          # 表格：分秒帧三列拼回原文
        c.write_text("卡栏,伊内丝\n分,秒,帧,动作,干员,位置,朝向\n0,14,18,部署,伊内丝,D5,右\n", encoding="utf-8")
        self.assertEqual(AX.load(c, self.names).steps[0].log_line(self.names), "[3] 0分14秒18帧 - 部署 伊内丝 D5 - 右")
        st = AX.Step(439, "retreat", 2, 6, line=5)                                    # 引擎 JSON：没有原文，用秒表写法和 (列,行)
        self.assertEqual(st.log_line(), f"[5] {AX.fmt_time(439)} - 撤退 (2,6)")
        st = AX.Step(6, "deploy", 4, 3, "char_4087_ines", "right", line=1)           # 对象用卡名
        self.assertEqual(st.log_line(self.names), f"[1] {AX.fmt_time(6)} - 部署 伊内丝 (4,3) - 右")


class CardSlot(unittest.TestCase):
    """部署步可以写“卡位N”（这一步暂停时这张卡在卡栏里从右数第几张，最右边是 1）。可不写。"""

    def setUp(self):
        self.names = Names.default()
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def load(self, name, text):
        p = self.d / name
        p.write_text(text, encoding="utf-8")
        return AX.load(p, self.names)

    HEAD = "卡栏: 伊内丝 可露希尔 望\n召唤: 棋子=望:9\n"

    def test_text_forms(self):
        ax = self.load("a.txt", self.HEAD
                       + "6 部署 伊内丝 4,3 右 卡位3\n"
                       + "40 部署 可露希尔 D4 卡位:2 上\n"
                       + "50 部署 望 slot=1 F7 下\n"
                       + "60 部署 棋子 E5 卡位 1      # 注释里写 卡位9 不算\n"
                       + "70 部署 棋子 E6 卡位：右数第2张\n"
                       + "80 部署 棋子 E4\n"
                       + "90 技能 4,3\n")
        self.assertEqual([s.slot for s in ax.steps], [2, 1, 0, 0, 1, None, None])        # 存的是右数第几张、从 0 数
        self.assertEqual([(s.col, s.row, s.direction) for s in ax.steps[:3]],
                         [(4, 3, "right"), (3, 3, "up"), (6, 5, "down")])               # 卡位写在哪都不影响别的列
        self.assertEqual(ax.steps[0].text(self.names), "部署 伊内丝 (4,3) 右 卡位3")
        self.assertEqual(ax.steps[5].text(self.names), "部署 棋子 (3,4)")

    def test_text_errors(self):
        for body, word in (("6 部署 伊内丝 4,3 右 卡位0\n", "最右边那张是 1"),
                           ("6 部署 伊内丝 4,3 右 卡位99\n", "最右边那张是 1"),
                           ("6 部署 伊内丝 4,3 右 卡位2 卡位3\n", "写了两次"),
                           ("6 部署 伊内丝 4,3 右 卡位\n", "看不懂"),
                           ("6 部署 伊内丝 4,3 右\n9 技能 4,3 卡位1\n", "只有部署")):
            with self.assertRaises(AX.AxisError) as cm:
                self.load("b.txt", self.HEAD + body)
            self.assertIn(word, str(cm.exception))

    def test_table_column(self):
        ax = self.load("c.csv", "卡栏,伊内丝 可露希尔\n时间,动作,干员,位置,朝向,卡位,备注\n"
                                '6,部署,伊内丝,"4,3",右,2,\n9秒20帧,技能,,"4,3",,,开技能\n00:14:18,部署,可露希尔,D4,上,右数第1张,\n')
        self.assertEqual([s.slot for s in ax.steps], [1, None, 0])
        for row, word in (('9,技能,,"4,3",,1,\n', "只有部署"), ('9,部署,可露希尔,D4,上,最左,\n', "卡位看不懂")):
            with self.assertRaises(AX.AxisError) as cm:
                self.load("d.csv", "卡栏,伊内丝 可露希尔\n时间,动作,干员,位置,朝向,卡位,备注\n" + row)
            self.assertIn(word, str(cm.exception))

    def test_dump_roundtrip(self):
        ax = self.load("a.txt", self.HEAD + "6 部署 伊内丝 4,3 右 卡位3\n40 部署 可露希尔 D4 上\n")
        text = AX.dump_text(ax, self.names)
        self.assertIn("卡位3", text)
        back = self.load("e.txt", text)
        self.assertEqual([s.slot for s in back.steps], [2, None])
        plain = self.load("f.txt", self.HEAD + "6 部署 伊内丝 4,3 右\n")
        self.assertNotIn("卡位", AX.dump_text(plain, self.names))                          # 没写卡位的轴，转出来和以前一样


class AuditFull2(unittest.TestCase):
    """第二次全量审计（2026-12-09）C07、C15 里采纳的几处。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def load(self, name, text):
        p = Path(self.tmp.name) / name
        p.write_text(text, encoding="utf-8")
        return AX.load(p, Names.default())

    def test_alias_works_wherever_it_is_written(self):
        """《轴格式说明》的设置表里“别名”排在“卡栏”后面，照着写以前外号不生效、check 直接报错。"""
        want = Names.default().resolve("凯尔希·思衡托")
        ax = self.load("a.txt", "卡栏: 老凯\n别名: 老凯=凯尔希·思衡托\n10 部署 老凯 4,3 右\n")
        self.assertEqual(ax.bar, [want])
        self.assertEqual(ax.steps[0].card, want)
        ax = self.load("a.csv", "卡栏,老凯\n别名,老凯=凯尔希·思衡托\n时间,动作,干员,位置,朝向\n10,部署,老凯,\"4,3\",右\n")
        self.assertEqual((ax.bar, ax.steps[0].card), ([want], want))

    def test_alias_without_equals_is_an_error(self):
        with self.assertRaises(AX.AxisError) as cm:
            self.load("b.txt", "别名: 老凯\n卡栏: 伊内丝\n10 部署 伊内丝 4,3 右\n")
        self.assertIn("外号=正式名字", str(cm.exception))

    def test_split_time_columns_are_range_checked(self):
        head = "卡栏,伊内丝\n分,秒,帧,动作,干员,位置,朝向\n"
        ax = self.load("ok.csv", head + '0,14,18,部署,伊内丝,"4,3",右\n')
        self.assertEqual(ax.steps[0].frame, AX.parse_time("14秒18帧", None))
        for row in ('20,99,5,部署,伊内丝,"4,3",右\n', '-1,10,5,部署,伊内丝,"4,3",右\n', '99,10,5,部署,伊内丝,"4,3",右\n'):
            with self.assertRaises(AX.AxisError, msg=row):
                self.load("bad.csv", head + row)

    def test_broken_json_is_an_axis_error(self):
        with self.assertRaises(AX.AxisError) as cm:
            self.load("broken.json", '{"ops": [')
        self.assertIn("不是完整的 JSON", str(cm.exception))


class Dot1211(unittest.TestCase):
    def test_the_axis_file_is_read_once_and_hashed_from_those_bytes(self):
        """以前解析完又读一遍文件算哈希：中间文件被另存的话，明细里的哈希说的就不是解析的那份。现在只读一次。"""
        import hashlib
        from unittest import mock
        names = Names.default()
        cases = {"a.txt": "卡栏: 伊内丝\n6 部署 伊内丝 D5 右\n",
                 "a.csv": "卡栏,伊内丝\n时间,动作,干员,位置,朝向\n6,部署,伊内丝,D5,右\n"}
        for name, text in cases.items():
            with tempfile.TemporaryDirectory() as d:
                p = Path(d) / name
                p.write_text(text, encoding="utf-8")
                want = hashlib.sha256(p.read_bytes()).hexdigest()
                reads = []
                rb, rt = Path.read_bytes, Path.read_text

                def read_bytes(self):
                    reads.append(self.name)
                    return rb(self)

                def read_text(self, *a, **k):
                    reads.append(self.name)
                    return rt(self, *a, **k)
                with mock.patch.object(Path, "read_bytes", read_bytes), mock.patch.object(Path, "read_text", read_text):
                    ax = AX.load(p, names)
                self.assertEqual(reads.count(name), 1, (name, reads))
                self.assertEqual(ax.sha256, want)
                self.assertEqual(len(ax.steps), 1)
                self.assertEqual(len(AX.load_text(p, names).steps) if name.endswith(".txt") else 1, 1)   # 直接调各自的读法照旧能用


if __name__ == "__main__":
    unittest.main()
