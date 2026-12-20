"""命令行主动重开。沿用面板的菜单、新局和开局印章判据，不解释外部按键或点击脚本。"""
import time

from arkautoplay import checkpoints, rounds, winapi
from arkautoplay.executor import OPENING_FRAMES
from arkautoplay.inputs import Abort


def perform(ex, allowed=lambda: True):
    """确认第一张开局印章才算成功。重开期间的任何中断都要原地松开输入。"""
    hwnd, size = ex.inp.hwnd, ex.size
    pid = winapi.window_pid(hwnd)

    def same_window():
        return (pid and winapi.window_pid(hwnd) == pid and winapi.foreground() == hwnd
                and winapi.client_rect(hwnd)[2:] == size)

    def check():
        ex._check_stop()
        if not same_window():
            raise Abort("游戏窗口、前台或画面大小已改变，停止重开", "focus")

    try:
        if size not in ((1920, 1080), (2560, 1440)):
            raise Abort("重开只支持 1080p 和 1440p 的战斗画面")
        # 时钟刚启动可能还没有采样。只接受有印章条的原局，开着菜单时不尝试盲点。
        deadline = time.perf_counter() + 5
        while True:
            check()
            r = ex._read()
            if r.in_battle and r.frame is not None and r.source == "orange_seal":
                break
            if time.perf_counter() >= deadline:
                raise Abort("没有确认原局印章条，请回到战斗画面核对")
            ex._sleep(20)
        scale = ex.clock.ui_scaler()
        ui = 100 * scale if scale else ex.s.ui_percent  # 不把原局的首帧记入新局
        t = time.perf_counter()
        img = ex.grab_menu()
        if img is None or img.shape[:2] != size[::-1] or not checkpoints.gear_visible(img, ui):
            raise Abort("没有认出战斗齿轮，不重开")
        if not allowed():
            raise Abort("轴或设置已改变，不重开")
        check()
        r = ex._gate("打开重开菜单")
        if r.source != "orange_seal" or time.perf_counter() - t > ex.s.fresh_s:
            raise Abort("打开菜单前战斗画面已失效")
        if min(r.frame % rounds.CYCLE, -r.frame % rounds.CYCLE) <= rounds.NEAR_CYCLE:
            raise Abort("原局靠近印章整圈，分不清重开和关菜单，请手动重开")
        ex.info["restart"] = detail = {"before": r.frame}
        if ex.info.get("menu_v"):
            ex.inp.key("v")
        else:
            ex.inp.click(*checkpoints.gear_point(img, ui))
        ex.log("已请求打开战斗菜单，等待两张新图确认")
        checkpoints.click_restart(ex, ui, size, lambda: same_window() and allowed())
        detail["clicked"] = True
        ex.log("已点重新开始，等待确认新局")
        watch = rounds.RoundWatch()
        deadline = time.perf_counter() + 60
        opening = False
        while time.perf_counter() < deadline:
            check()
            r = ex._read()
            if time.perf_counter() - r.t <= ex.s.fresh_s:
                if not opening and watch.feed(r):
                    opening = True
                    deadline = min(deadline, time.perf_counter() + 5)
                if opening:
                    if not r.in_battle or r.frame is None or not 0 <= r.frame <= OPENING_FRAMES:
                        raise Abort("未能确认开局印章，停止")
                    if r.source == "orange_seal":
                        if not allowed():
                            raise Abort("等待开局时轴或设置已改变，不继续")
                        check()
                        detail["opening"] = r.frame
                        ex.log(f"已确认新局，印章条第 {r.frame} 帧")
                        return r.frame
            ex._sleep(10)
        raise Abort("未能确认新局，不再点击，请手动核对")
    finally:
        ex._final_release()
