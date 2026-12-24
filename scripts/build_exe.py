"""打包成两个单文件 exe（PyInstaller）：

- ArkAutoplay.exe      小面板（没有黑框）
- ArkAutoplay-cli.exe  命令行（自检、检查轴、截图、时钟、报轴、实战……）

打包结果和使用说明一起放进 dist/ArkAutoplay/：两个 exe、README.md、docs/、examples/。
运行（在仓库根）：.venv/Scripts/python.exe scripts/build_exe.py
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
RULER = ROOT / "ark-dimo-costruler"
BUILD = ROOT / "build"
OUT = ROOT / "dist" / "ArkAutoplay"
EXCLUDE = ("PySide6", "PyQt5", "PyQt6", "scipy", "matplotlib", "cv2", "pytest", "playwright", "frida", "pystray", "PIL")


def entry(name, code):
    BUILD.mkdir(parents=True, exist_ok=True)
    p = BUILD / f"{name}.py"
    p.write_text(code, encoding="utf-8")
    return p


def build_info():
    """打包时的提交号写进 exe（面板标题、selftest 第一行会显示），用来确认手上的包不是旧的。"""
    import json
    import time

    def git(*a):
        r = subprocess.run(["git", *a], cwd=str(ROOT), capture_output=True, text=True)
        if r.returncode != 0:
            raise SystemExit(f"git {' '.join(a)} 失败：{r.stderr.strip()}")
        return r.stdout.strip()
    commit = git("rev-parse", "--short", "HEAD")
    dirty = bool(git("status", "--porcelain", "--untracked-files=no"))
    if dirty:
        print("注意：工作区有没提交的改动，包里会标“打包时有未提交的改动”", flush=True)
    BUILD.mkdir(parents=True, exist_ok=True)
    p = BUILD / "build_info.json"
    p.write_text(json.dumps({"commit": commit, "dirty": dirty, "built": time.strftime("%Y-%m-%d %H:%M")}), encoding="utf-8")
    return p


def build(name, script, windowed, info):
    sep = os.pathsep
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--name", name,
           "--distpath", str(OUT), "--workpath", str(BUILD / name), "--specpath", str(BUILD),
           "--paths", str(SRC), "--paths", str(RULER / "src"),
           "--add-data", f"{SRC / 'arkautoplay' / 'data'}{sep}arkautoplay_data",
           "--add-data", f"{info}{sep}arkautoplay_data",
           "--add-data", f"{RULER / 'configs' / 'profiles'}{sep}configs/profiles",
           "--add-data", f"{RULER / 'configs' / 'lut'}{sep}configs/lut",
           "--collect-submodules", "arkautoplay", "--collect-submodules", "ark_costruler",
           "--windowed" if windowed else "--console"]
    for m in EXCLUDE:
        cmd += ["--exclude-module", m]
    cmd.append(str(script))
    print(" ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=str(ROOT), check=True)


def copy_licenses(out):
    """费用尺及其上游、关卡数据的许可声明都随副本分发。"""
    shutil.copy2(RULER / "LICENSE", out / "LICENSE-ark-dimo-costruler.txt")
    shutil.copy2(RULER / "LICENSE-ArknightsCostBarRuler", out / "LICENSE-ArknightsCostBarRuler.txt")
    shutil.copy2(SRC / "arkautoplay" / "data" / "LICENSE-Arknights-Tile-Pos.txt", out / "LICENSE-Arknights-Tile-Pos.txt")


def main():
    for s in (sys.stdout, sys.stderr):                       # 输出重定向到文件时按 UTF-8 写中文
        if (s.encoding or "").lower().replace("-", "") != "utf8":
            s.reconfigure(encoding="utf-8", errors="replace")
    if OUT.exists():
        shutil.rmtree(OUT)
    panel = entry("panel_entry", "from arkautoplay.panel import main\nraise SystemExit(main())\n")
    cli = entry("cli_entry", "from arkautoplay.cli import main\nraise SystemExit(main())\n")
    info = build_info()
    build("ArkAutoplay", panel, windowed=True, info=info)
    build("ArkAutoplay-cli", cli, windowed=False, info=info)
    shutil.copy2(ROOT / "README.md", OUT / "README.md")
    copy_licenses(OUT)
    shutil.copytree(ROOT / "docs", OUT / "docs")
    (OUT / "examples").mkdir()
    for p in (SRC / "arkautoplay" / "data" / "examples").glob("*"):      # 只放写法示例；仓库 examples/ 里的真轴不随包发
        shutil.copy2(p, OUT / "examples" / p.name)
    print(f"打包完成：{OUT}")
    for p in sorted(OUT.rglob("*")):
        if p.is_file():
            print(f"  {p.relative_to(OUT)}  {p.stat().st_size:,} 字节")


if __name__ == "__main__":
    main()
