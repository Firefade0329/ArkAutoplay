"""命令行主动重开。沿用面板的菜单、新局和开局印章判据，不解释外部按键或点击脚本。"""
import time

from arkautoplay import checkpoints, rounds, winapi
from arkautoplay.executor import OPENING_FRAMES
from arkautoplay.inputs import Abort

MENU_OPEN_S = 2.5   # Delete 重开：点齿轮后等这么久再点中间。真机按 V 后菜单 1～2 秒才出来（checkpoints.MENU_WAIT_S 的记录）
PARK_S = 1.0        # 点完“重新开始”等画面变黑，最多这么久。录像里菜单 0.15 秒左右淡成全黑，黑 1 秒左右才出关卡名


def park_pointer(ex):
    """点完“重新开始”鼠标正停在画面正中，会挡住下一局开场的关卡名：画面一黑就挪到右边缘（没黑不挪，给 False，调用方再试）。
    黑了说明那一下已经点中；挪早了，正好碰上游戏卡，那一下会算在新的位置上，重开就没点到。
    只是为了好看：急停、切走、截不到图都只是不挪，不影响已经点成的重开。"""
    try:
        img = ex._shot()
        if img is None or img[8::16, 8::16].max() > 16:
            return False
        h, w = img.shape[:2]
        ex.inp.move(w - 4, h // 2)
        return True
    except Exception:  # noqa: BLE001              # 重开已经点成了，这一步出什么错都不能把它变成失败
        return False


def key_restart(ex, allowed=lambda: True, why="按了 Delete"):
    """面板实战里按 Delete（用户 2026-12-23）、或者看到掉耐久（why，用户 2026-12-24）：执行器已经像急停一样停下
    （结束码 key_restart、life_restart）以后，在同一条线程里重开。
    先确认在战斗里、游戏停住（还在跑就按一次暂停，判法和出错停下时的 _last_pause 一样：右上角暂停键 + 新鲜的时钟），
    再点左上角齿轮，等 MENU_OPEN_S 秒，点中间的“重新开始”。用户定的做法：不认菜单，等固定时长直接点。
    急停、许可失效（窗口、前台、轴）随时停；停下了不补点。新的一局由面板照常认出来，从第 1 组打。"""
    from arkautoplay import vision as V
    detail = ex.info["key_restart"] = {}

    def check():
        ex._check_stop()
        if not allowed():
            raise Abort("许可失效（窗口、前台或轴设置变了），没有重开", "step")

    try:
        check()
        if ex.info.get("stuck_inputs"):
            raise Abort("上一操作的键或鼠标没有松开，请手动松开并核对画面，没有重开", "input")
        img = ex._shot()
        r, now = ex.clock.latest(), time.perf_counter()
        if img is None:
            raise Abort("截不到图，没有重开", "step")
        if r.frame is None or not r.in_battle or now - r.t > ex.s.fresh_s:
            raise Abort(f"时钟说不在战斗或读数不新鲜（来源 {r.source}），没有重开", "step")
        h, w = img.shape[:2]
        st, _ = V.pause_state(img, ex._hud(w, h))
        detail.update(frame=r.frame, button=st)
        if ex.info.get("stop_pause_pressed"):                # 停下时 _last_pause 刚按过暂停：只确认，不再按（再按就放开了）
            f, st = ex._settle(time.perf_counter())
            if st == "running":                              # 那一下游戏没认到（正好卡了一下）：再按一次，不然游戏没人管地跑下去
                ex.inp.key(ex.s.pause_key)
                detail["paused_by_key"] = True
                f, st = ex._settle(time.perf_counter())
            if st != "paused":
                raise Abort(f"停下时按了暂停，没确认停住（{st}），没有重开", "step")
        elif st == "running" and r.paused is not True:
            ex.inp.key(ex.s.pause_key)
            detail["paused_by_key"] = True
            f, st = ex._settle(time.perf_counter())
            if st != "paused":
                raise Abort(f"按了暂停没确认停住（{st}），没有重开", "step")
        elif st != "paused":
            raise Abort("右上角暂停键认不出来（结算画面、菜单盖着都会这样），没有重开", "step")
        check()
        ui = ex.s.ui_percent
        ex.inp.click(*checkpoints.gear_point(img, ui))
        detail["gear"] = True
        ex.log(f"{why}：第 {r.frame} 帧，游戏停着，点了齿轮，{MENU_OPEN_S} 秒后点“重新开始”")
        ex._sleep(MENU_OPEN_S * 1000)
        check()
        ex.inp.click(*checkpoints.restart_point(img, ui))
        detail["clicked"] = True
        ex.log("已点“重新开始”，等新的一局")
        end, detail["parked"] = time.perf_counter() + PARK_S, False
        while not detail["parked"] and not ex.stop_event.is_set() and time.perf_counter() < end:
            time.sleep(0.05)
            detail["parked"] = park_pointer(ex)
    finally:
        ex._final_release()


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
        end, detail["parked"] = time.perf_counter() + PARK_S, False
        watch = rounds.RoundWatch()
        deadline = time.perf_counter() + 60
        opening = False
        while time.perf_counter() < deadline:
            check()
            if not detail["parked"] and time.perf_counter() < end:   # 边认新局边挪，不耽误认
                detail["parked"] = park_pointer(ex)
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
