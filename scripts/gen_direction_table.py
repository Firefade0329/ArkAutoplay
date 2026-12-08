"""从客户端预制体数据生成“部署后要不要选朝向”表：src/arkautoplay/data/build_direction.json。

数据：研究项目从客户端解出的预制体目录（每张卡一个 <卡 id>.json），
每张卡的 `_buildCondition.needSpecifyDirection`：1 = 松手后要玩家选朝向；0 = 游戏直接按朝左部署，玩家选不了
（客户端代码 UIDragAndPutDownState._PutDownInternal 读这个字节，为 0 就直接以朝向 3 调
_OnDirectionSelected——研究项目 2026-12-08 读的）。

用法（在仓库根）：.venv/Scripts/python.exe scripts/gen_direction_table.py <prefabs 目录>
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src" / "arkautoplay" / "data" / "build_direction.json"


def find_values(obj, out):
    if isinstance(obj, dict):
        bc = obj.get("_buildCondition")
        if isinstance(bc, dict) and "needSpecifyDirection" in bc:
            out.append(int(bc["needSpecifyDirection"]))
        for v in obj.values():
            find_values(v, out)
    elif isinstance(obj, list):
        for v in obj:
            find_values(v, out)


def main(prefabs):
    prefabs = Path(prefabs)
    src = json.loads((prefabs.parent / "SOURCE.json").read_text(encoding="utf-8")) if (prefabs.parent / "SOURCE.json").exists() else {}
    cards, odd, digest = {}, {}, hashlib.sha256()
    for p in sorted(prefabs.glob("*.json")):
        if not p.stem.startswith(("char_", "token_", "trap_")):
            continue
        raw = p.read_bytes()
        digest.update(p.name.encode() + raw)
        vals = []
        find_values(json.loads(raw), vals)
        if not vals:
            continue
        if len(set(vals)) > 1:
            odd[p.stem] = vals
        cards[p.stem] = max(vals)
    out = {"_source": {"what": "_buildCondition.needSpecifyDirection（1 = 要选朝向，0 = 游戏直接朝左）",
                       "client_resource_version": src.get("client_resource_version"), "game_version": src.get("game_version"),
                       "prefabs_dir": "研究项目导出的预制体（客户端资源 " + prefabs.parent.name + "）",
                       "sha256_of_inputs": digest.hexdigest()[:16],
                       "machine_code": "UIDragAndPutDownState._PutDownInternal：为 0 时直接以朝向 3 调 _OnDirectionSelected",
                       "conflicting": odd},
           "cards": cards}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    print(f"写了 {OUT}：{len(cards)} 张卡；要选朝向 {sum(cards.values())} 张，不用选 {len(cards) - sum(cards.values())} 张"
          + (f"；同一张卡有不同值：{odd}" if odd else ""))
    for k in sorted(cards):
        print(f"  {k}: {cards[k]}")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main(sys.argv[1])
