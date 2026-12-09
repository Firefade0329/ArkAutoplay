"""打包日志（pack-logs）：只拿选中的那几次运行、那段时间的截图、明细里点名的轴和停下证据；文本里的本机路径换成占位符。"""
import json
import os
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
