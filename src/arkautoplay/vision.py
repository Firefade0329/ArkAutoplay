"""截图识别（NumPy）：截图格式转换、拖卡时可部署格的绿色高亮、卡栏卡宽、卡片模板、暂停/倍速图标、费用条。"""
from __future__ import annotations

from collections import deque

import numpy as np

from arkautoplay.hud import Hud


def frame_to_rgb(frame):
    """ark_costruler 的 Frame（BGRA/BGR/RGB ndarray 或 bytes）→ H×W×3 RGB uint8。"""
    px = frame.pixels
    fmt = frame.pixel_format
    if isinstance(px, (bytes, bytearray, memoryview)):
        ch = 4 if fmt in ("bgra", "rgba") else 3
        px = np.frombuffer(bytes(px), np.uint8).reshape(frame.height, frame.width, ch)
    arr = np.asarray(px)
    if fmt == "bgra":
        arr = arr[..., 2::-1]
    elif fmt == "bgr":
        arr = arr[..., ::-1]
    elif fmt == "rgba":
        arr = arr[..., :3]
    return np.ascontiguousarray(arr[..., :3], dtype=np.uint8)


# —— 绿色高亮格（侧视自动标定用） ——
def green_mask(img):
    """拖卡/选卡时可部署格的绿色。暂停时整屏压暗，录像里是 (28, 49, 19) 左右；不暂停时更亮。阈值按两种都能过定的。"""
    a = img.astype(np.int16)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    return (g > 38) & (g >= r + 14) & (g >= b + 18) & (g * 10 >= r * 15)


def blobs(mask, min_area=200, step=2):
    """连通块：[(面积, cx, cy, x0, y0, x1, y1)]（坐标是原图像素）。step 是降采样步长。"""
    m = mask[::step, ::step]
    h, w = m.shape
    seen = np.zeros_like(m, bool)
    out = []
    ys, xs = np.nonzero(m)
    for y0, x0 in zip(ys.tolist(), xs.tolist()):
        if seen[y0, x0]:
            continue
        q = deque([(y0, x0)])
        seen[y0, x0] = True
        pts = []
        while q:
            y, x = q.popleft()
            pts.append((y, x))
            for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                if 0 <= ny < h and 0 <= nx < w and m[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    q.append((ny, nx))
        area = len(pts) * step * step
        if area >= min_area:
            a = np.array(pts)
            out.append((area, float(a[:, 1].mean() * step), float(a[:, 0].mean() * step),
                        int(a[:, 1].min() * step), int(a[:, 0].min() * step), int(a[:, 1].max() * step), int(a[:, 0].max() * step)))
    return out


def deploy_mask(img, hud):
    """绿色高亮，去掉左侧干员信息面板（`character_info_panel`；录像里实际内容到约 645 参考单位）、顶栏、卡栏。
    返回 (mask, valid)：valid 是参与比较的区域。"""
    m = green_mask(img)
    valid = np.ones(m.shape, bool)
    k = hud.k
    valid[:, :int(660 * hud.s)] = False
    valid[:int(130 * k), :] = False
    valid[int(hud.h - 210 * k):, :] = False
    return m & valid, valid


def components(mask, step=2, min_area=200):
    """连通块的像素坐标（原图坐标）列表。"""
    m = mask[::step, ::step]
    h, w = m.shape
    seen = np.zeros_like(m, bool)
    out = []
    ys, xs = np.nonzero(m)
    for y0, x0 in zip(ys.tolist(), xs.tolist()):
        if seen[y0, x0]:
            continue
        q = deque([(y0, x0)])
        seen[y0, x0] = True
        pts = []
        while q:
            y, x = q.popleft()
            pts.append((x, y))
            for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                if 0 <= ny < h and 0 <= nx < w and m[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    q.append((ny, nx))
        if len(pts) * step * step >= min_area:
            out.append(np.array(pts, float) * step)
    return out


def split_points(comps, tile_area):
    """每个连通块按面积估计含几格，用 k-means 拆成几个中心：[(u, v, 权重)]。"""
    out = []
    for pts in comps:
        area = len(pts) * 4.0
        k = max(1, min(6, int(round(area / tile_area))))
        if k == 1:
            out.append((float(pts[:, 0].mean()), float(pts[:, 1].mean()), min(1.0, area / tile_area)))
            continue
        # k-means：初值沿主轴均匀取
        c = pts.mean(axis=0)
        u, s, vt = np.linalg.svd(pts - c, full_matrices=False)
        proj = (pts - c) @ vt[0]
        cent = np.array([pts[np.argmin(np.abs(proj - q))] for q in np.quantile(proj, (np.arange(k) + 0.5) / k)])
        for _ in range(15):
            lab = np.argmin(((pts[:, None, :] - cent[None]) ** 2).sum(axis=2), axis=1)
            cent = np.array([pts[lab == j].mean(axis=0) if np.any(lab == j) else cent[j] for j in range(k)])
        for j in range(k):
            n = float(np.sum(lab == j)) * 4.0
            out.append((float(cent[j, 0]), float(cent[j, 1]), min(1.0, n / tile_area)))
    return out


def fill_quads(shape, quads, step=1):
    """把四边形（像素坐标）画进 bool 掩码（可降采样）。"""
    h, w = shape
    out = np.zeros((h, w), bool)
    for q in quads:
        c = np.asarray(q, float) / step
        if not np.all(np.isfinite(c)):
            continue
        x0, y0 = np.maximum(np.floor(c.min(axis=0)).astype(int), 0)
        x1, y1 = np.minimum(np.ceil(c.max(axis=0)).astype(int), [w - 1, h - 1])
        if x1 < x0 or y1 < y0:
            continue
        ys, xs = np.mgrid[y0:y1 + 1, x0:x1 + 1]
        area2 = sum((c[(j + 1) % 4][0] - c[j][0]) * (c[(j + 1) % 4][1] + c[j][1]) for j in range(4))
        inside = np.ones(xs.shape, bool)
        for i in range(4):
            ax, ay = c[i]
            bx, by = c[(i + 1) % 4]
            cross = (bx - ax) * (ys - ay) - (by - ay) * (xs - ax)
            inside &= (cross <= 0) if area2 > 0 else (cross >= 0)
        out[ys[inside], xs[inside]] = True
    return out


# —— 卡栏 ——
def card_width(img, hud):
    """用卡片顶部那一行的明暗变化做自相关，量出卡宽（像素）。卡宽在 109–178 参考单位之间（`_cardWidthRange`）。"""
    y = hud.card_strip_y()
    lo, hi = hud.card_width_bounds_px()
    band = img[max(0, y - 3):y + 4, int(hud.w * 0.25):].astype(float).mean(axis=(0, 2))
    d = np.abs(np.diff(band))
    d = d - d.mean()
    best, best_lag = -1e18, None
    for lag in range(int(lo), int(hi) + 2):
        if lag >= d.size // 2:
            break
        c = float(np.dot(d[:-lag], d[lag:])) / (d.size - lag)
        if c > best:
            best, best_lag = c, lag
    if best_lag is None:
        return hud.card_width_ref * hud.k
    # 细化到 0.1 像素：在最佳整数附近做抛物线插值
    def corr(l):
        return float(np.dot(d[:-l], d[l:])) / (d.size - l)
    c0, cm, cp = corr(best_lag), corr(best_lag - 1), corr(best_lag + 1)
    den = cm - 2 * c0 + cp
    off = 0.5 * (cm - cp) / den if den < 0 else 0.0
    return best_lag + max(-0.5, min(0.5, off))


def card_patch(img, hud, slot, cw):
    """右数第 slot 张卡的头像区（去掉顶部费用标签和底部职业条），缩成 16×16 灰度、减均值、归一化。"""
    x0, y0, x1, y1 = hud.card_box(slot, cw)
    ch = y1 - y0
    xa, xb = int(x0 + 0.15 * cw), int(x1 - 0.15 * cw)
    ya, yb = int(y0 + 0.28 * ch), int(y0 + 0.82 * ch)
    if xa < 0 or xb <= xa or yb <= ya:
        return None
    sub = img[ya:yb, xa:xb].astype(float).mean(axis=2)
    gy = np.linspace(0, sub.shape[0] - 1, 16).astype(int)
    gx = np.linspace(0, sub.shape[1] - 1, 16).astype(int)
    v = sub[gy][:, gx].ravel()
    v = v - v.mean()
    n = np.linalg.norm(v)
    return v / n if n > 1e-6 else None


class CardBar:
    """卡栏识别：开局（暂停时）按“卡栏:”那一行的顺序给每个卡位截一个模板；之后按模板找卡在第几位。"""

    def __init__(self, *, fixed_portrait=False):
        self.fixed_portrait = fixed_portrait
        self.templates = {}
        self.cw = None                # 开局学模板时量的卡宽
        self.cw_full = False          # 开局卡宽是不是上限（卡没被压窄）
        self.n_learned = 0

    def _patch(self, img, hud, slot, cw):
        if not self.fixed_portrait:                          # 涤墨沿用原来的取样方式，兼容分段存档的模板
            return card_patch(img, hud, slot, cw)
        # 7-18 录像：卡栏从 13 张减到 12 张，边框变宽，头像只移动不拉伸。
        # 取卡心固定大小的区域，每个小块求平均，减小框线取整一两个像素的影响。
        x, y = hud.card_center(slot, cw)
        dx = int(hud.card_width_bounds_px()[0] / 16)
        dy = int((hud.h - y) / 16)
        x, y = round(x), round(y + 9 * hud.k)               # 往下避开头像上部的红色标志（7-18、1-7）
        if min(dx, dy) < 1 or x < 8 * dx or x + 8 * dx > hud.w:
            return None
        sub = img[y - 8 * dy:y + 8 * dy, x - 8 * dx:x + 8 * dx, :3]
        v = sub.reshape(16, dy, 16, dx, 3).mean(axis=(1, 3, 4)).ravel()
        v -= v.mean()
        n = np.linalg.norm(v)
        # 7-18 卡栏左边的暗底归一化后也有 0.75 像障碍物。分块灰度标准差不足 5 的不拿来认卡。
        return v / n if n >= 16 * 5 else None

    def width(self, img, hud, n=None):
        """这次用的卡宽。n = 现在卡栏上有几张卡（不知道给 None）。开局量出的是上限宽（卡没被压窄）、现在的卡按上限宽
        摆得下或不比开局多时，直接用开局的（没被压窄就是上限宽：真机 35 张截图里 30 张量出来正好是上限 178.0，
        另外 5 张是量错的）；别的情况现量。卡只剩两三张时自相关没有周期峰、会量成背景纹理的宽度（第四轮审计 F01），
        这时不量，直接用上限宽。"""
        hi = hud.card_width_bounds_px()[1]
        fits = n is not None and n * hi <= hud.w              # 这么多张卡按上限宽摆得下：没被压窄
        if self.cw and self.cw_full and (n is None or fits or n <= self.n_learned):
            return self.cw
        if n is not None and n <= 3:                          # 卡太少，自相关没有周期峰（真机截图上 3 张卡量成 123.7，实际 178）；
            return hi                                         # 这么少的卡不会被压窄，就是上限宽。开局就压窄的队伍打到后面会走到这里（审计 C06）
        return card_width(img, hud)

    def learn(self, img, hud, cards_left_to_right):
        cw = card_width(img, hud)
        n = len(cards_left_to_right)
        hi = hud.card_width_bounds_px()[1]
        self.cw, self.n_learned, self.cw_full = cw, n, abs(cw - hi) <= 0.03 * hi
        for i, cid in enumerate(cards_left_to_right):
            p = self._patch(img, hud, n - 1 - i, cw)
            if p is not None:
                self.templates[cid] = p
        return cw

    def scores(self, img, hud, cid, cw=None, max_slots=14, n=None):
        t = self.templates.get(cid)
        if t is None:
            return None, []
        cw = cw or self.width(img, hud, n)
        out = []
        for s in range(max_slots):
            if hud.w - (s + 0.5) * cw < 0:                  # 边框可能差不到一像素；头像区是否完整由 _patch 查
                break
            p = self._patch(img, hud, s, cw)
            out.append(float(np.dot(t, p)) if p is not None else -1.0)
        return cw, out

    def learn_new(self, img, hud, cid, n_visible, threshold=0.6):
        """卡栏上出现了还没模板的卡（召唤物、主人上场后才有的卡）：找和所有已知模板都不像的卡位，正好一张就学它。
        返回 (右数第几张或 None, 卡宽, 说明)。已知卡暗着（费用不够）、在再部署倒计时时也可能不像，那时多于一张就放弃。"""
        cw = self.width(img, hud, n_visible)
        unknown = []
        for s in range(n_visible):
            p = self._patch(img, hud, s, cw)
            if p is None:
                continue
            best = max((float(np.dot(t, p)) for t in self.templates.values()), default=-1.0)
            if best < threshold:
                unknown.append((s, p))
        other, sc = self.best_at(img, hud, n_visible, cw)                  # 记账最左那张再往左一格
        if other is not None and sc >= threshold:
            return None, cw, (f"记账最左边再往左一张截图里像已知的卡 {other}（{sc:.2f}）：卡栏比记账多，"
                              "新卡可能在更左边，不认、不学")
        if len(unknown) == 1:
            self.templates[cid] = unknown[0][1]
            return unknown[0][0], cw, "新卡（和已知卡都不像的那一张，顺便学了模板）"
        return None, cw, f"和已知卡都不像的有 {len(unknown)} 张，认不出哪张是它"

    def best_at(self, img, hud, slot, cw, exclude=None):
        """右数第 slot 张最像哪张已知卡：(卡 id, 相似度)；没有模板或这一格出了画面给 (None, -1)。"""
        p = self._patch(img, hud, slot, cw)
        if p is None:
            return None, -1.0
        best = (None, -1.0)
        for k, t in self.templates.items():
            if k == exclude:
                continue
            s = float(np.dot(t, p))
            if s > best[1]:
                best = (k, s)
        return best

    def visible_order(self, img, hud, cards, threshold):
        """重排后按当前截图对齐整栏。每张只出现一次，最多留一张没有模板的新卡或被挡住的卡。"""
        n = len(cards)
        cw = self.width(img, hud, n)
        left = set(cards)
        if n < 2 or len(left) != n or self.best_at(img, hud, n, cw)[1] >= threshold:
            return None
        order = []
        for slot in reversed(range(n)):
            name, score = self.best_at(img, hud, slot, cw)
            if name is None:                             # 这个位置连头像区都没取到，不能当成新卡
                return None
            if score < threshold:
                order.append(None)
            elif name not in left:
                return None
            else:
                left.remove(name)
                order.append(name)
        if len(left) > 1:
            return None
        if left:
            order[order.index(None)] = left.pop()
        return order

    def locate(self, img, hud, cid, threshold=0.6, n=None):
        """(右数第几张, 相似度, 卡宽)；没认到给 (None, 最高分, 卡宽)。n = 记账的卡数：给了就只找到记账最左再往左两格
        （再往左是战场背景）。认到的那一格另一张已知卡更像时也算没认到（第四轮审计 F03）。"""
        cw, sc = self.scores(img, hud, cid, n=n, max_slots=14 if n is None else min(14, n + 2))
        if not sc:
            return None, None, cw
        i = int(np.argmax(sc))
        if sc[i] < threshold:
            return None, sc[i], cw
        other, so = self.best_at(img, hud, i, cw, exclude=cid)
        if other is not None and so > sc[i] + 0.05:
            return None, sc[i], cw
        return i, sc[i], cw


# —— 暂停 / 倍速图标（只给读截图用；实战用队友时钟的暂停判断） ——
GLYPH_BRIGHT = 180


def _glyph_area(img, box, scale720):
    x0, y0, x1, y1 = box
    sub = img[max(0, y0):max(0, y1), max(0, x0):max(0, x1)].astype(int)
    if sub.size == 0:
        return None
    bright = (sub[..., 0] > GLYPH_BRIGHT) & (sub[..., 1] > GLYPH_BRIGHT) & (sub[..., 2] > GLYPH_BRIGHT)
    return float(bright.sum()) / (scale720 * scale720)


def pause_state(img, hud):
    """暂停键图标亮像素面积（按 1280×720 归一化）：运行中两竖条 560–710，已暂停三角 380–500（费用尺 battle_state.rs 的阈值）。"""
    x0, y0 = hud._tr(138.0, 57.0)
    x1, y1 = hud._tr(75.0, 103.5)
    a = _glyph_area(img, (int(x0), int(y0), int(x1), int(y1)), hud.s * 1.5 * hud.e)
    if a is None:
        return "unknown", a
    if 560 <= a <= 710:
        return "running", a
    if 380 <= a <= 500:
        return "paused", a
    return "unknown", a


SPEED_BRIGHT = 220
SPEED_MIN_PX = 150                  # 1920×1080、界面缩放 90%：正视 771、侧视 0（用户 2026-12-17 的三张截图）


def speed_box(hud):
    """倍速键取样区 (x0, y0, x1, y1)：中心往四边各约 40 像素。时钟截图时顺手取这一块（clock.SealClock）。"""
    cx, cy = hud.speed_button
    half = 45.0 * hud.k
    return max(0, int(cx - half)), max(0, int(cy - half)), max(0, int(cx + half)), max(0, int(cy + half))


def _speed_lit(img, hud):
    x0, y0, x1, y1 = speed_box(hud)
    return img[y0:y1, x0:x1, :3].min(axis=2) > SPEED_BRIGHT if x1 > x0 and y1 > y0 else None


def speed_shown(img, hud):
    """右上角倍速键（1X / 2X）在不在。客户端里这个键只在平常的战斗画面显示：单位菜单开着、拖着卡、选朝向、点开卡、
    开局动画、系统菜单时都不显示（机器码，国服 2.7.81；真机截图：菜单开着 2 张都不在，没选中单位 8 张都在）。
    数取样区里三个通道都过 SPEED_BRIGHT 的像素，按界面比例换算后过 SPEED_MIN_PX 就算在。返回 (在不在, 像素数)。"""
    lit = _speed_lit(img, hud)
    if lit is None or lit.size == 0:
        return False, 0
    f = hud.k / 0.9                 # k 已经包含分辨率和界面缩放
    n = int(lit.sum())
    return n >= SPEED_MIN_PX * f * f, n


# 右上角倍速键是 1X 还是 2X（用户 2026-12-22：智能倍速只能看这个，不能看时钟）。1920×1080、界面缩放 90% 的 473 张真机截图
# （正视，跑着、停着都有）：下半（箭头）亮像素 1X 251–253、2X 459；左上三分之一（数字）1X 190–192、2X 263–264。
# 界限取两类中间，两处都要对上；别的分辨率、界面缩放按 hud.k 换算，没有截图验证。
SPEED_ARROWS = {1: (190, 330), 2: (390, 560)}
SPEED_DIGIT = {1: (150, 228), 2: (230, 310)}


def speed_state(img, hud):
    """右上角倍速键：返回 (1 / 2 / "hidden" / None, (箭头像素, 数字像素))。"hidden" = 倍速键不显示（侧视：拿着卡、点住单位，
    这时 1X、2X 都一样慢，也按不到）；None = 显示了但认不出（被特效挡住之类）。取样区和 speed_shown 一样。"""
    b = _speed_lit(img, hud)
    if b is None:
        return "hidden", (0, 0)
    return speed_of(b, hud)


def speed_of(b, hud):
    """speed_state 的后半：b 是取样区里哪些像素够亮。"""
    f = hud.k / 0.9
    if int(b.sum()) < SPEED_MIN_PX * f * f:
        return "hidden", (0, 0)
    hh, ww = b.shape
    arrows = int(b[hh // 2:, :].sum()) / (f * f)
    digit = int(b[:hh // 2, :ww // 3].sum()) / (f * f)
    for x in (1, 2):
        if SPEED_ARROWS[x][0] <= arrows <= SPEED_ARROWS[x][1] and SPEED_DIGIT[x][0] <= digit <= SPEED_DIGIT[x][1]:
            return x, (round(arrows), round(digit))
    return None, (round(arrows), round(digit))


def cost_bar_fill(img, hud):
    """费用条填充像素（读截图用）。"""
    x1, x2, y = hud.cost_bar()
    row = img[y, x1:x2].astype(int)
    white = (row > 250).all(axis=1)
    if white[-1]:
        return x2 - x1, x2 - x1
    idx = np.nonzero(white[1:-1])[0]
    if idx.size:
        return int(idx[-1]) + 2, x2 - x1
    dim = ((row > 150) & (row <= 165)).all(axis=1)
    idx = np.nonzero(dim[1:-1])[0]
    return (int(idx[-1]) + 2 if idx.size else 0), x2 - x1
