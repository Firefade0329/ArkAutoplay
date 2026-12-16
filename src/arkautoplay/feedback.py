"""把最近一次（或几次）运行的日志、截图、用的轴打成一个 zip，方便发回来排查（命令行 `pack-logs`）。

放进去的东西（都从 ArkAutoplay_work 里拿，原文件不动）：
- `logs/` 里选中的那几次运行的文件（`run-日期-时间-模式.txt` / `.json`，`step-test-*.json` 这类也算一次）；
- 那次运行存的截图和时钟记录：实战的在 `shots/<运行名>/` 里（整个文件夹放进包）；`shots/` 根下修改时间落在那次运行里的
  文件（面板截图、旧版本存的）也放；再加上明细里点名的停下截图、时钟记录；
- 明细里写的轴文件（还在的话；不同文件夹里同名的轴各放各的，第二份起在 `axis/2/`、`axis/3/`……）；
- ArkAutoplay_work 根下的小文件（侧视标定、面板设置）；
- 一份 `说明.txt`：打包用的是哪一版程序、打包时间、放了哪些文件；每次运行下面写它自己用的程序版本（明细里的 build），
  以及包里的轴和那次运行读入时是不是同一份（明细里的 axis_sha256）。旧版本写的日志没记这两样，照实写“没记”。

`shots=False`（`--no-shots`）：图片一张都不放，明细里点名的停下截图也不放；时钟记录是文本，照放。

文本文件（.txt / .json / .csv / .tsv）放进去之前把本机路径换成占位符：ArkAutoplay_work 的位置 → `<工作目录>`，
它的上一层（程序所在的文件夹）→ `<程序目录>`，轴文件所在的文件夹 → `<轴所在目录>`，用户目录 → `<用户目录>`；
这样包里不带电脑用户名和盘上的文件夹名。截图是游戏画面，原样放。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import time
import zipfile
from pathlib import Path

TEXT_SUFFIXES = (".txt", ".json", ".csv", ".tsv", ".log")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
_STAMP = re.compile(r"(\d{8})-(\d{6})")
SHOT_BEFORE_S = 10.0          # 运行开始前这么多秒内存的截图也算这次的（面板截图、标定）
SHOT_AFTER_S = 120.0          # 运行结束后这么多秒内的也算（停下时的截图写得慢）
RUN_MATCH_MAX = 20            # 按名字筛、没说要几次时最多打这么多次（一次带截图几兆，免得打出几百兆）
SHOT_RUNS_KEPT = 5            # shots/ 里只留最近这么多次实战的截图文件夹（用户 2026-12-16：常用，截图越攒越大）
_RUN_DIR = re.compile(r"run-\d{8}-\d{6}(-|$)")


def prune_shots(shots_root, keep=SHOT_RUNS_KEPT):
    """shots/ 里每次实战一个文件夹（`run-日期-时间-模式`，和日志同名）。只留最新 keep 个，多的整个删掉，不出声：
    删不掉（文件正被占用）就留着，下次再删。只认这种名字的文件夹；shots/ 根下的文件（面板“截图”、旧版本存的）不动。"""
    try:
        dirs = [p for p in Path(shots_root).iterdir() if p.is_dir() and _RUN_DIR.match(p.name)]
    except OSError:
        return
    dirs.sort(key=lambda p: p.name, reverse=True)         # 名字里的日期时间排在模式前面，按名字排就是按时间排
    for p in dirs[keep:]:
        shutil.rmtree(p, ignore_errors=True)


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
        return _ANY_PATH.sub(lambda m: "<本机路径>" + m.group(1), text)   # 兜底：上面没点到名的盘符路径，只留最后一段
    return scrub


# 兜底用：C:\a\b\c.txt、C:\\a\\b\\c.txt（JSON 里）、C:/a/b/c.txt。前面不能紧挨字母（免得把 http:// 当成盘符）。
# 用户目录下面的路径也收：只换掉用户名的话，后面“桌面\某某文件夹”这些文件夹名还留着。
# 文件夹名里有空格时只吃到空格为止，剩下的那截可能还留着（已知局限：上面点了名的几个目录不受影响）。
_ANY_PATH = re.compile(r"(?:(?<![A-Za-z])[A-Za-z]:|<用户目录>)(?:\\\\|\\|/)(?:[^\\/:*?\"<>|\r\n\s]+(?:\\\\|\\|/))*([^\\/:*?\"<>|\r\n\s]*)")
ROOT_FILES = ("panel.json", "side_pose.json")             # 工作目录里只放这两个小文件进包，别的 .json 不是这个程序写的


def _decode(raw):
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
    axis_arc = {}                                         # 轴的源路径 → 包里的名字（文件不在了是 None）
    axis_raw = {}                                         # 包里的名字 → 轴的内容。只读这一次：比哈希和写进包用同一份
    #                                                       （以前读两次，中间编辑器自动保存，说明写“一样”、包里却是新的；Dot 2026-12-13）
    run_notes = {}                                        # 运行名 → 说明.txt 里这次运行下面的几行（版本、轴）

    def add(src, arc):
        src = Path(src)
        if src.is_file():
            items.setdefault(arc, src)
        elif str(src) not in missing:
            missing.append(str(src))

    def add_axis(src):
        """轴放进包。不同文件夹里同名的轴各放各的：第二份起放进 axis/2/、axis/3/……（以前同名的只留第一份，
        Dot 2026-12-09 第 3 条）。返回包里的名字；文件不在了给 None。"""
        src = Path(src)
        try:
            key = str(src.resolve()).lower()
        except OSError:
            key = str(src).lower()
        if key not in axis_arc:
            try:
                raw = src.read_bytes()
            except OSError:
                raw = None
            if raw is None:
                if str(src) not in missing:
                    missing.append(str(src))
                axis_arc[key] = None
            else:
                arc, n = f"axis/{src.name}", 1
                while arc in items:
                    n += 1
                    arc = f"axis/{n}/{src.name}"
                items[arc], axis_raw[arc] = src, raw
                axis_arc[key] = arc
        return axis_arc[key]

    shots_dir = work_root / "shots"

    def shot_arc(p):
        """截图在包里的名字：shots/ 下面的相对路径（实战的在 shots/<运行名>/ 里，不同次同名的不会撞）。"""
        try:
            return "shots/" + Path(p).resolve().relative_to(shots_dir.resolve()).as_posix()
        except (OSError, ValueError):
            return f"shots/{Path(p).name}"

    for r in picked:
        notes = run_notes.setdefault(r["stem"], [])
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
            if "result" in rep or "version" in rep:       # 运行明细：这次运行用的是哪一版程序（第 4 条）
                b = rep.get("build")
                notes.append("程序版本：" + (str(b) if b else "明细里没记（旧版本写的日志），不能确认是哪一版"))
            ax = rep.get("axis")
            if isinstance(ax, str) and ax:
                arc = add_axis(ax)
                if Path(ax).is_absolute():                # 相对路径的上一级只是“examples”这种普通词，拿去替换会把正文换坏
                    axis_dirs.add(str(Path(ax).parent))
                if arc is None:
                    notes.append(f"轴：{Path(ax).name}（文件已经找不到，没放进包）")
                else:
                    want, have = rep.get("axis_sha256"), hashlib.sha256(axis_raw[arc]).hexdigest()
                    if not want:
                        st = "明细里没记当时的哈希（旧版本写的日志），不能确认包里这份是不是当时用的"
                    elif want == have:
                        st = "和这次运行读入时一样"
                    else:
                        st = "这次运行之后改过：包里是现在的内容，不是当时用的那份"
                    notes.append(f"轴：{arc}（{st}）")
            ev = rep.get("evidence") if isinstance(rep.get("evidence"), dict) else {}
            for k in ("screenshot", "clock_trace"):
                v = ev.get(k)
                if isinstance(v, str) and v:
                    if not shots and Path(v).suffix.lower() in IMAGE_SUFFIXES:
                        continue                          # 说了不放截图：停下那张也不放（时钟记录是文本，照放；第 2 条）
                    add(v, shot_arc(v))
        if shots and shots_dir.is_dir():
            for p in shots_dir.iterdir():
                if p.is_file() and r["start"] - SHOT_BEFORE_S <= p.stat().st_mtime <= r["end"] + SHOT_AFTER_S:
                    add(p, shot_arc(p))
            own = shots_dir / r["stem"]                   # 这次实战自己的截图文件夹
            if own.is_dir():
                for p in sorted(own.iterdir()):
                    if p.is_file():
                        add(p, shot_arc(p))
    for name in ROOT_FILES:                               # 面板设置、侧视标定。以前工作目录里所有小 .json 都放，
        p = work_root / name                              # 别人放在那里的文件也会被带走（第二次全量审计 C04）
        if p.is_file() and p.stat().st_size < 1_000_000:
            add(p, f"work/{name}")

    from arkautoplay import build_label
    scrub = _scrubber(work_root, axis_dirs)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = Path(out) if out else work_root / f"ArkAutoplay-feedback-{stamp}.zip"
    out.parent.mkdir(parents=True, exist_ok=True)
    files = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for arc in sorted(items):
            src = items[arc]
            if src.suffix.lower() in TEXT_SUFFIXES or arc in axis_raw:   # 轴不管什么后缀都当文本换路径
                raw = axis_raw[arc] if arc in axis_raw else src.read_bytes()
                text = _decode(raw)
                data = raw if text is None else scrub(text).encode("utf-8")
                z.writestr(arc, data)
                files.append((arc, len(data)))
                continue
            z.write(src, arc)
            files.append((arc, src.stat().st_size))
        lines = [f"打包用的程序：ArkAutoplay {build_label()}（只表示是哪一版程序打的包；每次运行用的是哪一版，看下面那次运行自己的“程序版本”）",
                 f"打包时间：{time.strftime('%Y-%m-%d %H:%M:%S')}"]
        if label:
            lines.append(f"说明：{scrub(label)}")               # 人填的那句话里也可能贴了路径（Dot 2026-12-11 B3）
        lines.append("选中的运行（新的在前）：")
        for r in picked:
            lines.append(f"  {r['stem']}（{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['start']))} 开始）")
            lines += [f"    {scrub(x)}" for x in run_notes.get(r["stem"], [])]
        lines.append(f"文件 {len(files)} 个：")
        lines += [f"  {a}  {n} 字节" for a, n in files]
        if missing:
            lines.append("明细里点名、但已经找不到的文件：")
            lines += [f"  {scrub(m)}" for m in missing]
        lines.append("文本文件里的本机路径已换成 <工作目录> / <程序目录> / <轴所在目录> / <用户目录>，别的盘符路径换成 <本机路径>文件名"
                     "（文件夹名带空格的可能换不干净，发之前可以自己看一眼）；"
                     + ("截图原样。" if shots else "按要求没放截图（--no-shots）；时钟记录是文本，照放。"))
        z.writestr("说明.txt", "\n".join(lines) + "\n")
    return {"zip": out, "runs": [r["stem"] for r in picked], "matched": matched, "files": files, "missing": missing,
            "run_notes": run_notes}
