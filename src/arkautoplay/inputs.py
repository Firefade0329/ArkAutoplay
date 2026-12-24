"""输入层（可替换）：PcInput 给官方 PC 客户端发 Windows 键鼠；NullInput 只记录（只演示 / 离线演练）；AdbInput 给模拟器留的接口。

所有坐标都是“游戏画面内”的像素（客户区左上角为原点）。PcInput 每次发新输入（按下、触摸、移动、带坐标的松开）前
确认：游戏窗口在前台、没按急停键、鼠标没甩到屏幕左上角；任何一条不满足就不发，只原地松开已经按着的鼠标键和键盘键，
然后抛 Abort。成对动作（取消暂停 → 再暂停）的后一半也一样查。
force=True 只给执行器的“补暂停”用（Executor._pause_if_running：游戏窗口还在前台、刚读到新鲜的战斗读数、明确在跑
时补按一次暂停键）：越过急停和甩角，前台照查。
检查前台和真正发出输入之间仍有竞态（SendInput 把输入放进系统输入流，发给当时的前台窗口），只能保证检查本身。
"""
from __future__ import annotations

import subprocess
import sys
import threading
import time

from arkautoplay.logtext import Detail


class Abort(RuntimeError):
    """停下。code 说明为什么停，给程序看（面板据此决定还要不要自动接下一局，只认 executor.GO_ON 里的几种）：
    user 人叫停的（急停、甩角、读不到鼠标）；focus 游戏不在前台；input 系统拒绝输入；battle_over 这一局没了（帧倒退、不在战斗）；
    late 超帧；missed 开始晚了、过了第 1 组；key_restart 按了 Delete；life_restart 掉耐久（这两种面板接着点“重新开始”）；空的是别的原因。"""

    def __init__(self, msg="", code=""):
        super().__init__(msg)
        self.code = code


NOT_FRONT = "游戏窗口不在前台"
PAUSE_KEYS = ("space", "esc")          # 游戏里切换暂停的键：暂停键（默认空格）和 ESC


class InputBackend:
    name = "base"

    def key(self, name, hold_ms=30, force=False):
        raise NotImplementedError

    def key_down(self, name, tap=False, force=False):
        """按下不松。tap 只给模拟时钟用（表示这是步进 / 选中时那种快速的按法）。"""
        raise NotImplementedError

    def key_up(self, name):
        raise NotImplementedError

    def touch_tap(self, x, y, toggles_pause=False, force=False):
        """触摸点一下（游戏画面内坐标）。toggles_pause 只给模拟时钟用：这一下点在暂停键上。"""
        raise NotImplementedError

    def down(self, x, y, force=False):
        raise NotImplementedError

    def move(self, x, y):
        raise NotImplementedError

    def up(self, x, y):
        raise NotImplementedError

    def click(self, x, y, hold_ms=40):
        self.move(x, y)
        time.sleep(0.02)
        self.down(x, y)
        time.sleep(hold_ms / 1000.0)
        self.up(x, y)

    def drag(self, a, b, ms=300, steps=20):
        self.move(*a)
        time.sleep(0.02)
        self.down(*a)
        self.drag_to(a, b, ms, steps)
        self.up(*b)

    def drag_to(self, a, b, ms=300, steps=20):
        for i in range(1, steps + 1):
            t = i / steps
            self.move(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            time.sleep(ms / 1000.0 / steps)

    def jump(self, points, gap_ms=16):
        """按住时光标直接跳过这几个点（绝对坐标，一下一个点），每两下之间隔 gap_ms（至少一个渲染帧）。快速拖卡用。"""
        for i, p in enumerate(points):
            if i:
                time.sleep(gap_ms / 1000.0)
            self.move(*p)


class NullInput(InputBackend):
    """不发任何输入，只记下来。传 fake_clock 时，按空格会切换模拟时钟的暂停（离线演练暂停步进的逻辑）。"""
    name = "null"

    def __init__(self, fake_clock=None, log=None, drop_keys=False, pause_keys=PAUSE_KEYS):
        self.fake = fake_clock
        self.log_fn = log
        self.records = []
        self.drop_keys = drop_keys                        # 测试用：模拟按键被游戏丢掉（比如游戏以管理员运行）
        self.pause_keys = tuple(pause_keys)
        self.held = set()

    def _rec(self, *a):
        self.records.append(a)
        if self.log_fn:
            self.log_fn(Detail("  [只演示] " + " ".join(str(x) for x in a)))

    def _toggle(self, name, tap):
        if name in self.pause_keys and self.fake is not None and not self.drop_keys:
            self.fake.toggle_pause(tap=tap)

    def key(self, name, hold_ms=30, force=False):
        if name in self.pause_keys:                       # 暂停 / 步进的键太多，只记不打印
            self.records.append(("key", name))
        else:
            self._rec("key", name)
        self._toggle(name, hold_ms < 30)                    # 比平常那一下（30 毫秒）短的都算步进的快按

    def key_down(self, name, tap=False, force=False):
        if name in self.held:                             # 没松开又按：游戏不会再认一次（自动重复不算）
            return
        self.held.add(name)
        self.records.append(("key_down", name))
        self._toggle(name, tap)

    def key_up(self, name):
        self.held.discard(name)
        self.records.append(("key_up", name))

    def touch_tap(self, x, y, toggles_pause=False, force=False):
        self.records.append(("touch", round(x), round(y)))
        if toggles_pause and self.fake is not None and not self.drop_keys:
            self.fake.toggle_pause(tap=True)

    def down(self, x, y, force=False):
        self._rec("down", round(x), round(y))

    def move(self, x, y):
        pass

    def up(self, x, y):
        self._rec("up", round(x), round(y))

    def drag_to(self, a, b, ms=300, steps=20):
        self._rec("drag", (round(a[0]), round(a[1])), "->", (round(b[0]), round(b[1])))

    def jump(self, points, gap_ms=16):
        self._rec("jump", *[(round(p[0]), round(p[1])) for p in points])


class PcInput(InputBackend):
    """SendInput。构造时 armed 必须为 True。stop_event：急停（winapi.StopWatcher 置位，等待期间执行器也在查）。"""
    name = "pc"

    def __init__(self, hwnd, armed=False, stop_event=None):
        if sys.platform != "win32":
            raise Abort("PC 输入只能在 Windows 上用")
        if not armed:
            raise Abort("没有确认实战（--live），不发输入")
        from arkautoplay import winapi
        self.w = winapi
        self.hwnd = hwnd
        self.stop_event = stop_event or threading.Event()
        self.is_down = False
        self.held = set()

    def blocked(self, force=False):
        """现在能不能发新输入：能给 None，不能给原因。force 只给“补暂停”用：越过急停和甩角，前台照查
        （失焦以后一律不发新的按下和触摸：新的前台窗口会收到它们）。"""
        if self.w.foreground() != self.hwnd:
            return NOT_FRONT
        if force:
            return None
        if self.stop_event.is_set():
            return "急停"
        corner = self.w.cursor_in_corner()
        if corner is None:
            return "读不到鼠标位置（可能切到了安全桌面或锁屏）"
        if corner:
            return "鼠标甩到了屏幕左上角"
        return None

    def _guard(self, force=False):
        reason = self.blocked(force)
        if reason:
            self._release()
            raise Abort(reason, "focus" if reason == NOT_FRONT else "user")

    @staticmethod
    def _try(fn, tries=3):
        """松开用：系统拒绝（OSError）就隔 10 毫秒再试，一共 tries 次。成了给 True。"""
        for i in range(tries):
            try:
                fn()
                return True
            except OSError:
                if i + 1 < tries:
                    time.sleep(0.01)
        return False

    def _release(self):
        """清理：只松开已经按着的鼠标键和键盘键，不移动光标，不发新的按下。
        拖卡时鼠标停在有效格上原地松开，游戏可能当成放下了（没实测）；调用方要在日志里写明。
        返回没松开成的（系统每次都拒绝）：空列表 = 都松开了。没松开成的照旧记着（is_down / held），下次清理再试——
        以前不管成没成都当成松开了，之后就没人再去松（Dot 2026-12-09 第 1 条）。不往外抛错。"""
        failed = []
        if self.is_down:                                  # 每一个松开都单独容错：一个失败不耽误松开别的（审计 F07）
            if self._try(self.w.mouse_up_here):
                self.is_down = False
            else:
                failed.append("鼠标左键")
        for k in sorted(self.held):                       # 按着没松的键也松开
            if self._try(lambda k=k: self.w.key_up(k)):
                self.held.discard(k)
            else:
                failed.append(k)
        return failed

    def stuck(self):
        """记着还按着、没确认松开的（鼠标左键、键名）。"""
        return (["鼠标左键"] if self.is_down else []) + sorted(self.held)

    def key(self, name, hold_ms=30, force=False):
        """按一下（按下、等、松开）。暂停、继续、技能、撤退都走这里。松开被系统拒绝时这个键还记在 held 里，
        清理时再试、试不成写进明细——以前这条路不记，键按着没人知道（第二次全量审计 C02）。"""
        self._guard(force)
        self.held.add(name)
        self.w.key(name, hold_ms)                         # 里面按下、等、松开；任何一下被拒绝都抛 OSError，不走到下一行
        self.held.discard(name)

    def key_down(self, name, tap=False, force=False):
        self._guard(force)
        self.held.add(name)
        self.w.key_down(name)

    def key_up(self, name):
        if name not in self.held:                         # 没按下过就不发松开（免得往前台窗口发多余的键）
            return
        self.w.key_up(name)                               # 松开不查保护：任何时候都要能松开
        self.held.discard(name)                           # 发成了才算松开；系统报错时还记着，清理时再试

    def touch_tap(self, x, y, toggles_pause=False, force=False):
        self._guard(force)
        self.w.touch_tap_client(self.hwnd, x, y)

    def prepare_touch(self):
        """开跑前先初始化触摸注入（不注入任何触摸），失败抛 OSError。"""
        self.w.touch_init()

    def move(self, x, y):
        self._guard()
        self.w.mouse(self.hwnd, x, y, "move")

    def down(self, x, y, force=False):
        self._guard(force)
        self.is_down = True
        self.w.mouse(self.hwnd, x, y, "down")

    def up(self, x, y):
        """正常松开：带坐标（拖卡放到目标格用）。这时已经不能发新输入（急停、甩角、失焦）就改成原地松开、
        不移动光标，然后抛 Abort。"""
        reason = self.blocked()
        if reason:
            self._release()
            raise Abort(reason, "focus" if reason == NOT_FRONT else "user")
        self.w.mouse(self.hwnd, x, y, "up")
        self.is_down = False


class AdbInput(InputBackend):
    """模拟器接口（没在真机上试过）：adb shell input tap/swipe。模拟器里没有空格/E/Q 快捷键，
    key() 只支持暂停（点暂停键位置），技能/撤退要改成点按钮——这部分还没做，调用会报错。"""
    name = "adb"

    def __init__(self, serial, hud, adb="adb"):
        self.serial, self.hud, self.adb = serial, hud, adb
        self._down_at = None

    def _sh(self, *args):
        subprocess.run([self.adb, "-s", self.serial, "shell", "input", *map(str, args)], check=True, timeout=5)

    def key(self, name, hold_ms=30, force=False):
        if name == "space":
            x, y = self.hud.pause_button
            self._sh("tap", int(x), int(y))
            return
        raise NotImplementedError(f"模拟器上还不支持按键 {name}（技能/撤退要点按钮，待做）")

    def down(self, x, y, force=False):
        self._down_at = (x, y)

    def move(self, x, y):
        pass

    def up(self, x, y):
        if self._down_at is not None:
            a = self._down_at
            if abs(a[0] - x) + abs(a[1] - y) < 3:
                self._sh("tap", int(x), int(y))
            else:
                self._sh("swipe", int(a[0]), int(a[1]), int(x), int(y), 300)
        self._down_at = None

    def drag(self, a, b, ms=300, steps=20):
        self._sh("swipe", int(a[0]), int(a[1]), int(b[0]), int(b[1]), int(ms))

    def touch_tap(self, x, y, toggles_pause=False, force=False):
        self._sh("tap", int(x), int(y))                  # 模拟器上 adb 的 tap 本来就是触摸（三下之间有 adb 延迟，没试过）
