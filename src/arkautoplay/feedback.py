"""把最近一次（或几次）运行的日志、截图、用的轴打成一个 zip，方便发回来排查（命令行 `pack-logs`）。

放进去的东西（都从 ArkAutoplay_work 里拿，原文件不动）：
- `logs/` 里选中的那几次运行的文件（`run-日期-时间-模式.txt` / `.json`，`step-test-*.json` 这类也算一次）；
- 那次运行期间存的截图和时钟记录（`shots/` 里修改时间落在那次运行里的文件，加上明细里点名的停下截图、时钟记录）；
- 明细里写的轴文件（还在的话）；
- ArkAutoplay_work 根下的小文件（侧视标定、面板设置）；
- 一份 `说明.txt`：程序版本、打包时间、放了哪些文件。

文本文件（.txt / .json / .csv / .tsv）放进去之前把本机路径换成占位符：ArkAutoplay_work 的位置 → `<工作目录>`，
它的上一层（程序所在的文件夹）→ `<程序目录>`，轴文件所在的文件夹 → `<轴所在目录>`，用户目录 → `<用户目录>`；
这样包里不带电脑用户名和盘上的文件夹名。截图是游戏画面，原样放。
"""
from __future__ import annotations

import json
import re
import sys
import time
import zipfile
from pathlib import Path

TEXT_SUFFIXES = (".txt", ".json", ".csv", ".tsv", ".log")
_STAMP = re.compile(r"(\d{8})-(\d{6})")
SHOT_BEFORE_S = 10.0          # 运行开始前这么多秒内存的截图也算这次的（面板截图、标定）
SHOT_AFTER_S = 120.0          # 运行结束后这么多秒内的也算（停下时的截图写得慢）
RUN_MATCH_MAX = 20            # 按名字筛、没说要几次时最多打这么多次（一次带截图几兆，免得打出几百兆）


def _run_start(stem, fallback):
    m = _STAMP.search(stem)
    if not m:
        return fallback
    try:
        return time.mktime(time.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S"))
    except (ValueError, OverflowError):
        return fallback


def list_runs(work_root):
    """logs/ 里的运行，新的在前：[{"stem", "files", "start", "end"}]。同名不同后缀的算一次。"""
    logs = Path(work_root) / "logs"
    by = {}
    if logs.is_dir():
        for p in logs.iterdir():
            if p.is_file():
                by.setdefault(p.stem, []).append(p)
    runs = []
    for stem, files in by.items():
        end = max(p.stat().st_mtime for p in files)
        runs.append({"stem": stem, "files": sorted(files), "start": _run_start(stem, end), "end": end})
    runs.sort(key=lambda r: r["end"], reverse=True)
    return runs


def _scrubber(work_root, axis_dirs=()):
    """返回一个函数：把文本里的本机路径换成占位符。每个路径换四种写法：反斜杠、JSON 里的双反斜杠、
    JSON 里把中文转成 \\uXXXX 的写法、正斜杠。axis_dirs = 放进包的轴文件所在的文件夹。"""
    pairs = []
    root = Path(work_root).resolve()
    exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else None
    places = [(root, "<工作目录>"), (root.parent, "<程序目录>"), (exe_dir, "<程序目录>"), (Path.home(), "<用户目录>")]
    places += [(Path(d), "<轴所在目录>") for d in axis_dirs]
    for p, tag in places:
        if p is None:
            continue
        s = str(p)
        if len(s) > 3:                                    # 盘符根（D:\）这种不换
            for form in (json.dumps(s)[1:-1], s.replace("\\", "\\\\"), s, s.replace("\\", "/")):
                pairs.append((form, tag))
    pairs.sort(key=lambda x: -len(x[0]))

    def scrub(text):
        for form, tag in pairs:
            text = re.sub(re.escape(form), lambda _m, t=tag: t, text, flags=re.IGNORECASE)
        return text
    return scrub


def _read_text(p):
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def pack(work_root, count=None, run=None, out=None, shots=True, label=""):
    """打包。count = 最近几次运行（不给：没给 run 时 1 次）；run = 只要名字里带这段字的那几次（比如 20261209-0853），
    不给 count 时筛出几次打几次，最多 RUN_MATCH_MAX 次（队友真机：按时间段筛出 10 次，却只打了最新 1 次）。
    返回 {"zip": 路径, "runs": [...], "matched": 筛出的次数, "files": [(包里的名字, 字节数)], "missing": [...]}；
    一次运行都没有时抛 FileNotFoundError。"""
    work_root = Path(work_root)
    runs = list_runs(work_root)
    if run:
        runs = [r for r in runs if run in r["stem"]]
    matched = len(runs)
    if count is not None:
        n = max(1, int(count))
    else:
        n = min(matched, RUN_MATCH_MAX) if run else 1
    picked = runs[:n]
    if not picked:
        raise FileNotFoundError(f"{work_root / 'logs'} 里没有" + (f"名字带“{run}”的" if run else "") + "运行日志")
    items = {}                                            # 包里的名字 → 源文件
    missing = []
    axis_dirs = set()

    def add(src, arc):
        src = Path(src)
        if src.is_file():
            items.setdefault(arc, src)
        else:
            missing.append(str(src))

    shots_dir = work_root / "shots"
    for r in picked:
        for p in r["files"]:
            add(p, f"logs/{p.name}")
        for p in r["files"]:                              # 明细里点名的轴、停下截图、时钟记录
            if p.suffix.lower() != ".json":
                continue
            try:
                rep = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(rep, dict):
                continue
            ax = rep.get("axis")
            if isinstance(ax, str) and ax:
                add(ax, f"axis/{Path(ax).name}")
                axis_dirs.add(str(Path(ax).parent))
            ev = rep.get("evidence") if isinstance(rep.get("evidence"), dict) else {}
            for k in ("screenshot", "clock_trace"):
                v = ev.get(k)
                if isinstance(v, str) and v:
                    add(v, f"shots/{Path(v).name}")
        if shots and shots_dir.is_dir():
            for p in shots_dir.iterdir():
                if p.is_file() and r["start"] - SHOT_BEFORE_S <= p.stat().st_mtime <= r["end"] + SHOT_AFTER_S:
                    add(p, f"shots/{p.name}")
    for p in work_root.iterdir():                         # 侧视标定、面板设置这类小文件
        if p.is_file() and p.suffix.lower() == ".json" and p.stat().st_size < 1_000_000:
            add(p, f"work/{p.name}")

    from arkautoplay import build_label
    scrub = _scrubber(work_root, axis_dirs)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = Path(out) if out else work_root / f"ArkAutoplay-feedback-{stamp}.zip"
    out.parent.mkdir(parents=True, exist_ok=True)
    files = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for arc in sorted(items):
            src = items[arc]
            if src.suffix.lower() in TEXT_SUFFIXES:
                text = _read_text(src)
                if text is not None:
                    data = scrub(text).encode("utf-8")
                    z.writestr(arc, data)
                    files.append((arc, len(data)))
                    continue
            z.write(src, arc)
            files.append((arc, src.stat().st_size))
        lines = [f"ArkAutoplay {build_label()}", f"打包时间：{time.strftime('%Y-%m-%d %H:%M:%S')}"]
        if label:
            lines.append(f"说明：{label}")
        lines.append("选中的运行（新的在前）：")
        lines += [f"  {r['stem']}（{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['start']))} 开始）" for r in picked]
        lines.append(f"文件 {len(files)} 个：")
        lines += [f"  {a}  {n} 字节" for a, n in files]
        if missing:
            lines.append("明细里点名、但已经找不到的文件：")
            lines += [f"  {scrub(m)}" for m in missing]
        lines.append("文本文件里的本机路径已换成 <工作目录> / <程序目录> / <轴所在目录> / <用户目录>；截图原样。")
        z.writestr("说明.txt", "\n".join(lines) + "\n")
    return {"zip": out, "runs": [r["stem"] for r in picked], "matched": matched, "files": files, "missing": missing}
