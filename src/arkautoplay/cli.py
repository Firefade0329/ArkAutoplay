"""ArkAutoplay 命令行。不带参数（或 panel）打开小面板；其余子命令见 `ArkAutoplay-cli.exe 子命令 -h`。

不发输入的：selftest、check、grid-guess、convert、map、demo、probe、calib-side、shot、clock、
run（不加 --live 时是“报轴”：只提示、不发输入；加 --dry 是离线演练）。
会发输入的只有：run --live、restart --live、agent --live、step-test --live（只按暂停键和 ESC）、select-test --live（暂停并选中一个单位），
以及面板里选“实战”点开始。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import threading
import time
from pathlib import Path

from arkautoplay import __version__
from arkautoplay import axis as AX
from arkautoplay import camera as CAM
from arkautoplay import clock as CK
from arkautoplay import stages
from arkautoplay.hud import ui_factor
from arkautoplay.logtext import Detail
from arkautoplay.names import Names
from arkautoplay.paths import work_dir


def _out(p, default_name):
    return Path(p) if p else work_dir("out") / default_name


def _load_axis(path, names):
    ax = AX.load(path, names)
    return ax


def load_stage(level_id):
    try:
        return CAM.Stage(stages.load(level_id))
    except ValueError as e:
        raise SystemExit(str(e)) from None


def side_pose_file():
    return work_dir() / "side_pose.json"


# 本次程序开着期间绿格自动标定过的侧视位姿（用户 2026-12-22）：同关卡、分辨率、界面缩放的下一局接着用，
# 不写进 side_pose.json（那份只在“标定侧视”时改）。面板重新标定以后清掉（forget_session_side）
_SESSION_SIDE = {}


def _side_key(level_id, w, h, ui):
    return (level_id, int(w), int(h), round(float(ui)))


def session_side_pose(level_id, w, h, ui, log=print):
    pose = _SESSION_SIDE.get(_side_key(level_id, w, h, ui))
    if pose is not None:
        log(Detail("用本次程序前几局绿格自动标定的侧视位姿（同关卡、分辨率、界面缩放）"))
    return pose


def keep_session_side(ex):
    """一局结束：这一局自动标定成功过，就把最后用的位姿留给本次程序的下一局。"""
    if getattr(ex, "side_calibrated", False) and ex.side_pose is not None and ex.size:
        _SESSION_SIDE[_side_key(ex.axis.level_id, *ex.size, ex.s.ui_percent)] = ex.side_pose


def forget_session_side():
    _SESSION_SIDE.clear()


def load_side_pose(w, h, log=print, level_id=None):
    p = side_pose_file()
    if not p.exists():
        return None
    try:
        pose, meta = CAM.load_pose(p, w, h, level_id)
        log(Detail(f"用侧视标定 {p}（{meta.get('how', '')}）"))
        return pose
    except (ValueError, KeyError) as e:
        log(Detail(f"侧视标定没用上：{e}"))
        return None


# —— 检查 ——
def check_axis(ax, stage, names, trace=None, simple=False):
    """返回 (问题列表, 提示列表)。问题 = 实战一定会出错；提示 = 可能写错了。
    trace 给一个字典时，往里记每个部署步（行号）之前程序推算的卡栏：(这张卡右数第几张（从 0 数）或 None, [卡栏从左到右的卡 id])。
    simple（简易模式）：只查轴本身能不能照着做——每个部署步写没写卡位、格子在不在地图里、该写的朝向写没写；
    “卡栏:”“召唤:”可以不写，推算的卡栏一概不比、不提示。"""
    errs, warns = [], []
    known = set(ax.bar) | set(ax.tokens)
    if not ax.bar and not simple:
        errs.append("没写“卡栏:”（开局卡栏从左到右），实战找卡要用它")
    from arkautoplay.bar import SPAWNED_BY_SKILL, BarTracker, is_dig_card
    bar = BarTracker(ax.bar, ax.tokens, ax.steps, support=ax.support)
    if ax.support and not simple:                                # 助战：排在自己的干员后面、关卡卡前面（客户端开局排序，见 bar.py）
        ops = [c for c in ax.bar if c not in ax.tokens and not bar.is_level(c)]
        if ax.support not in ax.bar:
            errs.append(f"“助战:”写的 {names.display(ax.support)} 不在“卡栏:”里")
        elif ops and ops[-1] != ax.support:
            warns.append(f"“助战:”写的是 {names.display(ax.support)}：游戏开局把助战干员排在自己所有干员的后面、关卡给的卡（书刀这类）前面，"
                         f"不看费用；“卡栏:”里干员的最后一个却是 {names.display(ops[-1])}。照游戏里开局看到的顺序核对一下“卡栏:”")
    dirs = {}                                                    # 表里没有的卡 → {写了朝向的行, 没写的行}
    nodir = {}                                                   # 游戏不让选朝向、轴里却写了的卡 → 行号
    for f, steps in ax.groups():
        takes = [s for s in steps if s.op == "take"]
        if takes and (steps[-1].op != "take" or len(takes) > 1 or any(s.op == "pause" for s in steps)):
            errs.append(f"第 {takes[0].line} 行（{AX.fmt_time(f)}，拿取）：拿取要是这一帧的最后一步，同一帧不能再有拿取或暂停"
                        "（拿着就进子弹时间，一直到下一个时间点）")
        for s in steps:
            where = f"第 {s.line} 行（{AX.fmt_time(s.frame)}，{s.text(names)}）"
            if AX.TODO_MARK in s.note:
                errs.append(f"{where}：注释里有“{AX.TODO_MARK}”——原表这一步有条件或顺延，帧不可信；改成实际执行的帧后删掉这个标记")
            if s.op == "pause":                                  # 暂停没有格子、不动卡栏
                continue
            if s.op == "take":                                   # 拿取：不动卡栏；拿卡核对卡在不在，拿单位核对格子
                kind = s.take_kind()
                if kind == "tile":
                    if not (0 <= s.col < stage.width and 0 <= s.row < stage.height):
                        errs.append(f"{where}：格子 ({s.col},{s.row}) 在地图外（{stage.width}×{stage.height}）")
                    elif not simple and (s.col, s.row) not in bar.on_tile:
                        warns.append(f"{where}：按记账 ({s.col},{s.row}) 上没有自己放的单位")
                elif kind == "card":
                    bar.at(s.frame)
                    if simple:
                        errs.append(f"{where}：简易模式拿卡要写卡位（卡位N），不写名字")
                    elif s.card not in known:
                        errs.append(f"{where}：{names.display(s.card)} 不在“卡栏:”也不在“召唤:”里")
                    elif bar.slot_of(s.card) is None:
                        warns.append(f"{where}：按记账这时卡栏上没有 {names.display(s.card)}；照轴执行，实战按截图找卡，找不到这步停下")
                continue
            if s.op == "deploy":
                need = names.needs_direction(s.card)
                if need is True and not s.direction:
                    src = "客户端数据" if s.card in names.direction else "干员都要选"
                    errs.append(f"{where}：这张卡部署后游戏要选朝向（{src}），轴里没写；不写的话程序不划，游戏会停在选朝向")
                elif need is False and s.direction:
                    nodir.setdefault(s.card, []).append(s.line)
                elif need is None and not s.card.startswith("char_"):
                    dirs.setdefault(s.card, ([], []))[0 if s.direction else 1].append(s.line)
            if not (0 <= s.col < stage.width and 0 <= s.row < stage.height):
                errs.append(f"{where}：格子 ({s.col},{s.row}) 在地图外（{stage.width}×{stage.height}）")
                continue
            bar.at(s.frame)
            if s.op == "deploy" and trace is not None and not bar.reordered:
                trace[s.line] = (bar.slot_of(s.card), list(bar.visible))
            if s.op == "deploy":
                if simple:
                    if s.slot is None:
                        errs.append(f"{where}：简易模式要每个部署步都写卡位（卡位N：暂停时这张卡在卡栏里从右数第几张，最右边是 1），这一步没写")
                elif s.card not in known:
                    errs.append(f"{where}：{names.display(s.card)} 不在“卡栏:”也不在“召唤:”里")
                elif s.slot is not None:                         # 写了卡位：实战照它拖，这里只说记账算的和它一不一样
                    exp = bar.slot_of(s.card)
                    if exp != s.slot and not bar.reordered:
                        vis = " ".join(names.display(c) for c in bar.visible) or "空"
                        seen = "这时卡栏上没有这张卡" if exp is None else f"它在右数第 {exp + 1} 张"
                        warns.append(f"{where}：轴里写的是卡位 {s.slot + 1}，按记账{seen}（记账的卡栏，左→右：{vis}）；"
                                     "实战照轴里写的卡位拖，不找卡")
                elif bar.slot_of(s.card) is None:
                    if bar.on_field(s.card):
                        warns.append(f"{where}：按记账 {names.display(s.card)} 还在场上，没写撤退；当它被打倒回了卡栏（实战按截图找卡）")
                    elif bar.owner_missing(s.card):
                        owner = names.display(bar.tokens[s.card]["owner"])   # 风雪之眼的主人可能是记账时补的
                        errs.append(f"{where}：{names.display(s.card)} 的主人 {owner} 在这之前没上过场，卡栏上不会有这张卡")
                    elif is_dig_card(s.card):
                        warns.append(f"{where}：按记账前面没有书刀挖出 {names.display(s.card)}（挖出哪个字看书刀放在哪一格），"
                                     "这时卡栏上应该没有它；照轴执行，实战按截图找卡，找不到这步停下")
                    else:
                        warns.append(f"{where}：按记账这时卡栏上没有 {names.display(s.card)}（召唤物用完？“召唤:”里的库存可能是草稿）；"
                                     "照轴执行，实战按截图找卡，找不到这步停下")
                pos = names.position(s.card)
                if pos in ("MELEE", "RANGED", "ALL") and (s.col, s.row) not in stage.deploy_tiles(pos):
                    kind = {"MELEE": "近战位", "RANGED": "远程位", "ALL": "任何单位（不是可部署格）"}[pos]
                    warns.append(f"{where}：({s.col},{s.row}) 按关卡数据不能放{kind}，看看格子是不是写反了")
                bar.deploy(s.card, (s.col, s.row), line=s.line, frame=s.frame)
            elif simple:
                pass                                             # 简易模式：撤退 / 技能不拿记账核对
            elif s.op == "retreat":
                if (s.col, s.row) not in bar.on_tile and s.card not in SPAWNED_BY_SKILL:
                    warns.append(f"{where}：按记账 ({s.col},{s.row}) 上没有自己放的单位；如果是游戏自己生成的召唤物"
                                 "（比如酒神的迷狂牢笼），照轴里写的格去点，实战照样执行")
                bar.retreat((s.col, s.row), frame=s.frame)
            elif s.op == "skill":
                if (s.col, s.row) not in bar.on_tile:
                    warns.append(f"{where}：按记账 ({s.col},{s.row}) 上没有自己放的单位")
    for card, lines in nodir.items():
        warns.append(f"{names.display(card)}：游戏里这种卡部署后不让选朝向、直接朝左（客户端数据），轴里有 {len(lines)} 次写了朝向"
                     f"（如第 {lines[0]} 行）；程序会忽略这些朝向、不划")
    for card, (with_d, without_d) in dirs.items():
        if with_d and without_d:
            warns.append(f"{names.display(card)}：{len(with_d)} 次写了朝向（如第 {with_d[0]} 行）、{len(without_d)} 次没写（如第 {without_d[0]} 行）。"
                         "这张卡不在客户端数据表里，不知道游戏要不要选朝向；写了朝向就会多划一下，没写就不划，统一一下")
        elif without_d and not with_d:
            warns.append(f"{names.display(card)}：这张卡不在客户端数据表里，不知道部署后游戏要不要选朝向，轴里一次都没写朝向"
                         f"（如第 {without_d[0]} 行）。确认游戏里放下就是朝左再跑；要选朝向的话，游戏会停在选朝向")
    if bar.reordered and not simple:
        warns.append("凛御银灰上场后卡栏按当前费用重排，离线不能推算后续卡位。实战从开局学模板，认不准的步请写卡位N")
    return errs, warns


def cmd_check(a):
    names = Names.default()
    ax = _load_axis(a.axis, names)
    stage = load_stage(ax.level_id)
    trace = {}
    simple = bool(getattr(a, "simple", False))
    errs, warns = check_axis(ax, stage, names, trace, simple=simple)
    print(f"轴 {a.axis}：关卡 {ax.level_id}，{len(ax.steps)} 步 / {len(ax.groups())} 组，偏移 {ax.offset}")
    if simple:
        print("按简易模式查：每个部署步都要写卡位；不比对推算的卡栏")
    print("卡栏（左→右）：" + " ".join(names.display(c) for c in ax.bar))
    if ax.support:
        print("助战：" + names.display(ax.support))
    if ax.tokens:
        from arkautoplay.bar import is_dig_card
        print("召唤：" + " ".join(f"{names.display(t)}（书刀挖出，开局 0 张）" if is_dig_card(t) else
                                  f"{names.display(t)}（{names.display(v['owner']) or '开局就有'}，{v['stock']} 个）"
                                  for t, v in ax.tokens.items()))
    if a.list:
        from arkautoplay.draw import team_label
        if not simple:
            print("（部署步下面那一行是程序推算的：这一步之前卡栏从左到右有哪些卡、要拖的那张从右数第几张。"
                  "和游戏里暂停时看到的不一样，就在那一步写 卡位N）")
        for s in ax.steps:
            if s.op == "pause" or (s.op == "take" and s.col is None):
                print(f"  {s.frame:6d}  {AX.fmt_time(s.frame):>10s}  {s.text(names)}")
                continue
            print(f"  {s.frame:6d}  {AX.fmt_time(s.frame):>10s}  {s.text(names):24s}  格子表格写法 {team_label(s.col, s.row)}")
            if s.line in trace and not simple:                # 简易模式不推算卡栏，就不列推算的那一行
                slot, vis = trace[s.line]
                seen = "卡栏上没有这张卡" if slot is None else f"右数第 {slot + 1} 张"
                wrote = "" if s.slot is None else ("（和你写的卡位一样）" if s.slot == slot else f"（你写的是卡位 {s.slot + 1}，实战照你写的）")
                print(f"{'':20s}推算：{seen}{wrote}｜卡栏：{' '.join(names.display(c) for c in vis) or '空'}")
    for e in errs:
        print("问题：" + e)
    for w in warns:
        print("提示：" + w)
    print("检查通过" if not errs else f"有 {len(errs)} 个问题要改")
    return 1 if errs else 0


def cmd_grid_guess(a):
    """格子写法拿不准时：把每种写法都试一遍，数一数有多少步的格子跑到地图外、或者干员放到了它不能放的格。"""
    import itertools
    names = Names.default()
    base = AX.load(a.axis, names)
    stage = load_stage(base.level_id)
    n_known = sum(1 for s in base.steps if s.op == "deploy" and names.position(s.card) in ("MELEE", "RANGED", "ALL"))
    mods = list(AX.GRID_MODS)
    rows = []
    for k in range(len(mods) + 1):
        for combo in itertools.combinations(mods, k):
            try:
                ax = AX.load(a.axis, names, grid=list(combo))
            except AX.AxisError as e:
                rows.append((10 ** 6, combo, str(e).splitlines()[0]))
                continue
            errs, warns = check_axis(ax, stage, names)
            bad = [e for e in errs if "地图外" in e] + [w for w in warns if "不能放" in w]
            rows.append((len(bad), combo, bad[0] if bad else ""))
    rows.sort(key=lambda r: (r[0], len(r[1])))
    print(f"轴 {a.axis}：{len(base.steps)} 步，其中 {n_known} 步是部署知道近战/远程的干员（判断的依据，越多越可信）")
    print(f"文件里现在写的格子写法：{' '.join(base.grid) or '默认'}")
    shown = set()
    for n, combo, ex in rows:
        if n >= 10 ** 6:
            continue
        key = (n, tuple(sorted(combo)))
        if key in shown:
            continue
        shown.add(key)
        print(f"  {n:3d} 步不对   格子写法: {' '.join(combo) or '默认'}" + (f"    例：{ex}" if ex else ""))
        if len(shown) >= a.top:
            break
    best = rows[0]
    ties = [r for r in rows if r[0] == best[0]]
    print(f"建议在轴文件里写：格子写法: {' '.join(best[1]) or '默认'}" + ("（有几种写法一样好，对一两步实际位置再定）" if len(ties) > 1 else ""))
    return 0


def cmd_convert(a):
    names = Names.default()
    ax = AX.load(a.src, names)
    if a.level:
        ax.set_level(load_stage(a.level).level_id)
    if getattr(a, "support", None):
        ax.support = names.resolve(a.support)
    dropped = {}                                               # 游戏不让选朝向的卡：丢掉写了的朝向
    not_left = []                                                # 其中原表不是朝左的：游戏里做不到，逐条列出来核对
    for s in ax.steps:
        if s.op == "deploy" and s.direction and names.needs_direction(s.card) is False:
            dropped[s.card] = dropped.get(s.card, 0) + 1
            if s.direction != "left":
                not_left.append(f"原表第 {s.line} 个操作（第 {s.frame} 帧）{names.display(s.card)} ({s.col},{s.row})："
                                f"原朝{AX.DIR_CN[s.direction]} → 游戏里实际朝左")
            s.direction = None
    dir_note = ""
    if dropped:
        dir_note = ("这些卡部署后游戏不让选朝向、直接朝左（客户端预制体 needSpecifyDirection = 0），原表写的朝向已去掉："
                    + "、".join(f"{names.display(c)} {n} 处" for c, n in dropped.items()))
        if not_left:
            dir_note += (f"。其中 {len(not_left)} 处原表不是朝左，游戏里做不到，这条轴在游戏里的结果可能和引擎不同：\n"
                         + "\n".join(not_left))
    if not ax.bar:
        from arkautoplay.names import TOKEN_OWNERS
        seen, uses = [], {}
        for s in ax.steps:
            if s.op == "deploy":
                uses[s.card] = uses.get(s.card, 0) + 1
                if s.card not in seen:
                    seen.append(s.card)
        from arkautoplay.bar import DECK_COST, RETURNS_BY_ITSELF, is_dig_card
        ops = [c for c in seen if not c.startswith(("token_", "trap_"))]
        sup = ax.support                                         # 助战：不看费用，排在自己的干员后面（见 bar.py）
        if ops and all(c in DECK_COST for c in ops):           # 客户端开局排序：费用从低到高，同费用比职业、卡键（见 bar.py）
            ops = sorted(ops, key=lambda c: (c == sup, DECK_COST[c], c))
            op_note = "干员按内置费用表从低到高排，客户端开局就这样排；费用是 7457 轴编队满潜、920 词条下的，潜能、词条不同会变"
        else:
            ops = [c for c in ops if c != sup] + [c for c in ops if c == sup]
            op_note = "有干员不在内置费用表里，干员按出场顺序排（游戏里是按费用从低到高）"
        if sup and sup in ops:
            op_note += f"；助战 {names.display(sup)} 排在自己的干员后面"
        elif sup:
            op_note += f"；--support 写的 {names.display(sup)} 在轴里没部署过，没排进卡栏"
        else:
            op_note += "；借了助战的话加 --support 名字 重转，或者自己把助战干员挪到干员的最后"
        level_cards = sorted((c for c in seen if c.startswith("trap_") and not is_dig_card(c)),
                             key=lambda c: (DECK_COST.get(c, 99), c))
        ax.bar = ops + level_cards
        for c in seen:
            if c.startswith("token_"):
                ax.tokens.setdefault(c, {"owner": TOKEN_OWNERS.get(c, ""), "stock": uses[c]})
            elif is_dig_card(c):
                ax.tokens.setdefault(c, {"owner": "", "stock": 0})
            elif c.startswith("trap_") and c not in RETURNS_BY_ITSELF:
                ax.tokens.setdefault(c, {"owner": "", "stock": uses[c]})
        note = (f"“卡栏:”是草稿（{op_note}，关卡给的卡排在后面）：请改成开局时游戏里卡栏从左到右的真实顺序，找卡的模板按这个顺序学。\n"
                "“召唤:”里的库存是轴里用到的次数（草稿），主人是内置表猜的；不对就改（召唤: 名字=主人:库存，关卡给的卡主人写“关卡”）。"
                "书刀挖出的字卡（财字、兵字……）开局 0 张、不在卡栏上，库存写 0，书刀每用一次记账加一张。")
    else:
        note = ""
    if dir_note:
        note += "\n注意：" + dir_note
    for d in ax.diagnostics:
        note += "\n说明：" + d
    n_todo = sum(1 for s in ax.steps if AX.TODO_MARK in s.note)
    if n_todo:
        note += (f"\n注意：有 {n_todo} 步标了“{AX.TODO_MARK}”（原表带条件或顺延：when / after / delay / retry / after_prev，"
                 "或者朝向值认不出）。引擎实际在哪一帧做成的要看引擎的执行报告；这里按原表写的帧。实机按写的帧只做一次，"
                 f"所以先把这些帧改成引擎实际执行的帧（或者直接用执行报告转），再删掉“{AX.TODO_MARK}”；没删之前 check 会报问题、跑不了。")
    out = Path(a.out) if a.out else Path(a.src).with_suffix(".txt")
    out.write_text(AX.dump_text(ax, names, header_note=f"由 {Path(a.src).name} 转换\n{note}".strip()), encoding="utf-8")
    print(f"写了 {out}（{len(ax.steps)} 步）" + ("\n" + note if note else ""))
    return 0


def cmd_map(a):
    from arkautoplay import draw, imgio
    stage = load_stage(a.level)
    if a.shot:
        img = imgio.read_png(a.shot)
        h, w = img.shape[:2]
        pose = None
        if a.side:
            pose = load_side_pose(w, h, level_id=stage.level_id)
            if pose is None:
                pose = CAM.side_pose_guesses(stage, w, h)[0]
                print("没有侧视标定，用默认侧视模型")
        out = draw.grid_overlay(img, stage, pose)
    else:
        out = draw.map_png(stage)
    p = _out(a.out, f"map_{stage.level_id}{'_shot' if a.shot else ''}.png")
    imgio.write_png(out, p)
    print(f"写了 {p}")
    return 0


def cmd_demo(a):
    from arkautoplay import draw, imgio
    from arkautoplay.hud import Hud
    names = Names.default()
    ax = _load_axis(a.axis, names)
    stage = load_stage(ax.level_id)
    img = imgio.read_png(a.shot)
    h, w = img.shape[:2]
    out, recs, lines = draw.demo(img, ax, stage, Hud(w, h, a.ui), names, a.first, a.count)
    p = _out(a.out, "demo.png")
    imgio.write_png(out, p)
    p.with_suffix(".json").write_text(json.dumps(recs, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(lines))
    print(f"标注图 {p}；动作清单 {p.with_suffix('.json')}（只演示，没发任何输入）")
    return 0


def cmd_probe(a):
    from arkautoplay import draw, imgio
    from arkautoplay.hud import Hud
    img = imgio.read_png(a.shot)
    h, w = img.shape[:2]
    res, out = draw.probe(img, Hud(w, h, a.ui))
    print(json.dumps(res, ensure_ascii=False, indent=1))
    p = _out(a.out, "probe.png")
    imgio.write_png(out, p)
    print(f"标注图 {p}")
    return 0


def cmd_calib_side(a):
    from arkautoplay import draw, imgio, sidecal
    from arkautoplay.hud import Hud
    names = Names.default()
    stage = load_stage(a.level)
    img = imgio.read_png(a.shot)
    h, w = img.shape[:2]
    pos = a.position or (names.position(names.resolve(a.card)) if a.card else None) or "ALL"
    if pos not in ("MELEE", "RANGED", "ALL"):
        pos = "ALL"
    t0 = time.time()
    res = sidecal.auto_calibrate(img, stage, Hud(w, h, a.ui), pos)
    print(f"部署位置 {pos}；用时 {time.time() - t0:.1f} 秒")
    print(json.dumps({k: v for k, v in res.items() if k not in ("pose", "pairs")}, ensure_ascii=False, indent=1))
    if "pose" in res:
        out = draw.grid_overlay(img.copy(), stage, res["pose"])
        p = _out(a.out, "calib_side.png")
        imgio.write_png(out, p)
        print(f"叠格线图 {p}（格线应该和绿格对齐）")
        d = sidecal.pose_shift_tiles(stage, w, h, res["pose"], CAM.side_pose_guesses(stage, w, h)[0])
        print(f"和默认侧视模型差 {d:.2f} 格")
        if res["ok"] and d > 0.6:
            print("差得太多（上限 0.6 格），不存：多半是截图时没按住卡，或者 --card / --position 给错了")
            return 1
        if res["ok"] and not a.no_save:
            CAM.save_pose(side_pose_file(), stage, w, h, res["pose"], how=f"calib-side {Path(a.shot).name}", recall=res["recall"])
            print(f"存了侧视标定 {side_pose_file()}（实战每次拖卡还会再自动标定，这个只当后备）")
    return 0 if res.get("ok") else 1


def _find_window():
    from arkautoplay import winapi
    hwnd = winapi.find_game_window(unity=True)
    if not hwnd:
        raise SystemExit("没找到游戏窗口（标题含“明日方舟”“Arknights”或“アークナイツ”）。先打开游戏。")
    return hwnd


def cmd_shot(a):
    from arkautoplay import imgio
    from arkautoplay.capture import Grabber
    hwnd = a.session.hwnd if a.session else _find_window()
    if a.delay > 0:
        print(f"{a.delay} 秒后截图（这段时间可以去游戏里按住一张卡不放，截拖卡时的画面）")
        time.sleep(a.delay)
    g = Grabber(hwnd, a.backend).start()
    img = g.grab()
    g.stop()
    if img is None:
        print("没截到图")
        return 1
    p = _out(a.out, time.strftime("shot_%H%M%S.png"))
    imgio.write_png(img, p)
    dark = float((img.max(axis=2) < 8).mean())
    print(f"截了 {img.shape[1]}×{img.shape[0]}（后端 {g.mode}）→ {p}" + ("；几乎全黑，换 --backend 试试" if dark > 0.95 else ""))
    return 0


def game_ui(hwnd, server="auto"):
    """游戏设置里的界面缩放（0.9～1.0，注册表）；读不到给 None。"""
    from arkautoplay import gamesettings
    try:
        return gamesettings.read(hwnd, server).get("ui")
    except Exception:  # noqa: BLE001
        return None


def make_clock(kind, hwnd=None, fpd=None, log=print, level_id=stages.DIMO, ui=None):
    if kind == "http":
        return CK.HttpClock()
    return CK.SealClock(profile="auto", backend="auto", hwnd=hwnd, frames_per_dp=fpd, log=log,
                        seal_bar=stages.has_seal_bar(level_id), ui=ui)


def cmd_clock(a):
    hwnd = a.session.hwnd if a.session else (_find_window() if a.clock == "seal" else None)
    ck = make_clock(a.clock, hwnd, a.fpd, print, load_stage(a.level).level_id, game_ui(hwnd, chosen_server()) if hwnd else None)
    ck.start()
    t_end = time.time() + a.seconds
    last = None
    try:
        while time.time() < t_end:
            if a.session and not a.session.valid():
                return 1
            r = ck.latest()
            key = (r.frame, r.paused, r.source)
            if key != last:
                print(f"{time.strftime('%H:%M:%S')}  帧 {r.frame}  {'' if r.frame is None else AX.fmt_time(r.frame):>10s}  "
                      f"{'暂停' if r.paused else ('运行' if r.paused is False else '?')}  {'战斗中' if r.in_battle else '不在战斗'}  来源 {r.source}  {r.note}")
                last = key
            time.sleep(0.01)
    except KeyboardInterrupt:
        return 1 if a.session else 0
    finally:
        ck.stop()
    return 0


SELECT_CHOICES = ("touch", "mouse", "click")
SELECT_HELP = ("技能 / 撤退前怎么选中单位：touch = 触摸注入，点暂停键—点单位—点暂停键一瞬间做完（默认，帧操小助手的做法）；"
               "mouse = 同样的意思用 ESC + 鼠标 + 暂停键；click = 暂停中直接用鼠标点——游戏目前不支持（暂停时点不中单位），"
               "选了技能和撤退会按不出来，只留着备用")


STOP_KEY_DEFAULT = "p"
STOP_KEY_OK = (tuple("abcdefghijklmnopqrstuvwxyz") + tuple("0123456789") + tuple(f"f{i}" for i in range(1, 13))
               + ("insert", "delete", "home", "end", "pgup", "pgdn", "pause"))
STOP_KEY_HELP = ("急停键（默认 p；面板里设过的会记住，命令行也跟着用）。只能用字母、数字、F1–F12、Insert/Delete/Home/End/PgUp/PgDn/Pause，"
                 "不能和游戏绑的键、程序要按的键（暂停、ESC、技能、撤退）相同")


MENU_HELP = ("技能 / 撤退时截图看单位菜单开了、按键后关了：warn 只记日志（默认）；stop 觉得不对就停；off 不截图。"
             "这个判断分不清菜单和特效、敌人移动，界限是估的，所以默认只记日志")


def stop_key_problem(key, settings, game_keys=None):
    """急停键能不能用。能用给 None，不能用给一句给人看的原因。
    game_keys：{游戏功能: 键名}，游戏里所有绑了的键（gamesettings.read 的 keys 和 all_keys）。"""
    from arkautoplay import gamesettings
    from arkautoplay.winapi import VK
    k = str(key or "").strip().lower()
    if k not in STOP_KEY_OK or k not in VK:
        return (f"急停键“{key}”不能用：只能用字母、数字、F1–F12、Insert、Delete、Home、End、PgUp、PgDn、Pause"
                "（空格、ESC、回车、Tab、Shift、Ctrl、Alt 都不行）")
    sent = {settings.pause_key: "暂停", settings.unpause_key: "取消暂停（步进、选中时按）", settings.skill_key: "技能",
            settings.retreat_key: "撤退"}
    if k in sent:
        return f"急停键 {k.upper()} 和程序自己要按的“{sent[k]}”键相同：程序一按这个键就会触发急停。换一个"
    for func, v in (game_keys or {}).items():
        if v == k:
            return f"急停键 {k.upper()} 是游戏里“{gamesettings.FUNC_CN.get(func, func)}”的键：按它会同时让游戏做那件事。换一个"
    return None


def stop_key_check(key, hwnd=None, server="auto"):
    """面板改急停键时用：按游戏设置里的键查（读不到就按默认键位查）。"""
    from arkautoplay import gamesettings
    from arkautoplay.executor import Settings
    s = Settings()
    try:
        g = gamesettings.read(hwnd, server)
    except Exception:  # noqa: BLE001
        g = {"keys": dict(gamesettings.DEFAULT_KEYS), "all_keys": {}}
    for attr, func in gamesettings.USED:
        if g["keys"].get(func):
            setattr(s, attr, g["keys"][func])
    return stop_key_problem(key, s, _game_keys(g))


def _game_keys(g):
    """急停键要避开的游戏键：读到的全部绑定，加上没读到时的默认值。"""
    from arkautoplay import gamesettings
    out = {**gamesettings.DEFAULT_OTHER, **gamesettings.DEFAULT_KEYS}
    if g is not None:
        out.update({f: v for f, v in g["keys"].items() if v})
        out.update(g.get("all_keys", {}))
    return out


def saved_stop_key():
    """面板里设过的急停键（存在 ArkAutoplay_work\\panel.json）；没设过用 p。命令行 --stop-key 优先。"""
    try:
        k = json.loads((work_dir() / "panel.json").read_text(encoding="utf-8")).get("stop_key")
    except (OSError, ValueError, AttributeError):
        k = None
    return str(k or STOP_KEY_DEFAULT).strip().lower()


def chosen_server():
    """沿用未迁移的旧面板区服，明确选择后以费用尺为准。"""
    from arkautoplay.gamesettings import chosen_server as ruler_choice
    try:
        old = json.loads((work_dir() / "panel.json").read_text(encoding="utf-8")).get("server")
    except (OSError, ValueError, AttributeError):
        old = None
    return ruler_choice(old)


def apply_game_settings(settings, hwnd, log, info=None, strict=True):
    """从游戏自己的设置（注册表）读按键和帧率：按键跟着游戏走，帧率定步进间隔的下限（一个渲染帧）。
    要按的三个键（暂停、技能、撤退）没绑、认不出、互相重复，或者几个区服键位不一样又没指定区服，都不跑。
    最后核对急停键（和游戏的键、程序要按的键撞了就不跑）。strict=False（报轴，不发输入）时这些只写进日志、照样跑。"""
    from arkautoplay import gamesettings
    if settings.server == "auto":
        log("注意：区服为自动，按注册表挑。在面板的“区服”里选（和费用尺记的是同一份）")
    warn = gamesettings.window_server_warning(settings.server, hwnd)
    if warn:
        log(f"注意：{warn}。到面板的“区服”里改")
    try:
        g = gamesettings.read(hwnd, settings.server)
    except Exception as e:  # noqa: BLE001
        if settings.again:                                    # 没有人在旁边确认：不拿默认键位去试（外部审计 2026-12-13 A07）
            raise SystemExit(f"读游戏设置出错（{e}），自动接上时不用默认键位") from e
        log(f"读游戏设置出错（{e}），用默认键位")
        g = None
    if g is not None:
        try:
            _apply_game_keys(settings, g, log, info)
        except SystemExit as e:
            if strict:
                raise
            log(f"注意（报轴不发输入，照样跑；实战前要解决）：{e}")
    else:
        settings.min_gap_ms = max(settings.min_gap_ms, 17.0)
    problem = stop_key_problem(settings.stop_key, settings, _game_keys(g))
    if problem:
        if strict:
            raise SystemExit(problem)
        log(f"注意（报轴不发输入，照样跑；实战前要解决）：{problem}")
    settings.stop_key = settings.stop_key.strip().lower()


def _apply_game_keys(settings, g, log, info):
    from arkautoplay import gamesettings
    if g.get("ambiguous"):
        lines = "；".join(f"{label}（{sid}）暂停 {k[0] or '未绑定'} / 技能 {k[1] or '未绑定'} / 撤退 {k[2] or '未绑定'}"
                         for sid, label, k in g["ambiguous"])
        raise SystemExit(f"注册表里有几个区服的按键设置，键位不一样：{lines}。程序分不清你在玩哪个区服：在面板的“区服”里选"
                         "（和费用尺记的是同一份）；或者在游戏里把这几个区服的键设成一样")
    log(gamesettings.describe(g))
    for n in g["notes"]:
        log("注意：" + n)
    k = g["keys"]
    for attr, func in gamesettings.USED:
        cn = gamesettings.FUNC_CN[func]
        if k.get(func) == "":
            raise SystemExit(f"游戏里“{cn}”没有绑定按键，先到游戏设置里绑定")
        if k.get(func) is None:
            raise SystemExit(f"游戏里“{cn}”绑的键程序认不出（{g.get('source', {}).get(func, '')}）：到游戏设置里换成字母、数字、"
                             "空格、F1–F12 这类普通键")
        setattr(settings, attr, k[func])
    used = [(gamesettings.FUNC_CN[f], k[f]) for _, f in gamesettings.USED]
    for i in range(len(used)):
        for j in range(i + 1, len(used)):
            if used[i][1] == used[j][1]:
                raise SystemExit(f"游戏里“{used[i][0]}”和“{used[j][0]}”是同一个键 {used[i][1]}：程序分不清，先到游戏设置里改开")
    if settings.smart_speed:                                  # 智能倍速按游戏自己的倍速键（用户 2026-12-22）
        sk, cn = k.get("changeSpeed"), gamesettings.FUNC_CN["changeSpeed"]
        if not sk:
            raise SystemExit(f"智能倍速要用游戏里的“{cn}”键，" + ("它没有绑定按键" if sk == "" else "它绑的键程序认不出")
                             + "：到游戏设置里绑一个字母、数字这类普通键，或者不开智能倍速")
        clash = [n for n, key in used if key == sk] + (["取消暂停（ESC）"] if sk == settings.unpause_key else [])
        if clash:
            raise SystemExit(f"游戏里“{cn}”和“{clash[0]}”是同一个键 {sk}：智能倍速会误按，先到游戏设置里改开，或者不开智能倍速")
        settings.speed_key = sk
    for name, key in used[1:]:
        if key == settings.unpause_key:
            raise SystemExit(f"游戏里“{name}”绑的是 {key}：程序步进、选中时要用 {key} 取消暂停，会误按到{name}。先到游戏设置里换个键")
    if settings.pause_key == settings.unpause_key:
        settings.step_mode = "same_key"
        log(Detail("注意：暂停键就是 ESC，步进改用同一个键按两下"))
    if g.get("fps"):
        settings.min_gap_ms = max(settings.min_gap_ms, math.ceil(1000.0 / min(g["fps"], 120)))
    else:
        settings.min_gap_ms = max(settings.min_gap_ms, 17.0)       # 读不到帧率：按 60 帧算一个渲染帧
        log(Detail("注意：读不到游戏帧率，步进间隔下限按 60 帧算（17 毫秒）"))
    if info is not None:
        info["game_settings"] = {"server": g["server"], "keys": k, "source": g.get("source"), "fps": g["fps"],
                                 "vsync": g["vsync"]}
        if "delete" in g.get("all_keys", {}).values():         # 面板重开也要避开菜单键等绑定，不用把整份键位写进日志
            info["delete_bound"] = True
        if settings.again:
            menu = {name: key for name, key in g.get("all_keys", {}).items() if "battleLeftPopup" in name}
            info["menu_v"] = (menu.get("battleLeftPopup") == "v" and set(menu.values()) == {"v"}
                              and "v" not in k.values() and settings.stop_key.lower() != "v")


def start_stop_watcher(stop, settings, hwnd, log):
    """命令行用的急停看门：急停键只在游戏窗口（或老式命令行窗口）在前台时算数；鼠标甩到左上角随时算。"""
    from arkautoplay import winapi
    con = winapi.console_window()
    w = winapi.StopWatcher(stop, key=settings.stop_key, log=log, focus=lambda: {hwnd, con})
    w.start()
    log(f"急停：游戏在前台时按 {settings.stop_key.upper()}，或把鼠标甩到主屏幕左上角；命令行里也可以 Ctrl+C")
    return w


def watch_stop_file(path, stop, log):
    """文件只读。单独轮询，文件系统卡住时不能耽误 15 毫秒一次的键鼠急停。"""
    def reason():
        try:
            path.lstat()
        except FileNotFoundError:
            return ""
        except (OSError, ValueError) as e:
            return f"无法检查停止文件（{e}）"
        return "停止文件已存在"

    why = reason()
    if why:
        raise SystemExit(f"{why}，请核对后再启动")
    if not path.parent.is_dir():
        raise SystemExit("停止文件所在的目录不存在或无法访问")
    quit_event = threading.Event()

    def poll():
        while not quit_event.is_set() and not stop.is_set():
            why = reason()
            if why and not quit_event.is_set():
                stop.set()
                log(f"急停：{why}")
                return
            quit_event.wait(0.05)

    thread = threading.Thread(target=poll, name="stop-file", daemon=True)
    log("建立指定的停止文件也会急停，程序不会删除它")
    thread.start()

    def close():
        quit_event.set()
        thread.join(timeout=0.2)
    return close


def _learned():
    """这台电脑上学到的东西（工作文件夹的 lead.json，换新版时跟着一起拷）：lags 是上一局最后几次的暂停延迟（帧），
    hold 是步进时暂停键该按久还是按短（long / short，试出来过才有）。没有或读不懂就是空的。"""
    try:
        d = json.loads((work_dir() / "lead.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return d if isinstance(d, dict) else {}


def load_lags():
    lags = _learned().get("lags")
    if not isinstance(lags, list) or any(type(x) is not int for x in lags):
        return []
    return [x for x in lags if 0 <= x <= 30]


def load_hold():
    kind = _learned().get("hold")
    return kind if kind in ("long", "short") else None        # build-914cd2b 记的是毫秒数，用不上了


def save_learned(ex):
    """这一局量到过新的暂停延迟、或者试出来暂停键该按久还是按短，就存下来给下一局用（Executor.use_lags、use_hold）。"""
    hold = getattr(ex, "hold_new", None)
    if not getattr(ex, "lags_new", 0) and not hold:
        return
    d = _learned()
    if getattr(ex, "lags_new", 0):
        d["lags"] = ex._lags
    if hold:
        d["hold"] = hold
    (work_dir() / "lead.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def build_run(axis_path, mode, settings, log, status=None, stop_event=None, clock_kind="seal", fpd=None, speed=10.0,
              clock=None, hwnd=None, report_path=None, axis=None):
    """mode：dry（离线演练）/ watch（报轴：真时钟、不发输入，返回的是 Caller）/ live（实战）。clock/hwnd：面板已经开着的时钟和窗口（不会被清理）。
    axis：已经读好、给人看过的那份轴（面板用）；给了就执行它，不再从 axis_path 重读——面板是先检查、等人点“是”、再开跑，
    中间文件被另存的话，重读到的就不是人确认的那份了（Dot 2026-12-12）。
    返回 (Executor, 清理函数)。"""
    from arkautoplay import inputs
    from arkautoplay.executor import Executor
    names = Names.default()
    if mode == "restart":                              # 独立重开不运行轴，复用同一套时钟、输入和收尾
        ax, stage, errs, warns = AX.Axis([]), None, [], []
    else:
        ax = axis if axis is not None else _load_axis(axis_path, names)
        stage = load_stage(ax.level_id)
        errs, warns = check_axis(ax, stage, names, simple=bool(getattr(settings, "simple", False)))
    for w in warns:
        log(Detail("提示：" + w))
    if errs:
        raise SystemExit("轴有问题，先改：\n" + "\n".join(errs))
    if settings.stop_at > len(ax.groups()):
        raise SystemExit(f"--stop-at 指定第 {settings.stop_at} 组，轴只有 {len(ax.groups())} 组")
    first = ax.groups()[0][0] + ax.offset + settings.frame_offset if ax.steps else 0
    if first < 0:
        raise SystemExit(f"偏移太大：第 1 组在第 {ax.groups()[0][0]} 帧，加上偏移（轴里 {ax.offset}，面板或命令行 {settings.frame_offset}）"
                         f"成了第 {first} 帧，开局之前没法做")
    stop_event = stop_event or threading.Event()
    cleanup = []
    info = {"mode": mode, "clock": clock_kind}
    if mode == "dry":
        if settings.smart_speed:
            log("离线演练不切倍速：智能倍速只在实战里用")
            settings.smart_speed = False
        from arkautoplay.clock import FakeClock
        ck = FakeClock(speed=speed)
        inp = inputs.NullInput(ck, log=log)
        settings.max_clock_speed = max(settings.max_clock_speed, speed * 1.5 + 1)
        ex = Executor(ax, stage, ck, inp, None, settings, names, log, status, stop_event, size=(1920, 1080),
                      report_path=report_path, info=info)
        return ex, lambda: None
    hwnd = hwnd or _find_window()
    from arkautoplay import winapi
    from arkautoplay.capture import Grabber
    _, _, w, h = winapi.client_rect(hwnd)
    info["window"] = [w, h]
    apply_game_settings(settings, hwnd, log, info, strict=(mode == "live"))
    if mode != "restart" and not stages.has_seal_bar(ax.level_id):     # 涤墨由时钟认出来（Executor._note_seal），别的关照游戏设置
        ui = game_ui(hwnd, settings.server)
        if ui and abs(ui * 100 - settings.ui_percent) > 0.5:
            log(f"注意：游戏设置里界面缩放是 {ui * 100:.0f}%，填的是 {settings.ui_percent:g}%；按 {ui * 100:.0f}% 算")
            settings.ui_percent = round(ui * 100, 1)
    if (w, h) not in CK.NATIVE_SIZES and (stages.has_seal_bar(ax.level_id) or not CK.near_native(w, h)):
        log(f"注意：游戏画面是 {w}×{h}，不是 1920×1080 或 2560×1440。费用尺只有这两套配置，时钟读不准。"
            "建议把游戏调成这两种分辨率之一" + ("；窗口的边框占掉了几个像素，改成全屏就好" if CK.near_native(w, h) else ""))
    try:
        ck = clock
        if ck is None:
            ck = make_clock(clock_kind, hwnd, fpd, log, ax.level_id, ui_factor(settings.ui_percent))
            ck.start()
            cleanup.append(ck.stop)
        if mode == "watch":
            from arkautoplay.caller import Beeper, Caller
            beep = Beeper() if settings.beep else None
            if beep is not None:
                cleanup.append(beep.stop)
            return (Caller(ax, ck, settings, names, log, status, stop_event, report_path=report_path, info=info, beep=beep),
                    lambda: _run_all(cleanup))
        g = Grabber(hwnd).start()
        cleanup.append(g.stop)
        grab = g.grab
        info["capture"] = g.mode
        log(Detail(f"整幅截图用 {g.mode}"))
        inp = inputs.PcInput(hwnd, armed=True, stop_event=stop_event)
        # 每次实战的截图放自己的文件夹（和日志同名）；收尾时 shots/ 里只留最近 SHOT_RUNS_KEPT 次的（用户 2026-12-16）
        shots = work_dir("shots") / report_path.stem if report_path is not None else work_dir("shots")
        if report_path is not None and mode != "restart":
            from arkautoplay.feedback import prune_shots
            cleanup.append(lambda: prune_shots(shots.parent))  # 收尾时做：这时 ex.run 已经结束，停下截图写完了
        pose = None
        if mode != "restart":
            pose = session_side_pose(ax.level_id, w, h, settings.ui_percent, log) or load_side_pose(w, h, log, ax.level_id)
        ex = Executor(ax, stage, ck, inp, grab, settings, names, log, status, stop_event, side_pose=pose,
                      size=(w, h), shots_dir=shots, report_path=report_path,
                      info=info)
        ex.grab_menu = g.grab_fresh
        ex.use_lags(load_lags())
        ex.use_hold(load_hold())
        cleanup.append(lambda: save_learned(ex))
        cleanup.append(lambda: keep_session_side(ex))
    except BaseException:                                 # 后面出错：已经开了的时钟、截图要关掉（审计 F18）
        _run_all(cleanup)
        raise
    return ex, lambda: _run_all(cleanup)


def _run_all(cleanup):
    for f in reversed(cleanup):
        try:
            f()
        except Exception:  # noqa: BLE001
            pass


def settings_from(a):
    from arkautoplay.executor import Settings
    if a.cmd == "restart":
        return Settings(ui_percent=a.ui, stop_key=a.stop_key or saved_stop_key(), server=a.server or chosen_server(), again=True)
    if a.restart_first and (a.dry or not a.live or a.resume or a.from_group not in (None, 1) or a.clock != "seal"):
        raise SystemExit("--restart-first 只用于内置印章时钟实战，必须从头开始，不能和 --resume 一起用")
    s = Settings(ui_percent=a.ui, lead=a.lead, frame_offset=a.offset, max_late=a.max_late,
                 start_group=max(0, (a.from_group or 1) - 1), select_mode=a.select, step_mode=a.step_mode,
                 stop_key=a.stop_key or saved_stop_key(), server=a.server or chosen_server(), menu_check=a.menu_check)
    if a.save_shots:
        s.save_shots = True
    if getattr(a, "slow_drag", False):
        s.fast_drag = False
    if getattr(a, "fixed_lead", False):
        s.auto_lead = False
    if a.no_auto_side:
        s.auto_side = False
    if getattr(a, "simple", False):
        from arkautoplay.executor import simple_mode
        simple_mode(s)
    s.exit_at_pause = a.exit_at_pause
    s.smart_speed = bool(getattr(a, "smart_speed", False))
    s.speed_up_frames, s.speed_back_frames = getattr(a, "speed_up", 60), getattr(a, "speed_back", 45)
    if s.smart_speed and not a.live:
        raise SystemExit("--smart-speed 只用于实战（--live）")
    from arkautoplay.executor import speed_problem
    problem = speed_problem(s)
    if problem:
        raise SystemExit(problem)
    s.stop_at = a.stop_at or 0
    s.again = a.restart_first
    s.resume = a.resume
    if s.resume and (a.dry or not a.live or s.start_group < 1 or a.clock != "seal"):
        raise SystemExit("--resume 只用于内置印章时钟实战，要用 --from 指定存档中的下一组（第 2 组或以后）")
    if a.live and not a.dry and (s.exit_at_pause or s.stop_at) and a.clock != "seal":
        raise SystemExit("分段实战只支持内置印章时钟（--clock seal）")
    if s.exit_at_pause or a.stop_at is not None or s.resume:
        if not (a.dry or a.live):
            raise SystemExit("报轴不执行分组操作，--exit-at-pause、--stop-at 只用于实战或离线演练")
        if (a.from_group is not None and a.from_group < 1) or (a.count is not None and a.count < 1):
            raise SystemExit("起始组号和组数都要大于 0")
        if a.stop_at is not None and (s.stop_at <= s.start_group + 1 or
                                      (a.count is not None and s.stop_at > s.start_group + a.count)):
            raise SystemExit("--stop-at 要在起始组之后，且不能超出 --count 指定的组数")
    return s


def cmd_run(a):
    mode = "dry" if a.dry else ("live" if a.live else "watch")
    if a.cmd == "restart":
        if not a.live:
            print("重开会操作游戏，需要明确加 --live")
            return 2
        mode = "restart"
    logs = work_dir("logs")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    logf = (logs / f"run-{stamp}-{mode}.txt").open("w", encoding="utf-8")
    rp = logs / f"run-{stamp}-{mode}.json"

    def log(s):
        line = f"{time.strftime('%H:%M:%S')} {s}"
        print(line, flush=True)
        logf.write(line + "\n")
        logf.flush()

    stop = a.session.stop if a.session else threading.Event()
    from arkautoplay import build_label
    log(f"ArkAutoplay {build_label()}")
    log({"dry": "离线演练（模拟时钟，不连游戏）", "watch": "报轴（读真时钟，只提示，不发任何输入；Ctrl+C 停）",
         "live": "实战（会发键鼠）", "restart": "重开当前关卡（会发键鼠）"}[mode])
    try:
        return _run_body(a, mode, log, logf, rp, stop)
    except SystemExit as e:                               # 开跑前就拒绝了（键位、急停键……）：原因也写进日志文件
        if not logf.closed and e.code not in (None, 0) and not isinstance(e.code, int):
            log(f"没开跑：{e.code}")
        raise
    finally:
        if not logf.closed:
            logf.close()


def _restart_allowed(ex, a):
    """主动重开前后复核轴和键位，不能拿旧的配置去操作新一局。"""
    import hashlib
    from arkautoplay import gamesettings
    old = ex.info.get("game_settings")
    if not old or (a.server is None and chosen_server() != ex.s.server):
        return False
    if a.axis and hashlib.sha256(Path(a.axis).read_bytes()).hexdigest() != ex.axis.sha256:
        return False
    g = gamesettings.read(ex.inp.hwnd, ex.s.server)
    return (g and not g.get("ambiguous") and g["server"] == old["server"] and g["keys"] == old["keys"]
            and not stop_key_problem(ex.s.stop_key, ex.s, _game_keys(g))
            and (not ex.info.get("menu_v") or g.get("all_keys", {}).get("battleLeftPopup") == "v"))


def _run_body(a, mode, log, logf, rp, stop):
    from arkautoplay.executor import save_result
    watcher = None
    close_file_watch = None
    rep = {"result": "没开始"}
    done = None
    try:
        if a.stop_file is not None:
            path = Path(a.stop_file) if a.stop_file else work_dir() / "STOP"
            close_file_watch = watch_stop_file(path, stop, log)
        settings = settings_from(a)
        hwnd = a.session.hwnd if a.session else (_find_window() if mode != "dry" else None)
        axis = None
        if a.session and a.axis:
            axis = _load_axis(a.axis, Names.default())
            if not axis.sha256 or axis.sha256 != a.session.known.get(Path(a.axis).name):
                raise SystemExit("代理启动后轴已改变，不执行")
        ex, done = build_run(a.axis, mode, settings, log, None, stop, a.clock, a.fpd, a.speed, hwnd=hwnd,
                             report_path=rp, **({"axis": axis} if axis is not None else {}))
        if mode == "live" and (settings.resume or settings.exit_at_pause or settings.stop_at):
            if stages.has_seal_bar(ex.axis.level_id):
                ex.resume_file = work_dir() / "checkpoint.json"
            elif settings.resume:                             # 时钟要从开局数起，程序退出就断了（Dot 2026-12-25）
                raise SystemExit("--resume 只能用在涤墨：这一关没有印章条，时钟要从开局数起，接不上原来那一局")
            else:
                log("注意：这一关没有印章条，分段停下以后不能用 --resume 接着打，剩下的要手动打")
        if a.session:
            if (not a.session.valid() or (settings.server, settings.stop_key) != a.session.controls
                    or ex.info.get("game_settings") != a.session.game_settings):
                raise SystemExit("代理的游戏窗口或设置已变，停止")
        elif mode != "dry":                               # 代理已有贯穿整个会话的看门线程
            watcher = start_stop_watcher(stop, ex.s, hwnd, log)
        if mode in ("live", "restart") and not stop.is_set():
            from arkautoplay import winapi
            winapi.bring_to_front(ex.inp.hwnd)
        if mode == "restart" or a.restart_first:
            from arkautoplay import restart
            from arkautoplay.inputs import Abort
            try:
                restart.perform(ex, lambda: _restart_allowed(ex, a))
            except (Abort, OSError) as e:
                rep = {"result": f"重开停止：{e}", "end": "restart", "info": ex.info}
            else:
                rep = {"result": "完成", "end": "done", "info": ex.info} if mode == "restart" else ex.run(count=a.count)
            if mode == "restart" or rep.get("end") == "restart":
                from arkautoplay.executor import save_report
                save_report(rp, rep)
        else:
            rep = ex.run(count=a.count)
    except KeyboardInterrupt:
        stop.set()
        rep = save_result(rp, "Ctrl+C 停止")              # 明细里已经写下的留着，只改结果
    finally:
        if done:
            done()
        if watcher:
            watcher.stop()
        if close_file_watch:
            close_file_watch()
    log(f"结果：{rep.get('result')}；日志 {logf.name}；明细 {rp}")
    logf.close()
    if rep.get("end") == "checkpoint":
        return 3
    return 0 if rep.get("result") in ("完成", "停止报轴") else 1


def cmd_step_test(a):
    """只按暂停键和 ESC：战斗中暂停，用几种间隔各步进几次，量“取消暂停→暂停”一次走几帧，最后按暂停键继续。"""
    if not a.live:
        print("这一步会对游戏按暂停键和 ESC（暂停、步进），要加 --live 才会做。别的键鼠都不发。")
        return 2
    from arkautoplay import inputs, winapi
    from arkautoplay.executor import Executor, Settings
    hwnd = _find_window()
    stop = threading.Event()
    s = Settings(step_mode=a.step_mode, stop_key=a.stop_key or saved_stop_key(), server=a.server or chosen_server())
    apply_game_settings(s, hwnd, print)
    watcher = start_stop_watcher(stop, s, hwnd, print)
    print(f"步进按法 {s.step_mode}，间隔下限 {s.min_gap_ms:g} 毫秒")
    ck = make_clock(a.clock, hwnd, a.fpd)
    ck.start()
    inp = inputs.PcInput(hwnd, armed=True, stop_event=stop)
    ex = Executor(AX.Axis(steps=[]), None, ck, inp, None, s, None, print, stop_event=stop)
    print(f"步进时暂停键按住 {ex.hold:g} 毫秒")
    rows = []
    late_read = None
    try:
        print("进一局战斗（别暂停），然后点一下游戏窗口。等时钟读到战斗……")
        winapi.bring_to_front(hwnd)
        ex._wait_battle()
        ex._wait_foreground(10 ** 9)
        cur = ex._pause_now()
        ex._cur = cur
        print(f"暂停在第 {cur} 帧")
        for gap in a.gaps:
            adv, missed = [], 0                             # 每次走几帧；暂停键没认到、补按过的次数（单独记，不混进帧数里；Dot 2026-12-13）
            for _ in range(a.taps):
                ex.gap = gap
                ex._gate("步进", paused_at=cur)                 # 和执行器一样：每次步进前核对游戏还停在这一帧（审计 F12）
                ex._tap_step()
                nxt, st = ex._settle(time.perf_counter())
                if st == "running" and ex._occluded_only():
                    raise inputs.Abort(f"步进后印章条被挡住、帧停在 {nxt}，只有暂停图标说在跑，不补按暂停")
                if st == "running":
                    missed += 1
                    inp.key(s.pause_key)
                    nxt, st = ex._settle(time.perf_counter())
                    if st != "paused":
                        raise inputs.Abort("补按暂停后游戏没停下")
                    cur = ex._cur = nxt
                    continue
                if st != "paused":
                    raise inputs.Abort(f"步进后判断不了状态（第 {nxt} 帧）")
                adv.append(nxt - cur)
                cur = ex._cur = nxt
            rows.append((max(gap, s.min_gap_ms), adv, missed))
            print(f"间隔 {max(gap, s.min_gap_ms):5.1f} 毫秒：每次走 {adv} 帧"
                  + (f"；另有 {missed} 次暂停键游戏没认到，补按了一下" if missed else ""))
        ex._sleep(500)                                       # 读数晚到：0.5 秒后再读一次，和最后的判断比
        r = ck.latest()
        late_read = None if r.frame is None else r.frame - cur
        if late_read:
            print(f"注意：0.5 秒后时钟读到 {r.frame}，比刚才判断的 {cur} 多 {late_read} 帧——时钟读数有延迟，"
                  "执行器的 settle_guard_ms 要调大；把记录发回来")
        ex._resume()
        print(f"按了{ex._pk()}继续。")
    except inputs.Abort as e:
        print(f"停止：{e}")
    finally:
        ex._final_release()                               # 还记着按着的键再松一次
        ck.stop()
        watcher.stop()
    from arkautoplay import build_label
    p = work_dir("logs") / time.strftime("step-test-%Y%m%d-%H%M%S.json")
    p.write_text(json.dumps({"build": build_label(), "step_mode": s.step_mode, "hold_ms": round(ex.hold, 1),
                             "rows": [{"gap_ms": g, "advance": v, "missed": m} for g, v, m in rows], "late_read": late_read},
                            ensure_ascii=False, indent=1), encoding="utf-8")
    good = [g for g, v, m in rows if v and not m and all(x == 1 for x in v)]
    print(f"记录 {p}")
    print(f"每次正好走 1 帧的间隔：{good}" if good else "没有哪个间隔每次都正好走 1 帧（短间隔有时走 0 帧是正常的；把记录发回来看看）")
    lost = sum(m for _, _, m in rows)
    if lost:
        print(f"注意：有 {lost} 次暂停键游戏没认到（按住 {ex.hold:g} 毫秒不够久，或者游戏卡了一下）；把记录发回来")
    twice = sorted({g for g, v, _ in rows if g <= 30 and any(x > 1 for x in v)})
    if twice:
        print(f"注意：间隔 {twice} 毫秒时出现过一次走 2 帧以上——实战从 25 毫秒起（连着两次一步走两帧才会自己收短），这样会超帧；把记录发回来")
    return 0


def cmd_select_test(a):
    """只测“能不能选中单位”：战斗中暂停，用指定的方式选中某一格上的单位，截一张图，不按技能 / 撤退键。"""
    if not a.live:
        print("这一步会对游戏发输入（暂停、选中单位），要加 --live 才会做。不会按技能和撤退键。")
        return 2
    from arkautoplay import inputs, winapi
    from arkautoplay.capture import Grabber
    from arkautoplay.executor import Executor, Settings
    stage = load_stage(a.level)
    tile = AX.parse_tile(a.tile, height=stage.height)
    if tile is None:
        print(f"格子写法看不懂：{a.tile}")
        return 2
    if not (0 <= tile[0] < stage.width and 0 <= tile[1] < stage.height):
        print(f"格子 ({tile[0]},{tile[1]}) 不在地图里（这关 {stage.width} 列 × {stage.height} 行，列、行都从 0 数）")
        return 2
    hwnd = _find_window()
    _, _, w, h = winapi.client_rect(hwnd)
    p = CAM.Projector(stage, w, h).tile(*tile)
    if not all(map(math.isfinite, p)) or not (0 <= p[0] < w and 0 <= p[1] < h):
        print(f"格子 ({tile[0]},{tile[1]}) 投到了游戏画面外 ({p[0]:.0f}, {p[1]:.0f})，不点")
        return 2
    stop = threading.Event()
    s = Settings(select_mode=a.select, ui_percent=a.ui, stop_key=a.stop_key or saved_stop_key(),
                 server=a.server or chosen_server())
    apply_game_settings(s, hwnd, print)
    watcher = start_stop_watcher(stop, s, hwnd, print)
    ck = make_clock(a.clock, hwnd, None, print, stage.level_id, ui_factor(s.ui_percent))
    ck.start()
    g = Grabber(hwnd).start()
    inp = inputs.PcInput(hwnd, armed=True, stop_event=stop)
    ex = Executor(AX.Axis(steps=[], level_id=stage.level_id), stage, ck, inp, g.grab, s, Names.default(), print, stop_event=stop,
                  size=(w, h), shots_dir=work_dir("shots"))
    try:
        if a.select == "touch":
            try:
                inp.prepare_touch()                          # 先初始化触摸注入，别等暂停了游戏才发现用不了（审计 F12）
            except OSError as e:
                raise inputs.Abort(f"触摸注入初始化失败（{e}）：换 --select mouse 再试") from e
        print(f"先在 ({tile[0]},{tile[1]}) 放一个干员，然后点一下游戏窗口（别暂停）。选中方式：{a.select}")
        winapi.bring_to_front(hwnd)
        ex._wait_battle()
        ex._wait_foreground(10 ** 9)
        cur = ex._pause_now()
        ex._cur = ex._target = cur
        ex._sleep(300)
        img0 = g.grab()
        f = ex._select_unit(p)
        ex._sleep(400)
        img = g.grab()
        shot = ex._save(img, f"select_{a.select}") if img is not None else None
        if f is None:
            print(f"暂停在第 {cur} 帧，click 方式不碰暂停，不核对帧")
        else:
            print(f"暂停在第 {cur} 帧，选中后第 {f} 帧" + (f"（走了 {f - cur} 帧）" if f != cur else ""))
        from arkautoplay.executor import menu_diff
        d = menu_diff(img0, img)
        if d is not None:
            print(f"选中前后画面中间变了 {d:.0%}（实战里低于 {s.menu_diff_limit:.0%} 会当成“没选中”；把这个数告诉我们，用来定界限）")
        print(f"截图 {shot}：看这个单位有没有被选中（出现技能 / 撤退按钮）。没有就换一种 --select 再试。")
        print("游戏留在暂停、菜单可能开着：菜单开着时游戏是慢动作，先手动关掉菜单（点空地或按 ESC，看哪个管用，也告诉我们）再继续。")
    except inputs.Abort as e:
        print(f"停止：{e}")
    finally:
        ex._final_release()                               # 还记着按着的键 / 鼠标再松一次
        g.stop()
        ck.stop()
        watcher.stop()
    return 0


def cmd_selftest(_a):
    from arkautoplay import selftest
    return selftest.main()


def cmd_pack_logs(a):
    """把最近的运行日志、截图、轴打成一个 zip（发回来排查用）。"""
    from arkautoplay import feedback
    from arkautoplay.paths import work_root
    root = work_root()
    if a.list:
        runs = feedback.list_runs(root)
        if a.run:
            runs = [r for r in runs if a.run in r["stem"]]
        if not runs:
            print(f"{root / 'logs'} 里" + (f"没有名字带“{a.run}”的运行" if a.run else "还没有运行日志"))
            return 1
        show = runs[:max(1, a.count or 20)]
        print(f"{root / 'logs'} 里" + (f"名字带“{a.run}”的" if a.run else "的") + f"运行共 {len(runs)} 次，列出最近 {len(show)} 次（新的在前）：")
        for i, r in enumerate(show, 1):
            print(f"  {i:2d}. {r['stem']}  {', '.join(p.suffix for p in r['files'])}")
        if len(show) < len(runs):
            print("  更早的：--list --count 50，或者 --list --run 名字里的一段（如 20261209-11 只看那天 11 点的）")
        print("打包最近一次：pack-logs；最近 3 次：pack-logs --count 3；按名字筛：pack-logs --run 名字里的一段"
              f"（如 20261209-0853 是那一次，20261209-08 是那天 8 点的每一次；筛出几次打几次，最多 {feedback.RUN_MATCH_MAX} 次）")
        return 0
    try:
        res = feedback.pack(root, count=a.count, run=a.run, out=a.out, shots=not a.no_shots, label=a.note or "")
    except FileNotFoundError as e:
        print(f"没打包：{e}。先跑一次（实战 / 报轴 / 离线演练都会写日志），或者用 pack-logs --list 看有哪些")
        return 1
    size = res["zip"].stat().st_size
    n_shot = sum(1 for arc, _n in res["files"] if arc.startswith("shots/"))
    print(f"打好了：{res['zip']}（{size:,} 字节，{len(res['files'])} 个文件，其中截图和时钟记录 {n_shot} 个）")
    print(f"包含的运行（{len(res['runs'])} 次）：" + "、".join(res["runs"]))
    if a.run and res["matched"] > len(res["runs"]):
        print(f"注意：名字带“{a.run}”的运行有 {res['matched']} 次，只打了最近 {len(res['runs'])} 次；"
              f"要全打加 --count {res['matched']}，或者把 --run 写得更具体")
    if res["missing"]:
        print(f"注意：明细里点名的 {len(res['missing'])} 个文件已经找不到，没放进去（包里的 说明.txt 列了是哪些）")
    print("文本文件里的本机路径已换成占位符。把这个 zip 发回来就行；另外说一句游戏窗口多大、问题出在第几组、游戏里实际看到了什么。")
    return 0


def cmd_agent(a):
    from contextlib import ExitStack
    from arkautoplay import agent
    from arkautoplay.executor import Settings
    if not a.live or agent.elevated():
        print("文件代理只允许在普通权限下用 agent --live 启动")
        return 2
    try:
        with ExitStack() as stack:
            stop = threading.Event()
            folder = work_dir("agent")
            for path in (folder.parent / "STOP", folder / "QUIT"):
                stack.callback(watch_stop_file(path, stop, print))
            hwnd = _find_window()
            session = agent.Session(folder, hwnd, stop)
            settings = Settings(server=chosen_server(), stop_key=saved_stop_key(), again=True)
            info = {}
            apply_game_settings(settings, hwnd, print, info)
            session.game_settings = info.get("game_settings")
            if not session.game_settings:
                raise SystemExit("代理没有读到游戏设置，不启动")
            session.controls = settings.server, settings.stop_key
            stack.callback(start_stop_watcher(stop, settings, hwnd, print).stop)
            return session.serve(lambda args: main(args, session=session))
    except (OSError, ValueError, KeyboardInterrupt) as e:
        print(f"代理已停止（{e}）")
        return 1


def cmd_panel(_a):
    from arkautoplay import panel
    return panel.main()


def _utf8_stdout():
    """输出被重定向到文件 / 管道 / NUL 时，Windows 默认按系统区域编码（英文系统是 cp1252），中文会报错；统一改成 UTF-8。
    直接在控制台里运行时 Python 走控制台的宽字符接口，编码本来就报 utf-8，不会被改。"""
    for s in (sys.stdout, sys.stderr):
        try:
            if s is not None and (s.encoding or "").lower().replace("-", "") != "utf8":
                s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def main(argv=None, *, session=None):
    _utf8_stdout()
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        return cmd_panel(None)
    ap = argparse.ArgumentParser(prog="ArkAutoplay-cli", description=f"ArkAutoplay {__version__}：照着逐帧轴在明日方舟 PC 客户端上自动操作")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("panel", help="打开小面板（默认）")
    sub.add_parser("selftest", help="自检（不连游戏）")
    p = sub.add_parser("pack-logs", help="把最近一次运行的日志、截图、轴打成一个 zip，发回来排查用（不连游戏、不发输入）")
    p.add_argument("--count", type=int, default=None, help="打包最近几次运行（默认 1；和 --run 一起用时是筛出来的里面最近几次）")
    p.add_argument("--run", help="只打包名字里带这段字的运行：20261209-0853 是那一次，20261209-08 是那天 8 点的每一次；"
                                 "筛出几次打几次，最多 20 次（用 --list 看有哪些）")
    p.add_argument("--list", action="store_true", help="只列出有哪些运行，不打包（可以加 --run 筛、--count 改列几次）")
    p.add_argument("--no-shots", action="store_true", help="不放截图，停下那一刻的截图也不放（包会小很多；时钟记录是文本，照放）")
    p.add_argument("--note", help="一句话说明，写进包里的 说明.txt（比如：第 6 组凯尔希开技能时停下）")
    p.add_argument("-o", "--out", help="zip 存到哪（默认 ArkAutoplay_work 里，名字带时间）")
    p = sub.add_parser("check", help="检查轴文件")
    p.add_argument("axis")
    p.add_argument("--list", action="store_true", help="列出每一步；部署步下面多一行程序推算的卡栏和这张卡右数第几张")
    p.add_argument("--simple", action="store_true", help="按简易模式的规矩查：每个部署步都要写卡位；不比对推算的卡栏，“卡栏:”“召唤:”可以不写")
    p = sub.add_parser("grid-guess", help="格子写法拿不准时，试各种写法，看哪种最说得通")
    p.add_argument("axis")
    p.add_argument("--top", type=int, default=6)
    p = sub.add_parser("convert", help="把轴（引擎 JSON / CSV / 文本）转成文本格式")
    p.add_argument("src")
    p.add_argument("-o", "--out")
    p.add_argument("--level", help="关卡，如 1-7 或 level_main_01-07（默认涤墨 level_crisis_v2_05-01）")
    p.add_argument("--support", help="助战干员的名字（借来的那个）：卡栏草稿里把它排在自己的干员后面，并写进“助战:”一行")
    p = sub.add_parser("map", help="画格子示意图（--shot 给截图时叠格线）")
    p.add_argument("--level", default="level_crisis_v2_05-01")
    p.add_argument("--shot")
    p.add_argument("--side", action="store_true", help="截图是拖卡时的侧视画面")
    p.add_argument("-o", "--out")
    for name, hp in (("demo", "演示：把轴的前几组动作画到截图上"), ("probe", "读截图：暂停、费用条、卡宽、绿格")):
        p = sub.add_parser(name, help=hp)
        p.add_argument("--shot", required=True)
        p.add_argument("--ui", type=float, default=90, help="游戏设置里的界面缩放（90 或 100，默认 90）")
        p.add_argument("-o", "--out")
        if name == "demo":
            p.add_argument("--axis", required=True)
            p.add_argument("--first", type=int, default=0, help="从第几组开始（同一帧算一组，从 0 数）")
            p.add_argument("--count", type=int, default=3)
    p = sub.add_parser("calib-side", help="用拖卡时的截图标定侧视")
    p.add_argument("--shot", required=True)
    p.add_argument("--card", help="截图里拖的是哪张卡（决定看近战位还是远程位）")
    p.add_argument("--position", choices=("MELEE", "RANGED", "ALL"))
    p.add_argument("--level", default="level_crisis_v2_05-01")
    p.add_argument("--ui", type=float, default=90)
    p.add_argument("--no-save", action="store_true")
    p.add_argument("-o", "--out")
    p = sub.add_parser("shot", help="截游戏画面（不发输入）")
    p.add_argument("--delay", type=float, default=0)
    p.add_argument("--backend", default="auto", choices=("auto", "wgc", "bitblt"))
    p.add_argument("-o", "--out")
    p = sub.add_parser("clock", help="看时钟读数（不发输入）")
    p.add_argument("--seconds", type=float, default=60)
    p.add_argument("--clock", default="seal", choices=("seal", "http"), help="seal = 内置印章费用尺；http = 读已开着的尺子 exe")
    p.add_argument("--fpd", type=int, help="非涤墨关卡退回费用条时，每费多少帧")
    p.add_argument("--level", default=stages.DIMO, help="打的是哪一关（1-7、LS-4……）。只有涤墨有印章条，别的关读费用条")
    p = sub.add_parser("run", help="执行轴：默认报轴（只提示，不发输入），--dry 离线演练，--live 实战")
    p.add_argument("axis")
    p.add_argument("--live", action="store_true", help="实战：真的发键鼠")
    p.add_argument("--dry", action="store_true", help="离线演练：模拟时钟，不连游戏")
    p.add_argument("--speed", type=float, default=10.0, help="离线演练时模拟时钟的倍速")
    p.add_argument("--ui", type=float, default=90)
    p.add_argument("--lead", type=int, default=3, help="提前几帧暂停（默认 3；开头的值，之后按实测的暂停延迟自动调，--fixed-lead 关掉）")
    p.add_argument("--fixed-lead", action="store_true", help="提前量固定用 --lead，不自动调")
    p.add_argument("--simple", action="store_true",
                   help="简易模式：照轴执行。每个部署步都要写卡位；不认卡、不比对推算的卡栏、选中后不截图核对、提前量不自动调；"
                        "帧对不上、超过目标帧只记日志照做。急停、窗口不在前台、时钟读不到仍会停")
    p.add_argument("--slow-drag", action="store_true", help="慢速拖卡：每次部署都慢慢拖、重新截图标定侧视。默认是快速拖卡，放错格时才用这个")
    p.add_argument("--fast-drag", action="store_true", help="快速拖卡现在是默认，写不写都一样")
    p.add_argument("--offset", type=int, default=0, help="时钟帧 = 轴帧 + 轴文件偏移 + 这个数")
    p.add_argument("--clock", default="seal", choices=("seal", "http"))
    p.add_argument("--fpd", type=int)
    p.add_argument("--save-shots", action="store_true")
    p.add_argument("--no-auto-side", action="store_true")
    p.add_argument("--count", type=int, help="只做几组（同一帧算一组）；报轴时报完这几组就结束")
    p.add_argument("--from", dest="from_group", type=int, help="从第几组开始（从 1 数，日志里“[组 N/总数]”的 N）；战斗中途接着跑必须给")
    p.add_argument("--max-late", type=int, default=2, help="停下时超过目标帧多于这么多帧就停（默认 2，负数 = 不管）")
    p.add_argument("--select", choices=SELECT_CHOICES, default="touch", help=SELECT_HELP)
    p.add_argument("--step-mode", choices=("two_keys", "same_key"), default="two_keys",
                   help="步进按法：two_keys = ESC 取消暂停、暂停键再暂停（默认）；same_key = 暂停键按两下")
    p.add_argument("--stop-key", help=STOP_KEY_HELP)
    p.add_argument("--server", choices=("auto", "cn", "tc", "en", "jp", "kr"), help="仅本次指定区服，不改费用尺记录")
    p.add_argument("--menu-check", choices=("warn", "stop", "off"), default="warn", help=MENU_HELP)
    p.add_argument("--stop-file", nargs="?", const="", metavar="路径", help="出现这个文件就急停，已有则不开跑。省略路径用工作目录的 STOP")
    p.add_argument("--no-skip", action="store_true", help="错过第 1 组就停、不跳着打，现在默认就是这样，写不写都一样")
    p.add_argument("--stop-at", type=int, metavar="N", help="到第 N 组的帧就停，不做这一组（从 1 数，退出码 3）")
    p.add_argument("--exit-at-pause", action="store_true", help="做完含暂停的组就退出，不等玩家继续（还有后续组时退出码 3）")
    p.add_argument("--resume", action="store_true", help="配合 --live --from N 从上次分段存档继续，只能用于原局仍停着时")
    p.add_argument("--restart-first", action="store_true", help="在原局主动重开，确认新局后从第 1 组开始（要加 --live）")
    p.add_argument("--smart-speed", action="store_true",
                   help="智能倍速（实战）：等下一组时离得远按游戏的倍速键切 2X，快到了切回 1X；几倍速看右上角倍速键。停下以后可能还在 2X，看一眼右上角")
    p.add_argument("--speed-up", type=int, default=60, metavar="帧", help="智能倍速：离下一次暂停多于这么多帧才切 2X（默认 60）")
    p.add_argument("--speed-back", type=int, default=45, metavar="帧", help="智能倍速：剩这么多帧时切回 1X（默认 45，至少 30）")
    p = sub.add_parser("agent", allow_abbrev=False, help="普通权限本机文件代理，可按轴操作、重开、截图、读时钟（要加 --live）")
    p.add_argument("--live", action="store_true")
    p = sub.add_parser("restart", allow_abbrev=False, help="只重开当前关卡，确认开局后退出（要加 --live）")
    p.set_defaults(axis=None, dry=False, clock="seal", speed=1.0, fpd=None)
    p.add_argument("--live", action="store_true")
    p.add_argument("--ui", type=int, choices=(90, 100), default=90)
    p.add_argument("--server", choices=("auto", "cn", "tc", "en", "jp", "kr"))
    p.add_argument("--stop-key", help=STOP_KEY_HELP)
    p.add_argument("--stop-file", nargs="?", const="", metavar="路径")
    p = sub.add_parser("select-test", help="只测能不能选中单位（要加 --live；不按技能 / 撤退键）")
    p.add_argument("--live", action="store_true")
    p.add_argument("--tile", required=True, help="单位所在的格子，如 4,3 或 D5")
    p.add_argument("--select", choices=SELECT_CHOICES, default="touch", help=SELECT_HELP)
    p.add_argument("--level", default="level_crisis_v2_05-01")
    p.add_argument("--ui", type=float, default=90)
    p.add_argument("--clock", default="seal", choices=("seal", "http"))
    p.add_argument("--stop-key", help=STOP_KEY_HELP)
    p.add_argument("--server", choices=("auto", "cn", "tc", "en", "jp", "kr"), help="仅本次指定区服，不改费用尺记录")
    p = sub.add_parser("step-test", help="量一次步进走几帧（只按暂停键和 ESC，要加 --live）")
    p.add_argument("--live", action="store_true")
    p.add_argument("--step-mode", choices=("two_keys", "same_key"), default="two_keys")
    p.add_argument("--gaps", type=int, nargs="+", default=[10, 20, 30, 40, 55], help="试哪些间隔（毫秒）")
    p.add_argument("--taps", type=int, default=5, help="每种间隔步进几次")
    p.add_argument("--clock", default="seal", choices=("seal", "http"))
    p.add_argument("--fpd", type=int)
    p.add_argument("--stop-key", help=STOP_KEY_HELP)
    p.add_argument("--server", choices=("auto", "cn", "tc", "en", "jp", "kr"), help="仅本次指定区服，不改费用尺记录")
    a = ap.parse_args(argv)
    a.session = session
    fn = {"panel": cmd_panel, "selftest": cmd_selftest, "pack-logs": cmd_pack_logs, "check": cmd_check, "grid-guess": cmd_grid_guess, "convert": cmd_convert, "map": cmd_map,
          "demo": cmd_demo, "probe": cmd_probe, "calib-side": cmd_calib_side, "shot": cmd_shot, "clock": cmd_clock,
          "run": cmd_run, "restart": cmd_run, "agent": cmd_agent, "step-test": cmd_step_test, "select-test": cmd_select_test}[a.cmd]
    try:
        return fn(a)
    except AX.AxisError as e:
        print(f"轴文件有错：{e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
