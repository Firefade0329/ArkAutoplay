"""卡的名字 ↔ id。轴里可以写中文名（伊内丝）、常用简称（凯尔希）或 id（char_4087_ines）。

内置表 data/names.json 是从游戏数据（ArknightsGameData 镜像的 character_table）里取的涤墨常用卡；
不在表里的名字原样当作卡名用（卡栏识别只看“卡栏:”那一行写的顺序，不需要 id）。
"""
from __future__ import annotations

import json

from arkautoplay.paths import DATA

BUILTIN_ALIASES = {"凯尔希": "char_1052_kalts2", "思衡托": "char_1052_kalts2", "可露": "char_4228_closur", "财": "trap_289_zicai",
                   "兵": "trap_291_zibin", "山": "trap_292_zishan", "石头": "token_10064_wang_stone1", "棋": "token_10064_wang_stone1",
                   "召唤物": "token_10066_closur_ourbase", "基地": "token_10066_closur_ourbase", "麦哲伦的无人机": "token_10005_mgllan_drone1"}


TOKEN_OWNERS = {"token_10066_closur_ourbase": "char_4228_closur", "token_10064_wang_stone1": "char_2027_wang",
                "token_10005_mgllan_drone1": "char_248_mgllan",
                **{f"token_10057_svash2_eagle{i}": "char_1045_svash2" for i in (1, 2, 3)}}  # 召唤物 → 主人（转换器写草稿用）


class Names:
    def __init__(self, table):
        self.table = table                                   # id → {"name", "position", ...}
        self.by_name = {}
        for cid, v in table.items():
            self.by_name[v.get("name") or cid] = cid
            self.by_name[cid] = cid
        for a, cid in BUILTIN_ALIASES.items():
            if cid in table:
                self.by_name.setdefault(a, cid)

    @classmethod
    def default(cls):
        p = DATA / "names.json"
        n = cls(json.loads(p.read_text(encoding="utf-8")) if p.exists() else {})
        d = DATA / "build_direction.json"
        if d.exists():
            n.direction = json.loads(d.read_text(encoding="utf-8")).get("cards", {})
        return n

    direction = {}                                           # 卡 id → 1（部署后要选朝向）/ 0（游戏直接朝左）

    def needs_direction(self, cid):
        """部署后游戏要不要玩家选朝向：True / False；不知道给 None。表来自客户端预制体
        `_buildCondition.needSpecifyDirection`（scripts/gen_direction_table.py）。表里没有的干员（char_）当要选：
        表里 13 个干员全是 1，干员部署后要选朝向（推断：没逐个读表外干员的预制体）。召唤物、关卡卡表外的给 None。"""
        v = self.direction.get(cid)
        if v is None:
            return True if str(cid or "").startswith("char_") else None
        return bool(v)

    def add_alias(self, alias, target):
        self.by_name[alias] = self.resolve(target)

    def resolve(self, s):
        s = str(s).strip()
        return self.by_name.get(s, s)

    def display(self, cid):
        if cid is None:
            return ""
        v = self.table.get(cid)
        return (v.get("name") if v else None) or cid

    def position(self, cid):
        """部署位置 MELEE / RANGED / ALL / NONE；不知道给 None。"""
        v = self.table.get(cid)
        return v.get("position") if v else None
