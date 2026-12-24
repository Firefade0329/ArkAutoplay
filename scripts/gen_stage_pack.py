"""把 Arknights-Tile-Pos 的关卡文件压成一个：src/arkautoplay/data/stage_pack.json.gz（全部关卡的地图、高台、可部署格、相机位置）。

数据来自 https://github.com/yuanyan3060/Arknights-Tile-Pos（MIT，许可原文在 data/LICENSE-Arknights-Tile-Pos.txt），
MAA 的 resource/Arknights-Tile-Pos 就是它。出了新关卡，更新那个文件夹以后重跑一遍：

  .venv/Scripts/python.exe scripts/gen_stage_pack.py <Arknights-Tile-Pos 文件夹>

每张图记成 [宽, 高, 相机位置, 格子]：格子从最上面一行起、从左到右，一格一个数字 = 高台 × 4 + 能放什么（0 不能，1 近战，2 远程，3 都行）。
关卡号（1-7）、stageId（main_01-07）都能找到关卡；同一个关卡号对到几张不一样的图时，几个都记下来，由人写清楚。
"""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "src" / "arkautoplay" / "data" / "stage_pack.json.gz"


def main(src):
    src = Path(src)
    maps, at, levels, keys = [], {}, {}, {}
    files = sorted(p for p in src.glob("*.json") if p.name != "overview.json")
    for p in files:
        d = json.loads(p.read_text(encoding="utf-8"))
        level = d["levelId"].split("/")[-1].lower()
        cells = "".join(str(4 * t["heightType"] + t["buildableType"]) for row in d["tiles"] for t in row)
        if len(cells) != d["width"] * d["height"] or any(t["heightType"] not in (0, 1) for row in d["tiles"] for t in row):
            raise SystemExit(f"{p.name}：格子数或高低不对")
        m = json.dumps([d["width"], d["height"], d["view"][0], cells])
        if m not in at:
            at[m] = len(maps)
            maps.append(json.loads(m))
        if levels.setdefault(level, at[m]) != at[m]:
            raise SystemExit(f"{level} 有两张不一样的图")
        for k in (d["code"], d["stageId"]):
            if k:
                keys.setdefault(k.lower(), set()).add(level)

    def pick(found):
        found = sorted(found, key=lambda x: (not x.startswith("level_main"), x))
        return found[0] if len({levels[x] for x in found}) == 1 else found     # 图一样就随便一个，主线优先
    keys = {k: pick(v) for k, v in sorted(keys.items())}
    keys = {k: v for k, v in keys.items() if v != k}
    d = {"source": "Arknights-Tile-Pos (MIT)", "files": len(files), "maps": maps, "levels": levels, "keys": keys}
    OUT.write_bytes(gzip.compress(json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 9, mtime=0))
    print(f"{len(files)} 个文件 → {len(levels)} 关、{len(maps)} 张不同的图、{len(keys)} 个写法"
          f"（{sum(isinstance(v, list) for v in keys.values())} 个对到不止一张图），{OUT.stat().st_size:,} 字节")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
