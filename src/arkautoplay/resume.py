"""命令行分段实战的单次存档。只有显式 --resume 才能用，与面板自动接局无关。"""
from __future__ import annotations

import json
import math
import tempfile
from dataclasses import asdict
from pathlib import Path

import numpy as np

from arkautoplay import camera, sidecal, vision, winapi
from arkautoplay.inputs import Abort
from arkautoplay.rounds import CYCLE

FORMAT = "ArkAutoplay/1"
MAX_BYTES = 2 * 1024 * 1024


def _identity(ex, next_group):
    # 用执行器实际解析的那份轴，不能为了算摘要再打开一次文件。
    s = ex.s
    hwnd = ex.inp.hwnd
    pid = winapi.window_pid(hwnd)
    if not pid or not ex.axis.sha256:
        raise Abort("缺少游戏进程或轴文件摘要，无法核对分段存档")
    try:
        if tuple(winapi.client_rect(hwnd)[2:]) != tuple(ex.size):
            raise Abort("游戏窗口大小已改变，无法核对分段存档")
    except OSError as e:
        raise Abort("无法核对分段存档的窗口大小") from e
    return dict(axis_sha256=ex.axis.sha256, level=ex.axis.level_id, next_group=next_group,
                hwnd=hwnd, pid=pid, size=list(ex.size), ui=ex._hud(*ex.size).e, offset=s.frame_offset,
                simple=s.simple, server=s.server, keys=[s.pause_key, s.skill_key, s.retreat_key])


def _read(path):
    with path.open("rb") as f:
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("文件过大")
    d = json.loads(raw)
    if not isinstance(d, dict) or d.get("format") != FORMAT:
        raise ValueError("不是本版的分段存档")
    return d


def save(ex, next_group, frame):
    path = ex.resume_file
    d = dict(format=FORMAT, identity=_identity(ex, next_group), frame=frame, cards=None, side_pose=None)
    if ex.learned:
        c = ex.cards
        d["cards"] = dict(cw=float(c.cw), n=int(c.n_learned),
                          templates={k: v.tolist() for k, v in c.templates.items()})
    if ex.side_accepted:
        d["side_pose"] = asdict(ex.side_pose)
    try:
        if path.exists():
            _read(path)  # 不覆盖同名的其他文件
        data = json.dumps(d, allow_nan=False, ensure_ascii=False).encode("utf-8")
        if len(data) > MAX_BYTES:
            raise ValueError("模板数据过大")
        f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
        tmp = Path(f.name)
        try:
            with f:
                f.write(data)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    except (OSError, ValueError, RecursionError) as e:
        raise Abort(f"分段存档写入失败（{e}），请手动接手") from e


def _cards(ex, d):
    cards = vision.CardBar()
    lo, hi = ex._hud(*ex.size).card_width_bounds_px()
    cw, n = d["cw"], d["n"]
    if not lo - 2 <= cw <= hi + 2 or type(n) is not int or n < 0:
        raise ValueError("卡宽或卡数异常")
    cards.cw, cards.n_learned, cards.cw_full = cw, n, abs(cw - hi) <= 0.03 * hi
    for ident, values in d["templates"].items():
        v = np.asarray(values, dtype=float)
        if v.shape != (256,) or not np.all(np.abs(v) <= 1) or not math.isclose(float(v @ v), 1, abs_tol=1e-5):
            raise ValueError("卡栏模板异常")
        cards.templates[ident] = v
    return cards


def restore(ex, start, cur):
    """只接受与原帧相差整圈的读数。不能从两组间隔猜圈数，也不能拿费用条读数补圈。"""
    path = ex.resume_file
    try:
        d = _read(path)
        if d["identity"] != _identity(ex, start + 1):
            raise ValueError("轴、组号、游戏窗口或设置不一致")
        frame = d["frame"]
        prev, target = (ex.target_of(ex.groups[i][0]) for i in (start - 1, start))
        if type(frame) is not int or frame < prev or frame > target + max(0, ex.s.max_late):
            raise ValueError("存档帧不在这两组之间或超出允许迟到")
        shift = frame - cur
        if shift < 0 or shift % CYCLE:
            raise ValueError(f"印章条第 {cur} 帧与存档第 {frame} 帧对不上")
        cards = _cards(ex, d["cards"]) if d["cards"] is not None else None
        pose = None
        if d["side_pose"] is not None:
            pose = camera.Pose(**d["side_pose"])
            ref = camera.side_pose_guesses(ex.stage, *ex.size)[0]
            if not all(math.isfinite(v) for v in asdict(pose).values()):
                raise ValueError("侧视标定异常")
            if sidecal.pose_shift_tiles(ex.stage, *ex.size, pose, ref) > ex.s.side_first_limit:
                raise ValueError("侧视标定超出范围")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError, RecursionError) as e:
        raise Abort(f"无法使用分段存档（{e}），请核对后手动接手") from e
    if cards is not None:
        ex.cards, ex.learned = cards, True
    if pose is not None:
        ex.side_pose, ex.side_accepted = pose, True
    ex.log(f"存档核对通过，从第 {start + 1} 组接着打。时钟少了 {shift // CYCLE} 圈，补 {shift} 帧")
    return shift, d


def consume(ex, saved):
    """等前台期间存档和窗口都可能换掉。只注销刚才核对过的那一份。"""
    try:
        if _read(ex.resume_file) != saved or _identity(ex, ex.s.start_group + 1) != saved["identity"]:
            raise Abort("续跑前分段存档或游戏窗口已变，请手动核对")
        ex._confirm_point(saved["frame"] - ex._clock_shift)
        ex.resume_file.unlink()
    except (OSError, ValueError, RecursionError) as e:
        raise Abort(f"无法核对或注销分段存档（{e}），不执行") from e
