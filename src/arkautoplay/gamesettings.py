"""读游戏自己存的设置（Windows 注册表里的 Unity PlayerPrefs），不读游戏内存：

- 按键：值名以 KEYBOARD_SETTING_V 开头（取版本号最大的），内容是 UTF-8 的 JSON。按玩法分节嵌套，
  形如 {"normalBattle":{"pauseBattle":{"keyId":"keySpace"}, ...}, "arkvent":{...}}，每个功能一个 {"keyId": ...}；
- 帧率：值名以 common_setting_ 开头，JSON 里 fpsStrategy 0/1/2 = 30/60/120 帧，enableVSync 开着时按显示器刷新率；
- 界面缩放：同一段 JSON 里的 uiScaler，0 = 90%，1 = 100%（同一台电脑上存的是 0，录像里量出来是 90%；1 = 100% 照研究项目
  核过的界面数据，没在缩放 100% 的电脑上对过注册表）。

位置、值名前缀、字段名、keyId 的写法参考了“明日方舟帧操小助手”（CloudTracey/arknights-frame-assistant，GPL-3.0）
的说明和代码，这里是自己写的实现，没有复制它的代码。值名后缀（_h 后面的数字）会随游戏版本变，所以按前缀找。
各区服注册表位置不同（SERVERS）。几个区服都有设置、键位又不一样时分不清在玩哪个，要人指定（server 参数）。

区服只记一份，记在费用尺那里（ark_costruler.server，用户 2026-12-18）：面板的“区服”和费用尺悬浮窗、费用尺命令行改的是同一份，
ArkAutoplay 不另外存，命令行 --server 只覆盖本次运行。没选过就按注册表自动挑（chosen_server 给 "auto"）。
"""
from __future__ import annotations

import json
import re

SERVERS = (("cn", "国服 / B 服", r"Software\HyperGryph\Arknights"), ("tc", "繁中服", r"Software\Gryphline\Arknights_TC"),
           ("jp", "日服", r"Software\Yostar\Arknights_JP"), ("kr", "韩服", r"Software\Yostar\Arknights_KR"),
           ("en", "国际服", r"Software\Yostar\Arknights_EN"))
SERVER_IDS = tuple(s[0] for s in SERVERS)
DEFAULT_KEYS = {"pauseBattle": "space", "releaseSkill": "e", "retreatChar": "q", "changeSpeed": "f"}
DEFAULT_OTHER = {"battleLeftPopup": "v", "homeKey": "tab"}     # 急停键要避开。命令行重开仅在设置确认后才按 V
USED = (("pause_key", "pauseBattle"), ("skill_key", "releaseSkill"), ("retreat_key", "retreatChar"))
FUNC_CN = {"pauseBattle": "暂停", "releaseSkill": "技能", "retreatChar": "撤退", "changeSpeed": "倍速"}

_SPECIAL = {"space": "space", "keyspace": "space", "keyesc": "esc", "escape": "esc", "keytab": "tab", "tab": "tab",
            "keyenter": "enter", "keyreturn": "enter", "enter": "enter", "return": "enter", "keybackspace": "backspace",
            "backspace": "backspace", "keydelete": "delete", "delete": "delete", "keyinsert": "insert", "keyhome": "home",
            "keyend": "end", "keypageup": "pgup", "keypagedown": "pgdn", "keypause": "pause", "keyup": "up", "keydown": "down",
            "keyleft": "left", "keyright": "right", "up": "up", "down": "down", "left": "left", "right": "right",
            "keylshift": "lshift", "keyrshift": "rshift", "keylctrl": "lctrl", "keyrctrl": "rctrl", "keylalt": "lalt", "keyralt": "ralt",
            "keyshift": "shift", "keycontrol": "ctrl", "keyalt": "alt", "keycapslock": "capslock", "keyscrolllock": "scrolllock",
            "keyprint": "printscreen", "keypadperiod": "numdot", "keypaddivide": "numdiv", "keypadmultiply": "nummul",
            "keypadminus": "numsub", "keypadplus": "numadd", "keypadenter": "numenter",
            "minus": "minus", "equals": "equals", "period": "period", "comma": "comma", "slash": "slash",
            "backslash": "backslash", "semicolon": "semicolon", "quote": "quote", "leftbracket": "lbracket",
            "rightbracket": "rbracket", "backquote": "backquote"}
# 符号键 char*：游戏按字符记，同一个物理键的两种字符都对到这个键（数字行上的符号对到数字键）
_CHAR = {"minus": "minus", "underscore": "minus", "plus": "equals", "equals": "equals", "period": "period", "greater": "period",
         "comma": "comma", "less": "comma", "slash": "slash", "question": "slash", "backslash": "backslash", "pipe": "backslash",
         "semicolon": "semicolon", "colon": "semicolon", "quote": "quote", "doublequote": "quote",
         "leftbracket": "lbracket", "leftcurlybracket": "lbracket", "lleftcurlybracket": "lbracket",
         "rightbracket": "rbracket", "rightcurlybracket": "rbracket", "lrightcurlybracket": "rbracket",
         "backquote": "backquote", "tilde": "backquote", "exclaim": "1", "at": "2", "hash": "3", "dollar": "4",
         "percent": "5", "caret": "6", "ampersand": "7", "asterisk": "8", "leftparen": "9", "rightparen": "0"}


def key_name(key_id):
    """游戏的 keyId → 本产品的键名（winapi.VK 里的名字）；鼠标键和认不出的给 None。"""
    k = (key_id or "").strip()
    low = k.lower()
    if low in _SPECIAL:
        return _SPECIAL[low]
    if low.startswith("char") and low[4:] in _CHAR:
        return _CHAR[low[4:]]
    m = re.fullmatch(r"alpha([a-z])", low) or re.fullmatch(r"([a-z])", low)
    if m:
        return m.group(1)
    m = re.fullmatch(r"(?:alpha|num)([0-9])", low)
    if m:
        return m.group(1)
    m = re.fullmatch(r"(?:keyalpha|keypad)([0-9])", low)
    if m:
        return "num" + m.group(1)
    m = re.fullmatch(r"(?:key)?f([0-9]{1,2})", low)
    if m and 1 <= int(m.group(1)) <= 12:
        return "f" + m.group(1)
    return None


def _walk(node, out, path=()):
    if isinstance(node, dict):
        for k, v in node.items():
            if isinstance(v, dict) and isinstance(v.get("keyId"), str):
                out.append((path, k, v["keyId"]))
            else:
                _walk(v, out, path + (str(k),))
    elif isinstance(node, list):
        for v in node:
            _walk(v, out, path)


def key_entries(text):
    """按键设置 JSON → [(所在的节, 功能, keyId 原文)]，按出现先后。JSON 坏了才退回正则（只认 {"keyId": ...} 打头的写法）。"""
    out = []
    try:
        _walk(json.loads(text or ""), out)
        return out
    except ValueError:
        pass
    return [((), func, kid) for func, kid in re.findall(r'"(\w+)"\s*:\s*\{\s*"keyId"\s*:\s*"([^"]*)"', text or "")]


def parse_key_ids(text):
    """按键设置 JSON → {功能: 游戏的 keyId 原文}。按 JSON 完整解析（不管字段顺序、嵌套几层）。
    同一个功能名在几节里都有时，先认 normalBattle（普通战斗）那一节，再按出现先后（第四轮审计 F13）。"""
    ents = key_entries(text)
    out = {}
    for path, func, kid in ents:
        if "normalBattle" in path:
            out.setdefault(func, kid)
    for path, func, kid in ents:
        out.setdefault(func, kid)
    return out


def all_key_names(text):
    """游戏里所有绑了、认得出的键：{名字: 键名}。同名功能在别的节绑了不同的键时也记下（名字写成“节.功能”），
    急停键要全部避开。"""
    out = {}
    for path, func, kid in key_entries(text):
        name = key_name(kid) if kid else None
        if not name:
            continue
        label = func if func not in out else ".".join(path + (func,))
        if out.get(func) != name:
            out.setdefault(label, name)
    return out


def parse_keys(text):
    """按键设置 JSON → {功能: 键名}；游戏里清空了的功能给 ""，认不出的 keyId 给 None。"""
    return {f: ("" if kid == "" else key_name(kid)) for f, kid in parse_key_ids(text).items()}


def parse_fps(text):
    """帧率设置 JSON → (fpsStrategy 对应的帧数或 None, 垂直同步开没开)。"""
    m = re.search(r'"fpsStrategy"\s*:\s*(-?\d+)', text or "")
    v = re.search(r'"enableVSync"\s*:\s*(-?\d+)', text or "")
    fps = {0: 30, 1: 60, 2: 120}.get(int(m.group(1))) if m else None
    return fps, bool(v and int(v.group(1)) == 1)


def parse_ui(text):
    """同一段 JSON → 界面缩放（0.9～1.0）；没有这一项或者不是数给 None。"""
    m = re.search(r'"uiScaler"\s*:\s*(-?\d+(?:\.\d+)?)', text or "")
    return round(0.9 + 0.1 * min(max(float(m.group(1)), 0.0), 1.0), 3) if m else None


def _decode(raw):
    if isinstance(raw, bytes):
        return raw.rstrip(b"\x00").decode("utf-8", "replace")
    return str(raw)


def _version(name, prefix):
    m = re.match(re.escape(prefix) + r"(\d+)", name)
    return int(m.group(1)) if m else -1


def _read_prefix(winreg, path, prefix):
    """值名以 prefix 开头的值；有几个（比如 V1、V2 同时在）就取 prefix 后面版本号最大的。返回 (内容或 None, 注册表项在不在)。"""
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
    except OSError:
        return None, False
    best = None
    try:
        i = 0
        while True:
            try:
                name, data, _ = winreg.EnumValue(k, i)
            except OSError:
                break
            if name.startswith(prefix):
                v = _version(name, prefix)
                if best is None or v > best[0]:
                    best = (v, _decode(data))
            i += 1
    finally:
        winreg.CloseKey(k)
    return (best[1] if best else None), True


def _blank(sid=None, label=None):
    return {"id": sid, "server": label, "keys": dict(DEFAULT_KEYS), "source": {f: "默认" for f in DEFAULT_KEYS},
            "keys_from_game": False, "all_keys": {}, "fps": None, "vsync": None, "ui": None, "notes": [], "ambiguous": None}


def _server_info(winreg, sid, label, path, hwnd):
    """一个区服的设置；注册表里没有这个区服给 None。"""
    text, exists = _read_prefix(winreg, path, "KEYBOARD_SETTING_V")
    if not exists:
        return None
    out = _blank(sid, label)
    if text:
        ids = parse_key_ids(text)
        keys = {f: ("" if kid == "" else key_name(kid)) for f, kid in ids.items()}
        out["all_keys"] = all_key_names(text)                       # 游戏里所有绑了的键（别的玩法的也算），急停键要避开
        for func, default in DEFAULT_KEYS.items():
            if func not in keys:
                out["notes"].append(f"游戏的按键设置里没有“{FUNC_CN[func]}”这一项，按默认 {default} 算")
            elif keys[func] == "":
                out["keys"][func] = ""
                out["source"][func] = "游戏里没绑"
            elif keys[func] is None:
                out["keys"][func] = None
                out["source"][func] = f"游戏里绑了程序认不出的键 {ids[func]}"
            else:
                out["keys"][func] = keys[func]
                out["source"][func] = "游戏"
        out["keys_from_game"] = any(v != "默认" for v in out["source"].values())
    else:
        out["notes"].append("注册表里没找到按键设置，用默认键位（空格 / E / Q）；请确认游戏里按键是默认的")
    ctext, _ = _read_prefix(winreg, path, "common_setting_")
    if ctext:
        fps, vsync = parse_fps(ctext)
        out["ui"] = parse_ui(ctext)
        out["vsync"] = vsync
        if vsync:
            from arkautoplay.winapi import monitor_refresh_rate
            out["fps"] = monitor_refresh_rate(hwnd)
        else:
            out["fps"] = fps
    return out


def used_keys(info):
    return tuple(info["keys"].get(f) for _, f in USED)


def read(hwnd=None, server="auto"):
    """返回 dict：id、server（区服名）、keys（功能 → 键名；游戏里没绑给 ""，认不出给 None）、source（每个键从哪来）、
    keys_from_game、all_keys（游戏里所有绑了的键）、fps、vsync、notes（给人看的说明）、
    ambiguous（几个区服都有设置且暂停 / 技能 / 撤退键不一样时，列出各区服的键；这时要人用 server 指定）。"""
    try:
        import winreg
    except ImportError:
        out = _blank()
        out["notes"].append("不是 Windows，读不了游戏设置，用默认键位")
        return out
    found = [i for i in (_server_info(winreg, sid, label, path, hwnd) for sid, label, path in SERVERS) if i]
    if server and server != "auto":
        pick = next((i for i in found if i["id"] == server), None)
        if pick is None:
            label = next((lb for sid, lb, _ in SERVERS if sid == server), server)
            pick = _blank(server, label)
            pick["notes"].append(f"注册表里没有{label}的设置（这个区服没在这台电脑上运行过？），用默认键位")
        return pick
    if not found:
        out = _blank()
        out["notes"].append("注册表里没找到明日方舟的设置（游戏没在这台电脑上运行过？），用默认键位")
        return out
    pick = found[0]
    if len(found) > 1:
        names = "、".join(i["server"] for i in found)
        if len({used_keys(i) for i in found}) == 1:
            # 三个键一样，别的可能不一样（真机：实际在玩繁中服 144 帧，读成了国服 120 帧）：别的区服绑的键也算进来
            # （急停键要避开），帧率取最低的（间隔下限按它算，偏保守）。第二次全量审计 C11
            differs = False
            for i in found[1:]:
                for func, key in (i.get("all_keys") or {}).items():
                    if key and pick.setdefault("all_keys", {}).get(func) != key:
                        pick["all_keys"][f"{func}（{i['server']}）"] = key
                        differs = True
            fps = [i["fps"] for i in found if i.get("fps")]
            if fps and len(set(fps)) > 1:
                pick["fps"], differs = min(fps), True
            pick["notes"].append(f"注册表里有几个区服的设置（{names}），暂停 / 技能 / 撤退键都一样，按{pick['server']}的读"
                                 + ("；别的键或帧率不一样，按最保守的算，要准就指定区服" if differs else ""))
        else:
            pick["ambiguous"] = [(i["id"], i["server"], used_keys(i)) for i in found]
    return pick


def _ruler_server():
    from arkautoplay.paths import setup_ruler_path
    setup_ruler_path()
    from ark_costruler import server
    return server


def shared_server():
    """只有还没有共享记录时才允许沿用旧面板选择。明确选过自动和读不到记录都不恢复旧值。"""
    try:
        ruler = _ruler_server()
        if not ruler.settings_path().exists():
            return None
        sid = ruler.load_server()
    except Exception:  # noqa: BLE001
        sid = None
    return sid if sid in SERVER_IDS else "auto"


def chosen_server(legacy=None):
    return shared_server() or (legacy if legacy in SERVER_IDS else "auto")


def choose_server(sid):
    """把区服记到费用尺那里（"auto" 或 None 是清掉，回到按注册表自动挑）。"""
    _ruler_server().save_server(None if sid in (None, "auto") else sid)


def window_server_warning(sid, hwnd):
    """游戏窗口肯定是别的区服时给一句提醒，不然 None（判断交给费用尺：认得出的窗口才说，现在只认得日服）。"""
    if not hwnd:
        return None
    try:
        from arkautoplay.winapi import window_title
        return _ruler_server().check_window_server(None if sid == "auto" else sid, window_title(hwnd))
    except Exception:  # noqa: BLE001
        return None


def describe(info):
    k, src = info["keys"], info.get("source", {})

    def one(func):
        v = k.get(func)
        txt = "未绑定" if v == "" else ("认不出" if v is None else v)
        return txt + ("（默认）" if src.get(func) == "默认" and info.get("id") else "")
    s = (f"游戏设置（{info['server'] or '没找到，用默认键位'}）：暂停 {one('pauseBattle')}，技能 {one('releaseSkill')}，"
         f"撤退 {one('retreatChar')}")
    if info["fps"]:
        s += f"；游戏帧率 {info['fps']}" + ("（垂直同步，按显示器刷新率）" if info["vsync"] else "")
    return s


if __name__ == "__main__":
    print(json.dumps(read(), ensure_ascii=False, indent=1))
