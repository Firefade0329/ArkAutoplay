"""打包日志（pack-logs）：只拿选中的那几次运行、那段时间的截图、明细里点名的轴和停下证据；文本里的本机路径换成占位符。"""
import json
import os
import stat
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from arkautoplay import feedback  # noqa: E402


def stamp(t):
    return time.strftime("%Y%m%d-%H%M%S", time.localtime(t))


class PackLogs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "某个文件夹" / "ArkAutoplay_work"
        (self.root / "logs").mkdir(parents=True)
        (self.root / "shots").mkdir()
        self.axis = Path(self.tmp.name) / "某个文件夹" / "轴.csv"
        self.axis.write_text("卡栏,伊内丝\n时间,动作,干员,位置,朝向\n6,部署,伊内丝,D5,右\n", encoding="utf-8")
        now = time.time()
        self.old = self.make_run("live", now - 3600, 40, stop_shot=False)
        self.new = self.make_run("live", now - 300, 45, stop_shot=True)
        self.touch(self.root / "shots" / "stray.png", now - 2000)                    # 两次运行之间存的图：哪次都不算
        (self.root / "side_pose.json").write_text(json.dumps({"from": str(self.root / "shots" / "calib.png")}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def touch(p, t, data=b"\x89PNG fake"):
        p.write_bytes(data)
        os.utime(p, (t, t))

    def make_run(self, mode, start, seconds, stop_shot):
        stem = f"run-{stamp(start)}-{mode}"
        end = start + seconds
        shot = self.root / "shots" / f"{stem[-11:-5]}_stop.png"
        rep = {"result": "停止", "axis": str(self.axis), "evidence": {}}
        if stop_shot:
            rep["evidence"] = {"screenshot": str(shot), "clock_trace": str(shot.with_name(shot.stem + "_clock.json"))}
            self.touch(shot, end + 1)
            self.touch(Path(rep["evidence"]["clock_trace"]), end + 2, json.dumps([{"F": 851}]).encode())
        self.touch(self.root / "shots" / f"{stem}_card_6.png", start + 5)
        txt = self.root / "logs" / f"{stem}.txt"
        txt.write_text(f"08:53:32 用侧视标定 {self.root}\\side_pose.json\n结果：停止\n", encoding="utf-8")
        js = self.root / "logs" / f"{stem}.json"
        js.write_text(json.dumps(rep, ensure_ascii=False), encoding="utf-8")
        for p in (txt, js):
            os.utime(p, (end, end))
        return stem

    def names(self, res):
        with zipfile.ZipFile(res["zip"]) as z:
            return sorted(z.namelist())

    def test_latest_run_only(self):
        res = feedback.pack(self.root, label="第 6 组停下")
        self.assertEqual(res["runs"], [self.new])
        names = self.names(res)
        self.assertEqual([n for n in names if n.startswith("logs/")], [f"logs/{self.new}.json", f"logs/{self.new}.txt"])
        shots = [n for n in names if n.startswith("shots/")]
        self.assertEqual(len(shots), 3, shots)                                       # 这次的拖卡截图、停下截图、时钟记录
        self.assertFalse(any("stray" in n or self.old in n for n in names), names)
        self.assertIn("axis/轴.csv", names)
        self.assertIn("work/side_pose.json", names)
        self.assertIn("说明.txt", names)
        self.assertEqual(res["missing"], [])
        with zipfile.ZipFile(res["zip"]) as z:
            text = "\n".join(z.read(n).decode("utf-8") for n in names if n.endswith((".txt", ".json", ".csv")))
        self.assertNotIn("某个文件夹", text)                                           # 本机路径换成了占位符（三种斜杠写法）
        self.assertIn("<工作目录>", text)
        self.assertIn("第 6 组停下", text)
        self.assertEqual(res["zip"].parent, self.root)

    def test_run_folder_of_shots(self):
        """实战的截图在 shots/<运行名>/ 里，停下截图（明细里也点了名）不重复放。"""
        now = time.time()
        stem = f"run-{stamp(now - 60)}-live"
        own = self.root / "shots" / stem
        own.mkdir()
        stop = own / "120000_stop.png"
        for p in (own / "115900_card_6.png", own / "115930_select_0.png", stop):
            self.touch(p, now - 3000)                     # 修改时间不在这次运行里也算：文件夹名说了是哪次
        js = self.root / "logs" / f"{stem}.json"
        js.write_text(json.dumps({"result": "停止", "evidence": {"screenshot": str(stop)}}), encoding="utf-8")
        (self.root / "logs" / f"{stem}.txt").write_text("结果：停止\n", encoding="utf-8")
        res = feedback.pack(self.root)
        self.assertEqual(res["runs"], [stem])
        self.assertEqual([n for n in self.names(res) if n.startswith("shots/")],
                         [f"shots/{stem}/115900_card_6.png", f"shots/{stem}/115930_select_0.png", f"shots/{stem}/120000_stop.png"])

    def test_restart_command_logs_and_menu_picture_are_packed(self):
        """命令行单独重开也要能打包发回来：日志、明细，和没认出菜单时存的那张图。"""
        stem = f"run-{stamp(time.time())}-restart"
        own = self.root / "shots" / stem
        own.mkdir()
        (own / "120000_restart_menu.png").write_bytes(b"png")
        (self.root / "logs" / f"{stem}.json").write_text('{"result": "重开停止"}', encoding="utf-8")
        (self.root / "logs" / f"{stem}.txt").write_text("结果：重开停止\n", encoding="utf-8")
        res = feedback.pack(self.root)
        self.assertEqual(res["runs"], [stem])
        self.assertLessEqual({f"logs/{stem}.json", f"logs/{stem}.txt", f"shots/{stem}/120000_restart_menu.png"}, set(self.names(res)))

    def test_prune_keeps_the_latest_five_runs(self):
        """用户 2026-12-16：截图只留最近 5 次实战的，多的不出声删掉；shots/ 根下的文件、别的文件夹不动。"""
        shots = self.root / "shots"
        stems = [f"run-20261216-1{i:02d}000-live" for i in range(8)]
        for s in stems:
            (shots / s).mkdir()
            (shots / s / "120000_stop.png").write_bytes(b"png")
            (shots / s / "120000_stop_clock.json").write_bytes(b"[]")
            (shots / s / "115900_deploy_7.png").write_bytes(b"png")
            (self.root / "logs" / f"{s}.json").write_bytes(b"{}")
        (shots / "我的截图").mkdir()
        feedback.prune_shots(shots)
        self.assertEqual(sorted(p.name for p in shots.iterdir() if p.is_dir()), sorted(stems[3:] + ["我的截图"]))
        self.assertTrue((shots / "stray.png").is_file())
        feedback.prune_shots(shots / "没有这个文件夹")     # 文件夹不在：不出错

    def test_prune_leaves_unrelated_and_mixed_folders_intact(self):
        shots = self.root / "shots"
        for name in ("run-20261216-103000-live-备份", "run-20261216-103000-dry", "run-20261216-103000-live", self.new, self.old):
            folder = shots / name
            folder.mkdir()
            (folder / "103005_error.png").write_bytes(b"png")
        (shots / self.new / "x.png").write_bytes(b"other")
        (shots / self.old / "子目录").mkdir()
        before = set(shots.rglob("*"))
        feedback.prune_shots(shots, keep=0)
        self.assertEqual(before, set(shots.rglob("*")))

    def test_only_known_shots_and_traces_in_the_selected_run_are_packed(self):
        shots = self.root / "shots"
        own = shots / self.new
        own.mkdir()
        keep = ("101510_cardbar.png", "101511_side.png", "101512_swipe_8.png", "101512_deploy_12.png", "101513_menu_1.png", "101513_restart_menu.png",
                "101514_crash.png", "101514_crash_clock.json")
        end = (self.root / "logs" / f"{self.new}.json").stat().st_mtime
        for name in (*keep, "private.png", "101514_other.json", "101512_deploy_.png", "101512_deploy_x.png"):
            self.touch(own / name, end)
        for name in ("private.txt", "shot_101510.png", "calib_101511_grid.png", "101512_select_mouse.png"):
            self.touch(shots / name, end)
        outside = self.root / "101514_stop.png"
        outside.write_bytes(b"other")
        self.patch_report(self.new, evidence={"screenshot": str(outside), "clock_trace": str(own / keep[-1])})
        files = self.names(feedback.pack(self.root))
        self.assertEqual(sorted(n for n in files if n.startswith(f"shots/{self.new}/")), sorted(f"shots/{self.new}/{p}" for p in keep))
        self.assertNotIn("shots/private.txt", files)
        self.assertNotIn("shots/101514_stop.png", files)
        for name in ("shot_101510.png", "calib_101511_grid.png", "101512_select_mouse.png"):
            self.assertIn(f"shots/{name}", files)
        files = self.names(feedback.pack(self.root, shots=False))
        self.assertEqual([n for n in files if n.startswith("shots/")], [f"shots/{self.new}/{keep[-1]}"])

    def test_shot_links_are_neither_packed_nor_pruned(self):
        own = self.root / "shots" / self.new
        own.mkdir()
        shot = own / "120000_stop.png"
        shot.hardlink_to(self.axis)
        self.patch_report(self.new, evidence={"screenshot": str(shot)})
        self.assertNotIn(f"shots/{self.new}/{shot.name}", self.names(feedback.pack(self.root)))
        feedback.prune_shots(own.parent, keep=0)
        self.assertTrue(shot.exists())

    def test_missing_run_folder_still_lists_its_evidence(self):
        shot = self.root / "shots" / self.new / "120000_stop.png"
        self.patch_report(self.new, evidence={"screenshot": str(shot)})
        self.assertEqual(feedback.pack(self.root)["missing"], [str(shot)])

    def test_windows_reparse_points_are_neither_packed_nor_pruned(self):
        own = self.root / "shots" / self.new
        own.mkdir()
        shot = own / "120000_stop.png"
        shot.write_bytes(b"png")
        self.patch_report(self.new, evidence={"screenshot": str(shot)})
        # 只模拟重解析点标志，测试不需要创建目录联接或取得符号链接权限。
        original = Path.lstat
        for linked in (own.parent, own, shot):
            def fake_lstat(p):
                info = original(p)
                if p == linked:
                    return mock.Mock(st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT, st_mode=info.st_mode, st_nlink=1)
                return info
            with self.subTest(linked=linked.name), mock.patch.object(Path, "lstat", fake_lstat):
                self.assertNotIn(f"shots/{self.new}/{shot.name}", self.names(feedback.pack(self.root)))
                feedback.prune_shots(own.parent, keep=0)
                self.assertTrue(shot.exists())

    def test_note_typed_by_the_user_is_scrubbed_too(self):
        """Dot 2026-12-11 B3：面板“打包日志”里人填的那句说明以前原样写进包，贴了路径就带出去了。"""
        res = feedback.pack(self.root, label="第 6 组停下，截图另存在 E:\\私人\\攻略组\\截图.png 了")
        with zipfile.ZipFile(res["zip"]) as z:
            text = z.read("说明.txt").decode("utf-8")
        self.assertIn("第 6 组停下", text)
        self.assertNotIn("私人", text)
        self.assertNotIn("攻略组", text)
        self.assertNotIn("E:\\", text)

    def test_paths_outside_the_named_folders_do_not_leak(self):
        """第二次全量审计 C04：面板设置里记着上次载入的轴（可以在任何文件夹）；轴可以是任何后缀；工作目录里
        别人放的 .json 不该带走；相对路径的轴不该把正文里的普通词换掉。"""
        elsewhere = Path(self.tmp.name) / "另一个私人文件夹"
        elsewhere.mkdir()
        third = Path(self.tmp.name) / "第三个文件夹"                                    # 面板上次载入的轴在别处，这次打包的运行没用它
        (self.root / "panel.json").write_text(json.dumps({"axis": str(third / "别的轴.txt"), "stop_key": "p"},
                                                         ensure_ascii=False), encoding="utf-8")
        (self.root / "my_notes.json").write_text(json.dumps({"note": "X:\\不相干\\memo.txt"}, ensure_ascii=False), encoding="utf-8")
        odd = elsewhere / "我的轴.axis"                                                # 不是 .txt / .csv 的轴
        odd.write_text(f"# 原表在 {elsewhere}\\表.xlsx\n卡栏: 伊内丝\n6 部署 伊内丝 D5 右\n", encoding="utf-8")
        now = time.time()
        stem = f"run-{stamp(now - 60)}-live"
        (self.root / "logs" / f"{stem}.txt").write_text("见 examples 文件夹里的说明；截图在 D:/Shots Folder/a.png\n", encoding="utf-8")
        (self.root / "logs" / f"{stem}.json").write_text(json.dumps({"result": "完成", "axis": str(odd)}, ensure_ascii=False),
                                                           encoding="utf-8")
        rel = f"run-{stamp(now - 30)}-dry"
        (self.root / "logs" / f"{rel}.json").write_text(json.dumps({"result": "完成", "axis": "examples\\mini.txt"}), encoding="utf-8")
        res = feedback.pack(self.root, count=2, out=Path(self.tmp.name) / "leak.zip")
        names = self.names(res)
        self.assertIn("work/panel.json", names)
        self.assertNotIn("work/my_notes.json", names)                                # 不是这个程序写的文件不带
        self.assertIn("axis/我的轴.axis", names)
        with zipfile.ZipFile(res["zip"]) as z:
            text = {n: z.read(n).decode("utf-8") for n in names if not n.endswith(".png")}
        everything = "\n".join(text.values())
        self.assertNotIn("另一个私人文件夹", everything)
        self.assertNotIn("第三个文件夹", everything)
        self.assertNotIn("某个文件夹", everything)
        self.assertEqual(json.loads(text["work/panel.json"])["axis"], "<本机路径>别的轴.txt")   # 还是合法的 JSON，只留文件名
        self.assertIn("<轴所在目录>", text["axis/我的轴.axis"])
        self.assertIn("见 examples 文件夹里的说明", text[f"logs/{stem}.txt"])           # 普通词没被换掉
        self.assertIn("<本机路径>Shots", text[f"logs/{stem}.txt"])                     # 没点到名的盘符路径：兜底，只留最后一段

    def test_panel_axis_from_another_run_keeps_only_the_filename(self):
        panel = self.root / "panel.json"
        for folder in ("E:/Other Folder/没打包的目录", r"\\server\Other Folder\没打包的目录", "上次的轴/没打包的目录"):
            with self.subTest(folder=folder):
                raw = json.dumps({"axis": folder + "/别的 轴.txt", "ui": 90}, ensure_ascii=False)
                panel.write_text(raw, encoding="utf-8")
                with zipfile.ZipFile(feedback.pack(self.root)["zip"]) as z:
                    data = json.loads(z.read("work/panel.json"))
                    self.assertEqual(data, {"axis": "<本机路径>别的 轴.txt", "ui": 90})
                self.assertEqual(panel.read_text(encoding="utf-8"), raw)

    def test_unreadable_panel_is_not_sent_verbatim(self):
        (self.root / "panel.json").write_bytes(b'{"axis":"private folder/')
        files = self.names(feedback.pack(self.root))
        self.assertNotIn("work/panel.json", files)
        self.assertIn(f"logs/{self.new}.txt", files)

    def test_only_run_logs_count_and_no_other_extensions_are_packed(self):
        logs = self.root / "logs"
        for name in ("panel-console.txt", "notes.txt", "private.json", self.new + ".png"):
            (logs / name).write_text("unrelated", encoding="utf-8")
        self.assertEqual([r["stem"] for r in feedback.list_runs(self.root)], [self.new, self.old])
        res = feedback.pack(self.root, count=3, shots=False)
        with zipfile.ZipFile(res["zip"]) as z:
            self.assertNotIn(f"logs/{self.new}.png", z.namelist())
            self.assertFalse(any(b"unrelated" in z.read(n) for n in z.namelist()))

    def test_text_only_runs_and_step_tests_still_count(self):
        logs = self.root / "logs"
        for name in ("run-20261209-101010-dry.txt", "run-20261209-101011-watch.json", "step-test-20261209-101012.json"):
            (logs / name).write_text("{}", encoding="utf-8")
        names = self.names(feedback.pack(self.root, count=5))
        self.assertIn("logs/run-20261209-101010-dry.txt", names)
        self.assertIn("logs/run-20261209-101011-watch.json", names)
        self.assertIn("logs/step-test-20261209-101012.json", names)

    def test_always_on_watch_logs_do_not_push_real_runs_out(self):
        """PR #5 以后小窗开着就在报轴，点一次 Auto、改一次偏移都换一份报轴日志：不占“最近几次”的名额，只带最近一份。"""
        import os
        logs = self.root / "logs"
        base = max(p.stat().st_mtime for p in logs.iterdir())
        for i in range(6):
            p = logs / f"run-20261222-10101{i}-watch.txt"
            p.write_text("报轴", encoding="utf-8")
            os.utime(p, (base + 60 + i, base + 60 + i))
        newest = "run-20261222-101015-watch"
        self.assertEqual(feedback.pack(self.root, count=2, shots=False)["runs"], [newest, self.new, self.old])
        self.assertEqual(feedback.pack(self.root, shots=False)["runs"], [newest, self.new])
        res = feedback.pack(self.root, run="20261222-10101", shots=False)      # 点名要的照给
        self.assertEqual(len(res["runs"]), 6)

    def test_log_links_and_linked_settings_are_not_packed(self):
        logs = self.root / "logs"
        js = logs / f"{self.new}.json"
        original = Path.lstat

        def fake_lstat(p):
            info = original(p)
            if p in (js, self.root / "side_pose.json"):
                return mock.Mock(st_file_attributes=0, st_mode=info.st_mode, st_nlink=2)
            return info

        with mock.patch.object(Path, "lstat", fake_lstat):
            names = self.names(feedback.pack(self.root))
            self.assertIn(f"logs/{self.new}.txt", names)
            self.assertNotIn(f"logs/{self.new}.json", names)
            self.assertNotIn("work/side_pose.json", names)

    def test_count_run_filter_and_no_shots(self):
        res = feedback.pack(self.root, count=2, out=Path(self.tmp.name) / "two.zip")
        self.assertEqual(res["runs"], [self.new, self.old])
        res = feedback.pack(self.root, run=self.old[4:19], shots=False, out=Path(self.tmp.name) / "old.zip")
        self.assertEqual(res["runs"], [self.old])
        self.assertEqual([n for n in self.names(res) if n.startswith("shots/")], [])
        with self.assertRaises(FileNotFoundError):
            feedback.pack(self.root, run="19990101")

    def test_run_filter_packs_every_match(self):
        """队友真机：按时间段筛（--run 20261209-110）筛出 10 次，却只打了最新 1 次。现在筛出几次打几次。"""
        res = feedback.pack(self.root, run="-live", out=Path(self.tmp.name) / "all.zip")
        self.assertEqual((res["runs"], res["matched"]), ([self.new, self.old], 2))
        res = feedback.pack(self.root, run="-live", count=1, out=Path(self.tmp.name) / "one.zip")   # 说了要几次就几次
        self.assertEqual((res["runs"], res["matched"]), ([self.new], 2))
        with mock.patch.object(feedback, "RUN_MATCH_MAX", 1):                                       # 筛出太多：只打上限那么多
            res = feedback.pack(self.root, run="-live", out=Path(self.tmp.name) / "cap.zip")
        self.assertEqual((res["runs"], res["matched"]), ([self.new], 2))
        res = feedback.pack(self.root, out=Path(self.tmp.name) / "latest.zip")                      # 不筛：还是最近 1 次
        self.assertEqual(res["runs"], [self.new])

    def patch_report(self, stem, **changes):
        """改一次运行的明细（不动它的修改时间，免得打乱新旧顺序）。"""
        js = self.root / "logs" / f"{stem}.json"
        st = js.stat()
        rep = json.loads(js.read_text(encoding="utf-8"))
        rep.update(changes)
        js.write_text(json.dumps(rep, ensure_ascii=False), encoding="utf-8")
        os.utime(js, (st.st_atime, st.st_mtime))

    def readme(self, res):
        with zipfile.ZipFile(res["zip"]) as z:
            return z.read("说明.txt").decode("utf-8")

    def test_no_shots_leaves_out_the_stop_screenshot_too(self):
        """Dot 2026-12-09 第 2 条：--no-shots 时明细里点名的停下截图还是进了包。"""
        res = feedback.pack(self.root, shots=False, out=Path(self.tmp.name) / "noshots.zip")
        names = self.names(res)
        self.assertEqual([n for n in names if n.lower().endswith((".png", ".jpg", ".webp"))], [])
        self.assertEqual([n for n in names if n.startswith("shots/")], [f"shots/{self.new[-11:-5]}_stop_clock.json"])   # 时钟记录是文本，照放
        self.assertIn("--no-shots", self.readme(res))
        self.assertEqual(res["missing"], [])

    def test_same_named_axes_from_two_folders_are_both_packed(self):
        """Dot 2026-12-09 第 3 条：两次运行用了不同文件夹里同名的轴，以前包里只剩一份。"""
        other = Path(self.tmp.name) / "另一个文件夹" / "轴.csv"
        other.parent.mkdir()
        other.write_text("卡栏,望\n时间,动作,干员,位置,朝向\n9,部署,望,E4,上\n", encoding="utf-8")
        self.patch_report(self.old, axis=str(other))
        res = feedback.pack(self.root, count=2, out=Path(self.tmp.name) / "two-axes.zip")
        self.assertEqual([n for n in self.names(res) if n.startswith("axis/")], ["axis/2/轴.csv", "axis/轴.csv"])
        with zipfile.ZipFile(res["zip"]) as z:
            self.assertIn("伊内丝", z.read("axis/轴.csv").decode("utf-8"))            # 新的那次用的
            self.assertIn("望", z.read("axis/2/轴.csv").decode("utf-8"))             # 旧的那次用的
        self.assertTrue(any("axis/2/轴.csv" in x for x in res["run_notes"][self.old]), res["run_notes"])
        self.assertTrue(any("axis/轴.csv" in x for x in res["run_notes"][self.new]), res["run_notes"])
        text = self.readme(res)
        self.assertNotIn("另一个文件夹", text)
        self.assertNotIn("某个文件夹", text)

    def test_readme_says_each_runs_build_and_whether_its_axis_changed(self):
        """Dot 2026-12-09 第 3、4 条：说明里每次运行自己的程序版本；轴和当时读入的是不是同一份。旧日志没记的写明没记。"""
        import hashlib
        sha = hashlib.sha256(self.axis.read_bytes()).hexdigest()
        self.patch_report(self.new, build="0.1.0（提交 abc1234，打包于 2026-12-09 10:00）", axis_sha256=sha)
        res = feedback.pack(self.root, count=2, out=Path(self.tmp.name) / "ids.zip")
        new, old = res["run_notes"][self.new], res["run_notes"][self.old]
        self.assertIn("程序版本：0.1.0（提交 abc1234，打包于 2026-12-09 10:00）", new)
        self.assertTrue(any(x.startswith("轴：axis/轴.csv") and "读入时一样" in x for x in new), new)
        self.assertTrue(any(x.startswith("程序版本：") and "没记" in x for x in old), old)      # 旧版本写的日志：不冒充
        self.assertTrue(any(x.startswith("轴：") and "没记当时的哈希" in x for x in old), old)
        text = self.readme(res)
        self.assertIn("打包用的程序：", text.splitlines()[0])
        self.assertIn("提交 abc1234", text)
        self.axis.write_text(self.axis.read_text(encoding="utf-8") + "30,部署,望,E4,上\n", encoding="utf-8")   # 运行之后轴改了
        res = feedback.pack(self.root, out=Path(self.tmp.name) / "changed.zip")
        self.assertTrue(any("之后改过" in x for x in res["run_notes"][self.new]), res["run_notes"])

    def test_axis_saved_again_while_packing_is_not_called_unchanged(self):
        """Dot 2026-12-13 第 1 条：以前先读一遍算哈希、写包时又读一遍，中间编辑器自动保存，包里放的是新的、说明却写“一样”。"""
        import hashlib
        used = self.axis.read_bytes()
        self.patch_report(self.new, axis_sha256=hashlib.sha256(used).hexdigest())
        real = zipfile.ZipFile

        def save_then_zip(*a, **kw):                                                  # 开始写包的那一刻，编辑器把轴存成了别的内容
            if len(a) > 1 and a[1] == "w":
                self.axis.write_text("卡栏,望\n时间,动作,干员,位置,朝向\n9,部署,望,E4,上\n", encoding="utf-8")
            return real(*a, **kw)
        with mock.patch.object(feedback.zipfile, "ZipFile", save_then_zip):
            res = feedback.pack(self.root, out=Path(self.tmp.name) / "race.zip")
        self.assertTrue(any("读入时一样" in x for x in res["run_notes"][self.new]), res["run_notes"])
        with zipfile.ZipFile(res["zip"]) as z:
            self.assertEqual(z.read("axis/轴.csv"), used)                              # 说一样，放的就得是那一份

    def test_missing_files_are_listed_not_fatal(self):
        self.axis.unlink()
        res = feedback.pack(self.root)
        self.assertEqual(len(res["missing"]), 1)
        self.assertNotIn("axis/轴.csv", self.names(res))

    def test_cli(self):
        import contextlib
        import io
        from unittest import mock
        from arkautoplay import cli, paths
        buf = io.StringIO()
        with mock.patch.object(paths, "_work_root", self.root), contextlib.redirect_stdout(buf):
            self.assertEqual(cli.main(["pack-logs", "--list"]), 0)
            self.assertEqual(cli.main(["pack-logs", "--note", "试一下"]), 0)
        out = buf.getvalue()
        self.assertIn(self.new, out)
        self.assertIn("打好了", out)
        self.assertEqual(len(list(self.root.glob("ArkAutoplay-feedback-*.zip"))), 1)


if __name__ == "__main__":
    unittest.main()
