"""画图：格子示意图（map）、截图上叠格线、演示标注（demo）、截图读数（probe）。都只读截图、写 PNG，不发输入。

图上的字只有英文大写、数字和少数符号（imgio 的点阵字库没有中文），所以中文名在命令行里按编号对照。
"""
from __future__ import annotations

import numpy as np

from arkautoplay import camera as CAM
from arkautoplay import imgio as IO
from arkautoplay import vision as V
from arkautoplay.bar import BarTracker

YELLOW, CYAN, GREEN, RED, ORANGE, MAGENTA, WHITE, GRAY, BLUE = ((255, 220, 0), (0, 230, 255), (40, 255, 80), (255, 50, 50),
                                                                 (255, 150, 0), (255, 60, 255), (255, 255, 255), (150, 150, 150),
                                                                 (80, 140, 255))


def team_label(col, row):
    """攻略组表格写法：字母 = 行（A = 最下面那行），数字 = 列（从 1 数）。(4,3) → D5。"""
    return f"{chr(ord('A') + row)}{col + 1}"


def map_png(stage, cell=96):
    """格子示意图：每格写“列,行”（引擎写法，从 0 数）和表格写法（如 D5）。高台灰、地面深、能放近战/远程的标 M/R。"""
    W, H = stage.width, stage.height
    m = 70
    img = np.full((H * cell + 2 * m, W * cell + 2 * m, 3), 24, np.uint8)
    melee = stage.buildable.get("MELEE", set())
    ranged = stage.buildable.get("RANGED", set())
    for row in range(H):
        for col in range(W):
            x0 = m + col * cell
            y0 = m + (H - 1 - row) * cell
            high = (col, row) in stage.highland
            base = (92, 92, 100) if high else (52, 58, 52)
            img[y0 + 1:y0 + cell - 1, x0 + 1:x0 + cell - 1] = base
            IO.text(img, x0 + 6, y0 + 6, f"{col},{row}", WHITE, 2, bg=None)
            IO.text(img, x0 + 6, y0 + cell - 24, team_label(col, row), YELLOW, 2, bg=None)
            tag = ("M" if (col, row) in melee else "") + ("R" if (col, row) in ranged else "")
            if tag:
                IO.text(img, x0 + cell - 14 * len(tag) - 6, y0 + 6, tag, GREEN if tag == "M" else (CYAN if tag == "R" else MAGENTA), 2, bg=None)
    for col in range(W):
        IO.text(img, m + col * cell + cell // 2 - 10, m - 30, str(col), WHITE, 2)
        IO.text(img, m + col * cell + cell // 2 - 10, m + H * cell + 10, str(col + 1), YELLOW, 2)
    for row in range(H):
        y = m + (H - 1 - row) * cell + cell // 2 - 7
        IO.text(img, m - 30, y, str(row), WHITE, 2)
        IO.text(img, m + W * cell + 12, y, chr(ord("A") + row), YELLOW, 2)
    IO.text(img, m, 8, f"{stage.level_id.upper()}  WHITE COL,ROW FROM 0 (ROW 0 = BOTTOM)  YELLOW = TEAM SHEET (LETTER=ROW, NUMBER=COL+1)", WHITE, 1)
    IO.text(img, m, 24, "GRAY = HIGHLAND   M = MELEE CAN DEPLOY   R = RANGED CAN DEPLOY", WHITE, 1)
    return img


def grid_overlay(img, stage, pose=None, labels=True, x0=0, y0=0, w=None, h=None):
    """在截图上叠格线（pose=None 用普通视角）。x0,y0,w,h：游戏画面在截图里的位置（默认整幅）。"""
    H, W = img.shape[:2]
    w = w or W
    h = h or H
    pr = CAM.Projector(stage, w, h, pose)
    for row in range(stage.height):
        for col in range(stage.width):
            c = pr.corners(col, row)
            colr = MAGENTA if (col, row) in stage.highland else GREEN
            for i in range(4):
                a, b = c[i], c[(i + 1) % 4]
                IO.line(img, (x0 + a[0], y0 + a[1]), (x0 + b[0], y0 + b[1]), colr, 1)
            if labels:
                u, v = pr.tile(col, row)
                IO.text(img, x0 + u - 10, y0 + v - 7, team_label(col, row), YELLOW, 1)
    return img


def probe(img, hud):
    """读截图：暂停图标、费用条、卡宽、绿格数。返回 (读数 dict, 标注图)。"""
    clean = img.copy()
    st, area = V.pause_state(clean, hud)
    fill = V.cost_bar_fill(clean, hud)
    cw = V.card_width(clean, hud)
    mask, _ = V.deploy_mask(clean, hud)
    comps = V.components(mask, step=2, min_area=int(400 * hud.s * hud.s))
    out = img.copy()
    x1, x2, y = hud.cost_bar()
    IO.line(out, (x1, y + 4), (x2, y + 4), CYAN, 1)
    px, py = hud.pause_button
    IO.circle(out, px, py, 26 * hud.k, YELLOW, 2)
    n = 0
    while n < 14:
        b = hud.card_box(n, cw)
        if b[0] < 0:                                    # 按实际画框的整数像素判断，左边框 −0.36 仍画在 0
            break
        IO.rect(out, b[0], b[1], b[2], b[3], GRAY, 1)
        IO.text(out, b[0] + 4, b[1] + 4, f"#{n + 1}", WHITE, 1)
        n += 1
    IO.text(out, 10, 10, f"PAUSE {st.upper()} ({area if area is None else round(area)})  BAR {fill}  CARD W {cw:.1f}  GREEN {len(comps)}", YELLOW, 2)
    return {"pause": st, "pause_glyph_area": None if area is None else round(area, 1), "cost_bar_fill": fill,
            "card_width_px": round(float(cw), 1), "green_blobs": len(comps), "size": [hud.w, hud.h]}, out


def demo(img, axis, stage, hud, names, first=0, count=3, side_pose=None):
    """演示：把第 first 组起 count 组要做的事画到一张普通视角的截图上。返回 (标注图, 记录, 命令行说明)。

    卡位用记账（截图里是哪张卡要靠人看：图上卡框编号 #1 是最右那张）；部署目标在普通视角里标白框，侧视落点要拖卡时
    才算得出来（实战每次自动标定），这里不画。"""
    out = img.copy()
    bar = BarTracker(axis.bar, axis.tokens, axis.steps, support=getattr(axis, "support", None))
    groups = axis.groups()
    for f, steps in groups[:first]:
        for s in steps:
            if s.op == "deploy":
                bar.deploy(s.card, (s.col, s.row), line=s.line, frame=f)
            elif s.op == "retreat":
                bar.retreat((s.col, s.row), frame=f)
    if first < len(groups):
        bar.at(groups[first][0])
    lines = []
    cw = V.card_width(img, hud)
    vis = list(bar.visible)
    if bar.reordered:
        lines.append("卡栏已经重排，卡位请看游戏画面。图上只按轴里写明的卡位画箭头。")
    else:
        lines.append("这时卡栏（记账，右数）：" + "  ".join(f"#{len(vis) - i} {names.display(c)}" for i, c in enumerate(vis)))
    for i in range(len(vis)):
        b = hud.card_box(i, cw)
        IO.rect(out, b[0], b[1], b[2], b[3], GRAY, 1)
        IO.text(out, b[0] + 4, b[1] + 4, f"#{i + 1}", WHITE, 1)
    pr = CAM.Projector(stage, hud.w, hud.h)
    recs = []
    n = 0
    for f, steps in groups[first:first + count]:
        lines.append(f"第 {f} 帧：")
        bar.at(f)
        for s in steps:
            n += 1
            if s.op == "pause":                                   # 没有格子，图上不画
                lines.append(f"  {n}. 暂停  ← 停在这一帧，等你在游戏里继续")
                continue
            if s.op == "take":                                    # 拿取：图上不画，只列出来
                lines.append(f"  {n}. {s.text(names)}  ← 拿着进子弹时间，侧视里步进到下一步，再点一下卡（单位是点空白处）放下")
                continue
            u, v = pr.tile(s.col, s.row)
            rec = {"n": n, "frame": f, "step": s.text(names), "tile_label": team_label(s.col, s.row), "tile_px": [round(u), round(v)]}
            if s.op == "deploy":
                slot = s.slot
                if slot is None and not bar.reordered:
                    slot = bar.slot_of(s.card)
                rec["card_slot"] = None if slot is None else slot + 1
                if slot is not None:
                    a = hud.card_center(slot, cw)
                    IO.circle(out, a[0], a[1], 18 * hud.s, ORANGE, 3)
                    IO.text(out, a[0] - 8, a[1] - 40 * hud.s, str(n), ORANGE, 2)
                    IO.arrow(out, (a[0], a[1] - 30 * hud.s), (u, v), ORANGE, 2, 14)
                IO.rect(out, u - 12, v - 12, u + 12, v + 12, WHITE, 2)
                IO.text(out, u + 14, v - 7, f"{n} {team_label(s.col, s.row)}", WHITE, 2)
                where = "卡栏已经重排，卡位请看画面" if bar.reordered else "记账没找到这张卡"
                if slot is not None:
                    where = f"卡在右数第 {slot + 1} 张" + ("（轴里写的卡位）" if s.slot is not None else "")
                lines.append(f"  {n}. {s.text(names)}  ← {where}，格子表格写法 {team_label(s.col, s.row)}")
                bar.deploy(s.card, (s.col, s.row), line=s.line, frame=f)
            else:
                IO.circle(out, u, v, 14, GREEN, 3)
                k = sum(1 for r in recs if r["tile_label"] == rec["tile_label"])      # 同一格的标签往下错开
                IO.text(out, u + 14, v + 12 + 18 * k, f"{n}-{'E' if s.op == 'skill' else 'Q'} {team_label(s.col, s.row)}", GREEN, 2)
                if s.op == "retreat":
                    bar.retreat((s.col, s.row), frame=f)
                lines.append(f"  {n}. {s.text(names)}  ← 点格子 {team_label(s.col, s.row)} 再按 {'E' if s.op == 'skill' else 'Q'}")
            recs.append(rec)
    IO.text(out, 10, 10, "DEMO ONLY - NO INPUT SENT   ORANGE = CARD AND TARGET   GREEN = SELECT + KEY   #N = CARD N FROM RIGHT", YELLOW, 2)
    return out, recs, lines
