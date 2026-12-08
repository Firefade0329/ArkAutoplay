"""战斗界面（HUD）元素在游戏画面里的位置。

来源：客户端 2.7.81 热更目录 `battle/[pack]common.ab` 的 `UI` 预制体（RectTransform），读法和核对见研究报告
（研究项目的赛博塑料原型报告）。参考画布 1920×1080；
宽高比 ≥ 16:9 按高度缩放，否则按宽度（费用尺 ArknightsCostBarRuler 的实测规则）。

“界面缩放”用游戏设置里看到的百分数（90%–100%，PC 端默认 90%，和队友印章费用尺的 ui_scaler 0.9/1.0 是同一个东西）：
贴边元素的尺寸和边距都乘这个比例。本机录像（界面缩放 90%）上暂停键、倍速键、费用条、卡栏边缘都对得上。
"""
from __future__ import annotations

REF_W, REF_H = 1920.0, 1080.0
CARD_W_MAX, CARD_W_MIN, CARD_H = 178.0, 109.0, 184.0     # `card_character` 178×184；`UICardList._cardWidthRange` (109, 178)


def ref_scale(w, h):
    return h / REF_H if w / h >= REF_W / REF_H else w / REF_W


def ui_factor(ui_percent):
    try:
        v = float(ui_percent)
    except (TypeError, ValueError):
        return 0.9
    if v > 1.5:                      # 写成 90 / 100
        v /= 100.0
    return min(max(v, 0.9), 1.0)


class Hud:
    """坐标原点是游戏画面（客户区）左上角，y 向下，单位像素。"""

    def __init__(self, w, h, ui_percent=90, card_width_ref=CARD_W_MAX):
        self.w, self.h = int(w), int(h)
        self.s = ref_scale(w, h)
        self.e = ui_factor(ui_percent)
        self.card_width_ref = float(card_width_ref)

    @property
    def k(self):
        return self.s * self.e

    def _tr(self, dx, dy):
        return self.w - dx * self.k, dy * self.k

    def _tl(self, dx, dy):
        return dx * self.k, dy * self.k

    def _br(self, dx, dy):
        return self.w - dx * self.k, self.h - dy * self.k

    @property
    def pause_button(self):
        """暂停键点击体中心（`toggle_pause/collider`）：离右 108.25、离顶 88。"""
        return self._tr(108.25, 88.0)

    @property
    def speed_button(self):
        return self._tr(270.0, 82.0)

    def cost_bar(self):
        """费用条取样线 (x1, x2, y)。1920×1080：界面缩放 100% 为 (1739, 1919, 814)，90% 为 (1757, 1919, 840)
        （与费用尺测试值、队友 pc_1080p 配置的 x 1758..1919 / y 840 一致）。"""
        x1, y = self._br(181.0, 266.5)
        x2, _ = self._br(1.0, 266.5)
        return int(round(x1)), int(round(x2)), int(round(y))

    def card_strip_y(self):
        """卡片顶部费用标签那一行的 y（卡顶往下约 14 参考单位），用来量卡宽。"""
        return int(round(self.h - (CARD_H - 14.0) * self.k))

    def card_center(self, slot_from_right, card_width_px=None):
        cw = card_width_px if card_width_px else self.card_width_ref * self.k
        return self.w - (slot_from_right + 0.5) * cw, self.h - CARD_H / 2.0 * self.k

    def card_box(self, slot_from_right, card_width_px=None):
        cw = card_width_px if card_width_px else self.card_width_ref * self.k
        x1 = self.w - slot_from_right * cw
        return int(round(x1 - cw)), int(round(self.h - CARD_H * self.k)), int(round(x1)), self.h - 1

    def card_width_bounds_px(self):
        return CARD_W_MIN * self.k, CARD_W_MAX * self.k
