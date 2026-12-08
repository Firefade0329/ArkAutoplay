"""自检：不连游戏、不发输入。打包后的 exe 也能跑（ArkAutoplay-cli.exe selftest），用来确认打包没丢东西。"""
from __future__ import annotations

import tempfile
import time
from pathlib import Path

import numpy as np


def main():
    from arkautoplay import build_label
    print(f"ArkAutoplay {build_label()}", flush=True)
    results = []

    def check(cond, what):
        results.append(bool(cond))
        print(("通过  " if cond else "失败  ") + what, flush=True)

    def run(what, fn):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            check(False, f"{what}：{type(e).__name__}: {e}")

    from arkautoplay import imgio as IO

    def t_png():
        check(all(len(v) == 35 for v in IO._FONT_SRC.values()), "点阵字库")
        img = (np.arange(30 * 40 * 3) % 251).astype(np.uint8).reshape(30, 40, 3)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t.png"
            IO.write_png(img, p)
            check(np.array_equal(IO.read_png(p), img), "PNG 写了再读一致")
    run("PNG", t_png)

    def t_hud():
        from arkautoplay.hud import Hud
        check(Hud(1920, 1080, 100).cost_bar() == (1739, 1919, 814), f"1080p 界面 100% 费用条 {Hud(1920, 1080, 100).cost_bar()} = 费用尺测试值 (1739, 1919, 814)")
        check(Hud(1920, 1080, 90).cost_bar() == (1757, 1919, 840), f"1080p 界面 90% 费用条 {Hud(1920, 1080, 90).cost_bar()} = (1757, 1919, 840)")
    run("界面位置", t_hud)

    def t_axis():
        from arkautoplay import axis as AX
        check(AX.parse_time("9秒29帧", None) == 299 and AX.parse_time("10秒30帧", None) == 330 and AX.parse_time("11:00", None) == 331,
              "秒表换算：第 10 秒有 31 帧（10秒30帧 = 330，11秒0帧 = 331）")
        check(AX.parse_time("00:14:19", None) == AX.parse_time("14s19", None), "分:秒:帧 和 秒帧 一致")
        check(AX.parse_tile("D5") == (4, 3) and AX.parse_tile("(4,3)") == (4, 3) and AX.parse_tile("G6") == (5, 6), "格子写法 D5 = (4,3)、G6 = (5,6)")
        from arkautoplay.paths import DATA
        ex = DATA / "examples"
        for name in ("mini.txt", "mini.csv"):
            if (ex / name).exists():
                ax = AX.load(ex / name)
                check(len(ax.steps) >= 3, f"示例轴 {name} 读出 {len(ax.steps)} 步")
    run("轴", t_axis)

    def t_proj():
        from arkautoplay import camera as CAM
        from arkautoplay.cli import load_stage
        st = load_stage("level_crisis_v2_05-01")
        u, v = CAM.Projector(st, 1280, 720).tile(4, 1)
        check(abs(u - 490) < 15 and abs(v - 530) < 20, f"涤墨 (4,1) 普通视角投到 720p ({u:.0f},{v:.0f})，录像目测约 (490,530)")
        side = CAM.side_pose_guesses(st, 1920, 1080)[0]
        su, sv = CAM.Projector(st, 1920, 1080, side).tile(9, 4)
        check(np.isfinite(su) and 0 < su < 1920 and 0 < sv < 1080, f"侧视模型 (9,4) 投到 ({su:.0f},{sv:.0f})")
    run("投影", t_proj)

    def t_ruler():
        from arkautoplay.paths import setup_ruler_path
        setup_ruler_path()
        from ark_costruler.capture.replay import SyntheticScenario, SyntheticSealReplayBackend
        from ark_costruler.config import resolve_profile
        from ark_costruler.core.engine import RulerEngine
        prof = resolve_profile("pc_1080p", None)
        sc = SyntheticScenario(resolution=prof.native_resolution, full_px=prof.lut.native_full_px, start_oc=prof.lut.entry_offset,
                               total_ticks=240, hz=prof.capture.target_hz)
        be = SyntheticSealReplayBackend(sc, seal_roi=prof.seal_bar_roi, cost_roi=prof.cost_bar_roi)
        be.start()
        eng = RulerEngine(profile=prof, backend=be)
        frames = []
        for _ in range(200):
            snap = eng.tick()
            if snap is not None and snap.adjusted_total_frame is not None:
                frames.append(snap.adjusted_total_frame)
        be.stop()
        check(len(frames) > 50 and frames[-1] > frames[0], f"内置印章费用尺（合成录像）读出帧 {frames[0] if frames else None} → {frames[-1] if frames else None}")
    run("印章费用尺", t_ruler)

    def t_data():                                      # 打包丢了数据文件时，下面这些会悄悄变空（第四轮审计 F19）
        from arkautoplay.names import Names
        n = Names.default()
        check(len(n.table) > 0, f"卡名表 names.json 读出 {len(n.table)} 张卡")
        check(len(n.direction) > 0, f"选朝向表 build_direction.json 读出 {len(n.direction)} 张卡（空的话棋子这类卡会被划朝向）")
    run("数据文件", t_data)

    def t_profiles():
        from arkautoplay.paths import setup_ruler_path
        setup_ruler_path()
        from ark_costruler.config import resolve_profile
        from ark_costruler.core.engine import RulerEngine
        for name in ("pc_1080p", "pc_1440p"):
            prof = resolve_profile(name, None)
            lut, alt = RulerEngine._load_profile_luts(prof)
            check(lut is not None and alt is not None, f"费用尺配置 {name}：界面 90% / 100% 两套对照表都在")
    run("费用尺配置", t_profiles)

    def t_platform():
        import sys as _sys
        if _sys.platform != "win32":
            return
        import ctypes
        from arkautoplay import winapi
        from arkautoplay.paths import setup_ruler_path
        setup_ruler_path()
        import importlib
        for mod in ("ark_costruler.capture.pc.wgc", "ark_costruler.capture.pc.bitblt"):
            importlib.import_module(mod)
        check(True, "截图后端 wgc、bitblt 能载入")
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            a, b = ctypes.sizeof(winapi.POINTER_TOUCH_INFO), ctypes.sizeof(winapi.INPUT)
            check(a == 144 and b == 40, f"输入结构体大小 POINTER_TOUCH_INFO {a}（应为 144）、INPUT {b}（应为 40）")
    run("截图和输入", t_platform)

    def t_dry():
        from arkautoplay import axis as AX
        from arkautoplay.clock import FakeClock
        from arkautoplay.executor import Executor, Settings
        from arkautoplay.inputs import NullInput
        from arkautoplay.names import Names
        from arkautoplay.cli import load_stage
        names = Names.default()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.txt"
            p.write_text("卡栏: 伊内丝 望\n召唤: 棋子=望:99\n40 部署 伊内丝 D5 右\n同帧 部署 望 F7 下\n70 部署 棋子 E5\n+3 技能 D5\n", encoding="utf-8")
            ax = AX.load(p, names)
        ck = FakeClock(speed=6.0)
        inp = NullInput(ck)
        s = Settings(hold_wait_ms=0, swipe_wait_ms=0, after_deploy_ms=0, select_wait_ms=0, action_gap_ms=0, step_gap_ms=0)
        ex = Executor(ax, load_stage(ax.level_id), ck, inp, None, s, names, log=lambda *_: None, size=(1920, 1080))
        t0 = time.time()
        rep = ex.run()
        at = [g.get("at") for g in rep["groups"]]
        check(rep["result"] == "完成" and at == [40, 70, 73], f"离线演练：每组停在 {at}（应为 [40, 70, 73]），用时 {time.time() - t0:.1f} 秒")
        downs = [r for r in inp.records if r[0] == "down"]
        touches = [r for r in inp.records if r[0] == "touch"]
        check(len(downs) == 5 and len(touches) == 3,
              f"离线演练发了 {len(downs)} 次鼠标按下、{len(touches)} 次触摸"
              f"（应为 5 和 3：3 次拖卡 + 2 次划朝向；选中单位 = 暂停键左半、单位、暂停键右半）")
    run("离线演练", t_dry)

    ok = all(results)
    print(f"自检{'全部通过' if ok else '有失败'}（{sum(results)}/{len(results)}）")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
