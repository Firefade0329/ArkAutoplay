"""卡栏记账：按轴的“卡栏:”“召唤:”两行，记每一步之后卡栏上从左到右是哪些卡、格子上有谁。

实战里每次点卡前先用截图模板找卡（vision.CardBar）；找不到才用这里记的账。记账和轴对不上时只提示、照轴执行
（引擎导出的轴每一步都在引擎里做成过；真机能不能点中交给截图核对）。

卡栏顺序（客户端 CN 2.7.81 机器码，研究项目读的）：
- 牌组开局排一次（`DefaultGameMode.SortDeck`），依次按升序比：是否预设（关卡给的卡算预设，
  排在所有干员和召唤物后面，0 费也一样）→ 是否助战 → 当前费用 → 职业枚举值 → 卡键（字符串）。
- 屏幕上从左往右只摆可见的卡（`UICardList._RefreshCardList`，`HorizontalLayoutGroup` 可见槽 0 在最左）。
  不显示：剩 0 张、已在场（状态 USING）、召唤物的主人不在场（`Deck.Card.get_isHiddenByCardState`、
  `Deck.TokenCard` 的覆写）。冷却中、还有张数的卡照样显示。召唤物卡出现时就在它排序后的位置。
- 平时不重排：只有挂着卡组光环、费用又变了才按费用重排（`Deck.OnCardCostChanged`），这套编队在引擎回放里没触发。
- 例（7457 轴，引擎回放）：439 帧放下可露希尔后：指挥中心 → 望 → 凯尔希·思衡托 → 真言 → 酒神 → 书刀；
  2370 帧：棋子 → 财字 → 书刀（冷却中）。
记账怎么用：干员的先后照“卡栏:”（游戏里看到的开局顺序，已经是排好的）；召唤物按费用插进干员里（费用表 DECK_COST，
没有的当 0 费，干员费用不知道时当它比召唤物贵——推断）；关卡卡排在最后，按（费用、卡键）。助战、同费用时的职业比较不管。

其他规则：
- 指挥中心撤退后不离场：召唤物形态下撤退 = 转成战术点形态，单位不结束、卡不回收（`RallyPoint.Withdraw`；
  研究项目 2026-12-08 的界面审计；引擎 b139 回放 7457 轴：632、1750、4195、5725 四次撤回都没离场）。
- 书刀放下后挖完字自己离场，卡回卡栏冷却，剩余次数一直是 1；挖出的字变成一张字卡（财字、兵字……），剩余次数加 1；
  字卡用掉后并进格子、自己离场（引擎 b139 回放的每秒快照）。挖出哪个字取决于书刀放在哪一格，记账不知道：
  按轴里书刀之后第一次用到的字卡算（plan）；轴里没用到的记成一张不知道是哪张的字卡（UNKNOWN，0 费，排在关卡卡最前面）。
  字卡 id 按 `trap_<数字>_zi…` 认。
"""
from __future__ import annotations

import re

STAYS_ON_RETREAT = {"token_10066_closur_ourbase"}           # 指挥中心
RETURNS_BY_ITSELF = {"trap_286_tjgsd"}                       # 书刀
SPAWNED_BY_SKILL = {"token_10055_phatm2_mndclv"}             # 酒神技能生成的迷狂牢笼：撤它照格去点
UNKNOWN = "<字卡?>"
_DIG_RE = re.compile(r"trap_\d+_zi[a-z]+")

# 开局费用：研究项目模拟器开局那一帧（7457 轴编队：满潜、920 词条）。干员的费用随潜能、词条变，只给转换器排草稿用；
# 召唤物、关卡卡的费用决定它们插在哪。
DECK_COST = {
    "token_10055_phatm2_mndclv": 0, "token_10066_closur_ourbase": 0, "token_10064_wang_stone1": 2,
    "trap_285_tjggt": 5, "trap_286_tjgsd": 20, "trap_287_baizi": 5, "trap_289_zicai": 0, "trap_290_zishi": 0,
    "trap_291_zibin": 0, "trap_292_zishan": 20, "trap_294_ziyou": 0, "trap_295_ziyin": 0,
    "char_4087_ines": 9, "char_2027_wang": 10, "char_4228_closur": 13, "char_1052_kalts2": 17,
    "char_4204_mantra": 19, "char_1042_phatm2": 28,
}


def is_dig_card(card):
    """书刀挖出来的字卡（开局 0 张、不显示）。"""
    return bool(card) and bool(_DIG_RE.fullmatch(card))


class BarTracker:
    def __init__(self, cards, tokens=None, steps=None):
        self.cards = list(cards)                                  # 开局卡栏，从左到右（游戏里看到的）
        self.tokens = dict(tokens or {})                          # 召唤物 / 关卡卡 id → {"owner": 主人 id（关卡卡为空）, "stock": n}
        self.stock = {t: (0 if is_dig_card(t) else int(v.get("stock", 1))) for t, v in self.tokens.items()}
        self.on_tile = {}
        self.deployed = set()                                     # 部署过的卡（判断召唤物的主人上没上过场）
        self.unknown = 0                                          # 书刀挖出、轴里没用到的字卡（不知道是哪张）
        self.grant_at = {}                                        # 书刀那一步的行号 → 它挖出的字卡（按轴推）
        self.deck = self._deck_order()
        if steps is not None:
            self.plan(steps)

    # —— 顺序 ——
    def is_level(self, c):
        return c.startswith("trap_") or (c in self.tokens and not self.tokens[c].get("owner"))

    def _deck_order(self):
        """开局排序后的牌组（见文件开头）。"""
        ops = [c for c in self.cards if c not in self.tokens and not self.is_level(c)]
        owned = sorted((t for t, v in self.tokens.items() if v.get("owner") and t not in ops),
                       key=lambda t: (DECK_COST.get(t, 0), t))
        front = list(ops)
        for t in owned:                                           # 插在第一个“比它贵”的干员前面（费用不知道当更贵）
            tc = DECK_COST.get(t, 0)
            i = next((k for k, c in enumerate(front)
                      if c in ops and (DECK_COST.get(c) is None or DECK_COST[c] > tc)), len(front))
            j = max((k + 1 for k, c in enumerate(front) if c in owned), default=0)  # 召唤物之间保持排好的先后
            front.insert(max(i, j), t)
        level = [c for c in self.cards if c not in front] + [t for t in self.tokens if t not in front and t not in self.cards]
        known = sorted((c for c in level if c in DECK_COST), key=lambda c: (DECK_COST[c], c))
        return front + known + [c for c in level if c not in DECK_COST]

    def _shown(self, c, on):
        if c in RETURNS_BY_ITSELF:                                # 书刀：剩余一直是 1，冷却中也显示
            return True
        if is_dig_card(c):
            return self.stock.get(c, 0) > 0
        if c in self.tokens:
            owner = self.tokens[c].get("owner")
            return self.stock.get(c, 0) > 0 and (not owner or owner in on)
        if self.is_level(c):
            return True
        return c not in on                                        # 干员：在场时不显示

    @property
    def visible(self):
        """现在卡栏上从左到右的卡。"""
        on = set(self.on_tile.values())
        out = [c for c in self.deck if self._shown(c, on)]
        if self.unknown:                                          # 不知道是哪张的字卡：0 费关卡卡，排在关卡卡里费用大于 0 的前面
            i = next((k for k, c in enumerate(out) if self.is_level(c) and DECK_COST.get(c, 1) > 0), len(out))
            out[i:i] = [UNKNOWN] * self.unknown
        return out

    @property
    def count(self):
        return len(self.visible)

    def slot_of(self, card):
        """右数第几张（0 = 最右）；不在栏上给 None。"""
        v = self.visible
        if card not in v:
            return None
        return len(v) - 1 - v.index(card)

    # —— 状态 ——
    def plan(self, steps):
        """书刀挖出哪张字卡：按轴里书刀之后、第一次用到的字卡算（一张书刀配一张字卡，按先后配对）。"""
        self.grant_at = {}
        pending = []
        for s in steps:
            if s.op != "deploy":
                continue
            if s.card in RETURNS_BY_ITSELF:
                pending.append(s.line)
            elif is_dig_card(s.card) and pending:
                self.grant_at[pending.pop(0)] = s.card

    def copy(self):
        b = BarTracker(self.cards, self.tokens)
        b.stock, b.on_tile, b.deployed = dict(self.stock), dict(self.on_tile), set(self.deployed)
        b.unknown, b.grant_at = self.unknown, dict(self.grant_at)
        return b

    def on_field(self, card):
        return card not in self.tokens and card in self.on_tile.values()

    def owner_missing(self, card):
        """召唤物的主人在这之前一次都没上过场：卡不可能出现。"""
        owner = self.tokens.get(card, {}).get("owner")
        return bool(owner) and owner not in self.deployed

    def slot_if_returned(self, card):
        """记账说干员还在场上、轴却要再部署它：多半是被打倒回了卡栏。按回到卡栏算右数第几张。"""
        b = self.copy()
        for t, c in list(b.on_tile.items()):
            if c == card:
                b.on_tile.pop(t)
        return b.slot_of(card)

    def deploy(self, card, tile, line=None):
        self.deployed.add(card)
        if card in RETURNS_BY_ITSELF:                             # 书刀：卡留在栏上（冷却），不占格；挖出一张字卡
            g = self.grant_at.get(line)
            if g is None:
                self.unknown += 1
            else:
                self.stock[g] = self.stock.get(g, 0) + 1
            return
        if is_dig_card(card):                                     # 字卡：用掉一张，并进格子、不占格
            self.stock[card] = self.stock.get(card, 0) - 1
            return
        if self.on_field(card):                                   # 被打倒过：先当它回了卡栏
            for t, c in list(self.on_tile.items()):
                if c == card:
                    self.on_tile.pop(t)
        if card in self.tokens:
            self.stock[card] = self.stock.get(card, 1) - 1
        self.on_tile[tuple(tile)] = card

    def retreat(self, tile):
        """撤掉格上自己放的单位，返回它的卡；格上没有自己放的单位给 None。指挥中心撤了还留在格上。"""
        tile = tuple(tile)
        card = self.on_tile.get(tile)
        if card is None:
            return None
        if card in STAYS_ON_RETREAT:
            return card
        self.on_tile.pop(tile)
        return card
