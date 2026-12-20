"""整幅截图（给卡栏识别、侧视自动标定、截图命令用）。用队友费用尺里的截图后端：

- bitblt（默认）：PrintWindow(PW_CLIENTONLY | PW_RENDERFULLCONTENT)，copy_frame=True。每次调用都画一张当前画面，
  不会拿到旧图；队友文档说在 1080p 的 Arknights.exe 上约 58 张/秒。
- wgc（后备）：Windows Graphics Capture。它的帧池只有 2 个缓冲，没人取的时候新帧被丢掉、池里留着旧帧，
  而且没有新帧时队友代码会返回上一张缓存（审计实测：隔 3 秒取一次，拿到的画面旧 3 秒）。所以用它时先把积压的帧
  取掉，等 WGC_WAIT 秒再取，拿到的才是新画面（审计实测约 40 毫秒内）。

时钟线程（clock.SealClock）用的是另一个后端实例，只取几条细条；这里每次要整幅画面时才截一张。
"""
from __future__ import annotations

import time

from arkautoplay.paths import setup_ruler_path
from arkautoplay.vision import frame_to_rgb

setup_ruler_path()

from arkautoplay.winapi import TITLES  # noqa: E402  费用尺的截图后端给了 hwnd 也按标题筛窗口，日服标题要传进去
PROCS = ("Arknights.exe",)
WGC_WAIT = 0.07


class Grabber:
    def __init__(self, hwnd=None, backend="auto"):
        self.hwnd = hwnd
        self.backend_name = backend
        self.backend = None
        self.mode = ""

    def start(self):
        from ark_costruler.capture.pc.bitblt import BitBltCaptureBackend
        from ark_costruler.capture.pc.wgc import WgcCaptureBackend

        errors = []
        order = ["bitblt", "wgc"] if self.backend_name == "auto" else [self.backend_name]
        for name in order:
            try:
                if name == "wgc":
                    b = WgcCaptureBackend(hwnd=self.hwnd, title_patterns=TITLES, process_names=PROCS, full_frame=True)
                else:
                    b = BitBltCaptureBackend(hwnd=self.hwnd, title_patterns=TITLES, process_names=PROCS, copy_frame=True)
                b.start()
                self.backend = b
                self.mode = getattr(b, "active_mode_label", name) if name == "wgc" else name
                if self.backend_name == "auto" and name == "bitblt" and self._looks_black():
                    errors.append("bitblt: 截出来几乎全黑")
                    b.stop()
                    self.backend = None
                    continue
                return self
            except Exception as e:  # noqa: BLE001
                errors.append(f"{name}: {type(e).__name__}: {e}")
        raise RuntimeError("截图后端都起不来：" + "；".join(errors))

    def _looks_black(self):
        img = self.grab()
        return img is None or float((img.max(axis=2) < 8).mean()) > 0.95

    def grab_fresh(self):
        """菜单核对用。不能把两次读到同一张缓存当作两张图。"""
        return self.grab(allow_cached=False)

    def grab(self, tries=5, *, allow_cached=True):
        """返回当前画面 H×W×3 RGB uint8；连续几次拿不到给 None。"""
        if self.backend is None:
            self.start()
        if self.mode.startswith("wgc"):
            self.backend.grab_frame()                           # 取掉积压的旧帧
            time.sleep(WGC_WAIT)
        for _ in range(tries):
            if not allow_cached and self.mode.startswith("wgc"):
                f = self.backend.grab_frame(allow_cached=False)
            else:
                f = self.backend.grab_frame()
            if f is not None and f.pixels is not None:
                return frame_to_rgb(f)
            time.sleep(0.01)
        return None

    def stop(self):
        if self.backend is not None:
            try:
                self.backend.stop()
            except Exception:  # noqa: BLE001
                pass
            self.backend = None
