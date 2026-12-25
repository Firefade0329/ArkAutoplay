"""关卡的地图数据：轴里“关卡:”写的是哪一关、多大、哪些格能放人、镜头在哪，这一关有没有印章条。

data/stages/<关卡 id>.json 是自己核对过的（现在只有涤墨），先用它；别的关从 data/stage_pack.json.gz 取
（Arknights-Tile-Pos 的全部关卡，scripts/gen_stage_pack.py 生成；涤墨那张和我们自己的逐格一样）。
"""
from __future__ import annotations

import functools
import gzip
import json

from arkautoplay.paths import DATA

DIMO = "level_crisis_v2_05-01"


def has_seal_bar(level_id):
    """画面顶上有没有印章条。它是涤墨那一季合约的机制（关卡数据里的 act49side_print_manager）；别的关同一高度可能有橙色的
    场景，费用尺会当成印章条卡住（LS-4 录像，三局都是），所以不是这一季就不看。"""
    return str(level_id or "").startswith("level_crisis_v2_05")


def clock_cycle(level_id):
    """时钟忘了圈数以后（关掉暂停菜单）帧会差多少的整数倍，给 rounds.FrameTrack。数费用条的时钟自己记着帧，不会忘：None。"""
    from arkautoplay.rounds import CYCLE
    return CYCLE if has_seal_bar(level_id) else None


@functools.lru_cache(maxsize=1)
def _pack():
    return json.loads(gzip.decompress((DATA / "stage_pack.json.gz").read_bytes()))


def resolve(name):
    """轴里写的关卡（1-7、main_01-07、level_main_01-07，不分大小写）→ 关卡 id。没有这一关、或者对到几张不同的图，给 ValueError。"""
    name = str(name or "").strip()
    if (DATA / "stages" / f"{name}.json").is_file():
        return name
    low = name.lower()
    if low in _pack()["levels"]:
        return low
    got = _pack()["keys"].get(low)
    if isinstance(got, list):
        raise ValueError(f"“{name}”有几张不一样的图，写清楚是哪一个：{'、'.join(got)}")
    if got is None:
        raise ValueError(f"没有关卡“{name}”的地图数据。写关卡号（1-7、LS-4）或者关卡 id（main_01-07）；新出的关卡可能还没收进来")
    return got


@functools.lru_cache(maxsize=8)
def _load(level_id):
    p = DATA / "stages" / f"{level_id}.json"
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    w, h, camera, cells = _pack()["maps"][_pack()["levels"][level_id]]
    at = {(i % w, h - 1 - i // w): int(c) for i, c in enumerate(cells)}         # 数据从最上面一行写起，我们的行从下往上数
    return {"level_id": level_id, "width": w, "height": h, "camera_world": camera, "highland_height": 0.4,
            "highland": sorted(t for t, c in at.items() if c >= 4),
            "buildable": {"MELEE": sorted(t for t, c in at.items() if c & 1), "RANGED": sorted(t for t, c in at.items() if c & 2)}}


def load(name):
    """关卡几何（camera.Stage 的内容）。"""
    return _load(resolve(name))
