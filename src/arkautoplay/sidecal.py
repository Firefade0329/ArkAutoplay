"""侧视自动标定：选中一张卡时（游戏暂停也行），可部署格会亮绿；按关卡数据知道哪些格能放这种干员，
把检测到的绿色块和这些格对上，拟合侧视相机的位姿（位置 + 三个角）。

做法：从几种初值出发做 ICP —— 用当前位姿投影所有候选格，每个绿块配最近的格，再用配对拟合位姿（LM + Huber），
直到配对不变；位姿加了软约束（俯仰≈−30°、横滚≈0°，侧视只该多一个偏航），防止点少时跑偏。再按“绿色落在预测格里
的比例”（召回）挑最好的初值、用 Nelder-Mead 细化。配上的格少于 3 个、或召回低于 80% 就报失败。

召回只看绿色有没有落进预测的格，部署位置给错（近战/远程）时也可能过（审计实测），所以执行器另外要求结果和已接受的
位姿（或默认侧视模型）相差不大才用（pose_shift_tiles）。验证：合成画面（tests/test_sidecal.py）和录像第 30840 帧。
"""
from __future__ import annotations

import math

import numpy as np

from arkautoplay import camera as CAM
from arkautoplay import vision as V


def _prior_fit(stage, w, h, pairs, init, prior_w):
    """在 camera.fit_pose 外面加软约束：把 (pitch+30)/5° 和 roll/2° 当额外残差（换成像素量纲）。"""
    tiles = [t for t, _ in pairs]
    uv = np.array([p for _, p in pairs], float)
    x = init.vec()
    steps = np.array([0.01, 0.01, 0.01, 0.05, 0.05, 0.05])
    lam = 1e-2

    def resid(v):
        pr = CAM.project_many(stage, w, h, v, tiles)
        r = (pr - uv).ravel()
        r[~np.isfinite(r)] = 1e4
        pri = np.array([(v[4] - CAM.NORMAL_PITCH) / 5.0, v[5] / 2.0]) * prior_w
        return np.concatenate([r, pri])

    def hub(r, c=12.0):
        a = np.abs(r)
        return np.where(a <= c, 1.0, c / np.maximum(a, 1e-9))

    r = resid(x)
    for _ in range(50):
        wt = hub(r)
        cost = float(np.sum(wt * r * r))
        J = np.zeros((r.size, 6))
        for i in range(6):
            d = np.zeros(6)
            d[i] = steps[i]
            J[:, i] = (resid(x + d) - r) / steps[i]
        A = (J * wt[:, None]).T @ J
        g = (J * wt[:, None]).T @ r
        ok = False
        for _t in range(8):
            try:
                dx = -np.linalg.solve(A + lam * np.diag(np.diag(A) + 1e-6), g)
            except np.linalg.LinAlgError:
                lam *= 10
                continue
            rn = resid(x + dx)
            if float(np.sum(hub(rn) * rn * rn)) < cost:
                x, r, ok = x + dx, rn, True
                lam = max(lam / 3, 1e-6)
                break
            lam *= 5
        if not ok or float(np.max(np.abs(dx))) < 1e-6:
            break
    n = len(pairs)
    return CAM.Pose.from_vec(x), np.hypot(r[0:2 * n:2], r[1:2 * n:2])


def icp(stage, w, h, points, tiles, init, tile_px, rounds=12):
    """points: [(u,v,权重)]；tiles: 候选格。返回 (位姿, 配对, 残差)。"""
    pose = init
    pairs, res = [], np.array([])
    last = None
    for _ in range(rounds):
        pr = CAM.Projector(stage, w, h, pose)
        proj = {t: pr.tile(*t) for t in tiles}
        used, pairs = set(), []
        cand = []
        for (u, v, _wt) in points:
            best = min(((math.hypot(u - p[0], v - p[1]), t) for t, p in proj.items() if np.isfinite(p[0])), default=None)
            if best is not None:
                cand.append((best[0], best[1], (u, v)))
        for dist, t, uv in sorted(cand):
            if t in used or dist > 1.2 * tile_px:
                continue
            used.add(t)
            pairs.append((t, uv))
        if len(pairs) < 3:
            return pose, pairs, np.array([1e9])
        key = tuple(sorted(pairs))
        if key == last:
            break
        last = key
        pose, res = _prior_fit(stage, w, h, pairs, pose, prior_w=tile_px / 4.0)
    return pose, pairs, res


STEP = 3                      # 算重叠率时的降采样（auto_calibrate 里按分辨率改）


def coverage(stage, w, h, pose, tiles, mask_s, valid_s, step=STEP):
    """(召回, 精度)：绿色像素有多少落在预测的可部署格里；预测格里有多少是绿的。
    真画面里不少可部署格被已部署的干员、高大的场景物（涤墨的书阁柱子）挡住不亮，所以以召回为主、精度只轻罚。"""
    pr = CAM.Projector(stage, w, h, pose)
    quads = []
    for t in tiles:
        c = np.array(pr.corners(*t))
        quads.append(c.mean(axis=0) + (c - c.mean(axis=0)) * 0.96)
    pred = V.fill_quads(mask_s.shape, quads, step) & valid_s
    g = np.count_nonzero(mask_s)
    inter = np.count_nonzero(pred & mask_s)
    p = np.count_nonzero(pred)
    return (inter / g if g else 0.0), (inter / p if p else 0.0)


def overlap(stage, w, h, pose, tiles, mask_s, valid_s, step=STEP):
    """打分：召回 − 0.15 ×（1 − 精度）。"""
    rec, prec = coverage(stage, w, h, pose, tiles, mask_s, valid_s, step)
    return rec - 0.15 * (1.0 - prec)


def nelder_mead(f, x0, scale, iters=160):
    n = len(x0)
    pts = [np.array(x0, float)] + [np.array(x0, float) + np.eye(n)[i] * scale[i] for i in range(n)]
    vals = [f(p) for p in pts]
    for _ in range(iters):
        order = np.argsort(vals)
        pts = [pts[i] for i in order]
        vals = [vals[i] for i in order]
        c = np.mean(pts[:-1], axis=0)
        xr = c + (c - pts[-1])
        fr = f(xr)
        if fr < vals[0]:
            xe = c + 2 * (c - pts[-1])
            fe = f(xe)
            pts[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]:
            pts[-1], vals[-1] = xr, fr
        else:
            xc = c + 0.5 * (pts[-1] - c)
            fc = f(xc)
            if fc < vals[-1]:
                pts[-1], vals[-1] = xc, fc
            else:
                pts = [pts[0] + 0.5 * (p - pts[0]) for p in pts]
                vals = [f(p) for p in pts]
    i = int(np.argmin(vals))
    return pts[i], vals[i]


def auto_calibrate(img, stage, hud, position, occupied=()):
    """img：选中一张卡时的游戏画面（RGB）。position：这张卡的部署位置（MELEE/RANGED/ALL）。
    返回 dict：ok、pose、overlap（交并比）、配对、绿块数、说明。"""
    h, w = img.shape[:2]
    mask, valid = V.deploy_mask(img, hud)
    tiles = sorted(stage.deploy_tiles(position) - set(map(tuple, occupied)))
    if not tiles:
        return {"ok": False, "why": f"关卡数据里没有 {position} 能放的格"}
    guesses = CAM.side_pose_guesses(stage, w, h)
    c0 = np.array(CAM.Projector(stage, w, h, guesses[0]).corners(*tiles[len(tiles) // 2]))
    tile_area = 0.5 * abs(sum(c0[j][0] * c0[(j + 1) % 4][1] - c0[(j + 1) % 4][0] * c0[j][1] for j in range(4))) * 0.85
    tile_px = math.sqrt(max(tile_area, 1.0))
    comps = V.components(mask, step=2, min_area=int(tile_area * 0.12))
    pts = V.split_points(comps, tile_area)
    if len(pts) < 3:
        return {"ok": False, "why": f"只找到 {len(pts)} 个绿色格（要 ≥3）：确认是选中卡、可部署格亮着时截的图", "blobs": len(pts)}
    step = 2 if h <= 800 else 3
    mask_s, valid_s = mask[::step, ::step], valid[::step, ::step]
    cands = []
    for init in guesses:
        pose, pairs, res = icp(stage, w, h, pts, tiles, init, tile_px)
        if len(pairs) >= 3:
            cands.append((overlap(stage, w, h, pose, tiles, mask_s, valid_s, step), pose, pairs, res))
    if not cands:
        return {"ok": False, "why": "没有一种初值能配上 3 个以上的格", "blobs": len(pts)}
    cands.sort(key=lambda t: -t[0])
    best_iou, pose, pairs, res = cands[0]

    def f(v):
        pr = CAM.Pose.from_vec(v)
        pen = ((v[4] - CAM.NORMAL_PITCH) / 3.0) ** 2 + (v[5] / 1.5) ** 2
        return -overlap(stage, w, h, pr, tiles, mask_s, valid_s, step) + 0.01 * pen

    v, val = nelder_mead(f, pose.vec(), np.array([0.15, 0.15, 0.3, 1.5, 1.0, 0.8]))
    if -val > best_iou:
        pose = CAM.Pose.from_vec(v)
    rec, prec = coverage(stage, w, h, pose, tiles, mask_s, valid_s, step)
    ok = rec >= 0.8 and len(pairs) >= 3
    return {"ok": bool(ok), "pose": pose, "recall": round(rec, 3), "precision": round(prec, 3), "blobs": len(pts),
            "matched": len(pairs), "pairs": [[list(t), [round(u, 1), round(vv, 1)]] for t, (u, vv) in pairs],
            "why": "" if ok else f"绿色只有 {rec:.0%} 落在预测的可部署格里（要 ≥80%），结果不可信"}


def pose_shift_tiles(stage, w, h, pose, ref, tiles=None):
    """两个位姿下各可部署格心在屏幕上最多差多少格（按 ref 下相邻格心的平均距离换算）。"""
    tiles = sorted(tiles or stage.deploy_tiles("ALL"))
    pa, pb = CAM.Projector(stage, w, h, pose), CAM.Projector(stage, w, h, ref)
    steps, worst = [], 0.0
    for c, r in tiles:
        a, b = np.array(pa.tile(c, r)), np.array(pb.tile(c, r))
        b2 = np.array(pb.tile(c + 1, r))
        if np.all(np.isfinite(b2)) and np.all(np.isfinite(b)):
            steps.append(float(np.linalg.norm(b2 - b)))
        if np.all(np.isfinite(a)) and np.all(np.isfinite(b)):
            worst = max(worst, float(np.linalg.norm(a - b)))
        else:
            return float("inf")
    tile_px = float(np.mean(steps)) if steps else 1.0
    return worst / max(tile_px, 1e-6)


def manual_calibrate(stage, w, h, pairs):
    """手工标定：[((列,行),(u,v)), ...]（≥4 对，格心像素）。从几种初值拟合，取残差最小的。"""
    if len(pairs) < 4:
        raise ValueError("手工标定至少要 4 对点")
    best = None
    for init in CAM.side_pose_guesses(stage, w, h):
        pose, res = _prior_fit(stage, w, h, pairs, init, prior_w=1.0)
        m = float(np.max(res))
        if best is None or m < best[0]:
            best = (m, pose, res)
    return best[1], best[2]
