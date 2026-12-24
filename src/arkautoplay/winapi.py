"""Windows API（ctypes）：找游戏窗口、客户区位置、前台检查、SendInput 键鼠、触摸注入、急停看门（读键盘状态）。
只调系统 API，不碰游戏进程。"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class _NoticeData(ctypes.Structure):
    """NOTIFYICONDATAW，Windows 10/11。"""
    _fields_ = [
        ("size", wt.DWORD), ("hwnd", wt.HWND), ("id", wt.UINT), ("flags", wt.UINT),
        ("callback", wt.UINT), ("icon", wt.HICON), ("tip", wt.WCHAR * 128),
        ("state", wt.DWORD), ("mask", wt.DWORD), ("info", wt.WCHAR * 256),
        ("timeout", wt.UINT), ("title", wt.WCHAR * 64), ("kind", wt.DWORD),
        ("guid", wt.BYTE * 16), ("balloon", wt.HICON),
    ]


def notice(hwnd, text):
    """系统通知区临时图标，空文本删除。不开弹窗、不切前台、不改通知设置。"""
    send = ctypes.WinDLL("shell32").Shell_NotifyIconW
    send.argtypes, send.restype = [wt.DWORD, ctypes.POINTER(_NoticeData)], wt.BOOL
    data = _NoticeData(size=ctypes.sizeof(_NoticeData), hwnd=hwnd, id=1)
    if not text:
        return bool(send(2, ctypes.byref(data)))  # NIM_DELETE
    load = user32.LoadIconW
    load.argtypes, load.restype = [wt.HINSTANCE, ctypes.c_void_p], wt.HICON
    data.icon = load(None, 32512)  # IDI_APPLICATION，共享图标
    data.flags = 2 | 4             # NIF_ICON | NIF_TIP
    data.tip = "ArkAutoplay"
    send(0, ctypes.byref(data))   # NIM_ADD，短时间连着过点时图标可能已经在
    data.flags = 0x10 | 0x40      # NIF_INFO | NIF_REALTIME，避免事后补报
    data.title, data.info, data.kind = "ArkAutoplay · 检查点", text[:240], 1
    return bool(send(1, ctypes.byref(data)))  # NIM_MODIFY


try:
    ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
except (OSError, AttributeError):
    try:
        user32.SetProcessDPIAware()
    except (OSError, AttributeError):
        pass

VK = {"space": 0x20, "esc": 0x1B, "tab": 0x09, "enter": 0x0D, "backspace": 0x08, "pause": 0x13,
      "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
      "pgup": 0x21, "pgdn": 0x22, "lshift": 0xA0, "rshift": 0xA1, "lctrl": 0xA2, "rctrl": 0xA3, "lalt": 0xA4, "ralt": 0xA5}
VK.update({chr(c): c for c in range(ord("A"), ord("Z") + 1)})          # 字母键的 VK 就是大写字母的编码
VK.update({chr(c).lower(): c for c in range(ord("A"), ord("Z") + 1)})
VK.update({str(d): 0x30 + d for d in range(10)})
VK.update({f"f{n}": 0x6F + n for n in range(1, 13)})
VK.update({f"num{d}": 0x60 + d for d in range(10)})
VK.update({"shift": 0x10, "ctrl": 0x11, "alt": 0x12, "capslock": 0x14, "scrolllock": 0x91, "printscreen": 0x2C,
           "nummul": 0x6A, "numadd": 0x6B, "numsub": 0x6D, "numdot": 0x6E, "numdiv": 0x6F, "numenter": 0x0D,
           "semicolon": 0xBA, "equals": 0xBB, "comma": 0xBC, "minus": 0xBD, "period": 0xBE, "slash": 0xBF,
           "backquote": 0xC0, "lbracket": 0xDB, "backslash": 0xDC, "rbracket": 0xDD, "quote": 0xDE})
# 这些键在键盘上和小键盘的键共用 VK，要带“扩展键”标志才不会被认成小键盘键
EXTENDED = {"insert", "delete", "home", "end", "pgup", "pgdn", "left", "up", "right", "down", "rctrl", "ralt",
            "numdiv", "numenter"}
INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOVE, LDOWN, LUP, ABSOLUTE, VIRTUALDESK = 0x1, 0x2, 0x4, 0x8000, 0x4000
KEYUP, EXTENDEDKEY = 0x2, 0x1
SM_X, SM_Y, SM_W, SM_H = 76, 77, 78, 79
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
TITLES = ("明日方舟", "Arknights", "アークナイツ")   # 国服 / 繁中 / 国际服等；日服客户端标题是“アークナイツ”（用户 2026-12-17）


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _U)]


def find_game_window(titles=TITLES, unity=False):
    """找到的第一个游戏窗口（game_windows）；没有给 None。"""
    found = game_windows(titles, unity)
    return found[0] if found else None


def game_windows(titles=TITLES, unity=False):
    """标题含 TITLES 里任一个（明日方舟 / Arknights / アークナイツ）的可见窗口，Unity 窗口类的排前面。返回 [hwnd]。
    unity：只要 Unity 窗口（标题里带“明日方舟”的浏览器网页不算）。"""
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if any(t in buf.value for t in titles):
                cls = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, cls, 256)
                found.append((0 if "Unity" in cls.value else 1, hwnd))
        return True

    user32.EnumWindows(cb, 0)
    return [h for other, h in sorted(found) if not (unity and other)]


def client_rect(hwnd):
    r = wt.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(r)):
        raise OSError("读不到游戏窗口大小（窗口可能已经关了）")
    pt = wt.POINT(0, 0)
    if not user32.ClientToScreen(hwnd, ctypes.byref(pt)):
        raise OSError("读不到游戏窗口位置（窗口可能已经关了）")
    return pt.x, pt.y, r.right - r.left, r.bottom - r.top


def foreground():
    return user32.GetForegroundWindow()


def cursor_in_corner(px=5):
    """鼠标在主显示器左上角 px 像素内（主屏左上角永远是 (0,0)；多屏时虚拟桌面原点不一定在哪块屏上）。
    读不到鼠标位置（系统拒绝，比如切到了安全桌面）给 None，调用方照样当成不能发输入，但原因写清楚（审计 F09）。"""
    pt = wt.POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        return None
    return 0 <= pt.x <= px and 0 <= pt.y <= px


def key_pressed(name):
    """读键盘状态：这个键现在是不是按着（GetAsyncKeyState；程序自己 SendInput 发的键也算）。认不出的键给 False。
    注意别和下面发送按键的 key_down 重名（856e33f 曾经重名，后定义的发送函数把它覆盖了，急停键读成了发 F12）。"""
    vk = VK.get(name)
    return vk is not None and bool(user32.GetAsyncKeyState(vk) & 0x8000)


def console_window():
    """命令行窗口的句柄（老式控制台；Windows Terminal 里拿到的是隐藏的伪窗口，对不上前台）。没有给 None。"""
    try:
        return ctypes.windll.kernel32.GetConsoleWindow() or None
    except (OSError, AttributeError):
        return None


def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    if user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)) != len(inputs):
        raise OSError(f"SendInput 失败（错误码 {ctypes.get_last_error()}）")


def mouse(hwnd, x, y, what):
    left, top, _, _ = client_rect(hwnd)
    vx, vy = user32.GetSystemMetrics(SM_X), user32.GetSystemMetrics(SM_Y)
    vw, vh = user32.GetSystemMetrics(SM_W), user32.GetSystemMetrics(SM_H)
    dx = int(round((left + x - vx) * 65535 / max(vw - 1, 1)))
    dy = int(round((top + y - vy) * 65535 / max(vh - 1, 1)))
    flag = {"move": 0, "down": LDOWN, "up": LUP}[what]
    i = INPUT(INPUT_MOUSE)
    i.u.mi = MOUSEINPUT(dx, dy, 0, flag | ABSOLUTE | VIRTUALDESK | MOVE, 0, None)
    _send(i)


def mouse_up_here():
    i = INPUT(INPUT_MOUSE)
    i.u.mi = MOUSEINPUT(0, 0, 0, LUP, 0, None)
    _send(i)


# —— 触摸注入（InitializeTouchInjection / InjectTouchInput，Windows 8 起有）——
# 结构体按微软文档的 POINTER_INFO / POINTER_TOUCH_INFO 写；64 位下 sizeof = 144，和帧操小助手（GPL-3.0，只参考做法）
# 里用到的偏移一致：pointerFlags @12、ptPixelLocation @32、touchMask @100、rcContact @104、orientation @136、pressure @140。
PT_TOUCH = 2
PF_INRANGE, PF_INCONTACT, PF_DOWN, PF_UPDATE, PF_UP = 0x2, 0x4, 0x10000, 0x20000, 0x40000
TOUCH_MASK_ALL = 0x7                                   # 接触面积 + 方向 + 压力
TOUCH_FEEDBACK_NONE = 3


class POINTER_INFO(ctypes.Structure):
    _fields_ = [("pointerType", ctypes.c_uint32), ("pointerId", ctypes.c_uint32), ("frameId", ctypes.c_uint32),
                ("pointerFlags", ctypes.c_uint32), ("sourceDevice", wt.HANDLE), ("hwndTarget", wt.HWND),
                ("ptPixelLocation", wt.POINT), ("ptHimetricLocation", wt.POINT), ("ptPixelLocationRaw", wt.POINT),
                ("ptHimetricLocationRaw", wt.POINT), ("dwTime", wt.DWORD), ("historyCount", ctypes.c_uint32),
                ("InputData", ctypes.c_int32), ("dwKeyStates", wt.DWORD), ("PerformanceCount", ctypes.c_uint64),
                ("ButtonChangeType", ctypes.c_int)]


class POINTER_TOUCH_INFO(ctypes.Structure):
    _fields_ = [("pointerInfo", POINTER_INFO), ("touchFlags", ctypes.c_uint32), ("touchMask", ctypes.c_uint32),
                ("rcContact", wt.RECT), ("rcContactRaw", wt.RECT), ("orientation", ctypes.c_uint32), ("pressure", ctypes.c_uint32)]


_touch_ready = False


def touch_init():
    """只初始化（不注入任何触摸）。成功给 True。"""
    global _touch_ready
    if not _touch_ready:
        if not user32.InitializeTouchInjection(1, TOUCH_FEEDBACK_NONE):
            raise OSError(f"InitializeTouchInjection 失败（错误码 {ctypes.get_last_error()}）：这台电脑可能不支持触摸注入")
        _touch_ready = True
    return True


ERROR_NOT_READY = 21
TOUCH_RETRY_MS = 30            # 一个触摸包被系统暂时拒绝（ERROR_NOT_READY）时，最多重试这么久
TOUCH_GAP_MS = 0.5             # 两个触摸包之间至少隔这么久（微软文档：间隔太短会被暂时拒绝）


def _touch(sx, sy, flags):
    ti = POINTER_TOUCH_INFO()
    ti.pointerInfo.pointerType = PT_TOUCH
    ti.pointerInfo.pointerId = 0
    ti.pointerInfo.pointerFlags = flags
    ti.pointerInfo.ptPixelLocation = wt.POINT(int(sx), int(sy))
    ti.touchMask = TOUCH_MASK_ALL
    ti.rcContact = wt.RECT(int(sx) - 2, int(sy) - 2, int(sx) + 2, int(sy) + 2)
    ti.orientation = 90
    ti.pressure = 32000
    if not user32.InjectTouchInput(1, ctypes.byref(ti)):
        code = ctypes.get_last_error()
        raise OSError(code, f"InjectTouchInput 失败（错误码 {code}）")


def _touch_retry(sx, sy, flags, budget_ms=TOUCH_RETRY_MS):
    """发一个触摸包；系统暂时拒绝（ERROR_NOT_READY）就隔 1 毫秒重发同一个包，最多 budget_ms 毫秒；别的错误直接抛出。"""
    end = time.perf_counter() + budget_ms / 1000.0
    while True:
        try:
            _touch(sx, sy, flags)
            return
        except OSError as e:
            if e.errno != ERROR_NOT_READY or time.perf_counter() >= end:
                raise
        precise_sleep(1)


def touch_tap(sx, sy):
    """在屏幕坐标 (sx, sy)（物理像素）点一下：按下 → 原地更新 → 抬起，包与包之间隔 TOUCH_GAP_MS。
    每个包被暂时拒绝时有限次重试；按下成功以后不管中间出什么错（包括 Ctrl+C），都优先把触点抬起来（抬起也重试）。
    按下没成功就不算有触点，不发抬起。"""
    touch_init()
    _touch_retry(sx, sy, PF_DOWN | PF_INRANGE | PF_INCONTACT)
    lifted = False
    try:
        precise_sleep(TOUCH_GAP_MS)
        _touch_retry(sx, sy, PF_UPDATE | PF_INRANGE | PF_INCONTACT)
        precise_sleep(TOUCH_GAP_MS)
        _touch_retry(sx, sy, PF_UP)
        lifted = True
    finally:
        if not lifted:
            try:
                _touch_retry(sx, sy, PF_UP, budget_ms=100)
            except OSError:
                pass


def touch_tap_client(hwnd, x, y):
    left, top, _, _ = client_rect(hwnd)
    touch_tap(left + x, top + y)


def _key_event(name, up):
    vk = VK[name]
    scan = user32.MapVirtualKeyW(vk, 0)
    i = INPUT(INPUT_KEYBOARD)
    i.u.ki = KEYBDINPUT(vk, scan, (KEYUP if up else 0) | (EXTENDEDKEY if name in EXTENDED else 0), 0, None)
    _send(i)


def key_down(name):
    """发送：按下一个键（不松开）。读键盘状态的是 key_pressed，别搞混。"""
    _key_event(name, False)


def key_up(name):
    _key_event(name, True)


def key(name, hold_ms=30):
    """按一下：按下 → 按住 hold_ms → 松开。中间出什么错（包括 Ctrl+C）都会松开。"""
    key_down(name)
    try:
        precise_sleep(hold_ms)
    finally:
        key_up(name)


def precise_sleep(ms):
    """准一点的等待：剩 3 毫秒以上时 sleep(1 毫秒)，最后忙等（步进的“跑多久”靠它）。"""
    end = time.perf_counter() + ms / 1000.0
    while True:
        left = end - time.perf_counter()
        if left <= 0:
            return
        if left > 0.003:
            time.sleep(0.001)


class DEVMODEW(ctypes.Structure):
    _fields_ = [("dmDeviceName", wt.WCHAR * 32), ("dmSpecVersion", wt.WORD), ("dmDriverVersion", wt.WORD), ("dmSize", wt.WORD),
                ("dmDriverExtra", wt.WORD), ("dmFields", wt.DWORD), ("dmPositionX", wt.LONG), ("dmPositionY", wt.LONG),
                ("dmDisplayOrientation", wt.DWORD), ("dmDisplayFixedOutput", wt.DWORD), ("dmColor", ctypes.c_short),
                ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short),
                ("dmCollate", ctypes.c_short), ("dmFormName", wt.WCHAR * 32), ("dmLogPixels", wt.WORD), ("dmBitsPerPel", wt.DWORD),
                ("dmPelsWidth", wt.DWORD), ("dmPelsHeight", wt.DWORD), ("dmDisplayFlags", wt.DWORD), ("dmDisplayFrequency", wt.DWORD),
                ("dmICMMethod", wt.DWORD), ("dmICMIntent", wt.DWORD), ("dmMediaType", wt.DWORD), ("dmDitherType", wt.DWORD),
                ("dmReserved1", wt.DWORD), ("dmReserved2", wt.DWORD), ("dmPanningWidth", wt.DWORD), ("dmPanningHeight", wt.DWORD)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD), ("szDevice", wt.WCHAR * 32)]


def monitor_refresh_rate(hwnd=None):
    """游戏窗口所在显示器的刷新率（Hz）；拿不到给 None。"""
    try:
        name = None
        if hwnd:
            mon = user32.MonitorFromWindow(hwnd, 2)                          # MONITOR_DEFAULTTONEAREST
            mi = MONITORINFOEXW()
            mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
            if user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
                name = mi.szDevice
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(DEVMODEW)
        if user32.EnumDisplaySettingsW(name, -1, ctypes.byref(dm)):          # ENUM_CURRENT_SETTINGS
            return int(dm.dmDisplayFrequency) or None
    except (OSError, AttributeError):
        pass
    return None


def bring_to_front(hwnd):
    """把游戏窗口切到前台（面板是前台程序时 Windows 才允许）。"""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)                                       # SW_RESTORE
    return bool(user32.SetForegroundWindow(hwnd))


GWL_EXSTYLE, WS_EX_LAYERED, WS_EX_TRANSPARENT, LWA_ALPHA = -20, 0x80000, 0x20, 0x2


def set_click_through(hwnd, on, alpha=0.8, alpha_off=1.0):
    """让面板鼠标穿透（实战时，免得拖卡划过面板时被面板截走；报轴小窗也用）。alpha_off：不穿透时的不透明度。
    设完读回来核对，返回设成了没有。"""
    get = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    put = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    get.restype = ctypes.c_ssize_t
    put.argtypes = (wt.HWND, ctypes.c_int, ctypes.c_ssize_t)
    st = get(hwnd, GWL_EXSTYLE)
    st = (st | WS_EX_LAYERED | WS_EX_TRANSPARENT) if on else ((st | WS_EX_LAYERED if alpha_off < 1 else st) & ~WS_EX_TRANSPARENT)
    put(hwnd, GWL_EXSTYLE, st)
    user32.SetLayeredWindowAttributes(hwnd, 0, int(255 * (alpha if on else alpha_off)), LWA_ALPHA)
    return bool(get(hwnd, GWL_EXSTYLE) & WS_EX_TRANSPARENT) == bool(on)


def window_title(hwnd):
    """窗口标题；窗口没了给空串。"""
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def window_pid(hwnd):
    """窗口属于哪个进程；窗口没了给 None。"""
    pid = wt.DWORD(0)
    return int(pid.value) if user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) and pid.value else None


class StopWatcher:
    """急停看门线程：每 15 毫秒看一次急停键有没有按下、鼠标是不是甩到了主屏左上角，任一条成立就置位 event。

    - key：急停键（VK 里的名字，默认 p，可改）。读的是键盘状态（GetAsyncKeyState），不用 RegisterHotKey（最早用 F12，
      Windows 默认把 F12 留给调试器，注册会失败，错误码 1409）。程序自己用 SendInput 发的键这里也读得到，
      所以急停键不能和程序要按的键、游戏绑的键相同（cli.stop_key_problem 查）。
    - armed：返回 False 时什么都不管（面板空闲时不响应，也不刷日志）。
    - focus：返回一组窗口句柄；急停键只在这些窗口在前台时算数（切到别的窗口打字不会误停）。鼠标甩到左上角不看前台。
    - hot：(键名, 管不管用, 按下时调用) 的列表：别的快捷键（面板实战里按 Delete 重开，用户 2026-12-23）。
      只认按下那一下（松开前不重复），同样只在 focus 的窗口在前台时算数；急停已经置位就不管。
    按键在真游戏前台时能不能读到没实测，docs/真机测试步骤.md 里有一步专门试。"""

    def __init__(self, event, key="p", log=None, armed=None, focus=None, hot=()):
        self.event = event
        self.key = key
        self.log = log
        self.armed = armed
        self.focus = focus
        self.hot = list(hot)
        self._held = set()
        self.reason = ""
        self._quit = threading.Event()
        self.thread = threading.Thread(target=self._run, name="stop-watcher", daemon=True)

    def check(self):
        """看一次，返回急停的原因；没事给空串。"""
        if self.armed is not None and not self.armed():
            return ""
        corner = cursor_in_corner()
        if corner is None:
            return "读不到鼠标位置（可能切到了安全桌面或锁屏）"
        if corner:
            return "鼠标甩到了屏幕左上角"
        if self.key and key_pressed(self.key):
            wins = self.focus() if self.focus is not None else None
            if not wins or foreground() in wins:
                return f"按了 {self.key.upper()}"
        return ""

    def _run(self):
        while not self._quit.is_set():
            try:
                why = self.check()
            except Exception as e:  # noqa: BLE001（看门线程不能悄悄死掉：出错就当急停）
                why = f"急停看门出错（{e}）"
            if why and not self.event.is_set():
                self.reason = why
                self.event.set()
                if self.log:
                    self.log(f"急停：{why}")
            self._check_hot()
            self._quit.wait(0.015)

    def _check_hot(self):
        for key, armed, fire in self.hot:
            try:
                down = key_pressed(key)
                if not down:
                    self._held.discard(key)
                    continue
                if key in self._held:
                    continue
                self._held.add(key)
                wins = self.focus() if self.focus is not None else None
                if not self.event.is_set() and armed() and (not wins or foreground() in wins):
                    fire()
            except Exception as e:  # noqa: BLE001（快捷键出错不能连累急停）
                if self.log:
                    self.log(f"{key.upper()} 快捷键出错：{e}")

    def start(self):
        self.thread.start()
        return True

    def stop(self):
        self._quit.set()
