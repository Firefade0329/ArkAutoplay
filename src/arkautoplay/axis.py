"""轴文件：手写文本格式（.txt），也能直接读本项目引擎的操作表 JSON。

手写格式（一行一步，# 后面是注释）：

    关卡: level_crisis_v2_05-01
    卡栏: 伊内丝 可露希尔 凯尔希 真言 望 酒神 书刀                # 开局卡栏，从左到右（字卡开局不显示，不写）
    召唤: 指挥中心=可露希尔:1 棋子=望:99                        # 召唤物=主人:库存（主人上场后才出现在卡栏）
    助战: 真言                                                 # 可不写。借来的干员：开局排在自己的干员后面、关卡卡前面
    偏移: 0                                                   # 执行帧 = 轴里写的帧 + 偏移

    # 时间      动作   对象        格子   朝向
    6           部署   伊内丝      4,3    右
    9秒20帧     技能               4,3
    00:14:19    部署   可露希尔    D4     上
    同帧        部署   指挥中心    G3
    +15         撤退               G3
    +30         暂停                          # 停在这一帧，等玩家自己在游戏里继续（也认繁体“暫停”）
    +10         拿取   卡位2                  # 拿起卡 / 点住单位进子弹时间到下一步；对象写格子、卡位N、名字三选一（也认“抓取”）

时间的写法：
- `439`、`439帧`、`f439`：绝对帧（印章费用尺上显示的“第几帧”，战斗开始为 0）；
- `9秒20帧`、`9s20`、`9:20`：秒表写法，帧从 0 数；第 10 秒有 31 帧（队友文档 §3），换算用队友的
  `ark_costruler.compat.timeline.game_sec_frame_to_frames`；
- `01:09:20`：分:秒:帧，同样按第 10 秒 31 帧换算；
- `同帧` 或 `=`：和上一步同一帧（同一次暂停里按顺序做）；`+15`、`+15帧`、`+2秒`：上一步之后多少帧。
格子：`4,3` 或 `(4,3)` 是“列,行”，都从 0 数，行从下往上；`D5` 是攻略组表格写法：字母是行（A = 最下面的边界行），
数字是列（从 1 数），D5 = (4,3)。朝向：上/下/左/右（或 U/D/L/R）。召唤物、关卡给的卡可以不写朝向。
表格的格子不是这种写法时，加一行“格子写法: …”（GRID_MODS：行列 / 从1 / 从上数 / 字母是列，可以组合），
拿不准就用 `grid-guess` 命令把每种写法试一遍。完整说明见 docs/轴格式说明.md。
卡位（可不写）：部署那一行任意位置写 `卡位3`（也认 `卡位:3`、`卡位=3`、`slot=3`），意思是这一步暂停时这张卡在卡栏里从右数
第 3 张（最右边那张是 1）。写了就照它拖，不找卡；没写照旧（截图模板找卡，找不到用记账）。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from arkautoplay import names as NM
from arkautoplay.paths import setup_ruler_path

setup_ruler_path()
from ark_costruler.compat.timeline import (frames_to_game_sec_frame, frames_to_game_sec_frame_parts,  # noqa: E402
                                           game_sec_frame_to_frames)

OPS = {"部署": "deploy", "放": "deploy", "下": "deploy", "放置": "deploy", "上场": "deploy", "deploy": "deploy", "spawn": "deploy",
       "技能": "skill", "开技能": "skill", "放技能": "skill", "开": "skill", "开大": "skill", "大招": "skill", "skill": "skill",
       "开s1": "skill", "开s2": "skill", "开s3": "skill", "s1": "skill", "s2": "skill", "s3": "skill",
       "撤退": "retreat", "撤": "retreat", "退": "retreat", "撤离": "retreat", "下场": "retreat", "retreat": "retreat",
       "withdraw": "retreat",
       "暂停": "pause", "暫停": "pause", "pause": "pause",            # 暂停：到点停在这一帧，等玩家自己在游戏里继续
       "拿取": "take", "抓取": "take", "take": "take", "grab": "take"}   # 拿取：拿起卡 / 点住单位，子弹时间到下一步
OP_CN = {"deploy": "部署", "skill": "技能", "retreat": "撤退", "pause": "暂停", "take": "拿取"}
DIRS = {"上": "up", "u": "up", "up": "up", "↑": "up", "下": "down", "d": "down", "down": "down", "↓": "down",
        "左": "left", "l": "left", "left": "left", "←": "left", "右": "right", "r": "right", "right": "right", "→": "right"}
DIR_CN = {"up": "上", "down": "下", "left": "左", "right": "右"}
ENGINE_DIRS = {0: "up", 1: "right", 2: "down", 3: "left"}


class AxisError(ValueError):
    pass


@dataclass
class Step:
    frame: int
    op: str                       # deploy / skill / retreat / pause / take
    col: int | None               # 暂停没有格子：col、row 是 None；拿取只在“拿格子上的单位”时有格子
    row: int | None
    card: str | None = None       # 部署时的卡（id 或名字，读入后统一成 id）
    direction: str | None = None
    line: int = 0
    note: str = ""
    slot: int | None = None       # 轴里写的卡位：卡栏右数第几张，从 0 数（文件里写“卡位N”，N = slot + 1）；没写是 None
    cell: str = ""                # 格子在轴里的原文（报轴时照着写，比如 D5）；从引擎 JSON 转来的是空
    when: str = ""                # 时间在轴里的原文（比如 9秒20帧、同帧、+15）；从引擎 JSON 转来的、表格里没填时间的是空
    who: str = ""                 # 对象（干员 / 卡）在轴里的原文（比如 可露、可露希尔）；没写、从引擎 JSON 转来的是空

    def text(self, names=None):
        if self.op == "pause":
            return "暂停"
        if self.op == "take":
            return f"拿取 {self.take_object(names)}"
        nm = names.display(self.card) if (names and self.card) else (self.card or "")
        d = DIR_CN.get(self.direction, "")
        op = OP_CN[self.op]
        tail = "" if self.slot is None else f" 卡位{self.slot + 1}"
        return f"{op} {nm} ({self.col},{self.row}) {d}".replace("  ", " ").strip() + tail

    def log_line(self, names=None):
        """执行时给人看的一行：`[行号] 时间原文 - 动作 对象 格子 - 朝向`。

        时间、对象、格子照轴里的原文写（方便对回轴文件）；轴里没写对象就不写，没写朝向就不写“- 朝向”。
        没有原文（引擎 JSON、表格没填时间）：时间写成秒表写法、格子写成 (列,行)、对象写卡的名字。
        """
        head = f"[{self.line}] {self.when or fmt_time(self.frame)} -"
        if self.op == "pause":
            return f"{head} 暂停"
        if self.op == "take":
            return f"{head} 拿取 {self.take_object(names, raw=True)}"
        op = OP_CN[self.op]
        nm = self.who or ((names.display(self.card) if names else self.card) if (self.card and not self.cell) else "")
        where = self.cell or f"({self.col},{self.row})"
        if self.direction:
            where += f" - {DIR_CN[self.direction]}"
        return " ".join(x for x in (head, op, nm, where) if x)

    def take_kind(self):
        """拿取的对象是哪一种：tile（格子上已经部署的单位）、slot（卡栏右数第几张）、card（卡栏里叫这个名字的卡）。"""
        return "tile" if self.col is not None else ("slot" if self.slot is not None else "card")

    def take_object(self, names=None, raw=False):
        """拿取的对象怎么写：raw=True 照轴里的原文（日志行），否则写成程序认的（格子 (列,行)、卡名）。"""
        k = self.take_kind()
        if k == "tile":
            return (self.cell if raw and self.cell else f"({self.col},{self.row})")
        if k == "slot":
            return f"卡位{self.slot + 1}"
        return (self.who if raw and self.who else ((names.display(self.card) if names else self.card) or ""))


@dataclass
class Axis:
    steps: list
    level_id: str = "level_crisis_v2_05-01"
    bar: list = field(default_factory=list)        # 开局卡栏（卡 id），从左到右
    tokens: dict = field(default_factory=dict)     # 卡 id → {"owner": id, "stock": n}
    support: str | None = None                     # 助战干员（卡 id）：开局排在自己的干员和召唤物后面、关卡卡前面；没借或没写是 None
    offset: int = 0
    source: str = ""
    sha256: str = ""                               # 读入时轴文件的 SHA-256（load 填；不是从文件读的为空）
    grid: list = field(default_factory=list)       # 格子写法的改动（GRID_MODS），读入时已经换算成“列,行 从 0、行从下数”
    tmode: list = field(default_factory=list)      # 时间写法（TIME_MODS）
    raw_times: list = field(default_factory=list)  # 读入时的时间原文（查 Excel 改格式）
    grid_lock: list | None = None                 # 不为 None 时忽略文件里的“格子写法:”（grid-guess 试各种写法用）
    kind: str = ""                                 # 引擎 JSON：plan（计划表）/ trace（执行报告）
    diagnostics: list = field(default_factory=list)  # 读引擎 JSON 时给人看的说明（没转进轴的操作等）

    def set_level(self, level_id):
        """关卡写在步骤后面、或 convert --level 换了关卡：按新图高度换算已经从上数过的行。"""
        if self.steps and "从上数" in self.grid:
            delta = _stage_height(level_id) - _stage_height(self.level_id)
            for step in self.steps:
                if step.row is not None:
                    step.row += delta
        self.level_id = level_id

    def groups(self):
        """同一帧的步骤合成一组（一次暂停里按文件顺序做完）。"""
        out = []
        for s in self.steps:
            if out and out[-1][0] == s.frame:
                out[-1][1].append(s)
            else:
                out.append((s.frame, [s]))
        return out


def fmt_time(frame):
    return frames_to_game_sec_frame(frame)


TIME_MODS = {
    "纯30帧": "秒:帧 按每秒 30 帧直接算（原版费用尺时间轴的 MM:SS:FF）；默认按游戏秒表，第 10 秒有 31 帧",
    "帧从1": "秒内的帧从 1 数（费用尺“1 到 n”显示方式）；默认从 0 数",
}
MAX_FRAME = 27000                   # 15 分钟；更大的多半是 Excel 把“14:18”改成了“14:18:00”


def sec_frame(sec, fr, tmode=()):
    """秒 + 秒内帧 → 绝对帧。tmode 见 TIME_MODS。秒内帧超范围报错。"""
    if "帧从1" in tmode:
        fr -= 1
    n = 31 if (sec == 10 and "纯30帧" not in tmode) else 30
    if not 0 <= fr < n:
        lo, hi = (1, n) if "帧从1" in tmode else (0, n - 1)
        raise AxisError(f"第 {sec} 秒的帧要在 {lo}–{hi} 之间，这里是 {fr + (1 if '帧从1' in tmode else 0)}")
    if "纯30帧" in tmode:
        return sec * 30 + fr
    return game_sec_frame_to_frames(sec, fr)


def parse_time(tok, prev, tmode=()):
    f = _parse_time(tok, prev, tmode)
    if f > MAX_FRAME:
        raise AxisError(f"时间 {tok!r} = 第 {f} 帧，超过 15 分钟：多半是 Excel 把“14:18”改成了“14:18:00”（时:分:秒）。"
                        "把时间写成 14秒18帧 这种写法，或者把单元格设成文本")
    return f


def _parse_time(tok, prev, tmode=()):
    t = tok.strip().lower()
    if t in ("同帧", "="):
        if prev is None:
            raise AxisError("第一步不能写“同帧”")
        return prev
    m = re.fullmatch(r"\+(\d+)(帧|f)?", t)
    if m:
        if prev is None:
            raise AxisError("第一步不能写相对时间")
        return prev + int(m.group(1))
    m = re.fullmatch(r"\+(\d+)(秒|s)", t)
    if m:
        if prev is None:
            raise AxisError("第一步不能写相对时间")
        return prev + 30 * int(m.group(1))
    m = re.fullmatch(r"f?(\d+)(帧|f)?", t)
    if m:
        return int(m.group(1))
    m = re.fullmatch(r"(\d+)(?:秒|s|:)(\d+)(?:帧|f)?", t)
    if m:
        return sec_frame(int(m.group(1)), int(m.group(2)), tmode)
    m = re.fullmatch(r"(\d+):(\d+):(\d+)", t) or re.fullmatch(r"(\d+)(?:分|m)(\d+)(?:秒|s)(\d+)(?:帧|f)?", t)
    if m:
        mm, ss, ff = (int(g) for g in m.groups())
        if ss >= 60:
            raise AxisError(f"时间 {tok!r} 的秒数 {ss} 超过 59")
        return sec_frame(mm * 60 + ss, ff, tmode)
    raise AxisError(f"看不懂的时间 {tok!r}")


HEADER_KEYS = ("关卡", "卡栏", "召唤", "助战", "偏移", "别名", "格子写法", "时间写法")
TODO_MARK = "【待改】"
# 格子写法（“格子写法:”一行，可以写几个，空格隔开）。默认：数字对是“列,行”、从 0 数；字母数字是“字母 = 行、数字 = 列（从 1 数）”；
# 行都从下往上数（最下面那行是 0 / A）。
GRID_MODS = {
    "行列": "数字对是“行,列”（默认“列,行”）",
    "从1": "数字对从 1 数（默认从 0）",
    "从上数": "行从上往下数（默认从下往上）；字母写法里 A 变成最上面一行",
    "字母是列": "字母写法里字母是列、数字是行（默认字母是行、数字是列）",
}


def _stage_height(level_id):
    from arkautoplay import stages
    try:
        return int(stages.load(level_id)["height"])
    except ValueError:
        return 8


def parse_tile(tok, mods=(), height=8):
    """格子 → (列, 行)，列从左往右、行从下往上，都从 0 数。mods 见 GRID_MODS；不是格子写法给 None。"""
    t = str(tok).strip().strip("()（）[]【】")
    m = re.fullmatch(r"(-?\d+)\s*[,，、/ ]\s*(-?\d+)", t)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        col, row = (b, a) if "行列" in mods else (a, b)
        if "从1" in mods:
            col, row = col - 1, row - 1
    else:
        m = re.fullmatch(r"([A-Za-z])\s*(\d+)", t)
        if not m:
            return None
        letter, num = ord(m.group(1).upper()) - ord("A"), int(m.group(2)) - 1
        col, row = (letter, num) if "字母是列" in mods else (num, letter)
    if "从上数" in mods:
        row = height - 1 - row
    return col, row


SLOT_MAX = 30                       # 卡位写到多大算写错（卡栏上不会有这么多张）
_SLOT_RE = re.compile(r"(?:卡位|slot)\s*[:：=]?\s*(?:右数?第?)?\s*(\d+)\s*张?", re.I)
_SLOT_CELL_RE = re.compile(r"(?:(?:卡位|slot)\s*[:：=]?\s*)?(?:右数?第?)?\s*(\d+)\s*张?", re.I)


def _slot_value(n):
    n = int(n)
    if not 1 <= n <= SLOT_MAX:
        raise AxisError(f"卡位是卡栏从右数第几张，最右边那张是 1，要在 1–{SLOT_MAX} 之间，这里是 {n}")
    return n - 1


def take_slot(line):
    """从文本格式的一行里取出“卡位N”。返回 (去掉卡位后的行, 右数第几张（从 0 数）或 None)。"""
    found = list(_SLOT_RE.finditer(line))
    if not found:
        if re.search(r"卡位", line):
            raise AxisError("卡位写法看不懂：写成 卡位3（这一步暂停时这张卡在卡栏里从右数第 3 张，最右边那张是 1）")
        return line, None
    if len(found) > 1:
        raise AxisError(f"卡位写了两次（{'、'.join(m.group(0).strip() for m in found)}）")
    m = found[0]
    return line[:m.start()] + " " + line[m.end():], _slot_value(m.group(1))


def parse_slot_cell(cell):
    """表格“卡位”列的一格：3、卡位3、右数第3张 都行；空着给 None。"""
    t = str(cell).strip()
    if not t:
        return None
    m = _SLOT_CELL_RE.fullmatch(t)
    if not m:
        raise AxisError(f"卡位看不懂：{cell!r}（写卡栏从右数第几张的数字，最右边那张是 1）")
    return _slot_value(m.group(1))


def _header(line, ax, names):
    key, _, val = re.split(r"([:：])", line, maxsplit=1)
    key = key.strip()
    val = val.split("#")[0].strip()
    if key in ("格子写法", "时间写法") and ax.steps:
        raise AxisError(f"“{key}:”要写在所有步骤前面（它前面的步骤已经按默认写法读了）")
    if key == "关卡":
        from arkautoplay import stages
        try:
            ax.set_level(stages.resolve(val))
        except ValueError as e:
            raise AxisError(str(e)) from None
    elif key == "卡栏":
        ax.bar = [names.resolve(v) for v in re.split(r"[\s,，、]+", val) if v]
    elif key == "召唤":
        for item in val.split():
            m = re.fullmatch(r"(.+?)=(.+?)(?::(\d+))?", item)
            if not m:
                raise AxisError(f"召唤要写成 名字=主人:库存，这里是 {item!r}")
            owner = m.group(2).strip()
            owner = "" if owner in ("关卡", "无", "-") else names.resolve(owner)
            ax.tokens[names.resolve(m.group(1))] = {"owner": owner, "stock": int(m.group(3) or 1)}
    elif key == "助战":
        ax.support = None if val in ("", "无", "-", "没有") else names.resolve(val)
    elif key == "偏移":
        try:
            ax.offset = int(val)
        except ValueError:
            raise AxisError(f"偏移要写整数帧，这里是 {val!r}") from None
    elif key == "时间写法":
        mods = [v for v in re.split(r"[\s,，、]+", val) if v and v not in ("默认", "游戏秒表")]
        bad = [v for v in mods if v not in TIME_MODS]
        if bad:
            raise AxisError(f"不认识的时间写法 {bad}（能写：{'、'.join(TIME_MODS)}，或者 默认）")
        ax.tmode = mods
    elif key == "别名":
        for item in val.split():
            a, eq, b = item.partition("=")
            if not (a and eq and b):
                raise AxisError(f"别名要写成 外号=正式名字，这里是 {item!r}")
            names.add_alias(a, b)
    elif key == "格子写法":
        mods = [v for v in val.replace("，", " ").replace(",", " ").split() if v not in ("默认", "引擎", "攻略组")]
        bad = [v for v in mods if v not in GRID_MODS]
        if bad:
            raise AxisError(f"不认识的格子写法 {bad}（能写：{'、'.join(GRID_MODS)}，或者 默认）")
        if ax.grid_lock is None:
            ax.grid = mods
    else:
        raise AxisError(f"不认识的设置 {key!r}")


_ALIAS_LINE = re.compile(r"^别名\s*[:：]")


def _decoded(path, data, encoding):
    """data（load 读好的整份字节）给了就用它，没给自己读文件。"""
    return data.decode(encoding) if data is not None else Path(path).read_text(encoding=encoding)


def load_text(path, names=None, grid=None, data=None):
    names = names or NM.Names.default()
    ax = Axis(steps=[], source=str(path), grid=list(grid or []), grid_lock=grid)
    prev = None
    lines = _decoded(path, data, "utf-8-sig").splitlines()
    for i, raw in enumerate(lines, 1):                        # 别名先读一遍：写在“卡栏:”后面也要管用（《轴格式说明》的表
        if _ALIAS_LINE.match(raw.strip()):                    # 就是这个顺序，以前照着写外号不生效；第二次全量审计 C07）
            try:
                _header(raw.strip(), ax, names)
            except AxisError as e:
                raise AxisError(f"{path} 第 {i} 行：{e}\n  {raw}") from None
    for i, raw in enumerate(lines, 1):
        line = raw.split("#")[0].strip() if not raw.strip().startswith(HEADER_KEYS) else raw.strip()
        if not line or _ALIAS_LINE.match(line):
            continue
        try:
            if re.match(r"^(" + "|".join(HEADER_KEYS) + r")\s*[:：]", line):
                _header(line, ax, names)
                continue
            note = raw.split("#", 1)[1].strip() if "#" in raw else ""
            line, card_slot = take_slot(line)
            toks = line.split()
            if len(toks) >= 2 and OPS.get(toks[1].lower()) == "pause":   # 暂停：只写时间（用户 2026-12-16）
                if len(toks) > 2:
                    raise AxisError(f"暂停只写时间，后面多出来 {' '.join(toks[2:])!r}")
                if card_slot is not None:
                    raise AxisError("只有部署、拿取能写卡位")
                frame = parse_time(toks[0], prev, ax.tmode)
                ax.raw_times.append(toks[0])
                if prev is not None and frame < prev:
                    raise AxisError(f"时间倒退了（{fmt_time(frame)} 在 {fmt_time(prev)} 之后）")
                ax.steps.append(Step(frame, "pause", None, None, line=i, note=note, when=toks[0]))
                prev = frame
                continue
            if len(toks) >= 2 and OPS.get(toks[1].lower()) == "take":    # 拿取：格子、卡位N、名字三选一（用户 2026-12-16）
                frame = parse_time(toks[0], prev, ax.tmode)
                ax.raw_times.append(toks[0])
                rest = toks[2:]
                if len(rest) > 1:
                    raise AxisError(f"拿取只写一个对象（格子、卡位N、干员 / 召唤物名三选一），这里写了 {' '.join(rest)!r}")
                tile = cell = card = None
                who = ""
                if rest and parse_tile(rest[0]) is not None:
                    tile, cell = parse_tile(rest[0], ax.grid, _stage_height(ax.level_id)), rest[0]
                elif rest:
                    card, who = names.resolve(rest[0]), rest[0]
                given = [x for x, on in (("格子", tile), ("卡位", card_slot is not None), ("名字", card)) if on]
                if len(given) != 1:
                    raise AxisError("拿取要写一个对象：格子（拿格子上的单位）、卡位N 或干员 / 召唤物名（拿卡栏里的卡）"
                                    + (f"，这里写了 {'和'.join(given)}" if given else "，这里一个都没写"))
                if prev is not None and frame < prev:
                    raise AxisError(f"时间倒退了（{fmt_time(frame)} 在 {fmt_time(prev)} 之后）")
                ax.steps.append(Step(frame, "take", tile[0] if tile else None, tile[1] if tile else None, card, None, i, note,
                                     card_slot, cell or "", toks[0], who))
                prev = frame
                continue
            if len(toks) < 3:
                raise AxisError("一步至少要写 时间 动作 格子（暂停只写 时间 暂停）")
            frame = parse_time(toks[0], prev, ax.tmode)
            ax.raw_times.append(toks[0])
            op = OPS.get(toks[1].lower())
            if op is None:
                raise AxisError(f"不认识的动作 {toks[1]!r}（部署/技能/撤退/暂停/拿取）")
            rest = toks[2:]
            card = None
            who = ""
            tile = None
            direction = None
            if op == "deploy":                                # 部署：动作后面第一个词就是卡（M3、A1 这类简称也不会被当成格子；审计 F11）
                card, who = names.resolve(rest[0]), rest[0]
                rest = rest[1:]
            for tk in rest:
                if tile is None and parse_tile(tk) is not None:
                    tile, cell = parse_tile(tk, ax.grid, _stage_height(ax.level_id)), tk
                elif tk.lower() in DIRS and tile is not None:
                    direction = DIRS[tk.lower()]
                elif card is None and tile is None:
                    card, who = names.resolve(tk), tk
                else:
                    raise AxisError(f"多出来的 {tk!r}")
            if tile is None:
                raise AxisError("没写格子")
            if op == "deploy" and not card:
                raise AxisError("部署要写放谁")
            if card_slot is not None and op != "deploy":
                raise AxisError("只有部署、拿取能写卡位（技能、撤退是点格子上的单位，不拖卡）")
            if prev is not None and frame < prev:
                raise AxisError(f"时间倒退了（{fmt_time(frame)} 在 {fmt_time(prev)} 之后）")
            ax.steps.append(Step(frame, op, tile[0], tile[1], card, direction, i, note, card_slot, cell, toks[0], who))
            prev = frame
        except AxisError as e:
            raise AxisError(f"{path} 第 {i} 行：{e}\n  {raw}") from None
    _check_excel_times(ax, path)
    return ax


def _check_excel_times(ax, path):
    """所有“分:秒:帧”的帧都是 00（3 个以上）：多半是 Excel 把“秒:帧”改成了“时:分:秒”。"""
    three = [t for t in ax.raw_times if re.fullmatch(r"\d+:\d+:\d+", t.strip())]
    if len(three) >= 3 and all(t.strip().endswith(":00") for t in three):
        raise AxisError(f"{path}：{len(three)} 个“分:秒:帧”写法的时间，帧全是 00（如 {three[0]}）——多半是 Excel 把“14:18”"
                        "（14 秒 18 帧）自动改成了“14:18:00”。把时间列设成文本重新填，或者写成 14秒18帧")


def _engine_dir(d, where, notes):
    """引擎的朝向编号 → up/right/down/left；认不出的写进 notes（这一步标【待改】）。"""
    if d is None:
        return None
    if isinstance(d, int) and d in ENGINE_DIRS:
        return ENGINE_DIRS[d]
    notes.append(f"原表朝向值 {d!r} 认不出（只认 0 上 1 右 2 下 3 左）")
    return None


def _engine_step(o, frame, i, path, notes, extra_note=""):
    op = OPS.get(str(o.get("op", "")).lower())
    if op is None or op in ("pause", "take"):                    # “暂停”是手写轴的动作；引擎表里的 pause 是什么没核对过，照旧不转
        return None
    for k in ("col", "row"):
        if not isinstance(o.get(k), int):
            raise AxisError(f"{path} 第 {i} 个操作：缺 {k}")
    dnotes = []
    d = _engine_dir(o.get("direction"), i, dnotes)
    note = " ".join(x for x in (str(o.get("id") or ""), extra_note) if x)
    if dnotes:
        note += f" {TODO_MARK}" + "；".join(dnotes) + f"；改好后删掉“{TODO_MARK}”"
    return Step(int(frame), op, int(o["col"]), int(o["row"]), o.get("card"), d, i, note.strip())


COND_KEYS = ("retry", "when", "after", "delay", "after_prev")


def _plain_same_frame(before, o):
    """after_prev 的上一步是客户端里有的操作、和这一步同一帧、本身不带任何条件或顺延记录：上一步不会挪，这一步也不会。"""
    if not isinstance(before, dict) or OPS.get(str(before.get("op", "")).lower()) is None:
        return False
    if not isinstance(o.get("frame"), int) or before.get("frame") != o.get("frame"):
        return False
    if any(before.get(k) for k in COND_KEYS):
        return False
    for x in (before, o):
        af = x.get("actual_frame")
        if isinstance(af, int) and af != x.get("frame"):
            return False
    return True


def load_engine_json(path, names=None, data=None):
    """本项目 C++ 引擎的 JSON，两种：
    - 计划表（操作列表或 {"ops": [...]}）：按计划帧转。带 when / after / delay / retry /
      after_prev 的步，引擎里会等或顺延，实际执行帧可能晚于计划帧，标“【待改】”；同行带了 actual_frame 且和计划帧不同的也标。
      例外：只带 after_prev、紧跟的上一步同一帧且自己不带条件（_plain_same_frame），不标。
      引擎运行时若开了默认重试（retry_ops），没写 retry 的步也可能顺延——计划表里看不出来，转换时提示。
    - 执行报告（{"settled": [...], "pending": [...], 可能带 "attempt_log": [...]}）：按引擎实际执行的帧和先后转。
      有 attempt_log 就按它的顺序取成功的尝试；没有就取 settled 里 ok 为 true 的行，帧用 actual_frame。
      actual_frame 在最后失败的行上也有值，所以只认 ok。失败的、没执行的（pending）、客户端里没有对应操作的，
      不转进轴，列进 ax.diagnostics。
    卡栏要另外给（转换器会写一个按出场顺序的草稿）。"""
    try:
        raw = json.loads(_decoded(path, data, "utf-8"))
    except ValueError as e:
        raise AxisError(f"{path}：不是完整的 JSON（{e}）") from None
    if isinstance(raw, dict) and ("settled" in raw or "pending" in raw):
        return _load_engine_report(raw, path)
    if isinstance(raw, dict) and isinstance(raw.get("ops"), list):
        ops = raw["ops"]
    elif isinstance(raw, list):
        ops = raw
    else:
        raise AxisError(f"{path}：认不出的 JSON。要么是操作列表 / {{\"ops\": [...]}}（计划表），"
                        "要么是引擎的执行报告（有 settled / pending）")
    ax = Axis(steps=[], source=str(path), kind="plan")
    ax.diagnostics.append("这是计划表：每步按计划帧转。引擎跑的时候如果开了默认重试，没写 retry 的步也可能顺延；"
                          "要可靠的执行帧，用引擎的执行报告（带 settled / attempt_log 的 JSON）转")
    prev = None                                                # 上一个原表操作（after_prev 指它）
    for i, o in enumerate(ops, 1):
        before, prev = prev, o
        if OPS.get(str(o.get("op", "")).lower()) is None:
            ax.diagnostics.append(f"第 {i} 个操作 {o.get('op')!r}：客户端里没有对应的操作，没转")
            continue
        cond = [k for k in COND_KEYS if o.get(k)]
        if cond == ["after_prev"] and _plain_same_frame(before, o):
            cond = []          # 紧跟同一帧、本身不带条件的上一步：同一次暂停里按顺序做，帧就是写的帧
        extra = ""
        if cond:
            extra = (f"{TODO_MARK}原表有 {'/'.join(cond)}：引擎里条件不满足、上一步没结算会往后等或顺延，实际执行的帧可能晚于这里写的帧；"
                     f"改成引擎实际执行的帧后删掉“{TODO_MARK}”")
        af = o.get("actual_frame")
        if isinstance(af, int) and af != o.get("frame"):
            extra += (f" {TODO_MARK}" if TODO_MARK not in extra else "") + f"同行记的 actual_frame 是 {af}（这里按计划帧 {o.get('frame')} 转了）"
        if not isinstance(o.get("frame"), int):
            raise AxisError(f"{path} 第 {i} 个操作：缺 frame")
        ax.steps.append(_engine_step(o, o["frame"], i, path, ax.diagnostics, extra))
    ax.steps.sort(key=lambda s: s.frame)                       # 稳定排序，同帧保持原顺序
    return ax


def _load_engine_report(raw, path):
    ax = Axis(steps=[], source=str(path), kind="trace")
    rows = [r for r in (raw.get("settled") or []) if isinstance(r, dict)]
    pending = [r for r in (raw.get("pending") or []) if isinstance(r, dict)]
    log = raw.get("attempt_log")

    def rid(r):
        return r.get("id") if r.get("id") is not None else (r.get("op") or {}).get("id")

    by_id = {rid(r): r.get("op") or {} for r in rows + pending if rid(r) is not None}
    if isinstance(log, list) and log:
        for i, at in enumerate(log, 1):
            if not at.get("ok"):
                continue
            o = dict(by_id.get(at.get("id"), {}))
            o.update({k: at[k] for k in ("op", "col", "row", "card", "direction") if k in at})
            o["id"] = at.get("id")
            if OPS.get(str(o.get("op", "")).lower()) is None:
                ax.diagnostics.append(f"第 {i} 次尝试 {o.get('op')!r}（第 {at.get('frame')} 帧）：客户端里没有对应的操作，没转")
                continue
            fr = at.get("frame")
            if not isinstance(fr, int) or isinstance(fr, bool):
                raise AxisError(f"{path}：attempt_log 第 {i} 次成功的尝试没有整数帧（frame = {fr!r}）")
            ax.steps.append(_engine_step(o, fr, i, path, ax.diagnostics))
        how = "attempt_log 里成功的尝试，按发生先后"
    else:
        for i, r in enumerate(rows, 1):
            if r.get("ok") is not True:
                continue
            o = r.get("op") or {}
            if OPS.get(str(o.get("op", "")).lower()) is None:
                ax.diagnostics.append(f"settled 第 {i} 行 {o.get('op')!r}：客户端里没有对应的操作，没转")
                continue
            if not isinstance(r.get("actual_frame"), int):
                ax.diagnostics.append(f"settled 第 {i} 行（{rid(r)}）：ok 但没有 actual_frame，没转")
                continue
            ax.steps.append(_engine_step(o, r["actual_frame"], i, path, ax.diagnostics))
        how = "settled 里 ok 的行，按 actual_frame 和结算先后（没有 attempt_log）"
    ax.steps.sort(key=lambda s: s.frame)
    ax.diagnostics.insert(0, f"这是引擎的执行报告：按实际执行的帧转（{how}）")
    for r in rows:
        if r.get("ok") is False:
            o = r.get("op") or {}
            ax.diagnostics.append(f"引擎里最后没做成、没转进轴：{rid(r) or ''} {o.get('op')} {o.get('card') or ''} "
                                  f"({o.get('col')},{o.get('row')})，计划第 {r.get('requested_frame')} 帧，最后尝试第 "
                                  f"{r.get('last_attempt_frame')} 帧，{r.get('description') or r.get('first_failure') or ''}".strip())
    for r in pending:
        o = r.get("op") or {}
        ax.diagnostics.append(f"引擎里到最后还没执行、没转进轴：{rid(r) or ''} {o.get('op')} {o.get('card') or ''} "
                              f"({o.get('col')},{o.get('row')})，计划第 {r.get('requested_frame') or o.get('frame')} 帧")
    return ax


COL_ALIASES = {
    "time": ("时间", "时刻", "帧", "帧号", "帧数", "时间点", "时点", "time", "frame"),
    "min": ("分", "分钟", "min"), "sec": ("秒", "sec", "s"), "fr": ("帧内", "秒内帧", "ff"),
    "op": ("动作", "操作", "类型", "指令", "op", "action"),
    "card": ("对象", "干员", "卡", "单位", "角色", "干员名", "card", "name", "operator", "unit"),
    "tile": ("格子", "格", "地块", "位置", "坐标", "格号", "落点", "tile", "location", "pos", "position"),
    "col": ("列", "x", "col"), "row": ("行", "y", "row"),
    "dir": ("朝向", "方向", "direction", "dir"),
    "slot": ("卡位", "卡栏位置", "卡位右数", "slot", "card_slot"),
    "note": ("备注", "说明", "注释", "note", "comment"),
}


def _col_kind(h):
    h = re.sub(r"[（(].*?[)）]", "", h).strip().lower()           # “时间(帧)” → “时间”
    for k, al in COL_ALIASES.items():
        if h in al:
            return k
    return None


def load_table(path, names=None, grid=None, data=None):
    """Excel 另存的 CSV（UTF-8 或 GBK）/ TSV。第一行含“动作”一类列名的行是表头；表头之前第一格是
    关卡/卡栏/召唤/偏移 的行当设置。时间可以是一列（写法同文本格式），也可以拆成 分/秒/帧 三列；格子可以是一列，也可以拆成 列/行。"""
    import csv
    import io

    raw = data if data is not None else Path(path).read_bytes()
    for enc in ("utf-8-sig", "gbk"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise AxisError(f"{path}：既不是 UTF-8 也不是 GBK 编码")
    delim = "\t" if Path(path).suffix.lower() == ".tsv" or text.count("\t") > text.count(",") else ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    names = names or NM.Names.default()
    ax = Axis(steps=[], source=str(path), grid=list(grid or []), grid_lock=grid)
    cols = None
    prev = None

    def setting(i, cells):
        try:
            _header(f"{cells[0].strip().rstrip(':：')}: {' '.join(c.strip() for c in cells[1:] if c.strip())}", ax, names)
        except AxisError as e:
            raise AxisError(f"{path} 第 {i} 行：{e}") from None
    for i, r in enumerate(rows, 1):                           # 别名先读一遍（同 load_text）
        if r and r[0].strip().rstrip(":：") == "别名":
            setting(i, r)
    for i, r in enumerate(rows, 1):
        cells = [c.strip() for c in r]
        if not any(cells):
            continue
        first = cells[0].rstrip(":：")
        if cols is None:
            if first == "别名":
                continue
            if first in HEADER_KEYS:
                val = " ".join(c for c in cells[1:] if c)
                try:
                    _header(f"{first}: {val}", ax, names)
                except AxisError as e:
                    raise AxisError(f"{path} 第 {i} 行：{e}") from None
                continue
            kinds = [_col_kind(c) for c in cells]
            if "op" in kinds:
                if "sec" in kinds:                               # 分 / 秒 / 帧 三列：这时“帧”是秒内帧
                    kinds = ["fr" if (k == "time" and re.sub(r"[（(].*?[)）]", "", c).strip().lower() in ("帧", "帧数", "frame"))
                             else k for k, c in zip(kinds, cells)]
                dup = sorted({k for k in kinds if k and kinds.count(k) > 1})
                if dup:
                    names_dup = "；".join("、".join(c for c, k in zip(cells, kinds) if k == d) for d in dup)
                    raise AxisError(f"{path} 第 {i} 行：这几列是同一种意思，不知道用哪列：{names_dup}。删掉或改名一列")
                if "time" in kinds and "sec" in kinds:
                    raise AxisError(f"{path} 第 {i} 行：既有“时间”列又有“秒”列，只留一种")
                cols = {k: j for j, k in enumerate(kinds) if k}
            continue
        if cells[0].startswith("#"):
            continue
        g = lambda k: cells[cols[k]] if k in cols and cols[k] < len(cells) else ""  # noqa: E731
        try:
            when = ""
            if g("time"):
                frame = parse_time(g("time"), prev, ax.tmode)
                ax.raw_times.append(g("time"))
                when = g("time")
            elif g("sec") or g("min") or g("fr"):                 # 分、秒、帧内只写了一部分：没写的当 0（审计 F11）
                when = "".join(f"{g(k)}{u}" for k, u in (("min", "分"), ("sec", "秒"), ("fr", "帧")) if g(k))
                mm, ss = int(g("min") or 0), int(g("sec") or 0)
                if mm < 0 or ss < 0 or (g("min") and ss >= 60):   # 和一列写法查的一样（只有秒一列时可以超过 59）
                    raise AxisError(f"分 {mm}、秒 {ss} 不对（不能是负数；写了分，秒就不能超过 59）")
                frame = sec_frame(mm * 60 + ss, int(g("fr") or 0), ax.tmode)
                if frame > MAX_FRAME:
                    raise AxisError(f"第 {frame} 帧，超过 15 分钟：分、秒、帧三列看看有没有填串")
            elif prev is not None:
                frame = prev
            else:
                raise AxisError("第一步没写时间")
            op = OPS.get(g("op").lower())
            if op is None:
                raise AxisError(f"不认识的动作 {g('op')!r}（部署/技能/撤退/暂停/拿取）")
            if op == "pause":                                     # 暂停：只看时间（和备注），别的列要空着
                extra = [g(k) for k in ("card", "tile", "col", "row", "dir", "slot") if g(k)]
                if extra:
                    raise AxisError(f"暂停只填时间，这一行还填了 {'、'.join(extra)}")
                if prev is not None and frame < prev:
                    raise AxisError(f"时间倒退了（{fmt_time(frame)} 在 {fmt_time(prev)} 之后）")
                ax.steps.append(Step(frame, "pause", None, None, line=i, note=g("note"), when=when))
                prev = frame
                continue
            hgt = _stage_height(ax.level_id)
            if op == "take":                                      # 拿取：格子、卡位、干员三列只能填一列，不填朝向
                if g("dir"):
                    raise AxisError("拿取不写朝向")
                has_tile = bool(g("tile") or g("col") or g("row"))
                slot = parse_slot_cell(g("slot"))
                given = [x for x, on in (("格子", has_tile), ("卡位", slot is not None), ("干员", g("card"))) if on]
                if len(given) != 1:
                    raise AxisError("拿取要填一个对象：格子（拿格子上的单位）、卡位或干员 / 召唤物名（拿卡栏里的卡）"
                                    + (f"，这一行填了 {'和'.join(given)}" if given else "，这一行一个都没填"))
                tile = None
                if g("tile"):
                    tile = parse_tile(g("tile"), ax.grid, hgt)
                elif has_tile:
                    tile = parse_tile(f"{g('col')},{g('row')}", [m for m in ax.grid if m != "行列"], hgt)
                if has_tile and tile is None:
                    raise AxisError(f"格子写法看不懂：{g('tile') or (g('col'), g('row'))!r}")
                if prev is not None and frame < prev:
                    raise AxisError(f"时间倒退了（{fmt_time(frame)} 在 {fmt_time(prev)} 之后）")
                card = names.resolve(g("card")) if g("card") else None
                ax.steps.append(Step(frame, "take", tile[0] if tile else None, tile[1] if tile else None, card, None, i,
                                     g("note"), slot, g("tile"), when, g("card")))
                prev = frame
                continue
            if g("tile"):
                tile = parse_tile(g("tile"), ax.grid, hgt)
            elif g("col") and g("row"):
                tile = parse_tile(f"{g('col')},{g('row')}", [m for m in ax.grid if m != "行列"], hgt)
            else:
                tile = None
            if tile is None:
                raise AxisError(f"格子写法看不懂：{g('tile') or (g('col'), g('row'))!r}")
            card = names.resolve(g("card")) if g("card") else None
            if op == "deploy" and not card:
                raise AxisError("部署要写放谁")
            d = g("dir").lower()
            direction = DIRS.get(d) if d else None
            if d and direction is None:
                raise AxisError(f"朝向写法看不懂：{g('dir')!r}")
            card_slot = parse_slot_cell(g("slot"))
            if card_slot is not None and op != "deploy":
                raise AxisError("只有部署、拿取能写卡位（技能、撤退是点格子上的单位，不拖卡）")
            if prev is not None and frame < prev:
                raise AxisError(f"时间倒退了（{fmt_time(frame)} 在 {fmt_time(prev)} 之后）")
            ax.steps.append(Step(frame, op, tile[0], tile[1], card, direction, i, g("note"), card_slot, g("tile"), when, g("card")))
            prev = frame
        except (AxisError, ValueError) as e:
            raise AxisError(f"{path} 第 {i} 行：{e}\n  {', '.join(cells)}") from None
    if cols is None:
        raise AxisError(f"{path}：没找到表头（要有一列叫“动作”）")
    _check_excel_times(ax, path)
    return ax


def load(path, names=None, grid=None):
    p = Path(path)
    suf = p.suffix.lower()
    try:
        data = p.read_bytes()                             # 文件只读这一次：解析的和算哈希的是同一份字节。以前解析完又读一遍
    except OSError:                                       # 算哈希，中间文件被另存的话哈希说的就不是解析的那份（Dot 2026-12-11）
        data = None                                       # 读不了：交给下面各自的读法，报它原来的错
    if suf == ".json":
        ax = load_engine_json(p, names, data=data)
    elif suf in (".csv", ".tsv"):
        ax = load_table(p, names, grid, data=data)
    else:
        ax = load_text(p, names, grid, data=data)
    if data is not None:                                  # 读入时文件的哈希：写进运行明细，事后能看出包里的轴是不是当时那份
        import hashlib
        ax.sha256 = hashlib.sha256(data).hexdigest()
    return ax


def dump_text(ax, names=None, header_note=""):
    """写成手写格式（转换器用）。时间写绝对帧，后面注释秒表写法。"""
    names = names or NM.Names.default()
    lines = []
    if header_note:
        lines += [f"# {ln}" for ln in header_note.splitlines()]
    lines.append(f"关卡: {ax.level_id}")
    if ax.bar:
        lines.append("卡栏: " + " ".join(names.display(c) for c in ax.bar))
    if ax.tokens:
        lines.append("召唤: " + " ".join(f"{names.display(t)}={names.display(v['owner']) if v.get('owner') else '关卡'}:{v['stock']}"
                                         for t, v in ax.tokens.items()))
    if ax.support:
        lines.append(f"助战: {names.display(ax.support)}")
    lines.append(f"偏移: {ax.offset}")
    lines.append("")
    has_slot = any(s.slot is not None for s in ax.steps)
    lines.append("# 时间(帧)  动作  对象  格子(列,行)  朝向" + ("  卡位(右数第几张)" if has_slot else "") + "   # 秒表写法 / 原 id")
    prev = None
    for s in ax.steps:
        t = "同帧" if s.frame == prev else str(s.frame)
        op = OP_CN[s.op]
        card = names.display(s.card) if s.card else ""
        d = DIR_CN.get(s.direction, "")
        cols = [t.ljust(8), op, card.ljust(6) if card else "", "" if s.col is None else f"{s.col},{s.row}", d,
                "" if s.slot is None else f"卡位{s.slot + 1}"]
        body = "  ".join(c for c in cols if c != "")
        lines.append(f"{body:<40} # {fmt_time(s.frame)}" + (f" {s.note}" if s.note else ""))
        prev = s.frame
    return "\n".join(lines) + "\n"
