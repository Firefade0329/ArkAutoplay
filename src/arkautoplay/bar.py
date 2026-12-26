"""卡栏记账：按轴的“卡栏:”“召唤:”两行，记每一步之后卡栏上从左到右是哪些卡、格子上有谁。

实战里每次点卡前先用截图模板找卡（vision.CardBar）；找不到才用这里记的账。记账和轴对不上时只提示、照轴执行
（引擎导出的轴每一步都在引擎里做成过；真机能不能点中交给截图核对）。

卡栏顺序（客户端 CN 2.7.81 机器码，研究项目读的）：
- 牌组开局排一次（`DefaultGameMode.SortDeck`），依次按升序比：是否预设（关卡给的卡算预设，
  排在所有干员和召唤物后面，0 费也一样）→ 是否助战 → 当前费用 → 职业枚举值 → 卡键（字符串）。
  所以助战干员排在自己所有的干员、召唤物后面，关卡卡（书刀、字卡）前面，不看费用。轴里用“助战:”一行说是谁：
  转换器排草稿、check 核对“卡栏:”、召唤物插位都用它。助战干员自己的召唤物带不带助战标记没读过，位置照旧按费用推（没核对）。
- 屏幕上从左往右只摆可见的卡（`UICardList._RefreshCardList`，`HorizontalLayoutGroup` 可见槽 0 在最左）。
  不显示：剩 0 张、已在场（状态 USING）、召唤物的主人不在场（`Deck.Card.get_isHiddenByCardState`、
  `Deck.TokenCard` 的覆写）。冷却中、还有张数的卡照样显示。召唤物卡出现时就在它排序后的位置。
- 平时不重排。凛御银灰的卡组光环会让卡栏按当前费用重排，关卡卡也一起排（国服 2.8.01，7-18 录像）。
  费用会随部署、天赋而变，不能从开局顺序算出新位置。实战用截图核对当前顺序，离线只记有哪些卡。
- 例（7457 轴，引擎回放）：439 帧放下可露希尔后：指挥中心 → 望 → 凯尔希·思衡托 → 真言 → 酒神 → 书刀；
  2370 帧：棋子 → 财字 → 书刀（冷却中）。
- 录像核对（2026-12-08，攻略组七人 920 的通关录像和未剪辑的试打录像，编队多一个麦哲伦）：
  开局 望10 → 可露希尔13 → 凯尔希17 → 真言19 → 麦哲伦20 → 酒神28 → 书刀20（伊内丝已上场）；真言是助战的那一局，
  真言排在酒神后面、书刀前面。放下可露希尔后指挥中心卡出现在最左边（望的左边）。书刀挖出财字后：
  无人机2 → 棋子2 → 可露希尔13（冷却）→ 财字0 → 书刀20（冷却）。这几处都和上面的规则一致；
  “召唤物紧跟主人”的旧记法（上一版）在这三处都对不上。棋子和伊内丝谁在左，录像里没见到两张同时在栏上（按规则棋子在左）。
记账怎么用：干员的先后照“卡栏:”（游戏里看到的开局顺序，已经是排好的）；召唤物按费用插进干员里（费用表 DECK_COST，
没有的当 0 费，干员费用不知道时当它比召唤物贵——推断）；关卡卡排在最后，按（费用、卡键）。助战、同费用时的职业比较不管。

其他规则：
- 指挥中心撤退后不离场：召唤物形态下撤退 = 转成战术点形态，单位不结束、卡不回收（`RallyPoint.Withdraw`；
  研究项目 2026-12-08 的界面审计；模拟器回放 7457 轴：632、1750、4195、5725 四次撤回都没离场）。
- 书刀放下后挖完字自己离场，卡回卡栏冷却，剩余次数一直是 1；挖出的字变成一张字卡（财字、兵字……），剩余次数加 1；
  挖字要 DIG_FRAMES 帧，这段时间书刀卡不在卡栏上、字卡也还没出来，挖完两张同一帧出现（引擎回放 2309 放下、2341 字卡到手；
  试打录像按计时 2833 放下、2863 财字和冷却中的书刀一起回到卡栏）。记账要知道帧（deploy / retreat 带 frame、at(帧)）
  才按这个算；不给帧时当放下就挖完（旧行为）。
  字卡用掉后并进格子、自己离场（模拟器回放的每秒快照）。挖出哪个字取决于书刀放在哪一格，记账不知道：
  按轴里书刀之后第一次用到的字卡算（plan，一把书刀配一张，按先后配对：前一把挖的字没用、后一把挖的用了时会配错）；
  轴里没用到的记成一张不知道是哪张的字卡（UNKNOWN，当 0 费，排在关卡卡最前面；挖出的是 20 费的山字时它其实在书刀右边，
  这时记账的位置会差一张）。
  字卡 id 按 `trap_<数字>_zi…` 认。
- “召唤:”里把字卡的主人写成书刀（`财字=书刀:1`）和写成关卡一样排：关卡卡（`trap_` 开头）不管主人写谁都排在最后那一段。
  以前写了主人就当成召唤物按 0 费插到干员里，记账以为字卡在最左（队友真机 2026-12-09：截图上是 棋子 → 兵字 → 书刀，
  记账算成 兵字 → 棋子 → 书刀）。
"""
from __future__ import annotations

import re

STAYS_ON_RETREAT = {"token_10066_closur_ourbase"}           # 指挥中心
RETURNS_BY_ITSELF = {"trap_286_tjgsd"}                       # 书刀
SPAWNED_BY_SKILL = {"token_10055_phatm2_mndclv"}             # 酒神技能生成的迷狂牢笼：撤它照格去点
UNKNOWN = "<字卡?>"
DIG_FRAMES = 32                                              # 书刀放下到挖完（见文件开头）
_DIG_RE = re.compile(r"trap_\d+_zi[a-z]+")

# 开局费用：研究项目模拟器开局那一帧（7457 轴编队：满潜、920 词条）。干员的费用随潜能、词条变，只给转换器排草稿用；
# 召唤物、关卡卡的费用决定它们插在哪。
DECK_COST = {
    "token_10055_phatm2_mndclv": 0, "token_10066_closur_ourbase": 0, "token_10064_wang_stone1": 2,
    "trap_285_tjggt": 5, "trap_286_tjgsd": 20, "trap_287_baizi": 5, "trap_289_zicai": 0, "trap_290_zishi": 0,
    "trap_291_zibin": 0, "trap_292_zishan": 20, "trap_294_ziyou": 0, "trap_295_ziyin": 0,
    "char_4087_ines": 9, "char_2027_wang": 10, "char_4228_closur": 13, "char_1052_kalts2": 17,
    "char_4204_mantra": 19, "char_1042_phatm2": 28,
    "char_248_mgllan": 20, "token_10005_mgllan_drone1": 2,   # 麦哲伦和无人机：七人录像的卡面
}


def is_dig_card(card):
    """书刀挖出来的字卡（开局 0 张、不显示）。"""
    return bool(card) and bool(_DIG_RE.fullmatch(card))


class BarTracker:
    def __init__(self, cards, tokens=None, steps=None, support=None):
        self.support = support                                    # 助战干员（卡 id）：自己这边的召唤物不会排到它后面
        self.cards = list(cards)                                  # 开局卡栏，从左到右（游戏里看到的）
        self.tokens = dict(tokens or {})                          # 召唤物 / 关卡卡 id → {"owner": 主人 id（关卡卡为空）, "stock": n}
        self.sorter = next((c for c in self.cards if c in ("凛御银灰", "凜御銀灰", "凛御銀灰", "凜御银灰", "char_1045_svash2")), None)
        if self.sorter and not any(v.get("owner") == self.sorter for v in self.tokens.values()):
            self.tokens.setdefault("风雪之眼", {"owner": self.sorter, "stock": 1})
        self.stock = {t: (0 if is_dig_card(t) else int(v.get("stock", 1))) for t, v in self.tokens.items()}
        self.on_tile = {}
        self.deployed = set()                                     # 部署过的卡（判断召唤物的主人上没上过场）
        self.unknown = 0                                          # 书刀挖出、轴里没用到的字卡（不知道是哪张）
        self.grant_at = {}                                        # 书刀那一步的行号 → 它挖出的字卡（按轴推）
        self.now = None                                           # 记账到第几帧（不知道时为 None）
        self.digs = []                                            # 还在挖的书刀：[(挖完的帧, 挖出的字卡或 None)]
        self.deck = self._deck_order()
        if steps is not None:
            self.plan(steps)

    # —— 顺序 ——
    def is_level(self, c):
        return c.startswith("trap_") or (c in self.tokens and not self.tokens[c].get("owner"))

    @property
    def reordered(self):
        # 撤退以后也不会恢复开局顺序。7-18 录像里障碍物仍在左边。
        return self.sorter in self.deployed

    def follow_order(self, order):
        """只换可见卡之间的顺序，保留暂时不在卡栏里的卡。"""
        shown = set(self.visible)
        if len(shown) != len(order) or shown != set(order) or UNKNOWN in shown:
            return
        it = iter(order)
        self.deck = [next(it) if c in shown else c for c in self.deck]

    def _deck_order(self):
        """开局排序后的牌组（见文件开头）。"""
        ops = [c for c in self.cards if c not in self.tokens and not self.is_level(c)]
        owned = sorted((t for t, v in self.tokens.items()          # 关卡卡不算：主人写成书刀的字卡照样排在最后那一段
                        if v.get("owner") and t not in ops and not self.is_level(t)),
                       key=lambda t: (DECK_COST.get(t, 0), t))
        front = list(ops)
        for t in owned:                                           # 插在第一个“比它贵”的干员前面（费用不知道当更贵）
            tc = DECK_COST.get(t, 0)
            i = next((k for k, c in enumerate(front)
                      if c in ops and (DECK_COST.get(c) is None or DECK_COST[c] > tc)), len(front))
            j = max((k + 1 for k, c in enumerate(front) if c in owned), default=0)  # 召唤物之间保持排好的先后
            if self.support in front and self.tokens[t].get("owner") != self.support:
                i = min(i, front.index(self.support))            # 助战排在所有非助战的牌后面：自己的召唤物再贵也在它左边
            front.insert(max(i, j), t)
        level = [c for c in self.cards if c not in front] + [t for t in self.tokens if t not in front and t not in self.cards]
        known = sorted((c for c in level if c in DECK_COST), key=lambda c: (DECK_COST[c], c))
        return front + known + [c for c in level if c not in DECK_COST]

    def _shown(self, c, on):
        if c in RETURNS_BY_ITSELF:                                # 书刀：剩余一直是 1，冷却中也显示；挖字时在场、不显示
            return not self.digs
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
        b = BarTracker(self.cards, self.tokens, support=self.support)
        b.deck = list(self.deck)
        b.stock, b.on_tile, b.deployed = dict(self.stock), dict(self.on_tile), set(self.deployed)
        b.unknown, b.grant_at = self.unknown, dict(self.grant_at)
        b.now, b.digs = self.now, list(self.digs)
        return b

    def at(self, frame):
        """记账推进到 frame：挖完的书刀交出字卡、书刀卡回到卡栏（冷却）。frame 为 None 时不动。"""
        if frame is None:
            return
        self.now = frame if self.now is None else max(self.now, frame)
        done = [d for d in self.digs if d[0] <= self.now]
        self.digs = [d for d in self.digs if d[0] > self.now]
        for _, g in done:
            self._grant(g)

    def _grant(self, g):
        if g is None:
            self.unknown += 1
        else:
            self.stock[g] = self.stock.get(g, 0) + 1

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

    def deploy(self, card, tile, line=None, frame=None):
        self.at(frame)
        self.deployed.add(card)
        if card in RETURNS_BY_ITSELF:                             # 书刀：不占格；挖 DIG_FRAMES 帧后回卡栏冷却、交出一张字卡
            g = self.grant_at.get(line)
            if frame is None:                                     # 不知道帧：当场挖完
                self._grant(g)
            else:
                self.digs.append((frame + DIG_FRAMES, g))
            return
        if is_dig_card(card):                                     # 字卡：用掉一张，并进格子、不占格
            self.stock[card] = max(0, self.stock.get(card, 0) - 1)   # 不减成负数：负数会吞掉后面真挖出来的字卡（审计 F08）
            return
        if self.on_field(card):                                   # 被打倒过：先当它回了卡栏
            for t, c in list(self.on_tile.items()):
                if c == card:
                    self.on_tile.pop(t)
        if card in self.tokens:
            self.stock[card] = max(0, self.stock.get(card, 1) - 1)
        self.on_tile[tuple(tile)] = card

    def retreat(self, tile, frame=None):
        """撤掉格上自己放的单位，返回它的卡；格上没有自己放的单位给 None。指挥中心撤了还留在格上。"""
        self.at(frame)
        tile = tuple(tile)
        card = self.on_tile.get(tile)
        if card is None:
            return None
        if card in STAYS_ON_RETREAT:
            return card
        self.on_tile.pop(tile)
        return card
