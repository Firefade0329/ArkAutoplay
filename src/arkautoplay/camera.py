"""地图格 → 屏幕像素：透视相机模型。

普通视角直接用客户端数据（研究报告第 3.2 节）：竖直视场 40°，相机绕 X 轴 −30°，世界位置 = 地图图形的 camera_focus + camera_offset
（涤墨 (0, −6.1, −9.76)），非 16:9 屏幕按 `CameraController` 的 16:9→4:3 适配后移；格心在 (列 − (宽−1)/2, 行 − (高−1)/2)，高台 z = −0.4。
本机录像上叠格线核对过。

侧视（拖卡、点选干员后镜头转过去的画面）按客户端 `SideBy` 占位推出来的模型和录像对不上，所以侧视用“位姿”表示
（位置 3 个数 + 偏航/俯仰/横滚 3 个角），由 sidecal.py 从截图标定；这里提供模型、投影和拟合。
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

FOV_DEG = 40.0
NORMAL_PITCH = -30.0
ADAPT_FROM, ADAPT_TO = 9.0 / 16.0, 3.0 / 4.0
ADAPT_TO_POS = np.array([0.0, -1.4, -2.8])
SIDE_POS = np.array([-0.75, -0.5, -1.0])
SIDE_YAW = -10.0
CAMERA_VIEWS = ((0.0, -4.81, -7.76), (0.0, -5.60, -8.92), (0.0, -5.08, -8.04), (0.0, -6.10, -9.78), (0.0, -7.96, -12.58))


def rot(yaw, pitch, roll):
    """R = Ry(yaw)·Rx(pitch)·Rz(roll)，角度用度。Unity 的子物体旋转在父物体旋转之后，和这里的乘法顺序一致。"""
    a, b, c = (math.radians(v) for v in (yaw, pitch, roll))
    ry = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])
    rx = np.array([[1, 0, 0], [0, math.cos(b), -math.sin(b)], [0, math.sin(b), math.cos(b)]])
    rz = np.array([[math.cos(c), -math.sin(c), 0], [math.sin(c), math.cos(c), 0], [0, 0, 1]])
    return ry @ rx @ rz


@dataclass
class Pose:
    x: float
    y: float
    z: float
    yaw: float = 0.0
    pitch: float = NORMAL_PITCH
    roll: float = 0.0

    def vec(self):
        return np.array([self.x, self.y, self.z, self.yaw, self.pitch, self.roll], float)

    @classmethod
    def from_vec(cls, v):
        return cls(*[float(t) for t in v])


class Stage:
    def __init__(self, data):
        self.data = data
        self.level_id = data.get("level_id", "?")
        self.width = int(data["width"])
        self.height = int(data["height"])
        self.camera_world = np.array(data["camera_world"], float)
        self.highland_height = float(data.get("highland_height", 0.4))
        self.highland = {tuple(t) for t in data.get("highland", [])}
        self.buildable = {k: {tuple(t) for t in v} for k, v in data.get("buildable", {}).items()}

    @classmethod
    def load(cls, path):
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def z_of(self, col, row):
        return -self.highland_height if (int(round(col)), int(round(row))) in self.highland else 0.0

    def world(self, col, row, z=None):
        if z is None:
            z = self.z_of(col, row)
        return np.array([col - (self.width - 1) / 2.0, row - (self.height - 1) / 2.0, z])

    def deploy_tiles(self, position):
        """某种部署位置（MELEE / RANGED / ALL）能放的格。ALL = 两种都行。"""
        if position == "ALL":
            return self.buildable.get("MELEE", set()) | self.buildable.get("RANGED", set())
        return set(self.buildable.get(position or "", set()))


def normal_pose(stage, w, h):
    t = (h / w - ADAPT_FROM) / (ADAPT_TO - ADAPT_FROM)
    adapt = ADAPT_TO_POS * min(max(t, 0.0), 1.0) if t > 1e-9 else np.zeros(3)
    p = stage.camera_world + adapt
    return Pose(p[0], p[1], p[2], 0.0, NORMAL_PITCH, 0.0)


def side_pose_guesses(stage, w, h):
    """侧视的几种初值（都不准，只给拟合当起点）：引擎已搬逻辑的算法、绕相机自身转、再加若干平移。"""
    n = normal_pose(stage, w, h)
    c = np.array([n.x, n.y, n.z])
    a = math.radians(SIDE_YAW)
    swing = np.array([math.cos(a) * c[0] + math.sin(a) * c[2], c[1], -math.sin(a) * c[0] + math.cos(a) * c[2]])
    out = [Pose(*(SIDE_POS + swing), SIDE_YAW, NORMAL_PITCH, 0.0), Pose(*(c + SIDE_POS), SIDE_YAW, NORMAL_PITCH, 0.0), n]
    base = list(out)
    for b in base:
        for dx in (-1.5, 1.5):
            for dz in (-1.5, 1.5):
                out.append(Pose(b.x + dx, b.y, b.z + dz, b.yaw, b.pitch, b.roll))
    return out


class Projector:
    def __init__(self, stage, w, h, pose=None):
        self.stage = stage
        self.w, self.h = int(w), int(h)
        self.f = (self.h / 2.0) / math.tan(math.radians(FOV_DEG / 2.0))
        self.pose = pose or normal_pose(stage, w, h)
        self._r = rot(self.pose.yaw, self.pose.pitch, self.pose.roll)
        self._p = np.array([self.pose.x, self.pose.y, self.pose.z])

    def world(self, p):
        q = self._r.T @ (np.asarray(p, float) - self._p)
        if q[2] <= 1e-6:
            return float("nan"), float("nan")
        return self.w / 2.0 + self.f * q[0] / q[2], self.h / 2.0 - self.f * q[1] / q[2]

    def tile(self, col, row, z=None):
        return self.world(self.stage.world(col, row, z))

    def corners(self, col, row):
        z = self.stage.z_of(col, row)
        return [self.tile(col + dx, row + dy, z) for dx, dy in ((-.5, -.5), (.5, -.5), (.5, .5), (-.5, .5))]


def project_many(stage, w, h, pose_vec, tiles):
    pr = Projector(stage, w, h, Pose.from_vec(pose_vec))
    return np.array([pr.tile(c, r) for c, r in tiles], float)


def fit_pose(stage, w, h, pairs, init, iters=60, huber_px=None):
    """[((col,row), (u,v)), ...] → 最小二乘位姿（LM，数值雅可比，可选 Huber 鲁棒）。返回 (Pose, 每点残差像素)。"""
    tiles = [t for t, _ in pairs]
    uv = np.array([p for _, p in pairs], float)
    x = init.vec()
    steps = np.array([0.01, 0.01, 0.01, 0.05, 0.05, 0.05])
    lam = 1e-2

    def resid(v):
        pr = project_many(stage, w, h, v, tiles)
        r = (pr - uv).ravel()
        r[~np.isfinite(r)] = 1e4
        return r

    def weights(r):
        if not huber_px:
            return np.ones_like(r)
        a = np.abs(r)
        return np.where(a <= huber_px, 1.0, huber_px / np.maximum(a, 1e-9))

    r = resid(x)
    for _ in range(iters):
        wts = weights(r)
        cost = float(np.sum(wts * r * r))
        J = np.zeros((r.size, 6))
        for i in range(6):
            d = np.zeros(6)
            d[i] = steps[i]
            J[:, i] = (resid(x + d) - r) / steps[i]
        Jw = J * wts[:, None]
        A = Jw.T @ J
        g = Jw.T @ r
        improved = False
        for _try in range(8):
            try:
                dx = -np.linalg.solve(A + lam * np.diag(np.diag(A) + 1e-6), g)
            except np.linalg.LinAlgError:
                lam *= 10
                continue
            xn = x + dx
            rn = resid(xn)
            if float(np.sum(weights(rn) * rn * rn)) < cost:
                x, r = xn, rn
                lam = max(lam / 3, 1e-6)
                improved = True
                break
            lam *= 5
        if not improved or float(np.max(np.abs(dx))) < 1e-6:
            break
    per = np.hypot(r[0::2], r[1::2])
    return Pose.from_vec(x), per


def fit_homography(pairs):
    if len(pairs) < 4:
        raise ValueError("拟合单应矩阵至少要 4 对点")
    rows = []
    for (x, y), (u, v) in pairs:
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y, -u])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y, -v])
    _, _, vt = np.linalg.svd(np.array(rows, float))
    hm = vt[-1].reshape(3, 3)
    return hm / hm[2, 2]


def save_pose(path, stage, w, h, pose, **meta):
    d = {"level_id": stage.level_id, "width": w, "height": h, "pose": asdict(pose), **meta}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def load_pose(path, w, h, level_id=None):
    """读侧视标定。分辨率不同但同为 16:9 时位姿不变（投影随分辨率等比缩放）；宽高比不同则拒绝。
    给了 level_id 时还要求是同一关标定的（换关卡镜头不同；第四轮审计 F16）。"""
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if level_id and d.get("level_id") and d["level_id"] != level_id:
        raise ValueError(f"侧视标定是关卡 {d['level_id']} 的，现在是 {level_id}，要重新标定")
    if abs(d["width"] / d["height"] - w / h) > 0.01:
        raise ValueError(f"侧视标定是 {d['width']}×{d['height']} 的，和现在的 {w}×{h} 宽高比不同，要重新标定")
    return Pose(**d["pose"]), d
