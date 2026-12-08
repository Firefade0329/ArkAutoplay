"""从关卡数据（ArknightsGameData 的 levels/*.json）生成关卡几何文件：地图尺寸、高台格、可部署格、相机位置。

相机位置：涤墨（level_crisis_v2_05-01）用研究项目引擎按客户端资源算出的 (0, −6.1, −9.76)；
别的关先用常数表 `Consts.CAMERA_VIEWS[3]` 近似（推断，没核对），叠格线核对后再改。
"""
from __future__ import annotations

import json
from pathlib import Path

from arkautoplay.camera import CAMERA_VIEWS


def build(level_json, camera_world=None, camera_source=""):
    lvl = json.loads(Path(level_json).read_text(encoding="utf-8"))
    md = lvl["mapData"]
    rows = md["map"]
    n = len(rows)
    highland, build = [], {"MELEE": [], "RANGED": []}
    for y in range(n):
        for x in range(len(rows[0])):
            t = md["tiles"][rows[n - 1 - y][x]]          # 数据里 map[0] 是最上面一行（录像叠格线核过）
            if t.get("heightType") == "HIGHLAND":
                highland.append([x, y])
            bt = t.get("buildableType")
            if bt in ("MELEE", "RANGED"):
                build[bt].append([x, y])
            elif bt == "ALL":
                build["MELEE"].append([x, y])
                build["RANGED"].append([x, y])
    if camera_world is None:
        camera_world = list(CAMERA_VIEWS[3])
        camera_source = camera_source or "Consts.CAMERA_VIEWS[3]（地图中心为原点的近似，推断，没核对）"
    return {"level_id": lvl.get("levelId") or Path(level_json).stem, "width": len(rows[0]), "height": n,
            "camera_world": list(camera_world), "camera_world_source": camera_source, "highland_height": 0.4,
            "highland": highland, "buildable": build, "level_json": Path(level_json).name}
