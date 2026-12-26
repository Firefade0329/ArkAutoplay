"""PNG 读写和标注用的画图函数。只用标准库和 NumPy（项目 .venv 里没有 Pillow，也不为原型新装包）。

- read_png：8 位、非隔行的灰度 / RGB / RGBA / 灰度带透明 PNG（游戏截图和常见截图工具存的 PNG 都是这种）。
- write_png：写 RGB。
- 画图：线、矩形、圆、箭头、5×7 点阵字（只有 ASCII：数字、大写字母和少量符号）。中文说明写在旁边的 JSON 和终端输出里。
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

import numpy as np

_SIG = b"\x89PNG\r\n\x1a\n"


def read_png(path):
    """读 PNG，返回 H×W×3 的 uint8（RGB）。不支持的格式直接报错。"""
    data = Path(path).read_bytes()
    if data[:8] != _SIG:
        raise ValueError(f"{path} 不是 PNG")
    p = 8
    width = height = depth = ctype = interlace = None
    idat = []
    while p < len(data):
        n = struct.unpack(">I", data[p:p + 4])[0]
        tag = data[p + 4:p + 8]
        body = data[p + 8:p + 8 + n]
        p += 12 + n
        if tag == b"IHDR":
            width, height, depth, ctype, _c, _f, interlace = struct.unpack(">IIBBBBB", body)
        elif tag == b"IDAT":
            idat.append(body)
        elif tag == b"IEND":
            break
    if depth != 8 or interlace != 0 or ctype not in (0, 2, 4, 6):
        raise ValueError(f"只支持 8 位非隔行的灰度/RGB/RGBA PNG（这张：位深 {depth}，颜色类型 {ctype}，隔行 {interlace}）")
    ch = {0: 1, 2: 3, 4: 2, 6: 4}[ctype]
    raw = zlib.decompress(b"".join(idat))
    stride = width * ch
    out = np.zeros((height, stride), np.uint8)
    prev = np.zeros(stride, np.int32)
    pos = 0
    for y in range(height):
        ft = raw[pos]
        line = np.frombuffer(raw, np.uint8, stride, pos + 1).astype(np.int32)
        pos += 1 + stride
        if ft == 0:
            cur = line
        elif ft == 2:
            cur = (line + prev) & 0xFF
        elif ft in (1, 3, 4):
            cur = np.zeros(stride, np.int32)
            for x in range(stride):            # 逐字节依赖左边的结果，只能顺序算；截图一般用 0/2 号滤波，慢路径少见
                a = cur[x - ch] if x >= ch else 0
                b = prev[x]
                if ft == 1:
                    cur[x] = (line[x] + a) & 0xFF
                elif ft == 3:
                    cur[x] = (line[x] + ((a + b) >> 1)) & 0xFF
                else:
                    c = prev[x - ch] if x >= ch else 0
                    pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                    pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                    cur[x] = (line[x] + pr) & 0xFF
        else:
            raise ValueError(f"PNG 第 {y} 行的滤波类型 {ft} 不认识")
        out[y] = cur
        prev = cur
    img = out.reshape(height, width, ch)
    if ch == 1:
        img = np.repeat(img, 3, axis=2)
    elif ch == 2:
        img = np.repeat(img[..., :1], 3, axis=2)
    elif ch == 4:
        img = img[..., :3]
    return np.ascontiguousarray(img)


def write_png(img, path):
    """写 RGB PNG（H×W×3 uint8）。"""
    img = np.ascontiguousarray(img, dtype=np.uint8)
    h, w = img.shape[:2]
    raw = b"".join(b"\x00" + img[y].tobytes() for y in range(h))

    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)

    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                           + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


# —— 画图 ——

def _put(img, x, y, col):
    if 0 <= y < img.shape[0] and 0 <= x < img.shape[1]:
        img[y, x] = col


def dot(img, x, y, col, r=1):
    xi, yi = int(round(x)), int(round(y))
    img[max(0, yi - r):max(0, yi + r + 1), max(0, xi - r):max(0, xi + r + 1)] = col     # 画面外的点不画（负的终点会从另一头切）


def line(img, a, b, col, width=1):
    x0, y0 = a
    x1, y1 = b
    n = int(max(abs(x1 - x0), abs(y1 - y0))) + 1
    r = max(0, (width - 1) // 2)
    for i in range(n + 1):
        t = i / max(n, 1)
        dot(img, x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, col, r)


def rect(img, x0, y0, x1, y1, col, width=1):
    for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
        line(img, a, b, col, width)


def circle(img, cx, cy, r, col, width=2):
    steps = max(24, int(2 * np.pi * r))
    pts = [(cx + r * np.cos(2 * np.pi * i / steps), cy + r * np.sin(2 * np.pi * i / steps)) for i in range(steps + 1)]
    for a, b in zip(pts, pts[1:]):
        line(img, a, b, col, width)


def arrow(img, a, b, col, width=2, head=12):
    line(img, a, b, col, width)
    ang = np.arctan2(b[1] - a[1], b[0] - a[0])
    for s in (-1, 1):
        t = ang + np.pi - s * 0.45
        line(img, b, (b[0] + head * np.cos(t), b[1] + head * np.sin(t)), col, width)


# 5×7 点阵字：每个字 7 行，每行 5 位（"#" 亮）
_FONT_SRC = {
    "0": ".###.#...##..###.#.###..##...#.###.", "1": "..#...##....#....#....#....#...###.",
    "2": ".###.#...#....#...#...#...#...#####", "3": "#####...#...#.....#.....##...#.###.",
    "4": "...#...##..#.#.#..#.#####...#....#.", "5": "#####.....####.....#....##...#.###.",
    "6": "..##..#...#....####.#...##...#.###.", "7": "#####....#...#...#...#....#....#...",
    "8": ".###.#...##...#.###.#...##...#.###.", "9": ".###.#...##...#.####....#...#..##..",
    "A": ".###.#...##...#######...##...##...#", "B": "####.#...##...#####.#...##...#####.",
    "C": ".###.#...##....#....#....#...#.###.", "D": "####.#...##...##...##...##...#####.",
    "E": "######....#....####.#....#....#####", "F": "######....#....####.#....#....#....",
    "G": ".###.#...##....#.####...##...#.####", "H": "#...##...##...#######...##...##...#",
    "I": ".###...#....#....#....#....#...###.", "J": "..###...#....#....#....#.#..#..##..",
    "K": "#...##..#.#.#..##...#.#..#..#.#...#", "L": "#....#....#....#....#....#....#####",
    "M": "#...###.###.#.##...##...##...##...#", "N": "#...###..##.#.##..###...##...##...#",
    "O": ".###.#...##...##...##...##...#.###.", "P": "####.#...##...#####.#....#....#....",
    "Q": ".###.#...##...##...##.#.##..#..##.#", "R": "####.#...##...#####.#.#..#..#.#...#",
    "S": ".####.....#.....###.....#....#####.", "T": "#####..#....#....#....#....#....#..",
    "U": "#...##...##...##...##...##...#.###.", "V": "#...##...##...##...##...#.#.#...#..",
    "W": "#...##...##...##.#.##.#.##.#..#.#..", "X": "#...##...#.#.#...#...#.#.#...##...#",
    "Y": "#...##...#.#.#...#....#....#....#..", "Z": "#####....#...#...#...#...#....#####",
    ":": ".......##..##.......##..##.........", "-": "...............#####...............",
    "(": "...#...#...#....#....#.....#.....#.", ")": ".#.....#.....#....#....#...#...#...",
    "/": "....#...#...#...#...#...#...#......", ",": "......................##...#...#...",
    ".": "...............................##..", "#": ".#.#..#.#.#####.#.#.#####.#.#..#.#.",
    ">": ".#.....#.....#.....#...#...#...#...", "+": ".......#....#..#####..#....#.......",
    "=": "..........#####.....#####..........", "_": "..............................#####",
    "?": ".###.#...#....#...#...#.........#..", " ": "." * 35,
}
_FONT = {k: np.array([c == "#" for c in v], bool).reshape(7, 5) for k, v in _FONT_SRC.items()}


def text(img, x, y, s, col, scale=2, bg=(0, 0, 0)):
    """在 (x, y) 左上角写 ASCII 字。小写自动转大写，不认识的字画成问号。bg 为 None 时不画底色。"""
    s = str(s).upper()
    w = len(s) * 6 * scale
    x, y = int(x), int(y)
    if bg is not None:
        img[max(0, y - scale):max(0, y + 8 * scale), max(0, x - scale):max(0, x + w)] = bg
    for i, ch in enumerate(s):
        g = _FONT.get(ch, _FONT["?"])
        for gy in range(7):
            for gx in range(5):
                if g[gy, gx]:
                    x0 = x + (i * 6 + gx) * scale
                    y0 = y + gy * scale
                    img[max(0, y0):max(0, y0 + scale), max(0, x0):max(0, x0 + scale)] = col
    return w
