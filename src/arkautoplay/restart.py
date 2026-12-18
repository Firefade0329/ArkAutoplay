"""本机实验：在游戏里按暂停菜单中间的“重新开始”，重开这一关（命令行 restart --live）。

不放弃行动，只用“重新开始”（用户 2026-12-19）。哪几个画面、按什么键、点哪里，都写在工作文件夹的
restart/restart.json 里，模板图放在同一个文件夹（用户截图以后做；不进 git）。程序只照着这份做，每一步：

- 截图，先看有没有“不许点”的画面（理智不足、源石补充这类）：看到了就停，什么都不点；
- key：按一个键；see：等某个画面出现，不点；click：等某个按钮出现，点它的中间；
- 等不到就停下，不猜着点。

做完以后等时钟读到新的一局（在战斗中、帧回到开头），才算重开成功。急停（急停键、鼠标甩到左上角、停止文件）随时管用：
每一个输入都过输入层的急停检查，收尾时松开所有按着的键和鼠标。

restart.json 的格式：
{
  "size": [1920, 1080],                       截模板时的游戏画面大小，不一样就不做
  "templates": {"名字": {"png": "文件名.png", "box": [x0, y0, x1, y1]}},   模板在那张截图里的位置
  "forbid": ["名字", ...],                    这些画面一出现就停
  "steps": [{"name": "说明", "do": "key", "key": "esc"},
            {"name": "说明", "do": "see", "see": "名字", "wait_s": 5},
            {"name": "说明", "do": "click", "see": "名字", "wait_s": 5, "after_ms": 500,
             "skip_if": "名字",                       已经看到这个画面就跳过这一步（比如菜单已经开着）
             "restart": true}],                       这一下就是“重新开始”：之前游戏要是停着，帧往前走就停下、补按暂停
  "battle_wait_s": 60                         点完以后最多等多久新的一局开始
}
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from arkautoplay.inputs import Abort

CONFIG = "restart.json"
MATCH_MIN = 0.90                # 模板和画面的相关系数到这么多才算看到了
SEARCH_PX = 24                  # 在模板原来的位置附近上下左右各找这么多像素
OPEN_FRAMES = 30                # 新的一局：时钟帧回到这么多以内
POLL_S = 0.2
KEYS = {"esc", "space", "enter", "v"}   # 能按的键。v：游戏开暂停菜单的快捷键（设置钮下面标着；程序点设置钮游戏不认，真机 2026-12-19）。
#                                          不放别的字母键（急停键 P 会被急停看门读到，技能、撤退键会按到战斗里）


def load_config(folder):
    """读 restart.json、核对格式、读模板图。有问题抛 Abort（说清楚缺什么）。"""
    from arkautoplay import imgio
    folder = Path(folder)
    p = folder / CONFIG
    if not p.exists():
        raise Abort(f"还没有重开的画面设置（{p} 不存在）：要先截暂停菜单、确认框这些画面，做成模板")
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as e:
        raise Abort(f"{p} 不是完整的 JSON（{e}）") from None
    size = cfg.get("size")
    if not (isinstance(size, list) and len(size) == 2 and all(isinstance(v, int) and v > 0 for v in size)):
        raise Abort(f"{p}：size 要写成 [宽, 高]")
    tpls = {}
    for name, t in (cfg.get("templates") or {}).items():
        box = t.get("box") if isinstance(t, dict) else None
        if not (isinstance(box, list) and len(box) == 4 and all(isinstance(v, int) for v in box)
                and 0 <= box[0] < box[2] <= size[0] and 0 <= box[1] < box[3] <= size[1]):
            raise Abort(f"{p}：模板 {name} 的 box 要写成画面里的 [x0, y0, x1, y1]")
        img = imgio.read_png(folder / t.get("png", ""))
        if img.shape[0] != box[3] - box[1] or img.shape[1] != box[2] - box[0]:
            raise Abort(f"{p}：模板 {name} 的图是 {img.shape[1]}×{img.shape[0]}，和 box 的大小对不上")
        tpls[name] = {"img": img, "box": box}
    for name in cfg.get("forbid") or []:
        if name not in tpls:
            raise Abort(f"{p}：forbid 里的 {name} 没有模板")
    steps = cfg.get("steps") or []
    if not steps:
        raise Abort(f"{p}：没有 steps")
    for i, st in enumerate(steps, 1):
        do = st.get("do")
        if do == "key":
            if st.get("key") not in KEYS:
                raise Abort(f"{p}：第 {i} 步只能按 {'、'.join(sorted(KEYS))}，这里是 {st.get('key')!r}")
        elif do in ("see", "click"):
            if st.get("see") not in tpls:
                raise Abort(f"{p}：第 {i} 步的 {st.get('see')!r} 没有模板")
        else:
            raise Abort(f"{p}：第 {i} 步的 do 只能是 key、see、click，这里是 {do!r}")
        if st.get("skip_if") is not None and st["skip_if"] not in tpls:
            raise Abort(f"{p}：第 {i} 步 skip_if 的 {st['skip_if']!r} 没有模板")
    return {"size": tuple(size), "templates": tpls, "forbid": list(cfg.get("forbid") or []), "steps": steps,
            "battle_wait_s": float(cfg.get("battle_wait_s", 60))}


def _gray(img):
    g = img.astype(np.float64)
    return g[..., 0] * 0.299 + g[..., 1] * 0.587 + g[..., 2] * 0.114 if g.ndim == 3 else g


def _box_sums(a, h, w):
    """每个 h×w 窗口里的和（积分图）。"""
    c = np.pad(a, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    return c[h:, w:] - c[:-h, w:] - c[h:, :-w] + c[:-h, :-w]


def match(img, tpl, box, search=SEARCH_PX):
    """在 box 附近 search 像素内逐像素找模板（归一化相关）。返回 (相关系数, 找到的 box)；画面太小找不了给 (0.0, None)。"""
    x0, y0, x1, y1 = box
    H, W = img.shape[:2]
    ax0, ay0 = max(0, x0 - search), max(0, y0 - search)
    ax1, ay1 = min(W, x1 + search), min(H, y1 + search)
    region = _gray(img[ay0:ay1, ax0:ax1])
    t = _gray(tpl)
    th, tw = t.shape
    if th < 2 or tw < 2 or region.shape[0] < th or region.shape[1] < tw:
        return 0.0, None
    t = t - t.mean()
    tn = float(np.sqrt((t * t).sum()))
    win = np.lib.stride_tricks.sliding_window_view(region, (th, tw))
    num = np.einsum("ijkl,kl->ij", win, t)                  # 模板减过均值：窗口的均值不用减
    n = th * tw
    s1, s2 = _box_sums(region, th, tw), _box_sums(region * region, th, tw)
    var = np.maximum(s2 - s1 * s1 / n, 0.0)
    den = np.sqrt(var) * tn
    with np.errstate(divide="ignore", invalid="ignore"):
        score = np.where(den > 1e-6, num / den, 0.0)
    iy, ix = np.unravel_index(int(np.argmax(score)), score.shape)
    bx, by = ax0 + int(ix), ay0 + int(iy)
    return float(score[iy, ix]), (bx, by, bx + (x1 - x0), by + (y1 - y0))


class Restarter:
    """照 restart.json 重开。grab()：截图（H×W×3）；inp：输入层（key / click，急停时抛 Abort）；clock.latest()：时钟读数。"""

    def __init__(self, cfg, grab, inp, clock, stop_event, log, sleep=time.sleep, now=time.monotonic, pause_key="space",
                 trace_dir=None, save=None):
        self.cfg, self.grab, self.inp, self.clock = cfg, grab, inp, clock
        self.stop_event, self.log, self.sleep, self.now = stop_event, log, sleep, now
        self.pause_key = pause_key
        self.trace_dir, self.save = trace_dir, save         # 给了就把每张截图存下来（查问题用），trace 记每张的时间和时钟读数
        self.trace = []
        self.done = []                                      # 做过的步（给明细）
        self.watch = None                                   # (开始时停着的帧)：点“重新开始”之前帧不该往前走

    def _check_stop(self):
        if self.stop_event.is_set():
            raise Abort("急停", "user")

    def _shot(self, tag=""):
        self._check_stop()
        img = self.grab()
        if img is None:
            raise Abort("截不到游戏画面")
        r = self.clock.latest()
        row = {"i": len(self.trace), "t": round(self.now(), 3), "tag": tag, "frame": r.frame, "paused": r.paused,
               "in_battle": r.in_battle, "source": r.source}
        self.trace.append(row)
        if self.trace_dir is not None and self.save is not None:
            self.save(img, Path(self.trace_dir) / f"{row['i']:03d}_{tag or 'shot'}.png")
        if self.watch is not None and r.in_battle and r.frame is not None and r.frame > self.watch + 3:
            raise Abort(f"游戏跑起来了（开始时停在第 {self.watch} 帧，现在第 {r.frame} 帧），还没点“重新开始”：停下", "running")
        h, w = img.shape[:2]
        if (w, h) != self.cfg["size"]:
            raise Abort(f"游戏画面是 {w}×{h}，模板是在 {self.cfg['size'][0]}×{self.cfg['size'][1]} 截的：不做")
        for name in self.cfg["forbid"]:
            t = self.cfg["templates"][name]
            score, _ = match(img, t["img"], t["box"])
            if score >= MATCH_MIN:
                raise Abort(f"看到了不该点的画面 {name}（相关 {score:.2f}），什么都没点，停下")
        return img

    def _seen(self, name, img):
        t = self.cfg["templates"][name]
        return match(img, t["img"], t["box"])

    def _wait_see(self, name, wait_s):
        end = self.now() + wait_s
        best = 0.0
        while True:
            img = self._shot(name)
            score, box = self._seen(name, img)
            if self.trace:
                self.trace[-1]["score"] = round(score, 3)
            best = max(best, score)
            if score >= MATCH_MIN:
                return score, box
            if self.now() >= end:
                raise Abort(f"等了 {wait_s:g} 秒没看到 {name}（最像的一次相关 {best:.2f}），不猜着点，停下")
            self.sleep(POLL_S)

    def _in_battle(self):
        r = self.clock.latest()
        return r, bool(r.in_battle and r.frame is not None)

    def run(self):
        """重开。成功返回新的一局读到的帧；不成抛 Abort（游戏在“点重新开始”之前跑起来了，就补按一次暂停）。"""
        try:
            return self._run()
        except Abort as e:
            if e.code == "running":
                self._pause_once()
            raise

    def _pause_once(self):
        """停下时游戏在跑：补按一次暂停键（越过急停，不越过前台），不核对、不按第二次（同实战的收尾）。"""
        try:
            self.inp.key(self.pause_key, force=True)
            self.log(f"  游戏在跑，补按了一次 {self.pause_key}")
        except Exception as e:  # noqa: BLE001
            self.log(f"  游戏在跑，补按暂停没成功（{e}）：请手动暂停")

    def _run(self):
        r, ok = self._in_battle()
        if not ok:
            raise Abort(f"时钟说现在不在战斗里（来源 {r.source}），不重开")
        f0 = r.frame
        if r.paused is True:
            self.watch = f0                                 # 开始时停着：点“重新开始”之前帧往前走就是不对
        self.log(f"重开前：第 {f0} 帧，{'暂停中' if r.paused is True else '在跑'}")
        restart_clicked = False
        for i, st in enumerate(self.cfg["steps"], 1):
            name = st.get("name") or st["do"]
            img = self._shot(f"step{i}")                    # 每一步之前都先看一眼有没有不该点的画面
            skip = st.get("skip_if")
            if skip:
                score, _ = self._seen(skip, img)
                if score >= MATCH_MIN:                      # 比如暂停菜单已经开着：不用再点设置钮
                    self.log(f"  {i}. {name}：已经看到 {skip}（相关 {score:.2f}），跳过")
                    continue
            if st["do"] == "key":
                self.inp.key(st["key"])
                self.log(f"  {i}. {name}：按了 {st['key']}")
            else:
                score, box = self._wait_see(st["see"], float(st.get("wait_s", 5)))
                if st["do"] == "click":
                    x, y = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
                    if st.get("restart"):                   # 点了“重新开始”以后帧会回到开头，不再看帧往前走
                        self.watch, restart_clicked = None, True
                    self.inp.click(x, y)
                    self.log(f"  {i}. {name}：点了 {st['see']} ({x},{y})，相关 {score:.2f}")
                else:
                    self.log(f"  {i}. {name}：看到了 {st['see']}，相关 {score:.2f}")
            self.done.append(name)
            self.sleep(float(st.get("after_ms", 300)) / 1000.0)
        self.watch = None
        if not restart_clicked:
            self.log("  注意：设置里没有一步标了 \"restart\": true，点完以后才不看帧")
        end = self.now() + self.cfg["battle_wait_s"]
        left = False                                        # 中间看到过“不在战斗”（换场景的那一下）
        while self.now() < end:
            self._check_stop()
            r, ok = self._in_battle()
            if not ok:
                left = True
            elif r.frame <= OPEN_FRAMES and (left or r.frame < f0):
                self.log(f"新的一局开始了：第 {r.frame} 帧")
                return r.frame
            self.sleep(POLL_S)
        raise Abort(f"点完以后 {self.cfg['battle_wait_s']:g} 秒没看到新的一局开始，停下（看一眼游戏停在哪个画面）")
