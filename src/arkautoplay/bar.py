"""卡栏记账：按轴的“卡栏:”“召唤:”两行，记每一步之后卡栏上从左到右是哪些卡、格子上有谁。

实战里每次点卡前先用截图模板找卡（vision.CardBar）；找不到才用这里记的账。记账和轴对不上时只提示、照轴执行
（引擎导出的轴每一步都在引擎里做成过；真机能不能点中交给截图核对）。

规则和依据：
- 召唤物剩 0 张时卡不显示（客户端：`TokenCard.readyToSpawn` 先看 `isMaxDeployed`，剩余 0 张 `isHiddenByCardState` 为真；
  研究项目的界面审计）。
- 指挥中心撤退后不离场：召唤物形态下撤退 = 转成战术点形态，单位不结束、卡不回收（`RallyPoint.Withdraw`；
  同一份审计；引擎 b139 回放 7457 轴：632、1750、4195、5725 四次撤回都没离场）。
- 书刀放下后挖完字自己离场，卡回卡栏冷却，剩余次数一直是 1；挖出的字变成一张字卡（财字、兵字……），剩余次数加 1；
  字卡用掉后并进格子、自己离场（引擎 b139 回放的每秒快照：书刀 2310 在场 → 2370 冷却、财字 0 → 1 → 2790 用掉回 0）。
  挖出哪个字取决于书刀放在哪一格（格子还会被打乱），记账不知道：按轴里书刀之后第一次用到的字卡算（plan）。
  字卡 id 按 `trap_<数字>_zi…` 认（财字 zicai、兵字 zibin、山字 zishan……，只核对过财字）。
- 卡栏从左到右：每个干员后面紧跟它的召唤物卡（编队顺序），最后是关卡给的卡（涤墨：山脊、书刀、断、财字、食字、兵字……）。
  依据：研究项目的 C++ 模拟器建牌组就是这个顺序（干员卡后面马上加它的召唤物卡）；队友真机（b9eba26）
  按“干员全部在前、召唤物在后”（研究项目 Python 版照机器码还原的 `Deck` 构造）记账时，指挥中心不在记账说的右数第 2 张，
  和这个顺序对得上。两个引擎在这里不一样，界面刷新卡栏的代码（`UICardList._RefreshCardList`）没读完，所以仍是推断；
  召唤物卡第一次出现时，截图里正好只有一张认不出的卡就信截图（executor._find_card）。只有挂着卡组光环时费用一变才按费用重排
  （`Deck.OnCardCostChanged` / `Deck.Compare`），引擎回放 7457 轴 0–4500 帧顺序没变。下标小的在左：
  队友真机看到开局最右边是书刀。干员上场后卡不显示，撤回后回到原位。
"""
from __future__ import annotations

import re

STAYS_ON_RETREAT = {"token_10066_closur_ourbase"}           # 指挥中心
RETURNS_BY_ITSELF = {"trap_286_tjgsd"}                       # 书刀
SPAWNED_BY_SKILL = {"token_10055_phatm2_mndclv"}             # 酒神技能生成的迷狂牢笼：没有卡，不是自己放的
_DIG_RE = re.compile(r"trap_\d+_zi[a-z]+")


def is_dig_card(card):
    """书刀挖出来的字卡（开局 0 张、不显示）。"""
    return bool(card) and bool(_DIG_RE.fullmatch(card))


class BarTracker:
    def __init__(self, cards, tokens=None, steps=None):
        self.cards = list(cards)                                  # 开局卡栏，从左到右（可以含召唤物）
        self.tokens = dict(tokens or {})                          # 召唤物 id → {"owner": 主人 id, "stock": n}
        self.stock = {t: (0 if is_dig_card(t) else int(v.get("stock", 1))) for t, v in self.tokens.items()}
        self.order = {c: i for i, c in enumerate(self._deck_order())}
        # 没有主人的卡（关卡给的）开局就在，字卡除外（开局 0 张、不显示）；有主人的等主人上场
        self.visible = [c for c in self.cards
                        if not is_dig_card(c) and (c not in self.tokens or not self.tokens[c].get("owner"))]
        for t, v in self.tokens.items():                          # 关卡给的卡没写进卡栏：排在关卡卡里（最好写进卡栏）
            if not v.get("owner") and not is_dig_card(t) and t not in self.visible:
                self.visible.append(t)
        self._sort()
        self.on_tile = {}
        self.deployed = set()                                     # 部署过的卡（判断召唤物的主人上没上过场）
        self.extra = 0                                            # 卡栏上多出来、记账不知道是哪张的卡（书刀挖出、轴里没用的字卡）
        self.grant_at = {}                                        # 书刀那一步的行号 → 它挖出的字卡（按轴推）
        if steps is not None:
            self.plan(steps)

    def _deck_order(self):
        """牌组顺序（见文件开头）：干员（卡栏里写的先后），每个后面紧跟它的召唤物 → 主人不在卡栏里的召唤物 →
        关卡给的卡（卡栏里写的先后，没写的在后）。"""
        level = lambda c: c.startswith("trap_") or (c in self.tokens and not self.tokens[c].get("owner"))  # noqa: E731
        ops = [c for c in self.cards if c not in self.tokens and not level(c)]
        out = []
        for o in ops:
            out.append(o)
            out += [t for t, v in self.tokens.items() if v.get("owner") == o]
        out += [t for t, v in self.tokens.items() if v.get("owner") and t not in out]
        out += [c for c in self.cards if c not in out]
        out += [t for t in self.tokens if t not in out]
        return out

    def _sort(self):
        n = len(self.order)
        self.visible.sort(key=lambda c: self.order.get(c, n))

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
        b.stock, b.visible, b.on_tile = dict(self.stock), list(self.visible), dict(self.on_tile)
        b.deployed, b.extra, b.grant_at = set(self.deployed), self.extra, dict(self.grant_at)
        return b

    @property
    def count(self):
        """卡栏上一共几张（含记账不知道是哪张的）。"""
        return len(self.visible) + self.extra

    def slot_of(self, card):
        """右数第几张（0 = 最右）；不在栏上给 None。"""
        if card not in self.visible:
            return None
        return len(self.visible) - 1 - self.visible.index(card)

    def on_field(self, card):
        return card not in self.tokens and card in self.on_tile.values()

    def owner_missing(self, card):
        """召唤物的主人在这之前一次都没上过场：卡不可能出现。"""
        owner = self.tokens.get(card, {}).get("owner")
        return bool(owner) and owner not in self.deployed

    def slot_if_returned(self, card):
        """记账说干员还在场上、轴却要再部署它：多半是被打倒回了卡栏。按回到原位算右数第几张。"""
        b = self.copy()
        for t, c in list(b.on_tile.items()):
            if c == card:
                b.on_tile.pop(t)
                b._back_to_bar(c)
        return b.slot_of(card)

    def deploy(self, card, tile, line=None):
        self.deployed.add(card)
        if card in RETURNS_BY_ITSELF:                             # 书刀：卡留在栏上（冷却），不占格；挖出一张字卡
            g = self.grant_at.get(line)
            if g is None:
                self.extra += 1
            else:
                self.stock[g] = self.stock.get(g, 0) + 1
                if g not in self.visible:
                    self.visible.append(g)
                    self._sort()
            return
        if is_dig_card(card):                                     # 字卡：用掉一张，并进格子、不占格
            self.stock[card] = self.stock.get(card, 0) - 1
            if self.stock[card] <= 0 and card in self.visible:
                self.visible.remove(card)
            return
        if self.on_field(card):                                   # 被打倒过：先当它回了卡栏
            for t, c in list(self.on_tile.items()):
                if c == card:
                    self.on_tile.pop(t)
                    self._back_to_bar(c)
        if card in self.tokens:
            self.stock[card] = self.stock.get(card, 1) - 1
            if self.stock[card] <= 0 and card in self.visible:
                self.visible.remove(card)
        elif card in self.visible:
            self.visible.remove(card)
            for t, v in self.tokens.items():
                if v.get("owner") == card and t not in self.visible and self.stock.get(t, 0) > 0:
                    self.visible.append(t)
            self._sort()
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
        self._back_to_bar(card)
        return card

    def _back_to_bar(self, card):
        if card in self.tokens:
            return
        if card not in self.visible:                              # 回到牌组里的原位
            self.visible.append(card)
        self._sort()
