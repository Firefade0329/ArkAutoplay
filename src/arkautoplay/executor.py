"""执行器：照着轴，在游戏里“暂停 → 一帧一帧步进到目标帧 → 暂停中做完这一帧的所有操作 → 继续”。

每一组（同一帧的几步）：
1. 运行中等到 目标帧 − 提前量（默认从 3 帧开始，按量到的暂停延迟自动调），确保暂停（游戏已经暂停就不按暂停键；按了要看到时钟说暂停才算数）；
2. 反复“ESC 按下取消暂停 → 隔 25 毫秒 → 暂停键按下再暂停”（step_mode=two_keys；same_key 是暂停键按两下），
   每次走 0–1 帧，直到时钟读到目标帧（间隔比一帧短：宁可空一步，不一步走两帧）。每次步进后都要看到“暂停且帧不变”；
   两下只被认了一下（游戏在跑）就补按一下再确认；
3. 超过目标帧多于 max_late（默认 2）帧就停，游戏留在暂停；
4. 按文件顺序做这一帧的每一步：
   - 部署：截一张当前画面找卡（开局第一次部署前按“卡栏:”学的模板；认不到才用记账的卡位）→ 按住卡往上提一点
     （游戏进入拖卡：镜头转侧视、能放的格亮绿）→ 截图用绿格自动标定侧视（结果和已接受的位姿相差不大才用）
     → 拖到目标格松手 → 朝朝向划一下；
   - 技能 / 撤退：一瞬间“取消暂停—点单位—再暂停”选中单位（select_mode：touch / mouse / click），按技能 / 撤退键；
     有截图时，选中前后、按键后各截一张，记下画面变了多少（默认只记日志，分不清菜单和特效）；
5. 下一组离得很近（near_frames 帧以内，或 提前量 + lead_margin 以内）就不取消暂停，直接接着步进；否则按暂停键继续，看到时钟在走才算数。
   最后一组做完不按继续：游戏留在暂停，再报完成。
   这一组最后一步是“拿取”（拿起卡 / 点住单位）：拿着继续，子弹时间；下一组到点先暂停（只看帧停没停），拿着在侧视里
   步进到那一帧，暂停中放下（卡再点一下那张卡，场上单位点空白处 take_release_point），直接做下一组。
每发一个新输入前都核对：时钟读数有效、新鲜、在战斗中，需要暂停的动作还要求游戏停在原来那一帧；不满足就停，不发。
日志里每步只写一行 `[行号] 时间原文 - 动作 对象 格子 - 朝向`（Step.log_line），意思是“已发输入”：游戏有没有真的做成，程序核对不了。

任何一步出错就停下（游戏多半留在暂停状态，可以手动接着打），停的时候存一张截图和时钟最近的记录。
只提示、不发输入的“报轴”不走这里，在 caller.py。

时钟读数 1 秒没更新、帧倒退、帧跳得比游戏最快速度还快，都当时钟出错，停下（中途重新锁定可能差 1200 帧的整数倍）。
战斗已经开始了一阵（超过 midway_limit 帧）才开始跑时，要指定从第几组开始（start_group），并核对时钟和那一组对得上。

下面这些是推断，没实测（要真机测，docs/真机测试步骤.md）：一次“取消暂停→暂停”走几帧；拖卡时镜头转侧视、松手后
朝向选择期间镜头还在侧视；三种选中方式哪种管用；按技能 / 撤退键后菜单关不关；截图核对菜单的界限；
操作完镜头回到普通视角要多久。
"""
from __future__ import annotations

import json
import math
import threading
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from arkautoplay import __version__
from arkautoplay import camera as CAM
from arkautoplay import sidecal
from arkautoplay import vision as V
from arkautoplay.bar import BarTracker
from arkautoplay.clock import COVERED, MAIN, SURE, Reading, raw_frame
from arkautoplay.hud import Hud
from arkautoplay.inputs import Abort
from arkautoplay.logtext import Detail
from arkautoplay.stages import has_seal_bar



def precise_sleep(ms):
    """准一点的等待（步进“跑多久”靠它）：剩 3 毫秒以上时睡 1 毫秒，最后忙等。"""
    end = time.perf_counter() + ms / 1000.0
    while True:
        left = end - time.perf_counter()
        if left <= 0:
            return
        if left > 0.003:
            time.sleep(0.001)


def menu_diff(a, b):
    """两张同样大小的截图（都在暂停中截的）变了多少：取画面中间那块（去掉顶上 12% 的按钮栏和底下 22% 的卡栏），
    分成 32×18 块，平均亮度差超过 12 的块占几成。选中单位时镜头转侧视、左边弹出干员面板，大部分块会变；
    菜单关了、只是一个单位撤走或技能图标变了，只有几块变（推断，没实测；界限 Settings.menu_diff_limit）。
    两张大小不同或缺一张给 None。"""
    import numpy as np
    if a is None or b is None or a.shape != b.shape:
        return None
    h = a.shape[0]
    y0, y1 = int(h * 0.12), int(h * 0.78)
    ga = a[y0:y1, :, :3].astype(np.float32).mean(axis=2)
    gb = b[y0:y1, :, :3].astype(np.float32).mean(axis=2)
    by, bx = 18, 32
    hh, ww = ga.shape[0] // by * by, ga.shape[1] // bx * bx
    if hh == 0 or ww == 0:
        return None
    ga = ga[:hh, :ww].reshape(by, hh // by, bx, ww // bx).mean(axis=(1, 3))
    gb = gb[:hh, :ww].reshape(by, hh // by, bx, ww // bx).mean(axis=(1, 3))
    return float((np.abs(ga - gb) > 12).mean())


# 朝向选择器的摇杆（客户端 2.7.81，机器码 + 预制体 `battle/[pack]common.ab`）：
# - 半径 = 预制体 `joystick` 的 sizeDelta.x 426 × 0.5 = 213（`ETCJoystick.GetRadius`，radiusBase 0 = 按宽）；
# - 偏移 = 手指当前位置 − 按下位置，单位是屏幕像素、不按画布缩放，取整后超过半径按半径截（`ETCJoystick.OnDrag`，
#   预制体 isNoReturnThumb、isNoOffsetThumb 都是 0）；
# - 送给 `UIDirectionSelector.OnJoystickMove` 的值 = 偏移 / 半径（`ETCJoystick.UpdateJoystick`；`ETCAxis.UpdateAxis`
#   在预制体参数下原样传：deadValue 0、valueMethod 0、不反向、无惯性、isValueOverTime 0）；
# - `OnJoystickMove` 先看 x 超没超 ±0.5（右 / 左），再看 y（上 / 下）；都没超就算没选，松手什么也不做。
# 所以：主方向要从按下点划过 106.5 像素，和分辨率、离格子多远无关；比的是屏幕上的横、纵分量，不是地图轴线。
JOY_RADIUS_PX = 213.0
JOY_PICK_PX = 0.5 * JOY_RADIUS_PX
SWIPE_MIN_PX = 130.0            # 被画面边缘截短后低于这个就不划（106.5 再留余量）
SCREEN_DIR = {"up": (0.0, -1.0), "right": (1.0, 0.0), "down": (0.0, 1.0), "left": (-1.0, 0.0)}   # 截图坐标：y 向下


def take_release_point(hud):
    """拿取以后放下用的空白处（用户 2026-12-16 提的位置）：画面最右边往左 30 参考像素、离底边两个卡高。
    1920×1080、界面缩放 90% 是 (1890, 749)：在费用数字（y≈790–850）上面、暂停 / 倍速键（y≈50–130）下面，右边贴边，
    普通视角下一般是地图边上的空地。暂停中点场上单位选不中，点到单位上也不会选中它（推断，同 _select_unit 的依据）。"""
    from arkautoplay.hud import CARD_H
    return hud.w - 30.0 * hud.s, hud.h - 2.0 * CARD_H * hud.k


def direction_swipe(pr, col, row, direction, length_px, w, h):
    """松手后选朝向的手势：起点 = 这一格中心（按这一格的真实高度投影，高台 z=−0.4），终点 = 沿**屏幕**轴线走
    length_px 像素（夹在画面里）。依据见上面摇杆常量的注释。

    cdfd522 以前按“格”算长度（1ea436c 是 1.5 格、终点按终点那一格的高度；cdfd522 是 2 格、同一高度）：屏幕上的长度随窗口
    大小和远近变，往上划（远处的行在屏幕上更挤）最短。1280×720 下可露希尔 (3,3) 往上只有约 99 像素，过不了 106.5；
    伊内丝 (4,3) 往右约 119 像素，过得了——和队友的反馈对得上，但队友的窗口大小不知道（推断，没在真机上验证）。"""
    b = pr.tile(col, row)
    ux, uy = SCREEN_DIR[direction]
    e = (b[0] + ux * length_px, b[1] + uy * length_px)
    e = (min(max(e[0], 5.0), w - 6.0), min(max(e[1], 5.0), h - 6.0))
    return b, e


def mark_swipe(img, b, e):
    """排查用：在截图上标出朝向手势的按下点（红十字）和终点（蓝十字）。"""
    out = img.copy()
    h, w = out.shape[:2]
    for (x, y), color in ((b, (255, 0, 0)), (e, (0, 0, 255))):
        x, y = int(round(x)), int(round(y))
        out[max(0, y - 1):min(h, y + 2), max(0, x - 14):min(w, x + 15), :3] = color
        out[max(0, y - 14):min(h, y + 15), max(0, x - 1):min(w, x + 2), :3] = color
    return out


@dataclass
class Settings:
    ui_percent: float = 90          # 游戏设置里的界面缩放（PC 默认 90%）
    lead: int = 3                   # 提前多少帧暂停（auto_lead 开着时是开头的值，之后自动调）。真机两位队友 152 次暂停，
    #                                 停住的帧比“目标帧 − 提前量”多走 0 帧 33 次、1 帧 106 次、2 帧 11 次、3 帧 2 次：
    #                                 提前 2 帧时有 2 次一停下就已经过了目标帧，提前 3 帧 0 次（第二次全量审计按真正的触发点重算；
    #                                 用户 2026-12-09 定 3。以前 6，中间一版 2）
    auto_lead: bool = True          # 按实测的暂停延迟调提前量：最近 lead_window 次暂停比触发点多走的帧数取最大，加 lead_margin
    lead_margin: int = 1
    lead_window: int = 5
    lead_min: int = 3
    lead_max: int = 30
    near_frames: int = 8            # 下一组离现在不超过这么多帧（或不超过 提前量 + lead_margin）：不取消暂停，直接步进过去。
    #                                 真机上“按继续 → 确认在跑”要走掉 2–4 帧，离 7 帧时取消暂停再暂停来不及（审计模拟 3% 晚帧）
    simple: bool = False            # 简易模式（见 simple_mode）：照轴执行，不认卡、不比对、不截图核对；帧对不上只记日志
    paused_step_max: int = 20       # 游戏本来就停着、离目标不到这么多帧：直接步进过去（不等人取消暂停）
    frame_offset: int = 0           # 时钟帧 = 轴里的帧 + 轴文件“偏移:” + 这个数（真机测试第 8 步定）
    start_group: int = 0            # 从第几组开始（从 0 数；命令行 --from 从 1 数）
    stop_at: int = 0                # 到第几组的帧停下，不做这一组（与日志一样从 1 数，0 关闭）
    exit_at_pause: bool = False     # 做完轴里的暂停组后退出
    resume: bool = False            # 只在原局暂停时读回分段存档，需明确给出下一组
    max_late: int = 2               # 停下时超过目标帧多于这么多帧就不做、停下（负数 = 不管）
    pause_key: str = "space"        # 游戏里的暂停键（开跑前从游戏设置读）
    unpause_key: str = "esc"        # 步进 / 选中时用来“取消暂停”的另一个键（参考工具说 ESC 在战斗里也切换暂停，没实测）
    server: str = "auto"            # 读哪个区服的游戏设置：auto / cn / tc / jp / kr / en（几个区服键位不同时要指定）
    skill_key: str = "e"
    retreat_key: str = "q"
    stop_key: str = "p"             # 急停键（winapi.StopWatcher 读）：不能和上面这些键、游戏绑的键相同（cli.stop_key_problem）
    step_mode: str = "two_keys"     # two_keys：按下 ESC 取消暂停、隔 gap 按下暂停键再一起松开；same_key：同一个键按两下
    select_mode: str = "touch"      # 技能 / 撤退前怎么选中单位（暂停时直接点选不中，要一瞬间取消暂停—点单位—再暂停）：
    #                                 touch：触摸注入点暂停键左半、点单位、点暂停键右半（帧操小助手就这么做）；
    #                                 mouse：ESC 按下 → 鼠标点单位 → 暂停键按下；
    #                                 click：暂停中直接用鼠标点——游戏目前不支持（暂停时点不中单位），面板里不再列，只留给命令行备用
    pause_touch_dx: float = 35.0    # touch 模式点暂停键时离中心左右各多少（参考单位；暂停键点击体宽 140，客户端数据）
    step_gap_ms: float = 25.0       # 步进时“取消暂停→暂停”之间等多久。游戏一个逻辑帧是 33.33 毫秒（客户端固定步长），每跑满
    #                                 这么久走一帧、零头留到下一步；按键每个渲染帧才读一次，所以游戏实际跑的时间是渲染帧的整数倍。
    #                                 间隔比一帧短：一步最多走 1 帧，有时空一步——宁可空，不超（超 1 帧补不回来：真机上一次技能
    #                                 没放出来，就是前面一组超了 1 帧，到点时技力 34/35）。25 毫秒在 60 / 120 / 144 帧下都不会
    #                                 一步两帧（模拟），每组多按不到半下。真机按“最后一步实际用的间隔”数：27 毫秒 13 组 0 超，
    #                                 30 毫秒 60 组 3 超，33 毫秒 81 组 7 超，36 毫秒 6 组 4 超。空一步不加长：
    #                                 以前空一步就加长，正是越调越超的原因（第二次全量审计；用户 2026-12-09 定）。
    #                                 只往短调：连着两次一步走两帧就收短 8 毫秒（真机 2026-12-12 第三台机器，见 _step_to）
    min_gap_ms: float = 9.0         # 间隔下限：一个渲染帧（开跑前按游戏帧率改），太短两下会落进同一渲染帧
    key_hold_ms: int = 8            # 步进时暂停键按住时间的下限。实际按多久由执行器按渲染帧算（Executor.hold：一个半渲染帧 + 2 毫秒）
    settle_ms: int = 700            # 按暂停键后最多等多久确认状态
    settle_guard_ms: int = 80       # 按暂停键后这么久之内的读数不算（时钟读数有延迟；真机 step-test 量了再调）
    settle_span_ms: int = 40        # “暂停且帧不变”要连续看到这么久
    occluded_still_ms: int = 400    # 选中后印章条被挡住时，费用条推的帧要连续这么久不动才算停着（0.2 倍速慢动作约 2 帧）
    lift_px: float = 60.0           # 按住卡后先往上提多少像素（1080p 参考单位）
    hold_wait_ms: int = 350         # 提起卡后等镜头转完再截图
    drag_ms: int = 350
    swipe_wait_ms: int = 250        # 松手后等朝向选择出现
    swipe_ms: int = 150
    swipe_px: float = 260.0         # 朝向手势沿屏幕轴线划多少像素（摇杆半径 213、过 106.5 才算选上，见 direction_swipe）
    after_deploy_ms: int = 450      # 部署完等镜头转回普通视角
    fast_drag: bool = True          # 快速拖卡（参考 AI 打图录像；真机 2026-12-12、12-13 放过两百多次，用户定为默认）：按住卡后光标两下跳到目标格，
    #                                 停 fast_hold_ms 等镜头转成侧视就松手；侧视用已接受的位姿（还没有时这一次照常提卡、截图标定）
    fast_jump_gap_ms: int = 16      # 两下跳之间隔多久（至少一个渲染帧）
    fast_hold_ms: int = 220         # 跳到目标格后停多久再松手（参考录像约 0.2 秒）
    fast_swipe_wait_ms: int = 150   # 松手后等朝向选择出现（参考录像约 0.18 秒后开始划）
    fast_swipe_ms: int = 45         # 朝向划多久（参考录像 2–3 帧）
    fast_swipe_steps: int = 3
    fast_after_deploy_ms: int = 250 # 部署完等镜头转回普通视角
    select_wait_ms: int = 300       # 点选单位后等面板出来
    action_gap_ms: int = 200
    card_threshold: float = 0.6
    auto_side: bool = True          # 每次拖卡都用绿格自动标定侧视
    side_first_limit: float = 0.6   # 第一次自动标定：和默认侧视模型最多差几格才用
    side_next_limit: float = 0.35   # 之后：和已接受的位姿最多差几格才用
    max_steps: int = 600            # 一组最多步进多少次
    save_shots: bool = False        # 每次拖卡的截图都存下来（排查用）
    stale_s: float = 1.0            # 时钟读数多久没更新算停了
    max_clock_speed: float = 2.5    # 时钟帧最快每秒涨 30×这个数，再快就当跳变（离线演练按模拟倍速放宽）
    midway_limit: int = 600         # 开始时战斗已经过了这么多帧，又没指定从第几组开始，就不跑
    again: bool = False             # 这次是面板“重开自动接上”开始的
    beep: bool = False              # 报轴的提示音（只有 caller.py 用；面板默认开）
    checkpoints: tuple[int, ...] = ()  # 面板实战主动重开截止点，按组号从 1 数。空时不额外取样
    menu_check: str = "warn"        # 选中单位后截图核对菜单开 / 关：warn 只记日志（默认）；stop 觉得不对就停；off 不截图
    menu_diff_limit: float = 0.10   # 截图核对：画面中间变了的块占几成以上算“菜单开着”（推断，分不清菜单和特效；日志记了每次的数）
    fresh_s: float = 0.5            # 发新输入前要求时钟读数是这么多秒以内的
    smart_speed: bool = False       # 智能倍速（用户 2026-12-22）：等下一组时离得远按游戏的倍速键切 2X，快到了切回 1X；
    #                                 切没切成只看右上角倍速键（_smart_speed），不看时钟
    speed_up_frames: int = 60       # 离下一次按暂停还多于这么多帧才切 2X
    speed_back_frames: int = 45     # 离下一次按暂停剩这么多帧时切回 1X（要留出按键生效、量帧速的时间，见 speed_problem）
    speed_key: str = "f"            # 游戏里的倍速键（开跑前从游戏设置读）


class StepError(RuntimeError):
    pass


LAST_PAUSE = ("", "step", "late", "user", "crash", "key_restart", "life_restart")   # 这样停下的，游戏还在跑就试着暂停一次（_last_pause）
GO_ON = ("done", "battle_over", "late", "missed")   # 这样结束的，面板可以接着等下一局（Abort.code；done 是轴做完了）。别的都要人再点一次“开始”
OPENING_FRAMES = 3                  # 自动接上的那一局，印章条最晚要在第几帧露出来（真机 8 次开局都是第 0～2 帧）
NO_SEAL_FRAMES = 90                 # 涤墨里到这一帧还没读到过印章条：在日志里提醒一次（只提醒，不停）
DOUBLE_STEP_CUT_MS = 8.0            # 连着两次一步走两帧：步进间隔收短这么多（25 → 17 → 9）
RUN_SURE_MS = 180.0                  # 按了暂停以后，这么久以后的画面还在跑才算没停住：早了看到的可能是停住以前的画面（_settle）
LOCK_STILL_S = 0.5                  # 开始时游戏停着：读数稳住这么久才锁定（_wait_battle）
LOCK_RUN_S = 0.1                    # 开始时游戏在跑：看它正常走这么久就锁定
HOLD_MS = 30.0                      # 步进时暂停键按住这么久（Executor.hold 的说明）
TAKE_RESUME_S = 2.0                 # 拿取后按继续：最多等这么久看帧动（子弹时间走得慢）；没动只写日志
TAKE_STILL_S = 0.6                  # 子弹时间里按了暂停：帧连着这么久不动才算停住（慢动作里帧本来就隔得久，没实测）
TAKE_PAUSE_MAX_S = 3.0              # 子弹时间里按了暂停：这么久还停不住就停下
TAKE_RELEASE_WAIT_MS = 300          # 放下以后等镜头转回普通视角（没实测）
TAP_HOLD_S = 0.04                   # 原地点一下卡按住多久（和 InputBackend.click 的默认一样）
PLAYER_PAUSE_S = 0.5              # 游戏该在跑时，时钟说暂停、帧停住这么久，算玩家自己暂停（面板顶上标〔主动暂停〕）
DRY_PLAYER_S = 1.5                 # 离线演练里轴的“暂停”：没有玩家，停这么久（墙上时间）以后装作玩家继续
CLOCK_BACK_PAUSE_FRAMES = 30       # 战斗中帧往回退不超过这么多：当费用尺修正读数，暂停游戏核对，不停程序（PR #3，2026-12-20）。重开、开菜单、失败退得远得多
RESUME_OCCLUDED_WAIT_S = 1.0       # 按了继续、印章条正好被挡住：最多再等这么久看帧动没动（真机上 0.09 秒后就读回来了）
FAST_SEGMENT_FPS = 36.0             # 一段运行比这个快就当开着二倍速：步进间隔减半（_gap_now）。真机 381 段：一倍速最快 31.4，二倍速最慢 56.7，中间 4 段都是半截切换的
FAST_SEGMENT_S = 0.35               # 比这还短的段量不准（0.2 秒的算出过 34），不拿来判断，沿用上一次的
SPEED_LOOK_S = 0.1                  # 智能倍速：看右上角倍速键最多这么久截一张（只在要判的时候截）
SPEED_SETTLE_S = 0.12               # 智能倍速：按了倍速键以后这么久之内不看（按键生效、画面更新有延迟）
SPEED_CONFIRM_S = 1.2               # 按了倍速键（最多 SPEED_PRESSES 下）这么久还没看到想要的倍速：这一局不再自动切
SPEED_BACK_MIN = 30                 # 切回 1X 最晚在离暂停这么多帧时：确认要截图，二倍速下按键到看见要几帧，再留余量
SPEED_GAP_MIN = 15                  # 切 2X 的门槛至少比切回的多这么多帧，不然刚切上去就要切回来
SPEED_AGAIN_S = 0.3                 # 按了倍速键这么久、右上角清清楚楚还是原来的倍速：那一下游戏没认到，再按
SPEED_PRESSES = 3                   # 倍速键一次最多按几下
HOLD_STALL_S = 0.6                  # 游戏正卡着时按键最多按住这么久（_hold）
HOLD_UNSURE_S = 0.4                 # 还不知道这台电脑停着时画不画新画面：最多按这么久
PICTURE_LAG_S = 0.03                # 游戏看完输入到这一帧上屏最多这么久（真机日志里按键到看见 18～26 毫秒）：按下这么久以后上屏的才算“按以后画的”
OLD_PICTURE_S = 0.05                # 截到的画面这么久没换过新的：游戏卡着，这张读数不算数（_old_picture）
OLD_PICTURE_MAX_S = 3.0             # 为等新画面最多多等这么久
MENU_OPEN_MS = 400                  # 点单位以后（select_wait_ms 之外）再等这么久看菜单开没开
MENU_CLOSE_MS = 800                 # 按技能 / 撤退、放下卡以后（原来那段等待之外）再等这么久看回没回到平常画面
SKILL_WAIT_FRAMES = 15              # 技能没放出来（多半差一点技力）：一帧一帧往后等，最多等这么多帧（真机两次都只差一两帧；一帧要停 0.8 秒左右）
SKILL_SEEN_MS = 250                 # 每按一下最多等这么久看菜单关没关（画面晚 18～26 毫秒，再要连着两张读数）
MENU_STILL_S = 0.25                 # 单位菜单开着时，帧连着这么久不变才算停住
SKILL_WAIT_TAPS = 30                # 最多走这么多小步（一小步约 0.75 帧；印章条被面板盖住、数不清走了几帧时靠它收住）
SLOW_MENU = 5.0                     # 单位菜单开着时游戏按 0.2 倍走（真机 2026-12-18：一帧约 0.18 秒）：步进间隔放大这么多倍
CLOCK_RECHECK_MAX = 3               # 等同一组时时钟跳动 / 倒退最多自动核对几次，再多就当读数不可信，停下
JUMP_STOP_S = 0.15                  # 时钟跳了、暂停核对：按下暂停到画面停住最多这么久（第三台电脑 0.11～0.13 秒）
JUMP_SLACK = 3                      # 核对时停住的帧比“跳之前那一帧 + 经过的时间（按二倍速算）”最多多这么多帧，再多就是没跳回来


def speed_problem(s):
    """智能倍速的两个帧数填得能不能用：返回问题说明，能用返回 None。"""
    if not s.smart_speed:
        return None
    if s.speed_back_frames < SPEED_BACK_MIN:
        return f"智能倍速切回 1X 的提前量至少 {SPEED_BACK_MIN} 帧（现在 {s.speed_back_frames}）：要留出按键生效、确认倍速的时间"
    if s.speed_up_frames < s.speed_back_frames + SPEED_GAP_MIN:
        return (f"智能倍速切 2X 的门槛（{s.speed_up_frames} 帧）至少要比切回 1X 的提前量（{s.speed_back_frames} 帧）"
                f"多 {SPEED_GAP_MIN} 帧")
    return None

SIMPLE_NOTE = ("简易模式：照轴执行。不认卡、不拿推算的卡栏比对、选中后不截图核对、提前量不自动调；"
               "暂停中帧对不上、超过目标帧、按了继续没看到时钟在走，都只记日志、照做。"
               "仍然会停的：急停、游戏窗口不在前台、时钟读不到（或从印章条退回费用条）、暂停键不起作用、该停着的时候游戏在跑。")


def simple_mode(s):
    """简易模式（用户 2026-12-09 要的“完全听话”的内置简化版）：把 Settings 改成照轴执行的那一套。
    每个部署步必须写卡位（cli.check_axis(simple=True) 开跑前查，_deploy 里再兜一次）；Executor 里按 s.simple 走的分支：
    不学卡栏模板只量卡宽、_written_slot 不比对、_gate 暂停中帧对不上只记日志（游戏明确在跑照样停）、
    _resume 没看到时钟在走不停。"""
    s.simple = True
    s.auto_lead = False              # 提前量就用填的那个数
    s.menu_check = "off"             # 选中单位后不截图核对
    s.max_late = -1                  # 超过目标帧多少都照做
    return s


class Executor:
    def __init__(self, axis, stage, clock, inp, grab=None, settings=None, names=None, log=print, status=None,
                 stop_event=None, side_pose=None, size=None, shots_dir=None, report_path=None, info=None):
        self.axis, self.stage, self.clock, self.inp, self.grab = axis, stage, clock, inp, grab
        self.s = settings or Settings()
        if self.s.simple:
            simple_mode(self.s)
        self.names = names
        self.log = log
        self.status_cb = status
        self.stop_event = stop_event or threading.Event()
        self.restart_event = None                           # 面板实战按 Delete 重开（用户 2026-12-23）：置位就像急停一样停下，结束码 key_restart
        self.side_pose = side_pose
        self.side_accepted = side_pose is not None
        self.size = size                                    # (w, h)；有截图时以截图为准
        self.shots_dir = shots_dir
        self.report_path = report_path
        self.info = dict(info or {})
        self.bar = BarTracker(axis.bar, axis.tokens, axis.steps, support=getattr(axis, "support", None))
        self.cards = V.CardBar(fixed_portrait=not has_seal_bar(axis.level_id))
        self.learned = False
        self.occupied = set()
        self.gap = max(self.s.step_gap_ms, self.s.min_gap_ms)
        # 步进时暂停键按住多久。游戏每画一帧看一次键盘，按下和松开落在两帧中间就漏了，游戏接着跑，这一局基本就废了。
        # 读到的设置和实际帧率可能不同，双键步进默认按 HOLD_MS。两次读键之间若卡了更久，仍可能漏。
        # 前两台电脑按 30 毫秒时平均一步约一帧，第三台经常走两帧。额外延迟是否随松开时间而变还不确定。
        # 连续两步各走至少两帧、收短间隔时试 _hold_short 并记住。短按后补停成功就改回来，不再改短。
        # 双键步进共用这份记录，切换区服或键位也沿用。
        # same_key 是同一个键按两下，第一下按住的时间计入运行时间。每局从短按开始，补按成功后局内加长。
        self._hold_short = min(HOLD_MS, max(float(self.s.key_hold_ms), 1.5 * self.s.min_gap_ms + 2.0))
        self.hold = HOLD_MS if self.s.step_mode == "two_keys" else self._hold_short
        self.hold_kind = None                               # 试出来的结论：long / short；None 是还没试出来（按 HOLD_MS）
        self.hold_new = None                                # 这一局新试出来的，记给以后的局（cli.save_learned）
        self._empty_run = 0                                 # 连着空了几步（步进间隔怎么调看它）
        self._base_gap = self.gap                           # 平时用的间隔；连着两次“一步两帧”会把它收短
        self._double_run = 0                                # 连着几次“一步走了两帧以上”
        self._fast = False                                  # 上一段运行量出来是二倍速（_end_segment）
        self._in_menu = False                               # 单位菜单开着时一小步一小步走（_wait_skill）：间隔按慢动作放大
        self.last_steps = 0
        self.last_advs = []                                 # 上一组每次步进各走了几帧（记进明细）
        self.last_gaps = []                                 # 每次步进设定等多少毫秒（和 last_advs 一一对应）
        self.last_rescue = None                             # 这一组最后一次补按暂停：当时按住多久、松开和补按的时刻、已经走到第几帧
        self.last_keys = []                                 # 每次步进两下按键发出去的时刻（perf_counter 秒，和时钟记录里的 t 是同一个钟）：
        #                                                     晚停住时分得清是程序发晚了还是游戏处理晚了
        self.report = []
        self.end = ""                                       # 为什么结束（done / Abort.code / step / input / crash），给面板看
        self.state = "准备"
        self.idx = 0
        self.groups = axis.groups()
        self._may_pause_on_error = False
        self.checkpoints = None  # 仅由面板在确认后安装，报轴、演练和普通实战都不装
        self.grab_menu = None    # 实战核对重开菜单时，WGC 不允许拿缓存当新图
        self.resume_file = None  # 仅分段实战使用，离线演练不能覆盖真机存档
        self._resume_data = None
        self._clock_shift = 0    # 重新开时钟少读的整圈帧数，单独记，不改用户的偏移
        self._shift = 0          # 最近一张读数含的计时平移（小窗的时差调整）
        self._last = None                                   # (帧, 取样时刻)：查时钟倒退 / 跳变
        self._clock_back = None                             # 小幅倒退（旧帧, 新帧），等 _wait_until 暂停游戏
        self._clock_jump = None                             # 等下一组时往前跳（旧帧, 新帧），同样等 _wait_until 暂停核对
        self._jump_t = 0.0                                  # 跳帧那张读数的取样时刻：同一张不再当起点
        self._frame_t = None                                # 现在这一帧是什么时候第一次读到的（跳帧核对用：时钟停过一阵再追上来的不算错）
        self._waiting = False                               # 在 _wait_until 里等下一组（游戏在跑、没拿着东西）：跳帧不直接停
        self._spd = None                                    # 智能倍速这一段的量帧速状态（_smart_speed）
        self.speed_now = None                               # 智能倍速最近一次在右上角看到的倍速：1 / 2；None 是没看过
        self.speed_off = None                               # 智能倍速这一局不再切的原因
        self.side_calibrated = False                        # 这一局绿格自动标定成功过（cli 把位姿留给本次程序的下一局）
        self._armed = False
        self._cur = None                                    # 当前停在第几帧（选中单位时可能变）
        self.lead = max(1, int(self.s.lead))                # 现在用的提前量（auto_lead 时按实测调）；0 或负数等于到点才按暂停，一定晚
        self._lags = []                                     # 最近几次暂停：停住的帧 − 触发暂停的帧
        self.lags_new = 0                                   # 这一局量到几次暂停延迟（有新的才存，cli.save_learned）
        self._pressed_pause = False
        self._take_card_at = None                           # 拿取拿的是卡栏的卡：点的位置（放下时再点一下这里）；场上单位是 None
        self._slow = False                                  # 拿着卡 / 单位在子弹时间里：时钟说“暂停”、帧在慢慢走，不算玩家暂停
        self._fast_ready = False                           # 快速拖卡：侧视标定已经试过（过没过都算）
        self._target = None
        self._seg = None                                    # 这段运行的起点（帧, 时刻, 来源）：记日志、估倍速（_end_segment）
        self._src0 = None                                   # 时钟来源（锁定时的；之后第一次读到印章条就改成印章条）：从印章条退回费用条就停
        self._seal_seen = False                             # 读到过印章条没有（_note_seal）
        self._seal_first = None                             # 第一次读到印章条是第几帧
        self._no_seal_said = False
        self.t_start = time.time()

    # —— 小工具 ——
    def _name(self, cid):
        return self.names.display(cid) if (self.names and cid) else (cid or "")

    def _step_text(self, st):
        return st.text(self.names)

    def _status(self, **kw):
        if self.status_cb:
            try:
                self.status_cb(dict(state=self.state, idx=self.idx, total=len(self.groups), gap=round(self._gap_now(), 1), **kw))
            except Exception:  # noqa: BLE001
                pass

    def _check_stop(self):
        if self.stop_event.is_set():
            raise Abort(f"急停（{self.s.stop_key.upper()} 键 / 鼠标甩到左上角 / 停止按钮）", "user")
        if self.restart_event is not None and self.restart_event.is_set():
            raise Abort("按了 Delete：重开这一关", "key_restart")
        if self.checkpoints:
            self.checkpoints.check()

    def _sleep(self, ms):
        end = time.perf_counter() + ms / 1000.0
        while True:
            self._check_stop()
            left = end - time.perf_counter()
            if left <= 0:
                return
            time.sleep(min(left, 0.01))

    def _read(self):
        r = self.clock.latest()
        if getattr(self.clock, "error", None):
            raise Abort(self.clock.error)
        now = time.perf_counter()
        self._shift = getattr(r, "shift", 0) or 0
        if r.frame is not None and now - r.t > self.s.stale_s:
            r = Reading(None, r.paused, r.in_battle, "stale", r.t, f"时钟读数 {now - r.t:.1f} 秒没更新（游戏窗口最小化了？）")
        if self._armed and r.frame is not None:
            if self._last is not None and r.t > self._last[1]:
                lf, lt = self._last
                if (r.frame < lf - 1 and lf - r.frame <= CLOCK_BACK_PAUSE_FRAMES and raw_frame(r) > CLOCK_BACK_PAUSE_FRAMES
                        and r.in_battle):   # 退到头一秒里的是重开了，照旧停（头一秒按没平移的帧算：时差调整不算，用户 2026-12-22）
                    # 费用尺改正了读数（真机 2026-12-20：3880 → 3876）：不停程序，在等下一组时暂停游戏（_wait_until）
                    self.log(f"注意：时钟帧倒退了 {lf - r.frame} 帧（{lf} → {r.frame}），当成时钟修正读数，按新的读数接着算")
                    self._clock_back = (lf, r.frame)
                elif r.frame < lf - 1:
                    raise Abort(f"时钟帧倒退了（{lf} → {r.frame}）：这一局结束了、打开了暂停菜单或者重开了都会这样"
                                f"（看停下截图）；都不是的话是时钟重新锁定了，停下", "battle_over")
                # 游戏卡了一下的话，这张和上张之间真正过的时间看画面是什么时候画的：卡完一口气补上去的帧不是读错
                gone = max(r.t - lt, r.img_t - self._last_img if r.img_t and self._last_img else 0.0)
                if r.frame - lf > gone * 30.0 * self.s.max_clock_speed + 15:
                    if not self._waiting:
                        raise Abort(f"时钟帧跳了（{lf} → {r.frame}，{(r.t - lt) * 1000:.0f} 毫秒内）：时钟读数不可信，停下")
                    # 等下一组时（游戏在跑）：不直接停，_wait_until 暂停游戏、看停住的帧再说（用户 2026-12-22）
                    self.log(f"注意：时钟帧跳了（{lf} → {r.frame}，{(r.t - lt) * 1000:.0f} 毫秒内），暂停核对")
                    self._clock_jump = (lf, r.frame, self._frame_t or lt)
                    self._last, self._jump_t = None, r.t      # 跳的那张多半是一闪而过的错读：之后的新读数重新当起点，不拿它比倒退
                    return r
            if (self._last is None or r.t > self._last[1]) and r.t > self._jump_t:
                if self._last is None or r.frame != self._last[0]:
                    self._frame_t = r.t
                self._last, self._last_img = (r.frame, r.t), r.img_t
            if not self._seal_seen:
                self._note_seal(r)
            if r.flaky and r.source not in ("orange_seal", "orange_frozen") and "dp_full" in r.note and "dp_full_at" not in self.info:
                self.info["dp_full_at"] = r.frame
                self.log(f"注意：第 {r.frame} 帧起费用满了，费用条不走，没有东西能数帧：这一局后面的帧是按时间推的，可能差几帧")
            if r.flaky and r.source == "cost_bar" and r.note == "estimated" and "estimated_at" not in self.info:
                self.info["estimated_at"] = r.frame
                self.log(f"注意，数到第 {r.frame} 帧时有些帧只能估计。条被挡住时走了几格是按时间推的，之后可能差整格费用，差多少帧取决于回费速度")
            if r.flaky and r.source == "cost_bar" and r.note == "estimated_boost" and "boost_at" not in self.info:
                self.info["boost_at"] = r.frame
                self.log(f"注意：回费减慢的合约里又有忍冬加速（第 {r.frame} 帧认出来的）：这一局后面的帧可能差十来帧")
        return r

    @property
    def _bar_name(self):
        """时钟读的是哪一条，给人看的名字。"""
        return "印章条" if has_seal_bar(self.axis.level_id) else "费用条"

    _last_img = None                                          # 上一张读数的画面是什么时候画的

    def _next_reading(self, r, sleep_s=0.002):
        """等下一张读数。时钟能叫醒就等它叫（SealClock.wait_new：读数一出来就醒，比隔几毫秒问一次早，也省占用）。"""
        if hasattr(type(getattr(self, "clock", None)), "wait_new"):
            self.clock.wait_new(r.t, 0.02)
        else:
            time.sleep(sleep_s)

    def _old_picture(self, r):
        """这张读数是新截的，可画面是旧的：游戏卡住了，一直没画新的。这种读数说明不了按键以后的事。
        在跑的游戏一定一直在画，所以画面上还在跑就直接这样判；画面上停着的，要看到过“这台电脑暂停着也一直画新画面”
        （clock.Pictures.in_pause）才这样判，不然停着没新画面会被当成卡住。"""
        pics = getattr(getattr(self, "clock", None), "pictures", None)
        return (pics is not None and r.same_s > OLD_PICTURE_S
                and (r.paused is False or pics.in_pause is True) and pics.flowing(time.perf_counter()))

    _in_menu = False
    _down = None                                              # 还没松的键：(键名, 什么时候按的, 平时按多久)

    _more = False                                             # 同一组里这一步后面还有别的步
    _hitched = False                                          # 这一组停下、步进的时候游戏卡过：超帧时写进日志，免得以为是按键的问题

    def _stalled(self, since, over_pause=False):
        """since 以后游戏卡过没有（clock.Pictures.stalled）；时钟说不出画面时刻就当没有。over_pause：这段里有停着的时候，
        只有停着也一直画新画面的电脑才分得出“卡了”和“停着没画”。"""
        pics = getattr(getattr(self, "clock", None), "pictures", None)
        return pics is not None and (pics.in_pause is True or not over_pause) and pics.stalled(since)

    def _hold(self, ms, *names):
        """键已经按下，至少按住 ms 毫秒。游戏每画一帧才看一次键盘，它正好卡一下、按下和松开都落在卡住的那一帧里，
        这一下就漏了，游戏接着跑。所以时钟说得出画面时刻的时候，要看到按下以后画的新画面才松（_let_go）：平时一共约 55 毫秒，
        卡多久就多按多久（最多 HOLD_STALL_S）。时钟说不出就按满 ms 松。多按的这一会儿不干等：先回去看停住没有（_settle），边看边松。
        不会多按一下：客户端在按下的那一帧执行，按住不放不会再执行（机器码，国服 2.7.81）。"""
        t0 = time.perf_counter()
        precise_sleep(ms)
        pics = getattr(getattr(self, "clock", None), "pictures", None)
        self._down = (names, t0, ms)
        self._let_go(force=pics is None or not pics.flowing(t0))

    def _let_go(self, force=False, quiet=False):
        """_hold 按着的键：看到按下以后画的新画面、按满 HOLD_STALL_S、或者 force，就松开；不然接着按着。
        系统拒绝松开时再试几次（_release_inputs），还松不开就抛 OSError 停下：键按着接着打，下一次按它游戏认不到。
        quiet：正在往外抛别的错，不拿这个盖掉它。"""
        if self._down is None:
            return
        names, t0, ms = self._down
        now = time.perf_counter()
        held = now - t0
        pics = None if force else self.clock.pictures
        # 停着时不画新画面的电脑（in_pause 是 False）等不来，照旧按满 ms 就松；还不知道（第一次暂停）就少等一会儿
        if pics is not None and pics.in_pause is not False and held < (HOLD_STALL_S if pics.in_pause else HOLD_UNSURE_S):
            last = pics.last()
            if ms >= HOLD_MS and last < t0 + PICTURE_LAG_S:   # 刚按下就出来的那几张是按之前就画好、排着队上屏的，不算
                return
            if ms < HOLD_MS and pics.in_pause and now - last > 0.06:
                return                                        # 要短按的电脑（按久了多跑）：明显卡住了才多按
        self._down = None
        err = None
        for name in names:
            try:
                self.inp.key_up(name)
            except OSError as e:
                err = e
        if err is not None and self._release_inputs() and not quiet:
            raise err
        if held > 0.1 and self._stalled(t0, over_pause=True):
            self.info["held_through_stall"] = self.info.get("held_through_stall", 0) + 1
            self.log(Detail(f"  按键时游戏卡了一下：按了 {held * 1000:.0f} 毫秒，等它画出新画面才松"))

    def _push(self, name):
        """按下一个键，按满 HOLD_MS 就回来；可能还按着，后面一定接着 _settle（它负责松）。"""
        if getattr(self.clock, "pictures", None) is None:
            self.inp.key(name)
            return
        self._let_go(force=True)
        self.inp.key_down(name)
        try:
            self._hold(HOLD_MS, name)
        except BaseException:
            self._down = None
            self._key_up_quiet(name)
            raise

    def _press(self, name):
        """按一下键，松开了才回来（技能、撤退、倍速键：后面不接 _settle 的用这个）。"""
        self._push(name)
        try:
            while self._down is not None:
                self._check_stop()
                self._let_go()
                time.sleep(0.001)
        finally:
            self._let_go(force=True, quiet=True)

    def _plain(self, r):
        """这张读数上是不是平常的战斗画面：True 是（右上角倍速键在）；False 不是（单位菜单开着、拿着卡、在选朝向，
        客户端这几种状态都把倍速键藏起来）；None 看不出来（时钟不看倍速键、不在战斗、画面是旧的）。"""
        if r.speed is None or not r.in_battle or self._old_picture(r):
            return None
        return r.speed != "hidden"

    def _wait_plain(self, want, ms):
        """等画面变成平常的（want=True）或者不是平常的（False）：连着两张都是才算，最多等 ms 毫秒。
        等到了 True，没等到 False，一直看不出来 None。不发输入。"""
        end, last_t, n, seen = time.perf_counter() + ms / 1000.0, None, 0, False
        while True:
            self._check_stop()
            r = self._read()
            if r.t != last_t:
                last_t, now = r.t, self._plain(r)
                seen = seen or now is not None
                n = n + 1 if now is want else 0
                if n >= 2:
                    return True
            if time.perf_counter() >= end:
                return False if seen else None
            self._next_reading(r)

    def _note_seal(self, r):
        """第一次读到印章条时做一次：记下来（之后退回费用条要停，_gate），界面缩放以时钟认出来的为准。
        不能只在锁定那一下看：开局第 0 帧印章条还没显示出来，时钟先按费用条读——真机 32 次实战里 25 次是这样开局的，
        其中一次界面缩放填错了，一直没被纠正（第二次全量审计 C01）。"""
        if r.source in MAIN:
            self._seal_seen = True
            self._seal_first = raw_frame(r)                   # 认开局用：扣掉时差调整的平移
            self._src0 = r.source
            self.info["clock_source"] = r.source
            get = getattr(self.clock, "ui_scaler", None)
            v = get() if get else None
            if v:
                self.info["clock_ui_scaler"] = v
                if abs(v * 100 - Hud(1, 1, self.s.ui_percent).e * 100) > 1:
                    self.log(f"注意：时钟认出游戏界面缩放是 {v * 100:.0f}%，设置里填的是 {self.s.ui_percent:g}%；按 {v * 100:.0f}% 算"
                             + ("（这之前的操作是按填的数算的，位置可能偏了；卡栏下一次部署前重新量）" if self.learned else ""))
                    self.s.ui_percent = v * 100
                    self.learned = False
        elif (r.source == "costbar_fallback" and not self._no_seal_said and r.frame >= NO_SEAL_FRAMES
              and has_seal_bar(self.axis.level_id)):
            self._no_seal_said = True
            self.log(f"注意：已经第 {r.frame} 帧了还没读到印章条，一直在按费用条估帧——画面分辨率、界面缩放不对时会这样，"
                     "帧可能不准，界面缩放也认不出来（照你填的算）")

    def target_of(self, frame):
        return frame + self.axis.offset + self.s.frame_offset - self._clock_shift

    def _hud(self, w, h):
        return Hud(w, h, self.s.ui_percent)

    def _shot(self):
        if self.grab is None:
            return None
        img = self.grab()
        if img is not None:
            self.size = (img.shape[1], img.shape[0])
        return img

    def _wh(self):
        if self.size is None:
            raise StepError("不知道游戏画面多大（没有截图）")
        return self.size

    # —— 时钟 ——
    def _wait_battle(self):
        self.state = "等战斗开始"
        t0 = time.perf_counter()
        last_note = 0.0
        seen = since = None                                   # 上一张读数；从什么时候起一直稳着
        while True:
            self._check_stop()
            r = self._read()
            self._status(frame=r.frame, source=r.source)
            if self.s.resume and time.perf_counter() - t0 > 5:
                raise Abort("续跑时没有锁定原局暂停画面，请手动核对")
            if self.s.again and "restart" in self.info and not (
                    r.in_battle and r.source in SURE and r.frame is not None
                    and 0 <= raw_frame(r) <= OPENING_FRAMES and time.perf_counter() - r.t <= self.s.fresh_s):
                raise Abort("重开后已失去刚确认的开局读数，不继续等下一局")
            if r.in_battle and r.frame is not None:
                # 刚关掉暂停菜单就点开始：时钟先闪一下第 0 帧（真机最长 0.18 秒），再从少几帧的地方爬回来（455 → 462，约 0.3 秒）。
                # 锁在那上面会停在“时钟帧跳了（0 → 455）”（真机 2026-12-12 两次）。等它稳住再锁；开局第 0 帧要站 1.4 秒，不耽误
                if seen is None or r.t > seen.t:
                    moved = 0 if seen is None else r.frame - seen.frame
                    if seen is None or moved and (r.paused is True or not 0 < moved <= (r.t - seen.t) * 30 * self.s.max_clock_speed + 2):
                        since = r.t
                    seen = r
                # 空费用条是否真是开局要看 0.5 秒，比运行中锁定时钟久。不能抢在 joined_midway 之前开打。
                if r.note == "checking_opening" or not (
                        r.source == "fake" or self.s.again or r.t - since >= (LOCK_STILL_S if r.paused is True else LOCK_RUN_S)):
                    time.sleep(0.01)
                    continue
                if r.note == "joined_midway":                 # 费用条一秒一格、每格一样：读数总在头 30 帧，看着像刚开局
                    raise Abort("这一关没有印章条，时钟要从开局数起；现在是半路接上的，不知道第几帧，这一局不打。"
                                "先让程序等着，再重新进这一关", "missed")
                self._last, self._frame_t = (r.frame, r.t), r.t
                self._armed = True
                self._src0 = r.source
                if r.source != "fake":
                    self._preflight(r)
                return r.frame
            seen = None
            if time.perf_counter() - last_note > 10:
                waited = f"已等 {time.perf_counter() - t0:.0f} 秒"
                self.log(Detail(f"等战斗开始……（时钟来源 {r.source}{'，' + r.note if r.note else ''}，{waited}）",
                                brief=f"等战斗开始……（{waited}）"))
                last_note = time.perf_counter()
            time.sleep(0.05)

    def _preflight(self, r):
        """时钟锁定后：记下来源。界面缩放、“一直没读到印章条”的提醒在 _note_seal（第一次读到印章条时）。"""
        self.info["clock_source"] = r.source
        self.log(Detail(f"时钟锁定：第 {r.frame} 帧，来源 {r.source}"))
        if r.source == "costbar_fallback" and has_seal_bar(self.axis.level_id):
            if r.note == "seal_not_seen_yet":                 # 开局头几帧印章条还没显示出来：正常，随后自己换成印章条
                self.log(Detail("  开局这一下印章条还没显示出来，先按费用条读；印章条一出来时钟自己换过去（每段运行的来源记在明细的 run_segments 里）"))
            else:
                self.log("注意：涤墨这类关卡本该读印章条，现在退回了费用条——画面分辨率、界面缩放不对时会这样，帧可能不准")
        self._note_seal(r)

    def _wait_until(self, frame):
        """运行中等到时钟读到 frame。到了就把这段运行的帧速记进日志（_end_segment）。"""
        last_none = None
        still_f, still_t, said_t = None, time.perf_counter(), None
        self._clock_back = self._clock_jump = None            # 步进、暂停中出的小幅倒退只记日志
        self._drop_speed_state()
        rechecks = 0
        while True:
            self._check_stop()
            self._waiting = not self._slow                    # 拿着卡在子弹时间里跳帧照旧停
            try:
                r = self._read()
            finally:
                self._waiting = False
            if self._clock_back is not None and self._slow:     # 拿着卡在子弹时间里：不另外按暂停，只记日志
                self._clock_back = None
            elif self._clock_back is not None or self._clock_jump is not None:
                rechecks += 1
                if rechecks > CLOCK_RECHECK_MAX:
                    raise Abort(f"等第 {frame} 帧时时钟已经跳动或倒退了 {rechecks} 次：时钟读数不可信，停下")
                at = self._recheck_clock(frame)
                if at is not None:
                    return at
                self._drop_speed_state()
                still_f, still_t, said_t = None, time.perf_counter(), None
                continue
            # 程序这时没按着暂停（游戏该在跑）：时钟说暂停、帧停住一会儿，就是玩家自己暂停的。第 0 帧是开局动画，不算；
            # 只看“说暂停”不够：选中单位的慢动作印章条也变暗，可帧还在慢慢走
            held = (not self._slow and r.paused is True and r.frame is not None and raw_frame(r) >= 1 and r.frame == still_f
                    and time.perf_counter() - still_t >= PLAYER_PAUSE_S)
            self._status(frame=r.frame, source=r.source, player_pause=held)
            if r.frame is not None:
                last_none = None
                if self._seg is None and raw_frame(r) >= 1 and r.paused is False and r.source in MAIN:
                    self._seg = (r.frame, r.t, r.source)     # 开局走起来就开始量：第 1 组也知道是不是二倍速
                if self.s.smart_speed and not self._slow and r.frame < frame:
                    self._smart_speed(r, frame)
                if r.frame >= frame:
                    self._end_segment(r)
                    return r.frame
                now = time.perf_counter()
                if r.frame != still_f:
                    still_f, still_t, said_t = r.frame, now, None
                elif now - still_t >= 10 and (said_t is None or now - said_t >= 10):   # 停帧时每 10 秒说一句（第四轮审计 F21）
                    said_t = now                              # 玩家自己暂停的：面板顶上标着〔主动暂停〕，停了多久只写日志文件（用户 2026-12-16）
                    self.log((Detail if r.paused is True else str)(f"时钟停在第 {r.frame} 帧已经 {now - still_t:.0f} 秒（{'暂停中' if r.paused else '没在走'}，来源 {r.source}），"
                             f"在等第 {frame} 帧；游戏暂停着的话手动取消暂停"
                             + ("" if has_seal_bar(self.axis.level_id) or r.paused else "。这一关要是不自然回费，费用条不动，数不了帧")))
            else:
                last_none = last_none or time.perf_counter()
                if time.perf_counter() - last_none > 5:
                    raise Abort(f"5 秒读不到时钟（来源 {r.source}：{r.note}）", "battle_over" if r.source == "idle" else "")
            self._next_reading(r)

    def _wait_opening(self):
        """自动接上的那一局（Settings.again），发第一个输入之前：要亲眼看到印章条从第 0～OPENING_FRAMES 帧露出来。
        开局动画里印章条还没显示，帧是费用条估的，原来那一局看不清时估出来也是 0（外部审计 2026-12-13 A04）。等的时候不发输入。"""
        t0 = time.perf_counter()
        while not self._seal_seen:
            self._check_stop()
            r = self._read()
            if r.frame is not None and raw_frame(r) > OPENING_FRAMES or time.perf_counter() - t0 > 5:
                raise Abort(f"自动接上以后没看到{self._bar_name}从头涨起来，拿不准是不是新的一局：不打。是的话手动点“开始”")
            time.sleep(0.004)
        if self._seal_first is None or self._seal_first > OPENING_FRAMES:
            raise Abort(f"自动接上以后{self._bar_name}一露出来就是第 {self._seal_first} 帧，不是刚开局：不打")

    def _wait_foreground(self, frame):
        """第一次发输入前：游戏不在前台就等用户点一下游戏窗口（之后再失去前台就停）。"""
        hwnd = getattr(self.inp, "hwnd", None)
        if hwnd is None:
            return
        from arkautoplay import winapi
        said = False
        while winapi.foreground() != hwnd:
            self._check_stop()
            r = self._read()
            if r.frame is not None and r.frame >= frame:
                raise Abort("到第一步的时间了，游戏窗口还不在前台", "focus")
            if not said:
                self.log("请点一下游戏窗口（游戏要在前台才发输入；之后切走就会自动停）")
                said = True
            time.sleep(0.05)

    def _settle(self, after, check_stop=True, occluded_ok=False, resumed=False):
        """看按键以后停住没有（_watch）；还按着的键边看边松，看出结果就松。"""
        try:
            got = self._watch(after, check_stop, occluded_ok, resumed)
        except BaseException:
            self._let_go(force=True, quiet=True)
            raise
        self._let_go(force=True)
        return got

    def _watch(self, after, check_stop, occluded_ok, resumed):
        """按暂停键之后确认状态。只看 after + settle_guard_ms 之后取的读数。
        返回 (帧, 状态)：状态 paused = 连续 settle_span_ms 帧不变且时钟没说在跑；running = 帧在涨或时钟说在跑；
        unknown = 超时也判断不了。check_stop=False 给“出错后把游戏停住”用（这时急停已经按了）。
        running 只数 after + RUN_SURE_MS 以后的读数，看到停着的画面就从头数：第三台电脑上按下暂停约 0.11～0.13 秒画面才停
        （真机 2026-12-14），以前松开后 0.08 秒看到一张“在跑”、下一张已经停了也判成在跑，补按的那一下反而把游戏放开，
        三次运行都停在这里。判晚了只是真没停住时多跑两三帧；判错了整局就断。
        resumed：刚按的是“继续”，本来就该在跑，看到在跑就算（下一组可能几帧以后就到）；反过来，看到停着要过了 RUN_SURE_MS
        才算没继续——早了看到的是继续以前的画面（2026-12-13 用真机延迟模拟整局查出，真机没见过）。
        occluded_ok（选中单位后用）：印章条被挡住的读数（orange_frozen）不看暂停图标，只看帧——队友费用尺在印章条被挡住、
        图标说在跑时按右下角费用条的走动往前推帧（ark_costruler/core/clock.py 的 ORANGE_FROZEN 一支，CostBarFallback.observe_step），
        所以帧连续 occluded_still_ms 不动 = 费用条没走 = 停着；帧在涨 = 真在跑。"""
        t_ok = after + self.s.settle_guard_ms / 1000.0
        t_sure = after + RUN_SURE_MS / 1000.0
        t_run, t_still = (t_ok, t_sure) if resumed else (t_sure, t_ok)
        # 单位菜单开着：慢动作里一帧约 0.18 秒，暂停键又可能被盖住（时钟就一直说停着），帧要不变得比一帧久才算停住
        still = MENU_STILL_S if self._in_menu else self.s.settle_span_ms / 1000.0
        deadline = after + self.s.settle_ms / 1000.0 + (still if self._in_menu else 0.0)
        hard = deadline + OLD_PICTURE_MAX_S
        last_t, first_f, run_f, cnt, first_t = None, None, None, 0, None
        last_f = None
        running_votes = 0
        info = self._settle_info = {"sources": set(), "moved": False, "occluded_still": False}   # 给调用方看
        while time.perf_counter() < deadline:
            if check_stop:
                self._check_stop()
            self._let_go()
            r = self._read()
            if r.t != last_t and r.t >= t_ok and self._old_picture(r):
                last_t = r.t                                  # 游戏卡着，看到的还是以前的画面：不算数，等它画出新的
                deadline = min(max(deadline, r.t + 0.3), hard)
            elif r.t != last_t and r.t >= t_ok:
                last_t = r.t
                info["sources"].add(r.source)
                occl = occluded_ok and r.source == "orange_frozen"   # 只有印章条被挡住时还有费用条能证明没走
                if r.frame is None:
                    first_f, cnt = None, 0
                else:
                    if last_f is not None and r.frame > last_f:
                        info["moved"] = True
                    last_f = r.frame
                    if r.paused is True and not occl:        # 这张已经停着：前面看到的“在跑”是暂停生效以前的
                        running_votes = 0
                        run_f = None
                    elif r.t >= t_run:
                        if run_f is not None and r.frame > run_f:
                            running_votes += r.frame - run_f
                        if r.paused is False and not occl:
                            running_votes += 1
                        if running_votes >= 2:
                            return r.frame, "running"
                        run_f = r.frame
                    span = max(still, self.s.occluded_still_ms / 1000.0) if occl else still
                    if r.t < t_still:
                        pass
                    elif r.frame == first_f and (r.paused is not False or occl):
                        cnt += 1
                        if cnt >= 2 and r.t - first_t >= span:
                            info["occluded_still"] = occl
                            return r.frame, "paused"
                    else:
                        first_f, first_t, cnt = r.frame, r.t, 0
            self._next_reading(r, 0.004)
        return last_f, "unknown"

    def _occluded_only(self):
        """上一次 _settle 只读到被挡住的印章条（orange_frozen：帧停在挡住前的值）、帧也没动：“在跑”只是暂停图标说的。
        这时按暂停键是瞎切换——游戏要是其实停着，按了反而会跑起来。"""
        info = getattr(self, "_settle_info", None) or {}
        src = info.get("sources") or set()
        return bool(src) and src <= set(COVERED) and not info.get("moved")

    def _pk(self):
        """暂停键给人看的名字。"""
        return {"space": "空格", "esc": "ESC"}.get(self.s.pause_key, self.s.pause_key.upper())

    def _usable(self, r, what):
        """一份读数能不能拿来放行新输入的硬条件：读得到帧、在战斗中、够新（fresh_s 内）；开始时读的是印章条、
        现在没退回费用条估算。不满足就停。简易模式也不放过这几条。返回这份读数。"""
        age = time.perf_counter() - r.t
        if r.frame is None or not r.in_battle or age > self.s.fresh_s:
            why = r.note or ("不在战斗" if not r.in_battle else ("读不到帧" if r.frame is None else f"读数 {age:.1f} 秒前的"))
            raise Abort(f"{what}前时钟读数不可用（来源 {r.source}：{why}），不发输入，停下")
        if self._src0 in MAIN and r.source == "costbar_fallback":
            raise Abort(f"{what}前时钟读不到{self._bar_name}、退回了费用条粗估（帧不可信），不发输入，停下")
        return r

    def _gate(self, what, paused_at=None):
        """发下一个新输入前核对状态（第三轮审计）：时钟读数有效、新鲜（fresh_s 内）、在战斗中；开始时读的是印章条、
        现在却退回了费用条估算也不行；给了 paused_at 还要求游戏停在这一帧（时钟没说在跑、帧没动）。
        不满足就停，不发这个输入。返回这次读数。"""
        self._check_stop()
        r = self._usable(self._read(), what)
        if (paused_at is not None and r.source in COVERED and r.frame == paused_at and r.paused is False
                and getattr(self, "_occl_still_at", None) != paused_at):
            f, st = self._settle(time.perf_counter(), occluded_ok=True)       # 印章条被挡住：当场按费用条确认帧没动（审计 F04）
            if st == "paused" and f == paused_at and self._settle_info.get("occluded_still"):
                self._occl_still_at = f
            r = self._usable(self._read(), what)              # 等了这一会儿以后重读的才是放行用的读数：同样要过硬条件（Dot 2026-12-11 B1）
        occl_ok = (r.source in COVERED and r.frame == paused_at
                   and getattr(self, "_occl_still_at", None) == paused_at)      # 选中后印章条被挡住、费用条确认没走
        if paused_at is not None and (r.paused is False or r.frame != paused_at) and not occl_ok:
            seen = f"时钟读到第 {r.frame} 帧{'、在跑' if r.paused is False else ''}，原来停在第 {paused_at} 帧"
            # 遮住条时只凭图标猜“在跑”不算数。满费也用 cost_covered，但这时图标说在跑、估计帧也已走过暂停帧。
            running = r.paused is False and (r.source not in COVERED or r.note == "dp_full" and r.frame > paused_at)
            if not self.s.simple or running:                  # 简易模式只放过“还停着、帧对不上”；游戏明确在跑时照样停：
                raise Abort(f"{what}前游戏不在暂停（{seen}），不发输入，停下")   # 这时发操作帧全是乱的，选中还会把暂停按反（审计 C03）
            self.log(Detail(f"  简易模式：{what}前{seen}；只记一笔，照做"))
            if paused_at == self._cur:                        # 之后按时钟现在读到的帧算
                self._cur = r.frame
        return r

    def _pause_if_running(self):
        """成对动作（取消暂停 → 再暂停）做到一半停下以后：只有游戏窗口还在前台、刚读到新鲜的战斗读数、明确在跑时，
        才补按一次暂停键（越过急停和甩角，不越过前台），再确认结果；否则不发任何新输入（输入层已经松开按着的键），
        日志如实写状态。"""
        self._may_pause_on_error = False  # 成对动作自行收尾，异常处理不能再按一次
        blocked = getattr(self.inp, "blocked", None)
        why = blocked(force=True) if blocked is not None else None
        if why:
            self.log(f"  中途停下：{why}，没补按暂停——游戏可能还在跑，请手动暂停")
            return
        try:
            f, st = self._settle(time.perf_counter(), check_stop=False)
            r = self._read()
            fresh = r.frame is not None and r.in_battle and time.perf_counter() - r.t <= self.s.fresh_s
            if st == "running" and self._occluded_only():
                self.log(f"  中途停下：时钟读不到帧（{self._bar_name}被挡住，帧停在 {f}），只有暂停图标说在跑，没补按暂停——请手动检查游戏是不是在跑")
            elif st == "running" and fresh:
                self.inp.key(self.s.pause_key, force=True)
                f2, st2 = self._settle(time.perf_counter(), check_stop=False)
                self.log(f"  中途停下时游戏在跑（第 {f} 帧），补按了一次{self._pk()}："
                         + (f"停住了（第 {f2} 帧）" if st2 == "paused" else f"没确认停住（{st2}），请手动检查"))
            elif st == "paused":
                self.log(Detail(f"  中途停下时游戏停着（第 {f} 帧），没补按"))
            else:
                self.log(f"  中途停下时判断不了游戏状态（{st}{'' if fresh else '，读数不新鲜'}），没补按——请手动检查游戏是不是在跑")
        except Exception as e:  # noqa: BLE001
            self.log(f"  补按暂停没成功（{e}）：游戏可能还在跑，请手动暂停")

    def _pause_now(self):
        """确保游戏暂停，返回暂停在第几帧。已经暂停就不按暂停键；时钟读数不可用、不在战斗就不按、停下。"""
        r = self._gate("暂停")
        t = time.perf_counter()
        self._pressed_pause = r.paused is not True              # 这次真按了暂停键（量提前量只用这种）
        if r.paused is not True:
            self._push(self.s.pause_key)
            t = time.perf_counter()
        f, st = self._settle(t)
        self._hitched = self._pressed_pause and self._stalled(t - 0.2)
        if st == "running" and self._pressed_pause and not self._occluded_only():
            # 这一下游戏没认到，或者人正好也按了一下（真机 2026-12-18 16:10：停了约 0.05 秒又跑起来，以前这一局就断在这里）。
            # 再按一次；晚了几帧由后面的超帧检查管，不算进提前量
            self.log(Detail(f"  按了{self._pk()}游戏还在跑（第 {f} 帧），再按一次", brief="  暂停那一下没停住，再按一次"))
            self.info["pause_again"] = self.info.get("pause_again", 0) + 1
            self._pressed_pause = False
            self._push(self.s.pause_key)
            f, st = self._settle(time.perf_counter())
        if st == "paused":
            return f
        if r.paused is True:
            raise Abort("时钟说游戏暂停着，可帧还在变：时钟读数不可信，停下")
        raise Abort(f"按了{self._pk()}，时钟没显示暂停（游戏可能没收到按键：游戏以管理员身份运行？中文输入法开着？），停下")

    def _resume(self):
        """按暂停键继续，并看到时钟在走。按之前核对游戏还停在原来那帧（已经在跑就停下、不按，免得反而暂停）。
        之后这段运行的帧速只记进日志（info.run_segments），不据此停或按键。"""
        self._gate("继续", paused_at=self._cur)
        self._push(self.s.pause_key)
        self._occl_still_at = None
        f, st = self._settle(time.perf_counter(), resumed=True)
        if st == "paused" and f == self._cur:
            r = self._read()
            if r.paused is True and r.frame == f and r.source in SURE and self._plain(r):
                # 平常画面、暂停键还是停着的样子、帧一点没动：这一下游戏没认到，再按一次。单位菜单开着（慢动作）不走这里
                self.log(Detail(f"  按了{self._pk()}继续，游戏还停在第 {f} 帧，再按一次"))
                self.info["resume_again"] = self.info.get("resume_again", 0) + 1
                self._push(self.s.pause_key)
                f, st = self._settle(time.perf_counter(), resumed=True)
        why = None
        if st == "running" and self._occluded_only():
            # 印章条正好被挡住（真机 2026-12-12：继续那一下有爆炸特效盖在印章条上，0.09 秒后就读回来了，游戏一直在跑，
            # 以前在这里直接停下）。多看一会儿：帧动了、或者印章条回来并且说在跑，就是跑起来了。
            if not self._wait_occluded_resume(f):
                # 还是看不出来：不停。这时没有输入要发；游戏要是真停着，等下一组那里每 10 秒会说一句。
                self.log(f"  按了{self._pk()}继续，{self._bar_name}被挡住、帧停在 {f} 没动，只有暂停图标说在跑：没法确认游戏跑起来了；"
                         f"不停，接着等下一组（游戏要是真停着，手动按一下{self._pk()}）")
        elif st != "running":
            why = f"按了{self._pk()}继续，没能确认游戏正常运行（{st}，第 {f} 帧）"
        if why and not self.s.simple:
            # 菜单开着时游戏可能在慢动作，时钟仍显示暂停。只改停下原因，不重按。
            steps = self.report[-1]["steps"] if self.report else []
            why += "，程序停下"
            if steps and steps[-1].get("menu_after_diff", -1) >= self.s.menu_diff_limit:
                why += "。请先看单位菜单是否还开着，游戏可能在慢动作"
            raise Abort(why)
        if why:                                               # 简易模式：不停，接着等下一组的帧；游戏真停着时等待那里每 10 秒会说一句
            self.log(f"  简易模式：{why}；不停，接着等下一组（游戏要是真停着，手动按一下{self._pk()}）")
        r = self._read()
        if r.frame is not None:
            self._seg = (r.frame, r.t, r.source)

    # —— 拿取（用户 2026-12-16）：拿起卡 / 点住单位，子弹时间一直到下一组；到了先暂停、拿着步进到帧，放下（卡再点一下卡，单位点空白处），直接做下一组 ——
    # 子弹时间里时钟也说“暂停”（印章条变暗），帧还在慢慢走：这三步都只看帧动没动，不看时钟的暂停标志。
    def _take(self, st, rec):
        """暂停中拿起卡（点一下卡）或选中格子上的单位。之后游戏还停着，run 里按继续进子弹时间。"""
        w, h = self._wh()
        kind = st.take_kind()
        rec["take"] = kind
        self._take_card_at = None
        if kind == "tile":                                    # 场上的单位：和技能 / 撤退一样一瞬间取消暂停去点（暂停中点不中）
            p = CAM.Projector(self.stage, w, h).tile(st.col, st.row)
            f = self._select_unit(p)
            rec["click_at"] = [round(p[0]), round(p[1])]
            if f is not None:
                rec["select_frame"] = f
                if self._cur is not None and f != self._cur:
                    self.log(Detail(f"  选中单位时游戏走了 {f - self._cur} 帧（{self._cur} → {f}）"))
                    self._cur = f
                    if 0 <= self.s.max_late < f - self._target:
                        raise Abort(f"选中单位后已经超过目标帧 {f - self._target} 帧，停下", "late")
            self._check_taken(rec)
            return
        img = self._shot()
        if img is None and self.grab is not None:
            raise StepError("拿取前没截到卡栏，无法核对卡位")
        hud = self._hud(*self._wh())
        self.bar.at(self._cur)
        if kind == "slot":
            slot, cw, how = self._written_slot(st, img)
        else:
            if self.s.simple:
                raise StepError(f"简易模式拿卡要写卡位，第 {st.line} 行（{self._step_text(st)}）没写")
            slot, cw, how = self._find_card(st.card, img)
        if slot is None:
            raise StepError(f"卡栏上找不到 {self._name(st.card)}（召唤物用完、主人还没上场，或者“卡栏:”写得不对）")
        a = hud.card_center(slot, cw)
        if not (0 <= a[0] < hud.w and 0 <= a[1] < hud.h):
            raise StepError(f"第 {st.line} 行要拿的卡在画面外，没按卡")
        self.inp.move(*a)
        self._sleep(30)
        self._gate("拿卡", paused_at=self._cur)
        self._tap_card(a)                                     # 点一下：卡拿在手上，镜头转侧视（不拖，不会放下）
        self._sleep(self.s.hold_wait_ms)
        self._take_card_at = a
        rec.update(card_slot=slot, card_how=how, card_at=[round(a[0]), round(a[1])],
                   card_width=None if cw is None else round(float(cw), 1))
        self._check_taken(rec)

    def _tap_card(self, a):
        """原地点一下卡：按住 TAP_HOLD_S 再松开。按下和松开挨着发会落在游戏的同一个渲染帧里，
        按键在这种情况下已知会漏（DEVELOPMENT.md“按键怎么被游戏读到”），鼠标没有证据说不会，和别处的点击一样按住。"""
        self.inp.down(*a)
        time.sleep(TAP_HOLD_S)                                # 这时游戏停着，多按一会儿不占帧；急停由下面的 up 处理
        self.inp.up(*a)

    def _side_view(self):
        """现在是不是侧视（拿着卡、点住单位）：侧视时右上角倍速键不显示（用户 2026-12-17 截图，vision.speed_shown）。
        时钟看得到就问时钟，不另截图；没有截图（离线演练）返回 None。"""
        plain = self._plain(self._read())
        if plain is not None:
            return not plain
        img = self._shot()
        if img is None:
            return None
        h, w = img.shape[:2]
        shown, _ = V.speed_shown(img, self._hud(w, h))
        return not shown

    def _check_taken(self, rec):
        """拿完看一眼：倍速键还在 = 没进侧视，可能没拿起来。只提醒，不停（用户 2026-12-17 同意）。"""
        sv = self._side_view()
        rec["take_side_view"] = sv
        if sv is False:
            self.log(Detail("  拿取以后右上角倍速键还在（没进侧视）：可能没拿起来，照样接着跑",
                            brief="  拿取以后没看到侧视：可能没拿起来"))

    def _resume_take(self, cur):
        """拿着继续：按一下暂停键，游戏进子弹时间。等最多 TAKE_RESUME_S 看到帧往前走；没看到只写日志、接着等下一组
        （子弹时间走得慢；游戏真停着的话等下一组那里每 10 秒说一句）。这段慢动作不拿来估倍速。"""
        self._gate("继续（拿着）", paused_at=cur)
        self._press(self.s.pause_key)
        self._seg = None
        self._slow = True
        t_end = time.perf_counter() + TAKE_RESUME_S
        while time.perf_counter() < t_end:
            self._check_stop()
            r = self._read()
            if r.frame is not None and r.frame > cur:
                self.log(Detail(f"  拿着继续了：子弹时间，第 {cur} → {r.frame} 帧"))
                return
            time.sleep(0.01)
        self.log(f"  拿着按了{self._pk()}继续，{TAKE_RESUME_S:g} 秒没看到帧走（第 {cur} 帧）；接着等下一组")

    def _pause_take(self):
        """子弹时间里到点了：按一下暂停键，帧连着 TAKE_STILL_S 不动才算停住（时钟的暂停标志这时不可信）。
        TAKE_PAUSE_MAX_S 内停不住就停下。不算进提前量（慢动作里的暂停延迟和平时不一样）。"""
        self._gate("暂停（拿着）")
        self._press(self.s.pause_key)
        self._pressed_pause = False
        t0 = time.perf_counter()
        last_f, since, last_t = None, None, None
        while time.perf_counter() - t0 < TAKE_PAUSE_MAX_S:
            self._check_stop()
            r = self._read()
            # 用不同截图的取样时刻计时。长时间卡在同一张图上，不能说明游戏停住了。
            if (r.frame is None or not r.in_battle or r.t < t0 + self.s.settle_guard_ms / 1000.0
                    or time.perf_counter() - r.t > self.s.fresh_s):
                last_t = None
            elif r.t != last_t:
                if last_t is None or not 0 < r.t - last_t <= self.s.fresh_s or r.frame != last_f:
                    last_f, since = r.frame, r.t
                elif r.t - since >= TAKE_STILL_S:
                    self._slow = False
                    return r.frame
                last_t = r.t
            time.sleep(0.01)
        raise Abort(f"拿着到点按了{self._pk()}，{TAKE_PAUSE_MAX_S:g} 秒内没确认游戏停住，停下")

    def _release_take(self, cur):
        """暂停中解除拿取，镜头回到普通视角（用户 2026-12-17 实测）。是不是还在侧视看右上角倍速键（_side_view）：
        - 拿的是卡栏的卡：点空白处放不下，要再点一下卡。点拿卡时的位置：卡栏没变就是同一张，一下放下；拿着期间卡栏变了
          （单位撤退、阵亡，卡插进来），那个位置换成了别的卡，点一下变成拿着它（冷却中的卡也拿得起来，用户截图），
          倍速键还没回来就在同一处再点一下；
        - 点住的是场上单位：点空白处关掉单位面板，点在右边贴边、卡栏两倍高的地方（take_release_point 的说明）。
          暂停中点场上单位选不中，所以点到单位上也不会选中它。
        点完还在侧视就停下（游戏留在暂停）：拿着东西接着部署、开技能会点错。没有截图（离线演练）就不核对。
        返回点完以后停在第几帧。"""
        self._slow = False
        a, self._take_card_at = self._take_card_at, None
        size = self._wh()
        if self.grab is not None and self._shot() is None:
            raise StepError("放下前没截到图，无法核对位置")
        self._gate("放下拿着的", paused_at=cur)
        if a is not None:
            what = f"点一下拿卡的位置 ({round(a[0])},{round(a[1])})"
            for n in (1, 2):
                # 两步之间可能经过很久。第一次点之前和重试之前都按最新画面核对原来的落点。
                if self._wh() != size or not (0 <= a[0] < size[0] and 0 <= a[1] < size[1]):
                    raise StepError("拿卡期间画面大小变了，无法按原位置放下")
                if n == 2:
                    self._gate("再次放下拿着的卡", paused_at=cur)
                self.inp.move(*a)
                self._sleep(30)
                self._tap_card(a)
                self._sleep(TAKE_RELEASE_WAIT_MS)
                sv = self._side_view()
                if sv is not True:
                    break
                if n == 1:
                    self.log(Detail("  点了一下还在侧视：卡栏变过，这个位置换成了别的卡，再点一下"))
                    what = f"点了两下拿卡的位置 ({round(a[0])},{round(a[1])})"
        else:
            w, h = self._wh()
            p = take_release_point(self._hud(w, h))
            self.inp.click(*p)
            self._sleep(TAKE_RELEASE_WAIT_MS)
            sv = self._side_view()
            what = f"点空白处 ({round(p[0])},{round(p[1])})"
        if sv is None and self.grab is not None:
            raise StepError(f"{what}以后没截到图，无法确认是否已放下")
        if sv is True:
            raise StepError(f"{what}以后还在侧视（右上角倍速键没出来），没放下拿着的东西")
        r = self._gate("放下以后", paused_at=cur)
        self.log(Detail(f"  {what}放下" + ("（没截图，没核对）" if sv is None else "") + f"，停在第 {r.frame} 帧"))
        return r.frame

    def _wait_player(self, at, note=""):
        """轴里的“暂停”：游戏停在第 at 帧，程序不按继续，等玩家自己在游戏里继续（看到帧往前走）。
        和玩家中途自己按暂停一样：等多久都行，急停照样管用；不发任何输入。读不到时钟不算数（窗口最小化、被挡住），
        只有时钟说不在战斗了连着 5 秒才停（这一局没了）；帧倒退（重开、退出）照旧由 _read 停下。返回明细里记的那一笔。
        note：轴里这个暂停写的备注，送给小窗的状态行（用户 2026-12-22）。"""
        self.state = "暂停中"
        self._status(frame=at, player_pause=True, pause_note=note)
        self.log(f"  已暂停在第 {at} 帧：在游戏里按{self._pk()}继续，程序接着往下打")
        t0 = time.perf_counter()
        idle_since, faked = None, False
        while True:
            self._check_stop()
            r = self._read()
            # 暂停中尺子修正一帧，或者印章被挡住、临时退回费用条，都不能当成玩家按了继续。
            moved = (r.frame is not None and r.frame > at and r.paused is False and r.in_battle
                     and time.perf_counter() - r.t <= self.s.fresh_s and r.source not in COVERED
                     and not (self._src0 in MAIN and r.source == "costbar_fallback"))
            self._status(frame=r.frame, source=r.source, player_pause=not moved, pause_note=note if not moved else "")
            if moved:
                break
            if r.source == "fake" and not faked and time.perf_counter() - t0 > DRY_PLAYER_S:   # 离线演练没有玩家：装作玩家停一会儿再继续
                faked = True                                   # 只拨一次
                self.log(Detail(f"  离线演练：装作玩家，{DRY_PLAYER_S:g} 秒后继续"))
                self.clock.toggle_pause()                      # 直接拨假时钟，不是程序发的输入
                continue
            if r.frame is None and r.source == "idle":
                idle_since = idle_since or time.perf_counter()
                if time.perf_counter() - idle_since > 5:
                    raise Abort(f"等玩家继续时这一局没了（时钟说不在战斗：{r.note}）", "battle_over")
            else:
                idle_since = None
            time.sleep(0.01)
        waited = time.perf_counter() - t0
        self.log(Detail(f"  玩家继续了：时钟读到第 {r.frame} 帧（来源 {r.source}），停了 {waited:.1f} 秒",
                        brief="  继续了，程序接着往下打"))
        self._seg = (r.frame, r.t, r.source)                  # 这段运行从玩家继续那一下算（_end_segment 估倍速用）
        return {"at": at, "resumed_frame": r.frame, "waited_s": round(waited, 1)}

    def _recheck_clock(self, frame):
        """等下一组时时钟小幅倒退或往前跳了（_read）：暂停游戏，以停住以后读到的帧为准，不停程序、也不等人（用户 2026-12-22）。
        停住的帧离下一组还远：自动按继续，接着等第 frame 帧；已经很近（和 run 里两组挨得近时同一条规矩）或者过了：
        返回停在第几帧，由 run 照常步进过去、超帧照常停。暂停那一下照旧要过 _gate、_settle 的核对，读数不可用、停不住都会停。
        往前跳的，停住以后还读到跳过去的帧（比跳之前那一帧加上经过的时间多出一截）就停下，不接着打：真机时钟记录里有的两次跳
        （2111 → 2129、3845 → 3867）跳之前数的都是对的，跳完一直多 18、22 帧，照它接着打后面每一组都会早这么多。"""
        back, jump = self._clock_back, self._clock_jump
        self._clock_back = self._clock_jump = None
        lf, f = (back or jump)[:2]
        what = "倒退了" if back else "跳了"
        prev = self.state
        self.state = "核对时钟"
        self._status(frame=f, warn=f"时钟{what}，暂停核对")    # 小窗 Auto 变琥珀色 Warning，游戏恢复运行再变回来（用户 2026-12-22）
        t0 = time.perf_counter()
        at = self._pause_now()
        self._seg = None                                      # 这段里时钟改过读数，不拿来估倍速
        self.info.setdefault("clock_back_pauses" if back else "clock_jump_pauses", []).append(
            {"from": lf, "to": f, "at": at, "trigger": frame})
        if jump:
            most = lf + int((t0 - jump[2] + JUMP_STOP_S) * 60) + JUMP_SLACK
            if at > most:
                raise Abort(f"时钟帧跳了（{lf} → {f}），暂停以后还是读到第 {at} 帧（按经过的时间最多到第 {most} 帧）："
                            "时钟读数不可信，停下")
        if frame + self.lead - at <= max(self.lead + self.s.lead_margin, self.s.near_frames):
            self.log(f"  时钟{what}（{lf} → {f}），暂停核对停在第 {at} 帧，离下一组很近：直接做下一组")
            self.state = prev
            return at
        self._cur = at
        self._resume()
        self.state = prev
        self.log(f"  时钟{what}（{lf} → {f}），暂停核对停在第 {at} 帧，离下一组还有 {frame + self.lead - at} 帧：自动继续")

    def _smart_speed(self, r, trigger):
        """智能倍速（用户 2026-12-22）：等下一组、游戏在跑时，离下一次按暂停（trigger）多于 speed_up_frames 帧切 2X，
        剩 speed_back_frames 帧以内切回 1X，中间不动。按游戏自己的倍速键（和暂停、技能一样从游戏设置读）。
        现在是几倍速、切成了没有，只看右上角倍速键（vision.speed_state），不看时钟走得快慢（用户 2026-12-22：时钟是量出来的，会错）。
        倍速键不显示是侧视（拿着卡、点住单位）：这时 1X、2X 一样慢，也按不到，不按也不判。
        时钟的截图里带着倍速键（Reading.speed），直接用，不另截图。时钟不看倍速键时才自己截，只在要判的时候截
        （还不知道现在几倍速、要切、刚按了等确认），最多每 SPEED_LOOK_S 秒一张。
        按了以后 SPEED_AGAIN_S 秒，右上角清清楚楚还是原来的倍速，就是那一下没认到，再按，一共最多 SPEED_PRESSES 下：每次都看着
        右上角按，按多了也会再按回来。认不出的时候不补按。SPEED_CONFIRM_S 秒还没切成，这一局不再自动切，写日志让人看一眼。"""
        if self.speed_off:
            return
        now = time.perf_counter()
        live = r.speed is not None
        if live and self._old_picture(r):
            return                                            # 游戏卡着，看到的是以前的画面
        p = self._spd
        if p is None:
            p = self._spd = {"pending": None, "next": 0.0, "unknown": 0}
        left = trigger - r.frame
        want = 2 if left > self.s.speed_up_frames else 1 if left <= self.s.speed_back_frames else None
        pending = p["pending"]                                # (想要几倍速, 第一下什么时候按的, 最近一下, 按了几下)
        if live and pending is None and r.speed in (1, 2):
            self.speed_now = r.speed                          # 人自己切了也马上知道
        if pending is None and self.speed_now is not None and want in (None, self.speed_now):
            return
        if not live and now < p["next"] or (pending is not None and r.t - pending[2] < SPEED_SETTLE_S):
            return
        if not (r.paused is False and r.in_battle and r.source in SURE and now - r.t <= self.s.fresh_s):
            return
        p["next"] = now + SPEED_LOOK_S
        st, seen = (None if r.speed == "unknown" else r.speed, "时钟没给") if live else self._speed_icon()
        if st == "hidden":
            return
        if st is None:
            p["unknown"] += 1
            if p["unknown"] == 1:
                self.log(Detail(f"  智能倍速：第 {r.frame} 帧右上角倍速键认不出是 1X 还是 2X（亮像素 {seen}），先不按"))
            if pending is not None and now - pending[1] > SPEED_CONFIRM_S:
                self._speed_failed(pending[0], r, left, "右上角倍速键认不出")
            return
        self.speed_now = st
        if pending is not None:
            if st == pending[0]:
                p["pending"] = None
                self.info["speed_switches"][-1].update(confirmed=r.frame)
                self.log(Detail(f"  智能倍速：第 {r.frame} 帧右上角是 {st}X 了，离下一次暂停 {left} 帧"))
            elif now - pending[1] > SPEED_CONFIRM_S:
                self._speed_failed(pending[0], r, left, f"右上角一直是 {st}X")
            elif now - pending[2] > SPEED_AGAIN_S and pending[3] < SPEED_PRESSES:
                self._gate("切倍速")
                self._press(self.s.speed_key)
                p["pending"] = (pending[0], pending[1], time.perf_counter(), pending[3] + 1)
                self.info["speed_switches"][-1]["presses"] = pending[3] + 1
                self.log(Detail(f"  智能倍速：第 {r.frame} 帧右上角还是 {st}X，那一下没认到，再按一次"))
            return
        if want is None or st == want:
            return
        self._gate("切倍速")
        self._press(self.s.speed_key)
        t = time.perf_counter()
        p["pending"] = (want, t, t, 1)
        self.info.setdefault("speed_switches", []).append({"at": r.frame, "to": want, "left": left})
        self.log(Detail(f"  智能倍速：第 {r.frame} 帧右上角是 {st}X，按 {self.s.speed_key.upper()} 切 {want}X（离下一次暂停 {left} 帧）"))

    def _drop_speed_state(self):
        """换一段重新等（新的一组、暂停核对以后）：刚按的倍速键还没看到结果的话，现在是几倍速就不知道了，重新看。"""
        if (self._spd or {}).get("pending"):
            self.speed_now = None
        self._spd = None

    def _speed_in_pause(self, cur):
        """开着智能倍速，停下来要步进了，右上角还是 2X（没来得及切回来、这一局从 2X 开局）：趁停着切回 1X 再步进，
        时间不走，不赶。按了没变就算了，照二倍速步进（间隔减半）。
        依据：倍速键的点击不看是不是暂停，暂停中改的倍速存起来、继续时生效（机器码，国服 2.7.81）。没在真机上验证。"""
        if not self.s.smart_speed or self.speed_off or self.info.get("speed_in_pause") == "没用":
            return
        for n in range(SPEED_PRESSES):
            r = self._read()
            st = r.speed if r.speed is not None else self._speed_icon()[0]
            if st != 2:
                break
            self._gate("切回 1X", paused_at=cur)
            self._press(self.s.speed_key)
            pressed = time.perf_counter()
            while time.perf_counter() - pressed < 2 * SPEED_AGAIN_S:
                self._sleep(30)
                r = self._read()
                st = (r.speed if r.t - pressed >= SPEED_SETTLE_S and not self._old_picture(r) else None) if r.speed is not None \
                    else self._speed_icon()[0]
                if st == 1:
                    self.speed_now, self._fast = 1, False
                    self.info["speed_in_pause"] = self.info.get("speed_in_pause", 0) + 1
                    self.log(Detail(f"  智能倍速：停在第 {cur} 帧时还在 2X，趁暂停切回 1X"))
                    return
        else:
            self.info["speed_in_pause"] = "没用"
            self.speed_now, self._fast = 2, True
            self.log(Detail(f"  智能倍速：停在第 {cur} 帧时还在 2X，暂停中按了 {SPEED_PRESSES} 下倍速键没切回来，照二倍速步进"))

    def _speed_icon(self):
        """自己截一张看右上角倍速键：1 / 2 / "hidden"（侧视）/ None（认不出、没有截图）。时钟不看倍速键时才用。"""
        img = self._shot()
        if img is None:
            return None, None
        h, w = img.shape[:2]
        return V.speed_state(img, self._hud(w, h))

    def _speed_failed(self, want, r, left, seen):
        self.speed_off = f"按了倍速键 {SPEED_CONFIRM_S:g} 秒没看到切到 {want}X（{seen}）"
        self._spd["pending"] = None
        self.info["speed_switches"][-1].update(failed=r.frame)
        self.info["speed_off"] = self.speed_off
        self.log(f"注意：智能倍速{self.speed_off}，这一局不再自动切倍速（再按可能把切成了的又切回去）。"
                 f"看一眼游戏右上角是 1X 还是 2X" + (f"；离下一次暂停只剩 {left} 帧，要是还在 2X，这一组可能超帧" if want == 1 else ""))

    def _wait_occluded_resume(self, f):
        """按了继续以后印章条被挡住、帧没动：最多等 RESUME_OCCLUDED_WAIT_S，看到帧往前走（费用条推的或印章条读回来的），
        或者印章条读回来并且说在跑，返回 True；一直看不出来返回 False。不发任何输入。"""
        deadline = time.perf_counter() + RESUME_OCCLUDED_WAIT_S
        while time.perf_counter() < deadline:
            self._check_stop()
            r = self._read()
            if r.frame is not None and (r.frame > f or (r.source not in COVERED and r.paused is False)):
                return True
            time.sleep(0.004)
        return False

    def _end_segment(self, r):
        """一段运行（继续 → 下一次暂停前）结束：记下来源、时间、帧增量和帧速，供真机校准（菜单慢动作等）。
        只有一处用它影响执行：按这一段的平均速度估计是不是二倍速（_fast），决定下面步进等多久。量的是刚结束的这一段，不是读游戏的倍速开关。
        时钟的截图里认得出倍速键时，就用这一张上看到的倍速（Reading.speed）：刚切过也马上知道，不用等量够一段。
        时钟不看倍速键、开着智能倍速时，用智能倍速最后看到的。都没有（认不出、刚按还没确认、不再切了）才按帧速判。"""
        if self._seg is None or r.frame is None:
            return
        f0, t0, s0 = self._seg
        self._seg = None
        dt = r.t - t0
        if dt > 0:
            fps = (r.frame - f0) / dt
            self.info.setdefault("run_segments", []).append(
                {"from": f0, "to": r.frame, "seconds": round(dt, 3), "fps": round(fps, 1),
                 "source": s0 if s0 == r.source else f"{s0}→{r.source}"})
            if r.speed in (1, 2) and not self._old_picture(r):
                if self._fast != (r.speed == 2):
                    self._fast = r.speed == 2
                    self.log(Detail(f"  第 {r.frame} 帧右上角是 {r.speed}X：步进间隔{'减半' if self._fast else '照旧'}",
                                    brief="  游戏在二倍速：比一倍速容易超 1 帧，要紧的地方切回 1X 更稳"
                                    if self._fast and not self.s.smart_speed else None))
            elif self.s.smart_speed and self.speed_now in (1, 2) and not self.speed_off and not (self._spd or {}).get("pending"):
                self._fast = self.speed_now == 2
            elif dt >= FAST_SEGMENT_S and "fake" not in (s0, r.source) and self._fast != (fps >= FAST_SEGMENT_FPS):   # 离线演练的假时钟可以加速，不算
                self._fast = not self._fast
                if self._fast:
                    self.log(Detail(f"  第 {f0}–{r.frame} 帧这一段游戏每秒走了 {fps:.0f} 帧（一倍速是 30）：按二倍速算，步进间隔减半。"
                                    f"二倍速比一倍速容易超 1 帧，要紧的地方切回 1X 更稳",
                                    brief="  游戏在二倍速：比一倍速容易超 1 帧，要紧的地方切回 1X 更稳"))
                else:
                    self.log(Detail(f"  第 {f0}–{r.frame} 帧这一段每秒 {fps:.0f} 帧：按一倍速算，步进间隔照旧"))

    def _gap_now(self):
        """这一次步进实际等多久。二倍速下同样的时间游戏走两倍的帧，25 毫秒就是一帧半，所以减半（真机 2026-12-13：
        二倍速 47 组里 8 组超；模拟里减半以后 120 帧以上的电脑从约 10% 降到 3% 以下）。"""
        if self._in_menu:                                     # 单位菜单开着：不管几倍速，游戏都按 0.2 倍走
            return self.gap * SLOW_MENU
        return max(self.gap / 2 if self._fast else self.gap, self.s.min_gap_ms)

    def _tap_step(self):
        """取消暂停 → 跑 gap 毫秒 → 暂停。two_keys：ESC 按下取消暂停、暂停键按下再暂停，两个键最后一起松开，
        第二下不用等第一下松开（参考帧操小助手的过帧做法）。
        暂停键按下后按住 self.hold 毫秒再松开（见 __init__；游戏正好卡住时多按一会儿，见 _hold）。按多久两头都吃过亏：
        - 30 毫秒：第三台电脑（144 帧垂直同步）按 30 毫秒时每步折算约 61 毫秒，按 15.5 毫秒时约 49 毫秒。
          短按样本少，间隔也有变化。研究项目读的客户端在按下时执行，外部转发是否晚到没实测。
        - 8 毫秒：另一台电脑（120 帧，一个渲染帧 8.33 毫秒）483 次步进里有 8 次补按，游戏接着跑了三四帧，
          6 次长运行每次都因此超了 3～4 帧停下。游戏每个渲染帧看一次键盘，按下和松开落在同一帧里就看不到（客户端机器码）。
        第二下照样查前台、急停、甩角；被拦下（或系统报错）时交给 _pause_if_running：只在条件都满足时补按一次暂停。"""
        gap = self._gap_now()
        self.last_gaps.append(round(gap, 1))
        if self.s.step_mode == "two_keys":
            try:
                self.inp.key_down(self.s.unpause_key, tap=True)
                self.last_keys.append([round(time.perf_counter(), 4)])
                precise_sleep(gap)
                self.inp.key_down(self.s.pause_key, tap=True)
                self.last_keys[-1].append(round(time.perf_counter(), 4))
                self._hold(self.hold, self.s.unpause_key, self.s.pause_key)
            except (OSError, Abort, KeyboardInterrupt):
                self._down = None
                self._key_up_quiet(self.s.unpause_key)       # 先松开按着的键，再决定补不补暂停（审计 F07）
                self._key_up_quiet(self.s.pause_key)
                self._release_inputs()
                self._pause_if_running()
                raise
            finally:
                if self._down is None:                       # 不然接着按着，由后面的 _settle 松（_hold）
                    self._key_up_quiet(self.s.unpause_key)
                    self._key_up_quiet(self.s.pause_key)
        else:
            self.inp.key(self.s.pause_key, hold_ms=self.hold)
            try:
                precise_sleep(gap)
                self.inp.key(self.s.pause_key, hold_ms=self.hold)
            except (OSError, Abort, KeyboardInterrupt):
                self._release_inputs()
                self._pause_if_running()
                raise

    def _release_inputs(self):
        """原地松开输入层按着的键和鼠标（不移动、不发新按下）；松开出错不再往外抛。
        没松开成的（系统一直拒绝）写进日志、返回；输入层还记着它们，下次清理和整次运行结束时再试（Dot 2026-12-09 第 1 条）。"""
        self._down = None
        rel = getattr(self.inp, "_release", None)
        if not rel:
            return []
        try:
            failed = rel() or []
        except OSError as e:
            self.log(Detail(f"  松开按键 / 鼠标时系统报错（{e}）"))
            return []
        if failed:
            self.log(f"  注意：{'、'.join(failed)} 没松开成（系统拒绝了松开）：可能还按着。程序结束前会再试；"
                     "还不行请手动各按一下这些键 / 点一下鼠标左键")
        return failed

    def _key_up_quiet(self, name):
        try:
            self.inp.key_up(name)
        except OSError as e:
            self.log(Detail(f"  松开 {name} 时系统报错（{e}）"))

    def _select_unit(self, p):
        """暂停中选中格子上的单位，返回选中后时钟停在第几帧（click 模式给 None）。

        依据：帧操小助手的“暂停选中 / 暂停技能”是用触摸注入点暂停键左半（取消暂停）、点单位、点暂停键右半（再暂停），
        三下中间不停顿，说明暂停时直接点单位选不中（推断，没实测）。
        - touch：照这个做法，用 Windows 触摸注入；
        - mouse：同样的意思换成键盘 + 鼠标：ESC 按下 → 隔一个渲染帧 → 鼠标在单位上按下松开 → 隔一个渲染帧 → 暂停键按下
          （暂停键就是 ESC 时先松开再按）→ 松开。隔一个渲染帧是怕几下落进同一帧只被认一下（推断）；
        - click：暂停中直接用鼠标点。
        每一下都查前台、急停、甩角；中途被拦下就不再发后面几下，交给 _pause_if_running 决定能不能补按一次暂停。
        这一瞬间游戏在跑、点中单位后还会进慢动作，走几帧以时钟读数为准，调用方核对。"""
        mode = self.s.select_mode
        if mode == "click":
            self.inp.click(*p)
            return None
        try:
            if mode == "touch":
                w, h = self._wh()
                hud = self._hud(w, h)
                px, py = hud.pause_button
                dx = self.s.pause_touch_dx * hud.k
                self.inp.touch_tap(px - dx, py, toggles_pause=True)
                self.inp.touch_tap(*p)
                self.inp.touch_tap(px + dx, py, toggles_pause=True)
            else:
                self.inp.move(*p)
                self._sleep(30)
                try:
                    self.inp.key_down(self.s.unpause_key, tap=True)
                    precise_sleep(self.s.min_gap_ms)
                    self.inp.down(*p)
                    self.inp.up(*p)
                    precise_sleep(self.s.min_gap_ms)
                    if self.s.pause_key == self.s.unpause_key:
                        self.inp.key_up(self.s.unpause_key)          # 同一个键：先松开再按，游戏才认第二下
                    self.inp.key_down(self.s.pause_key, tap=True)
                    precise_sleep(30)
                finally:
                    self._key_up_quiet(self.s.unpause_key)
                    self._key_up_quiet(self.s.pause_key)
        except OSError as e:
            self._release_inputs()                           # 鼠标可能还按着：先松开再决定补不补暂停（审计 F07）
            self._pause_if_running()
            if mode == "touch":
                raise Abort(f"触摸注入失败（{e}）：换一种选中方式（面板“更多设置”里选“键盘+鼠标”，命令行 --select mouse）", "input") from e
            raise Abort(f"发键鼠失败（{e}），停下", "input") from e
        except (Abort, KeyboardInterrupt):
            self._release_inputs()
            self._pause_if_running()
            raise
        self._occl_still_at = None
        f, st = self._settle(time.perf_counter(), occluded_ok=True)
        if st == "running":
            why = "费用条在走" if self._settle_info.get("sources", set()) <= set(COVERED) else "时钟说在跑"
            self.log(Detail(f"  选中后游戏在跑（第 {f} 帧，{why}），补按一下暂停"))
            self._push(self.s.pause_key)
            f, st = self._settle(time.perf_counter(), occluded_ok=True)
        if st == "paused" and self._settle_info.get("occluded_still"):
            self._occl_still_at = f
            self.log(Detail(f"  选中后印章条被挡住（orange_frozen），不看暂停图标：按费用条推的帧 {self.s.occluded_still_ms} 毫秒没动，"
                     f"当作停在第 {f} 帧（费用满了不走时会看错，推断）"))
        if st != "paused":
            src = "、".join(sorted((getattr(self, "_settle_info", None) or {}).get("sources") or [])) or "无"
            raise Abort(f"选中单位后游戏没停住（{st}，时钟读数来源 {src}），停下")
        return f

    def use_lags(self, lags):
        """接着用这台电脑上一局最后几次的暂停延迟（cli.load_lags），不用每局从头学。真机 499 次暂停离线算过：每局从 3 学起，
        开局第一次暂停有 2 次会超；接着用的话没有，平均多步进约 0.1 帧。接过来的数先封顶，提前量不会因为它们超过 near_frames：
        上一局偶尔卡一下的大数不带进这一局（真机 499 次里最大是 6，不受影响；外部审计 2026-12-13 第二份 A09）。"""
        top = max(0, self.s.near_frames - self.s.lead_margin)
        lags = [min(int(x), top) for x in lags or [] if isinstance(x, (int, float)) and x >= 0][-max(1, self.s.lead_window):]
        if not self.s.auto_lead or not lags:
            return
        self._lags = lags
        start = max(lags) + self.s.lead_margin
        self.info["lead_seed"] = list(lags)
        if start > self.lead:
            self.log(Detail(f"提前量从 {start} 帧开始（接着上一局：这台电脑最近 {len(lags)} 次暂停多走了 {'、'.join(str(x) for x in lags)} 帧）"))
            self.lead = start

    def _note_lag(self, lag, tag=""):
        """记一次暂停延迟（停住的帧 − 触发暂停的帧：读时钟、按键、游戏响应一共多走的帧），按它调下一次的提前量。
        提前量 = 最近 lead_window 次里最大的延迟 + lead_margin，限在 lead_min–lead_max。"""
        if not self.s.auto_lead or lag is None:
            return
        self._lags = (self._lags + [max(0, int(lag))])[-max(1, self.s.lead_window):]
        self.lags_new += 1
        new = min(max(max(self._lags) + self.s.lead_margin, self.s.lead_min), self.s.lead_max)
        if new != self.lead:
            self.log(Detail(f"{tag} 提前量 {self.lead} → {new} 帧（最近 {len(self._lags)} 次暂停比触发点多走了 "
                     f"{'、'.join(str(x) for x in self._lags)} 帧）"))
            self.lead = new
        self.info["lead_now"] = self.lead

    def use_hold(self, kind):
        """接着用以前试出来的（cli.load_hold）：short 是按久了一步走两帧，long 是按短了漏过。别的当没有。"""
        if kind in ("long", "short") and self.s.step_mode == "two_keys":
            self._set_hold(kind, "这台电脑以前试出来的")

    def _set_hold(self, kind, why):
        self.hold_kind, self.hold = kind, HOLD_MS if kind == "long" else self._hold_short
        self.info["hold_kind"] = kind
        self.log(Detail(f"  步进时暂停键按住 {self.hold:g} 毫秒（{why}）"))

    def _step_to(self, target, cur, slow=False):
        """slow：拿着卡 / 单位，在侧视子弹时间里步进（用户 2026-12-16：子弹时间就是为了步进更准）。这时时钟一直说“暂停”，
        “停住”只能看帧不动，所以“帧不变”要连着 TAKE_STILL_S 才算（平时 settle_span_ms）；慢动作里空步多、间隔会被放长，
        走完把间隔恢复成进来时的，免得带到下一组平常速度的步进里一步走好几帧。"""
        if not slow:
            return self._step_loop(target, cur)
        saved = (self.s, self.gap, self._base_gap, self._empty_run, self._double_run)
        self.s = replace(self.s, settle_span_ms=int(TAKE_STILL_S * 1000),
                         settle_ms=max(self.s.settle_ms, int(TAKE_STILL_S * 1000) + self.s.settle_guard_ms + 800))
        try:
            return self._step_loop(target, cur)
        finally:
            self.s, self.gap, self._base_gap, self._empty_run, self._double_run = saved

    def _step_loop(self, target, cur):
        n = 0
        self.last_advs, self.last_gaps, self.last_keys = [], [], []
        self.last_rescue = None
        while cur < target:
            n += 1
            if n > self.s.max_steps:
                raise Abort(f"步进 {self.s.max_steps} 次还没到第 {target} 帧（停在 {cur}）：暂停键可能没起作用")
            self.state = "步进"
            self._status(frame=cur, target=target)
            r = self._gate("步进", paused_at=cur)
            if self.s.simple and r.frame is not None and r.frame != cur:   # 简易模式放行了对不上的帧：从时钟现在读到的帧接着走
                cur = r.frame
                if cur >= target:
                    break
            self._tap_step()
            released = time.perf_counter()
            nxt, st = self._settle(released)
            if st == "running" and self._occluded_only():
                raise Abort(f"步进后{self._bar_name}被挡住、帧停在 {nxt}，只有暂停图标说在跑：判断不了游戏状态，不补按暂停，停下")
            if st == "running":                              # 两下只被认了一下：游戏在跑
                self.log(Detail(f"  步进后游戏在跑（第 {nxt} 帧，可能两下只算了一下），补按一下暂停"))
                self.last_rescue = dict(running_at=nxt, hold_ms=self.hold, released=round(released, 4), retry_at=round(time.perf_counter(), 4))
                self._push(self.s.pause_key)
                nxt, st = self._settle(time.perf_counter())
                if st != "paused":
                    self._pause_if_running()                 # 别把游戏留在跑着的状态就走
                    raise Abort(f"补按{self._pk()}后游戏还没停下，停下")
                self.log(Detail("  暂停键那一下游戏没认到", brief="  步进时暂停那一下游戏没认到，补按后停住了。只有一次多半是游戏卡了一下；老这样的话，把日志发回来"))
                if self.s.step_mode != "two_keys":           # 同一个键按两下：可能是两下挨得太近被并成一下，间隔也放长
                    self.hold = min(self.hold + self.s.min_gap_ms, HOLD_MS)
                    self.gap = min(self.gap + 8, 100)        # （two_keys 的两下是两个键，不会并；以前一律加 8，对它没用还更容易一步两帧）
                elif self.hold < HOLD_MS:
                    self._set_hold("long", "按短了游戏会漏掉")
                    self.hold_new = "long"
                self._empty_run = self._double_run = 0
                self.last_advs.append(nxt - cur)
                cur = nxt
                continue
            elif st != "paused":
                raise Abort(f"步进后时钟判断不了状态（第 {nxt} 帧）：时钟读不到或一直在变，停下")
            adv = nxt - cur
            self.last_advs.append(adv)
            base = self._base_gap
            if self._stalled(released - 0.1, over_pause=True):                # 这一步里游戏卡了一下：走多走少都不说明间隔、按键合不合适，不拿来学
                self.info["stalled_steps"] = self.info.get("stalled_steps", 0) + 1
                self._hitched = self._hitched or adv > 1
            elif adv <= 0:                                     # 空了一步：正常（间隔比一帧短），不为它加长
                self._empty_run += 1
                self._double_run = 0                         # 空步打断“连着两帧”：间隔真偏长时不会空步，空步和两帧混着出是卡顿在抖，收短没用（Dot B2）
                if self._empty_run >= 4:                     # 连着空 4 步：游戏卡了、渲染帧很长，放长一点
                    self.gap = min(self.gap + 3, 100)
            else:
                self._empty_run = 0
                if self.gap > base:                          # 放长过、现在又走了：回到原来的间隔（走了两帧就一下回去）
                    self.gap = base if adv > 1 else max(base, self.gap - 3)
                    self._double_run = 0
                elif adv > 1:                                # 平时的间隔下一步走了两帧：这台机器上游戏实际跑得比间隔久
                    self._double_run += 1                    # （真机 2026-12-12：57 次里 47 次一步两帧，一半的组因此超 1 帧）
                    if self._double_run >= 2 and self.gap > self.s.min_gap_ms:   # 连着两次才收短，一次可能只是卡了一下
                        new = max(self.s.min_gap_ms, self.gap - DOUBLE_STEP_CUT_MS)
                        self.log(Detail(f"  步进连着两次一步走了两帧以上：间隔 {self.gap:.0f} → {new:.0f} 毫秒（宁可空一步，不超）"))
                        self.gap = self._base_gap = new
                        if self.s.step_mode == "two_keys" and self.hold_kind is None:   # 也可能是松开键才停的电脑、按久了多跑
                            self._set_hold("short", "连着两次一步走了两帧以上")
                            self.hold_new = "short"
                        self._double_run = 0
                else:
                    self._double_run = 0
            cur = nxt
        self.last_steps = n
        return cur

    # —— 卡栏 ——
    def _learn_cards(self):
        img = self._shot()
        if img is None:
            return
        h, w = img.shape[:2]
        hud = self._hud(w, h)
        names = [] if self.s.simple or self.bar.reordered else list(self.bar.visible)
        cw = self.cards.learn(img, hud, names)
        lo, hi = hud.card_width_bounds_px()
        if not lo - 2 <= cw <= hi + 2:
            raise StepError(f"量出的卡宽 {cw:.1f} 像素不在 {lo:.0f}–{hi:.0f} 之间：截到的可能不是战斗画面，或者界面缩放填错了")
        self.learned = True
        if self.s.simple:
            self.log(Detail(f"量了卡宽：{cw:.1f} 像素（简易模式：照轴里写的卡位拖，不认卡）"))
            return
        if self.bar.reordered:
            self.log("凛御银灰已上过场，不能用开局卡序给现在的卡认名字。没有模板的步请写卡位")
            return
        dup = []
        ids = list(self.cards.templates)
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                if float(self.cards.templates[ids[i]] @ self.cards.templates[ids[j]]) > 0.92:
                    dup.append((ids[i], ids[j]))
        n = len(names)
        mapping = "  ".join(f"#{n - i} {self._name(c)}" for i, c in enumerate(names))
        self.log(Detail(f"学了卡栏模板：{len(self.cards.templates)} 张，卡宽 {cw:.1f} 像素；右数编号：{mapping}"
                 + (f"；这几对长得太像，识别可能混：{', '.join(self._name(a) + '/' + self._name(b) for a, b in dup)}" if dup else "")))
        self._save_bar(img, hud, cw, n)

    def _save_card_pick(self, img, hud, slot, cw, st, how):
        """排查用（save_shots）：拖卡前的画面，框出程序要拖的那张卡（右数第几张、按模板还是记账）。"""
        try:
            from arkautoplay import imgio
            if cw is None:
                cw = V.card_width(img, hud)
            out = img.copy()
            b = hud.card_box(slot, cw)
            imgio.rect(out, b[0], b[1], b[2], b[3], (255, 0, 0), 3)
            imgio.text(out, b[0] + 4, b[1] + 4, f"#{slot + 1}", (255, 0, 0), 2)
            self._save(out, f"card_{st.line}")
            self.log(Detail(f"  拖卡截图：{self._name(st.card)} 拖右数第 {slot + 1} 张（{how}），红框"))
        except Exception as e:  # noqa: BLE001
            self.log(Detail(f"  拖卡截图没存上：{e}"))

    def _save_bar(self, img, hud, cw, n):
        """把学模板用的截图存下来，卡框标上右数编号（日志里有编号对应的卡名），事后能核对“卡栏:”写得对不对。"""
        if self.shots_dir is None:
            return
        try:
            from arkautoplay import imgio
            out = img.copy()
            for s in range(n):
                b = hud.card_box(s, cw)
                imgio.rect(out, b[0], b[1], b[2], b[3], (255, 220, 0), 2)
                imgio.text(out, b[0] + 4, b[1] + 4, f"#{s + 1}", (255, 220, 0), 2)
            self._save(out, "cardbar")
        except Exception as e:  # noqa: BLE001
            self.log(Detail(f"  卡栏截图没存上：{e}"))

    def _check_slot(self, img, cid, exp, cw):
        """要按记账拖卡前：记账那一格截图里明显是另一张已知卡，就说明记账和卡栏对不上，停下（游戏留在暂停），
        不拖错卡（第四轮审计 F03）。"""
        if img is None or exp is None or cw is None:
            return
        h, w = img.shape[:2]
        other, sc = self.cards.best_at(img, self._hud(w, h), exp, cw, exclude=cid)
        if other is not None and sc >= self.s.card_threshold:
            raise StepError(f"卡 {self._name(cid)}：截图没认出来，记账说在右数第 {exp + 1} 张，可那一格截图里像 "
                            f"{self._name(other)}（{sc:.2f}）——记账和卡栏对不上，不拖，停下（游戏留在暂停）")

    def _dry_card_width(self):
        """离线没有截图，卡栏摆不下时按记账张数平分。不靠写的卡位反推卡数。"""
        n = self.bar.count
        if self.grab is not None or not self.size or not n:
            return None
        hud = self._hud(*self.size)
        lo, hi = hud.card_width_bounds_px()
        return max(lo, hud.w / n) if n * hi > hud.w else None

    def _find_card(self, cid, img):
        # 关卡给的卡也会挪，风雪之眼还会插进来。逐次核对，不能用上次的顺序猜这一步。
        need_order = self.bar.reordered and (img is not None or self.grab is not None)
        if need_order and img is not None and self.cards.templates:
            h, w = img.shape[:2]
            order = self.cards.visible_order(img, self._hud(w, h), self.bar.visible, self.s.card_threshold)
            if order:
                if order != self.bar.visible:
                    self.bar.follow_order(order)
                    self.log(Detail("  按截图更新重排后的卡栏：" + " ".join(self._name(c) for c in order)))
                need_order = cid not in order or order != self.bar.visible
        exp = self.bar.slot_of(cid)
        if exp is None and self.bar.on_field(cid):
            exp = self.bar.slot_if_returned(cid)
        known = img is not None and cid in self.cards.templates
        if known:
            h, w = img.shape[:2]
            slot, score, cw = self.cards.locate(img, self._hud(w, h), cid, self.s.card_threshold, n=self.bar.count)
            if slot is not None:
                if exp is not None and exp != slot:
                    self.log(Detail(f"  卡 {self._name(cid)}：模板认在右数第 {slot + 1} 张（记账是第 {exp + 1} 张），按模板"))
                return slot, cw, f"模板 {score:.2f}"
        if need_order:
            raise StepError(f"凛御银灰上场后卡栏重排，无法确认 {self._name(cid)} 的位置，请写卡位N")
        if known:
            self.log(Detail(f"  卡 {self._name(cid)}：模板没认到（最高 {score if score is None else round(score, 2)}），用记账"))
            self._check_slot(img, cid, exp, cw)
            return exp, cw, "记账"
        if img is not None and self.learned:
            h, w = img.shape[:2]
            slot, cw, how = self.cards.learn_new(img, self._hud(w, h), cid, self.bar.count, self.s.card_threshold)
            if slot is not None and slot == exp:
                return slot, cw, how
            if slot is not None and cid in self.bar.tokens:  # 召唤物 / 关卡卡第一次出现：记账的位置是推的，信截图里唯一那张新卡
                self.log(Detail(f"  卡 {self._name(cid)}：截图里唯一一张不像已知卡的在右数第 {slot + 1} 张，记账说在第 "
                         f"{'?' if exp is None else exp + 1} 张，按截图（召唤物卡的位置记账是推的）"))
                return slot, cw, how
            if slot is not None:                             # 和记账不一致：不学（可能把背景、选中的卡学成了新卡）
                self.cards.templates.pop(cid, None)
                self.log(Detail(f"  卡 {self._name(cid)}：截图里不像已知卡的是右数第 {slot + 1} 张，记账说在第 "
                         f"{'?' if exp is None else exp + 1} 张，对不上，按记账、不学模板"))
            else:
                self.log(Detail(f"  卡 {self._name(cid)}：没有模板，{how}；用记账"))
            self._check_slot(img, cid, exp, cw)
            return exp, cw, "记账"
        cw = V.card_width(img, self._hud(img.shape[1], img.shape[0])) if img is not None else self._dry_card_width()
        return exp, cw, "离线占位，重排后要看实际画面" if img is None and self.bar.reordered else "记账"

    def _written_slot(self, st, img):
        """这一步在轴里写了“卡位N”：就拖卡栏右数第 N 张，不找卡。写卡位是给“自动找卡会错”的时候用的，所以模板、记账
        和它不一致时只写日志、照样按写的拖；只有这一格在画面外才停。返回和 _find_card 一样的 (右数第几张, 卡宽, 说明)。"""
        slot = st.slot
        how = f"轴里写的卡位 {slot + 1}"
        simple = self.s.simple                                # 简易模式：不拿记账、模板和它比，连提示都不出
        exp = None if simple or self.bar.reordered else self.bar.slot_of(st.card)
        if exp is not None and exp != slot:
            self.log(Detail(f"  卡 {self._name(st.card)}：轴里写的是卡位 {slot + 1}，记账算的是右数第 {exp + 1} 张；照轴里写的拖"))
        if img is None:
            hud = self._hud(*self._wh())
            cw = self._dry_card_width()
            if hud.card_center(slot, cw)[0] < 0:
                raise StepError(f"第 {st.line} 行写的卡位 {slot + 1} 按估计卡宽算在画面外，没按卡")
            return slot, cw, how
        h, w = img.shape[:2]
        hud = self._hud(w, h)
        cw = self.cards.width(img, hud, max(self.bar.count, slot + 1))   # 卡数只用来判断卡栏有没有被压窄（vision.CardBar.width）
        if hud.card_center(slot, cw)[0] < 0:                 # 和没有截图时一样，查实际按下的位置。卡栏铺满时左边框有取整误差
            raise StepError(f"第 {st.line} 行写的卡位 {slot + 1} 在画面外（卡宽 {cw:.0f} 像素，画面宽 {hud.w}）：卡位是从右数第几张，最右边那张是 1")
        if simple:
            return slot, cw, how
        other, sc = self.cards.best_at(img, hud, slot, cw)
        if other is not None and other != st.card and sc >= self.s.card_threshold:
            self.log(Detail(f"  卡 {self._name(st.card)}：轴里写的卡位 {slot + 1} 那一格，截图里像 {self._name(other)}（{sc:.2f}）；照轴里写的拖"))
        return slot, cw, how

    # —— 侧视 ——
    def _side(self, cid):
        w, h = self._wh()
        ref = self.side_pose or CAM.side_pose_guesses(self.stage, w, h)[0]
        ref_name = "已接受的侧视位姿" if self.side_accepted else "默认侧视模型"
        info = {"how": ref_name}
        pos = self.names.position(cid) if self.names else None
        if self.s.auto_side and self.grab is not None and pos in ("MELEE", "RANGED", "ALL"):
            img = self._shot()
            if img is not None:
                h, w = img.shape[:2]
                res = sidecal.auto_calibrate(img, self.stage, self._hud(w, h), pos, self.occupied)
                if res.get("ok"):
                    d = sidecal.pose_shift_tiles(self.stage, w, h, res["pose"], ref)
                    limit = self.s.side_next_limit if self.side_accepted else self.s.side_first_limit
                    if d <= limit:
                        self.side_pose, self.side_accepted = res["pose"], True
                        self.side_calibrated = True
                        info = {"how": "绿格自动标定", "recall": res["recall"], "matched": res["matched"], "shift_tiles": round(d, 2)}
                    else:
                        info["fail"] = f"标定结果和{ref_name}差 {d:.2f} 格（上限 {limit}），不用"
                        self.log(Detail(f"  侧视自动标定的结果和{ref_name}差 {d:.2f} 格，不可信，用{ref_name}"))
                else:
                    info["fail"] = res.get("why", "")
                    self.log(Detail(f"  侧视自动标定没过：{res.get('why', '')}；用{ref_name}"))
                if self.s.save_shots or "fail" in info:
                    self._save(img, "side")
        elif pos not in ("MELEE", "RANGED", "ALL"):
            info["note"] = "这张卡不知道能放哪种格，不做自动标定"
        return CAM.Projector(self.stage, w, h, self.side_pose or ref), info

    def _save(self, img, tag):
        if self.shots_dir is None:
            return None
        try:
            from arkautoplay import imgio
            self.shots_dir.mkdir(parents=True, exist_ok=True)    # 每次实战一个文件夹，存第一张时才建（没截图的不留空文件夹）
            p = self.shots_dir / f"{time.strftime('%H%M%S')}_{tag}.png"
            imgio.write_png(img, p)
            self.log(Detail(f"  存了截图 {p}"))
            return p
        except Exception as e:  # noqa: BLE001
            self.log(Detail(f"  截图没存上：{e}"))
            return None

    def _last_pause(self, img, captured_at):
        """打轴途中停下（急停、甩角、出错、超帧都算）以后最后试一次暂停，免得游戏没人管地跑下去。
        只按一次，按完不核对。停下那一刻的截图（右上角是暂停键）和时钟（新鲜、在战斗、在跑）都说在跑才按；越过急停和甩角，
        不越过前台（和 _pause_if_running 一样的规矩，第三轮审计）：切走了窗口、系统拒绝输入、这一局已经没了、正在点重开都不按。"""
        if (not self._may_pause_on_error or self.end not in LAST_PAUSE
                or self._slow):
            return
        self._may_pause_on_error = False
        try:
            if img is None:
                self.log(Detail("  停下时没有截图，没试着暂停"))
                return
            h, w = img.shape[:2]
            st, area = V.pause_state(img, self._hud(w, h))
            self.info["stop_pause_button"] = {"state": st, "area": None if area is None else round(area)}
            if st == "paused":
                self.log(Detail(f"  停下时右上角是继续键（游戏停着，亮像素 {area:.0f}），没按"))
                return
            if st != "running":
                self.log(f"  停下时右上角暂停键认不出来（{'' if area is None else f'亮像素 {area:.0f}，'}结算画面、菜单盖着都会这样），"
                         f"没按{self._pk()}——请看一眼游戏是不是还在跑")
                return
            blocked = getattr(self.inp, "blocked", None)
            why = blocked(force=True) if blocked is not None else None
            if why:
                self.log(f"  停下时游戏在跑，可{why}，没按{self._pk()}——请手动暂停")
                return
            # 截图到现在人可能自己按了暂停：按之前再看一眼时钟。直接取读数，不走 _read：因为“时钟帧跳了”停下时，
            # _read 会把同一个错再报一遍，可这正是最常见的意外停下，游戏真的在跑。
            r, now = self.clock.latest(), time.perf_counter()
            if (r.frame is None or not r.in_battle or r.paused is not False or r.source in COVERED
                    or now - r.t > self.s.fresh_s or now - captured_at > self.s.fresh_s):
                self.log(f"  停下时截图里游戏在跑，时钟没跟着确认，没按{self._pk()}——请看一眼游戏是不是还在跑")
                return
            self.inp.key(self.s.pause_key, force=True)
            self.info["stop_pause_pressed"] = True
            self.log(f"  停下时游戏在跑，按了一次{self._pk()}")
        except Exception as e:  # noqa: BLE001              # 收尾不能再出新的错
            self.log(f"  停下时试着暂停没成功（{e}）：游戏可能还在跑，请手动暂停")

    def _evidence(self, tag):
        """先用刚截的画面核对，再保存截图和时钟记录。写文件的耗时不可控。"""
        out = {}
        try:
            captured_at = time.perf_counter()
            img = self._shot()
            self._last_pause(img, captured_at)
            if img is not None:
                p = self._save(img, tag)
                out["screenshot"] = str(p) if p else None
        except Exception as e:  # noqa: BLE001
            out["screenshot_error"] = str(e)
        trace = getattr(self.clock, "trace", None)
        if trace is not None and self.shots_dir is not None:
            try:
                self.shots_dir.mkdir(parents=True, exist_ok=True)
                p = self.shots_dir / f"{time.strftime('%H%M%S')}_{tag}_clock.json"
                p.write_text(json.dumps(trace(), ensure_ascii=False, default=str), encoding="utf-8")
                out["clock_trace"] = str(p)
            except Exception as e:  # noqa: BLE001
                out["clock_trace_error"] = str(e)
        return out

    # —— 单步 ——
    def _deploy(self, st, rec):
        img = self._shot()
        if img is None and self.grab is not None:
            raise StepError("部署前没截到卡栏，无法核对卡宽，没按卡")
        w, h = self._wh()
        hud = self._hud(w, h)
        self.bar.at(self._cur)
        if self.s.simple and st.slot is None:
            raise StepError(f"简易模式要每个部署步都写卡位，第 {st.line} 行（{self._step_text(st)}）没写")
        if st.slot is not None:                               # 轴里写了卡位：照写的拖，不找卡
            slot, cw, how = self._written_slot(st, img)
        else:
            slot, cw, how = self._find_card(st.card, img)
        if self.s.save_shots and img is not None and slot is not None:
            self._save_card_pick(img, hud, slot, cw, st, how)
        if slot is None:
            raise StepError(f"卡栏上找不到 {self._name(st.card)}（召唤物用完、主人还没上场，或者“卡栏:”写得不对）")
        a = hud.card_center(slot, cw)
        lift = (a[0], a[1] - self.s.lift_px * hud.s)
        fast = self.s.fast_drag and (self.side_accepted or self._fast_ready or not (self.s.auto_side and self.grab is not None))
        if fast:                                              # 快速拖卡：侧视位姿先定好，按下后两下跳到目标格
            ref = self.side_pose or CAM.side_pose_guesses(self.stage, w, h)[0]
            pr = CAM.Projector(self.stage, w, h, ref)
            side = {"how": "快速拖卡，" + ("已接受的侧视位姿" if self.side_accepted else "默认侧视模型")}
            b = pr.tile(st.col, st.row)
            if not all(map(math.isfinite, b)) or not (0 <= b[0] < w and 0 <= b[1] < h):
                raise StepError(f"格子 ({st.col},{st.row}) 投到了画面外 {b}（还没按卡）")
            self.inp.move(*a)
            self._sleep(30)
            self.inp.down(*a)
            rec["drag_phase"] = "dragging"
            self.inp.jump([lift, b], gap_ms=self.s.fast_jump_gap_ms)
            rec["drag_phase"] = "at_target"
            self._sleep(self.s.fast_hold_ms)
            self.inp.up(*b)
            rec["drag_phase"] = "released"
        else:
            if self.s.fast_drag:
                self.log(Detail("  快速拖卡：还没有标定好的侧视位姿，这一次照常提卡、截图标定"))
            self.inp.move(*a)
            self._sleep(30)
            self.inp.down(*a)
            rec["drag_phase"] = "holding_card"
            self.inp.drag_to(a, lift, ms=80, steps=6)
            self._sleep(self.s.hold_wait_ms)
            pr, side = self._side(st.card)
            if self.s.fast_drag and (side.get("how") == "绿格自动标定" or "fail" in side):
                self._fast_ready = True                       # 标定试过一次（没过就用默认侧视模型），之后都走快速
            b = pr.tile(st.col, st.row)
            if not all(map(math.isfinite, b)) or not (0 <= b[0] < w and 0 <= b[1] < h):
                self.inp.up(*lift)
                rec["drag_phase"] = "cancelled"
                raise StepError(f"格子 ({st.col},{st.row}) 投到了画面外 {b}")
            rec["drag_phase"] = "dragging"
            self.inp.drag_to(lift, b, ms=self.s.drag_ms, steps=20)
            rec["drag_phase"] = "at_target"
            self._sleep(60)
            self.inp.up(*b)
            rec["drag_phase"] = "released"
        e = None
        if st.direction and self.names is not None and self.names.needs_direction(st.card) is False:
            rec["direction_skipped"] = "这种卡游戏直接朝左、不让选朝向（客户端数据），不划"
            self.log(Detail(f"  {self._name(st.card)} 部署后游戏直接朝左、不让选朝向，轴里写的朝向不划"))
        elif st.direction:
            b, e = direction_swipe(pr, st.col, st.row, st.direction, self.s.swipe_px, w, h)
            if math.hypot(e[0] - b[0], e[1] - b[1]) < SWIPE_MIN_PX:               # 划之前就停：摇杆要过 106.5 像素才认
                raise StepError(f"朝{st.direction}的手势被画面边缘截得太短（{math.hypot(e[0] - b[0], e[1] - b[1]):.0f} 像素），没划。"
                                "卡已经放下、游戏多半停在选朝向，请手动选朝向，再从下一组接着跑")
            self._sleep(self.s.fast_swipe_wait_ms if fast else self.s.swipe_wait_ms)
            self._gate("划朝向", paused_at=self._cur)
            if self.s.save_shots:                                # 真机排查：划之前的画面，标上按下点和终点
                img = self._shot()
                if img is not None:
                    self._save(mark_swipe(img, b, e), f"swipe_{st.line}")
            if fast:
                self.inp.drag(b, e, ms=self.s.fast_swipe_ms, steps=self.s.fast_swipe_steps)
            else:
                self.inp.drag(b, e, ms=self.s.swipe_ms, steps=8)
        self.bar.deploy(st.card, (st.col, st.row), line=st.line, frame=self._cur)   # 只是记账：有没有真的放下没法确认
        if (st.col, st.row) in self.bar.on_tile:              # 书刀、字卡放下后自己离场，不算占格
            self.occupied.add((st.col, st.row))
        self._sleep(self.s.fast_after_deploy_ms if fast else self.s.after_deploy_ms)
        self._check_deployed(st, rec, b, e)
        rec.update(fast=fast, card_slot=slot, card_how=how, card_width=None if cw is None else round(float(cw), 1),
                   card_at=[round(a[0]), round(a[1])], drop_at=[round(b[0]), round(b[1])],
                   swipe_to=None if e is None else [round(e[0]), round(e[1])], side=side)

    def _check_deployed(self, st, rec, b, e):
        """放下、划完朝向以后看一眼：客户端里拖卡和选朝向是同一个状态，倍速键藏着；放成了就回到平常画面、倍速键出来（机器码）。
        一直没出来多半是朝向那一下没划上，再划一次。还不行只记日志、存截图，不停。时钟不看倍速键、简易模式时不查。"""
        if self.s.menu_check == "off" or self._plain(self._read()) is None:
            return
        back = self._wait_plain(True, MENU_CLOSE_MS)
        if back is False and e is not None:
            self.log(Detail("  放下以后没回到平常画面，多半朝向没划上：再划一次", brief="  朝向好像没划上，再划一次"))
            rec["swipe_again"] = True
            self._gate("再划朝向", paused_at=self._cur)
            self.inp.drag(b, e, ms=self.s.swipe_ms, steps=8)
            self._sleep(self.s.after_deploy_ms)
            back = self._wait_plain(True, MENU_CLOSE_MS)
        rec["plain_after"] = back
        if back is False:
            img = self._shot()
            if img is not None:
                self._save(img, f"deploy_{st.line}")
            self.log("  注意：放下以后右上角倍速键一直没出来，可能停在选朝向或者还拿着卡，看一眼游戏")

    def _menu_problem(self, msg, imgs, tag, brief):
        """截图核对觉得不对：存下截图；menu_check=stop 就停（游戏留在暂停），warn（默认）只在日志里提示。
        brief：视窗里那句短的（用户 2026-12-16：要留，但别那么长）；全文（变了几成、截图路径）写日志文件。"""
        saved = [self._save(im, f"{tag}_{i}") for i, im in enumerate(imgs) if im is not None]
        where = f"（截图 {', '.join(str(x) for x in saved if x)}）" if any(saved) else ""
        if self.s.menu_check == "stop":
            raise StepError(msg + where + "。这是“不对就停”模式；截图核对分不清菜单和特效、敌人移动，误报的话改回“只记日志”")
        self.log(Detail("  注意（截图核对，只记日志）：" + msg + where, brief=f"  注意：{brief}（截图核对，可能误报）"))

    def _select(self, st, key, rec):
        w, h = self._wh()
        p = CAM.Projector(self.stage, w, h).tile(st.col, st.row)
        check = self.s.menu_check != "off"
        # 时钟看得到倍速键：菜单开没开直接看它，不用截图比。这时它就藏着的话（上一步停在选朝向之类）看不出菜单开没开，照旧截图比
        look = check and self._plain(self._read()) is True
        img0 = self._shot() if check and not look else None      # 选中前（暂停中、菜单关着）
        if check and not look and img0 is None and self.grab is not None:
            self.log(Detail("  截图核对跳过：没截到选中前的图"))
        self._pick(p, rec)
        lim = self.s.menu_diff_limit
        kname = key.upper()
        if look:
            opened = self._wait_plain(False, MENU_OPEN_MS)
            if opened is False and self.bar.on_tile.get((st.col, st.row)):
                # 格上有自己放的单位却没选中：触摸那三下没认全（游戏卡了一下）。再点一次；格上没单位的不重点（比如牢笼已经没了）
                self.log(Detail("  点了单位，菜单没打开：再点一次"))
                rec["select_again"] = True
                self._pick(p, rec)
                opened = self._wait_plain(False, MENU_OPEN_MS)
            rec["menu_opened"] = opened
            if opened is False:
                self._menu_problem(f"点了以后单位菜单没打开（右上角倍速键还在）：没选中单位，按 {kname} 也没用",
                                   [self._shot()], "select", "没选中单位")
        if img0 is not None:
            img1 = self._shot()
            d1 = menu_diff(img0, img1)
            if d1 is None:
                self.log(Detail("  截图核对跳过：选中后没截到图，或者画面大小变了"))
            else:
                rec["menu_open_diff"] = round(d1, 3)
                if d1 < lim:
                    self._menu_problem(f"选中后画面几乎没变（变了 {d1:.0%}，界限 {lim:.0%}）：可能没选中单位，按 {kname} 也没用",
                                       [img0, img1], "select", "可能没选中单位")
        self._gate(f"按 {kname}", paused_at=self._cur)            # click 方式没核对过帧：按键前再看一次游戏停着
        self._press(key)
        self._occl_still_at = None                               # 菜单关了状态会变：下一个输入前重新确认（审计 F04）
        if st.op == "retreat":
            self.bar.retreat((st.col, st.row), frame=self._cur)  # 只是记账：撤没撤掉没法确认（日志写“已发输入”）
            if (st.col, st.row) not in self.bar.on_tile:         # 指挥中心撤了还在格上
                self.occupied.discard((st.col, st.row))
        self._sleep(self.s.action_gap_ms)
        if look and opened:
            closed = self._wait_plain(True, MENU_CLOSE_MS)
            if closed is False:
                closed = self._menu_stuck(st, key, rec)
            rec["menu_closed"] = closed
            if closed is False:
                self._menu_problem(f"按了 {kname} 以后单位菜单还开着，关也没关掉；菜单开着时游戏是慢动作", [self._shot()], "menu",
                                   "单位菜单还开着")
        if img0 is not None:
            img2 = self._shot()
            d2 = menu_diff(img0, img2)
            if d2 is not None and d2 >= lim:                             # 镜头可能还在往回转：再等一下
                self._sleep(300)
                img2 = self._shot()
                d2 = menu_diff(img0, img2)
            if d2 is None:
                self.log(Detail("  截图核对跳过：按键后没截到图，或者画面大小变了"))
            else:
                rec["menu_after_diff"] = round(d2, 3)
                if d2 >= lim:
                    self._menu_problem(f"按了 {kname} 以后画面没回到选中前（变了 {d2:.0%}）：单位菜单可能还开着"
                                       "（技能还没好？），菜单开着时游戏是慢动作", [img0, img2], "menu",
                                       "单位菜单可能还开着")
        rec.update(click_at=[round(p[0]), round(p[1])], key=key, select_mode=self.s.select_mode)

    def _pick(self, p, rec):
        """选中一次单位，记下走了几帧；走过头就停。之后等面板出来。"""
        f = self._select_unit(p)
        if f is not None:
            rec["select_frame"] = f
            if self._cur is not None and f != self._cur:
                self.log(Detail(f"  选中单位时游戏走了 {f - self._cur} 帧（{self._cur} → {f}）"))
                self._cur = f
                if 0 <= self.s.max_late < f - self._target:
                    raise Abort(f"选中单位后已经超过目标帧 {f - self._target} 帧，这步不做，停下", "late")
        self._sleep(self.s.select_wait_ms)

    def _menu_stuck(self, st, key, rec):
        """按了技能 / 撤退，菜单还开着。客户端里技能放出去、单位撤走，菜单当场就关（机器码），所以还开着 = 没做成。
        真机上碰到过两次，都是凯尔希的技能差一点技力（前面有一组超了 1 帧，她晚开始回技力）：以前整局断在这里。
        1. 再按一下：可能是那一下没认到；
        2. 技能：一帧一帧往后等，每帧按一下，好了就放，最多等 SKILL_WAIT_FRAMES 帧；同一帧后面还有步、或者下一组紧跟着的话，
           最多让它们晚允许的那几帧（max_late）：漏一个技能比下一组晚一两帧糟得多；
        3. 还不行：点空白处把菜单关掉（和拿取放下场上单位同一个办法，队友实测过），写进日志，接着打后面的。
        返回菜单关了没有。"""
        kname = key.upper()
        self._gate(f"再按 {kname}", paused_at=self._cur)
        self._press(key)
        if self._wait_plain(True, MENU_CLOSE_MS) is not False:
            rec["key_again"] = True
            self.log(Detail(f"  {kname} 那一下没认到，再按一次好了"))
            return True
        if st.op == "skill" and self._wait_skill(key, rec):
            return True
        rec["not_done"] = True
        if self.s.menu_check == "stop":
            raise StepError(f"{self._step_text(st)} 没做成，单位菜单还开着。这是“不对就停”模式")
        hud = self._hud(*self._wh())
        self._gate("关单位菜单", paused_at=self._cur)
        self.inp.click(*take_release_point(hud))
        closed = self._wait_plain(True, MENU_CLOSE_MS)
        self.log(f"  注意：{self._step_text(st)} 没做成（"
                 + (f"等了 {rec.get('skill_waited', 0)} 帧技能还没好" if st.op == "skill" else f"按了两次 {kname} 单位都没撤")
                 + "）" + ("，关掉了单位菜单，接着打后面的" if closed is not False else ""))
        return closed

    def _wait_skill(self, key, rec):
        """菜单开着、游戏停着：走一小步、按一下技能键，直到放出来。放出来了返回 True。不用步进那一套（_step_loop）：
        这里不挑停在哪一帧，走 0 帧、1 帧都行，只要每一小步以后确认停住。"""
        start, left, ok = self._cur, SKILL_WAIT_FRAMES, max(0, self.s.max_late)
        if self._more:                                        # 同一帧后面还有别的步：它们最多也只能晚这么多
            left = min(left, self._target + ok - start)
        elif self.idx + 1 < len(self.groups):
            left = min(left, self.target_of(self.groups[self.idx + 1][0]) + ok - start)
        self.log(Detail(f"  技能没放出来（多半差一点技力）：从第 {start} 帧起一点一点往后等，最多 {max(0, left)} 帧",
                        brief="  技能还没好，等它一下"))
        for _ in range(SKILL_WAIT_TAPS):
            if self._cur - start >= left:
                break
            self._gate("等技能", paused_at=self._cur)
            self._in_menu = True
            try:
                self._tap_step()
                f, state = self._settle(time.perf_counter(), occluded_ok=True)
                if state == "running" or state == "unknown" and self._settle_info["moved"]:       # 帧还在走：暂停那一下没认到，补按
                    self._push(self.s.pause_key)
                    f, state = self._settle(time.perf_counter(), occluded_ok=True)
            finally:
                self._in_menu = False
            if state != "paused":
                self._pause_if_running()
                raise Abort(f"等技能时游戏没停住（{state}），停下")
            self._occl_still_at = f if self._settle_info.get("occluded_still") else None
            self._cur = f
            rec["skill_waited"] = f - start
            self._gate(f"按 {key.upper()}", paused_at=self._cur)
            self._press(key)
            if self._wait_plain(True, SKILL_SEEN_MS) is not False:
                self.log(f"  技能晚了 {f - start} 帧放出来（第 {f} 帧）：轴上那一帧技力还没好"
                         + ("；同一帧后面的步也晚了这么多" if self._more and f > start and f - self._target <= ok else ""))
                return True
        return False

    def _do(self, st):
        rec = {"line": st.line, "step": self._step_text(st)}
        shown = st.log_line(self.names)
        if st.op == "pause":                         # 暂停：游戏已经停在这一帧了，不发输入；这一组做完不按继续（run 里 _wait_player）
            rec.update(result="停在这一帧，等玩家继续", at=self._cur)
            self.report[-1]["steps"].append(rec)
            self.log(f"  {shown}")
            if st.note:
                self.log(f"    备注：{st.note}")
            return
        self.state = "执行"
        self._status(doing=self._step_text(st))
        try:
            r = self._gate(self._step_text(st), paused_at=self._cur)
            rec["frame_before"] = r.frame
            if st.op == "deploy":
                self._deploy(st, rec)
            elif st.op == "take":
                self._take(st, rec)
            else:
                self._select(st, self.s.skill_key if st.op == "skill" else self.s.retreat_key, rec)
        except BaseException:
            self._release_inputs()                                   # 拖到一半出错：原地松开鼠标（不移动）
            if rec.get("drag_phase") == "at_target":
                rec["maybe_committed"] = True
                self.log(f"  注意：停下时正拖着卡停在目标格 ({st.col},{st.row}) 上，鼠标原地松开了——这张卡可能已经放下了"
                         "（朝向没选），续跑前在游戏里核对")
            elif rec.get("drag_phase") == "dragging":
                rec["maybe_committed"] = True
                self.log("  注意：停下时卡正拖在半路，鼠标原地松开了——这张卡可能落在了半路某个能放的格上"
                         "（朝向没选），续跑前在游戏里核对")
            elif rec.get("drag_phase") == "released":
                rec["maybe_committed"] = True
                self.log("  注意：卡已经松手，可能已经放下，也可能还在选朝向，续跑前在游戏里核对")
            raise
        finally:
            self.report[-1]["steps"].append(rec)
        rec["result"] = "已发输入"
        self.log(f"  {shown}")                       # 这一行出现 = 输入发出去了；游戏有没有真的做成没核对
        if st.note:                                  # 轴里这一行的备注（# 后面 / 表格的备注列）：紧跟着单独一行（用户 2026-12-16）
            self.log(f"    备注：{st.note}")
        if "side" in rec:
            self.log(Detail(f"    卡：{rec.get('card_how')}，侧视：{rec['side']['how']}"))

    # —— 主循环 ——
    def _replay(self, upto):
        """前 upto 组只记账（当作已经做了）。"""
        for f, steps in self.groups[:upto]:
            for st in steps:
                if st.op == "deploy":
                    self.bar.deploy(st.card, (st.col, st.row), line=st.line, frame=self.target_of(f))
                    if (st.col, st.row) in self.bar.on_tile:
                        self.occupied.add((st.col, st.row))
                elif st.op == "retreat":
                    self.bar.retreat((st.col, st.row), frame=self.target_of(f))
                    if (st.col, st.row) not in self.bar.on_tile:
                        self.occupied.discard((st.col, st.row))

    def _choose_start(self, cur):
        """决定从第几组开始。战斗已经过了一阵又没指定从哪组开始就不跑；指定了就核对时钟和那一组对得上。"""
        n = len(self.groups)
        start = self.s.start_group
        if self.s.resume and (not start or self.resume_file is None):
            raise Abort("续跑需要分段存档和起始组号")
        if start:
            if not 0 <= start < n:
                raise Abort(f"轴只有 {n} 组，没有第 {start + 1} 组")
            if self.s.resume:
                from arkautoplay import resume
                self._confirm_point(cur)
                self._clock_shift, self._resume_data = resume.restore(self, start, cur)
                self.info["clock_wrap_shift"] = self._clock_shift
            prev_t = self.target_of(self.groups[start - 1][0])
            tgt = self.target_of(self.groups[start][0])
            if cur < prev_t - 30:
                raise Abort(f"时钟读到第 {cur} 帧，可第 {start + 1} 组之前那组在第 {prev_t} 帧：时钟可能差了 1200 帧的整数倍"
                            "（中途接上时会这样），或者组号写错了。停下")
            if cur > tgt and not self.s.resume:  # 存档可能停在 --stop-at 的允许迟到范围内，照常核对迟到
                raise Abort(f"现在已经是第 {cur} 帧，过了第 {start + 1} 组的第 {tgt} 帧；从后面的组开始")
            self._replay(start)
            self.log(f"从第 {start + 1} 组开始（第 {tgt} 帧）；前 {start} 组当作已经做了，卡栏照样记账")
            return start
        if cur > self.s.midway_limit:
            raise Abort(f"战斗已经开始 {cur} 帧了。从中间接着跑要指定从第几组开始（命令行 --from，面板“从第几组”）："
                        "时钟中途接上可能差 1200 帧的整数倍，程序要拿组号核对")
        # 以前手动开始时会跳过已经过了的组、当作做过。真机 58 局里有 8 局这样，没有一局真的往下打：人都是马上重开
        if n and self.target_of(self.groups[0][0]) < cur:
            raise Abort(f"开始晚了：现在已经是第 {cur} 帧，过了第 1 组。这一局不打，重开就行。"
                        "前面的组自己做过了、想从中间接着打，先填从第几组开始（面板“从第几组”，命令行 --from）", "missed")
        return 0

    def _confirm_point(self, cur):
        r = self._gate("分段执行", paused_at=cur)
        if r.paused is not True or r.frame != cur:
            raise Abort("无法确认仍暂停在原帧，请手动核对")
        if self.resume_file is not None and r.source not in SURE:
            raise Abort("印章条读数不清楚，无法核对分段存档，请手动接手")

    def _stop_point(self, next_group, cur, why):
        self._confirm_point(cur)
        frame = cur + self._clock_shift
        if self.resume_file is not None:
            from arkautoplay import resume
            resume.save(self, next_group, frame)
        self.state, self.end = "关键点", "checkpoint"
        self.info["checkpoint"] = {"next_group": next_group, "frame": frame, "why": why}
        result = f"关键点：{why}，停在第 {frame} 帧，下次从第 {next_group} 组开始"
        if self.resume_file is not None:
            result += f"（原局保持暂停，用 --from {next_group} --resume）"
        elif self.info.get("mode") == "live":                 # 没有印章条的关（cli._run_body）
            result = f"关键点：{why}，停在第 {frame} 帧，第 {next_group} 组起没做。这一关不能续跑，剩下的请手动打"
        self.log(result)
        return result

    def _save_report(self, result=None):
        if self.report_path is None:
            return
        try:
            save_report(self.report_path, self._report(result))
        except Exception:  # noqa: BLE001
            pass

    def _final_release(self):
        """整次运行结束（做完、停下、出错都算）：输入层还记着按着的键 / 鼠标就再松一次；还是松不开，写进日志和明细。"""
        stuck = getattr(self.inp, "stuck", None)
        try:
            if not stuck or not stuck():
                return
            left = self._release_inputs()
        except Exception as e:  # noqa: BLE001              # 收尾不能再出新的错
            self.log(Detail(f"  收尾松开按键时出错（{e}）"))
            return
        if left:
            self.info["stuck_inputs"] = list(left)
            self.log(f"注意：结束时 {'、'.join(left)} 还是没松开成：现在可能还按着，请手动各按一下这些键 / 点一下鼠标左键")
        else:
            self.log("  结束时把之前没松开成的键 / 鼠标松开了")

    def _report(self, result):
        from arkautoplay import build_label
        return {"version": __version__, "build": build_label(),          # build：这次运行用的是哪一版程序（提交号、打包时间）
                "result": result or "进行中", "end": self.end, "seconds": round(time.time() - self.t_start, 1),
                "axis": self.axis.source, "axis_sha256": getattr(self.axis, "sha256", "") or None,   # 读入那一刻轴文件的哈希
                "size": list(self.size) if self.size else None,
                "info": self.info, "settings": asdict(self.s), "groups": self.report}

    def run(self, count=None):
        """count 限制从起始组算起的执行组数。最后一组做完保留暂停，等人接手。"""
        self.t_start = time.time()
        result, self.end = "完成", "done"
        evidence = {}
        if self.s.simple:
            self.info["simple"] = True
            self.log(SIMPLE_NOTE)
        if self.s.select_mode == "click":
            self.log("注意：选中方式是“暂停中直接点”（click）。游戏目前不支持：暂停时点不中单位，技能和撤退会按不出来。"
                     "换成触摸注入（默认）或键盘+鼠标（--select mouse）")
        if self.s.smart_speed:
            self.log(f"智能倍速开着：等下一组时离下一次暂停多于 {self.s.speed_up_frames} 帧按 {self.s.speed_key.upper()} 切 2X，"
                     f"剩 {self.s.speed_back_frames} 帧切回 1X，几倍速看右上角倍速键；急停、出错停下、手动操作以后游戏可能还在 2X，接手前看一眼右上角")
        try:
            cur = self._wait_battle()
            start = self._choose_start(cur)
            if self.checkpoints:
                self.checkpoints.start(start)
            prep = getattr(self.inp, "prepare_touch", None)
            if (prep and self.s.select_mode == "touch"
                    and any(s.op in ("skill", "retreat") or (s.op == "take" and s.take_kind() == "tile")
                            for _, g in self.groups[start:] for s in g)):
                try:                                          # 开跑前先初始化触摸注入，别拖到第一次选中那一瞬间
                    prep()
                except OSError as e:
                    raise Abort(f"触摸注入初始化失败（{e}）：换一种选中方式（面板“更多设置”里选“键盘+鼠标”，命令行 --select mouse）", "input") from e
            paused = False
            if self.s.resume:
                from arkautoplay import resume
                target = self.target_of(self.groups[start][0])
                self._wait_foreground(max(target - self.lead, 1))
                resume.consume(self, self._resume_data)
                self._may_pause_on_error = True
                # 续跑时的第 0 帧可以是整圈。近处直接从已确认的暂停帧步进，远处才按继续。
                if target - cur <= self.s.paused_step_max:
                    paused = True
                else:
                    self._cur = cur
                    self._resume()
            taking = False                                    # 上一组拿取了、还在子弹时间：这一组先按暂停、拿着步进到帧，再放下
            end = len(self.groups) if not count else min(len(self.groups), start + count)
            for gi in range(start, end):
                f, steps = self.groups[gi]
                target = self.target_of(f)
                self.idx = gi
                tag = f"[组 {gi + 1}/{len(self.groups)}]"
                nxt = "；".join(self._step_text(s) for s in steps)
                self.state = "等待"
                self._status(next=nxt, target=target)
                rec = {"group": gi + 1, "axis_frame": f, "target": target, "steps": []}
                self._hitched = False
                self.report.append(rec)
                released = False                              # 这一组开头放下了上一组拿着的：做完这一组再说“解除子弹时间”
                if gi == start and paused:
                    rec.update(paused_at=cur, trigger_seen=cur)
                if not paused:
                    # 最早等到第 1 帧：开局动画里时钟读的是“第 0 帧、暂停”，可游戏只是还没开始，这时按什么都不算数
                    # （真机 2026-12-09：第一步在第 5～8 帧的 14 次开局，13 次从第 0 帧就去步进，其中 6 次游戏自己跑了起来，靠补按才停下）
                    # 时差调过（费用尺的计时平移）的话，开局动画读到的不是第 0 帧，照没平移的帧算
                    trigger = max(target - self.lead, 1 + self._shift)
                    if gi == start and self.s.again:
                        self._wait_opening()
                    if gi == start and not self.s.resume:
                        self._wait_foreground(trigger)
                        self._may_pause_on_error = True
                    r0 = self._read()
                    if (not taking and r0.paused is True and r0.frame is not None and raw_frame(r0) >= 1   # 子弹时间里时钟也说“暂停”，不算停着
                            and target - self.s.paused_step_max <= r0.frame <= target):
                        seen = r0.frame                           # 本来就停着、离目标不远：从这里步进
                    else:
                        seen = self._wait_until(trigger)
                    cur = self._pause_take() if taking else self._pause_now()
                    paused = True
                    rec.update(lead=self.lead, trigger_seen=seen, paused_at=cur)
                    if self._pressed_pause:                       # 本来就停着（开局、手动暂停）不算延迟
                        base = trigger if seen - trigger <= 2 else seen   # 开始等时已经过了触发点：从读到的帧算
                        self._note_lag(cur - base, tag)
                    if not taking:
                        self._speed_in_pause(cur)
                try:
                    cur = self._step_to(target, cur, slow=True) if taking else self._step_to(target, cur)   # 拿着：在侧视子弹时间里步进（用户 2026-12-16）
                finally:                                          # 步进中途停下也要记：查原因正要看这一组（真机 2026-12-14 三次都缺）
                    # gap_ms：这一组最后一步等的毫秒（没步进是空的）；step_gap 每一步的，和 step_adv 一一对应
                    rec.update(gap_ms=self.last_gaps[-1] if self.last_gaps else None, fast=self._fast, step_adv=list(self.last_advs),
                               step_gap=list(self.last_gaps), step_keys=list(self.last_keys), hold_ms=round(self.hold, 1))
                    if self.last_rescue:
                        rec["step_rescue"] = self.last_rescue
                if taking:                                    # 到了这一组的帧：暂停中再点一下拿着的卡 / 点空白处关掉单位面板，直接做这一组
                    rec["stepped_while_holding"] = True
                    cur = self._release_take(cur)
                    taking, released = False, True
                self.bar.at(cur)
                rec.update(at=cur, steps_taken=self.last_steps)
                late = cur - target
                if late > 0:
                    too_late = 0 <= self.s.max_late < late
                    why = "，游戏卡了一下，卡完一口气多走的" if self._hitched else ""
                    rec["hitched"] = self._hitched
                    msg = f"{tag} 第 {target} 帧：停在了 {cur}（超了 {late} 帧{why}）"
                    self.log(Detail(msg, brief=msg if too_late else None))   # 不停的话视窗里并进下面的组标题；要停就在这里说是哪一组
                    if too_late:
                        raise Abort(f"超了 {late} 帧（上限 {self.s.max_late}{why}），这组不做，停下（游戏留在暂停）", "late")
                if self.checkpoints:
                    self.checkpoints.reached(gi + 1, cur)
                if self.s.stop_at == gi + 1:
                    rec["checkpoint"] = True
                    result = self._stop_point(gi + 1, cur, f"到了第 {gi + 1} 组，这一组没做")
                    break
                if not self.learned and any(s.op == "deploy" or (s.op == "take" and s.take_kind() == "card") for s in steps):
                    self._learn_cards()
                # 视窗里只留组号（“从第几组”接着跑要用）和超了几帧；帧、步进次数、间隔写日志文件（用户 2026-12-16）
                self.log(Detail(f"{tag} 第 {target} 帧" + (f"（轴里 {f}，加偏移 {target - f}）" if target != f else "")
                                + f"：{len(steps)} 步（步进了 {self.last_steps} 次"
                                + (f"，间隔 {self.last_gaps[-1]:.1f} 毫秒）" if self.last_gaps else "）"),
                                brief=tag + (f" 第 {target} 帧停在了 {cur}，超了 {late} 帧" if late > 0 else "")))
                self._cur, self._target = cur, target
                for i, st in enumerate(steps):
                    self._more = i + 1 < len(steps)
                    over = self._cur - target
                    if i and 0 <= self.s.max_late < over:     # 前一步等技能时多走了（卡了一下、暂停漏了）：和超帧一样停（Dot 2026-12-23）
                        raise Abort(f"等技能时多走了，超了 {over} 帧（上限 {self.s.max_late}），同一帧剩下的 {len(steps) - i} 步不做，"
                                    "停下（游戏留在暂停）", "late")
                    self._do(st)
                cur = self._cur                               # 选中单位时可能走了帧
                if released:                                  # 子弹时间只算拿取到下一步做完（用户 2026-12-17）
                    self.log("  解除子弹时间")
                self._save_report()
                if any(s.op == "pause" for s in steps):       # 轴里的“暂停”：不按继续，等玩家自己继续（用户 2026-12-16）
                    if self.s.exit_at_pause and gi + 1 < len(self.groups):
                        result = self._stop_point(gi + 2, cur, f"第 {gi + 1} 组有暂停，这一组已做完")
                        break
                    if gi + 1 < end:                          # 最后一组就不等了：游戏留在暂停，轴到这里结束
                        note = "；".join(s.note.strip() for s in steps if s.op == "pause" and (s.note or "").strip())
                        rec["player_pause"] = self._wait_player(cur, note)
                    paused = False
                    continue
                near = max(self.lead + self.s.lead_margin, self.s.near_frames)
                if gi + 1 >= end:
                    continue                                  # 最后一组：做完不按继续，游戏留在暂停再报完成（用户 2026-12-16）；拿取的话还拿着、侧视
                if steps[-1].op == "take":                    # 拿取（用户 2026-12-16）：拿着继续，子弹时间一直到下一组
                    taking = True
                    self.log("  进入子弹时间：拿着步进到下一步，做完再解除")
                    if self.target_of(self.groups[gi + 1][0]) - cur <= near:
                        continue                              # 下一组很近：不继续，拿着直接步进过去，到了再放下
                    self._resume_take(cur)
                    paused = False
                    continue
                if self.target_of(self.groups[gi + 1][0]) - cur <= near:
                    continue                                  # 下一组很近（near_frames 或 提前量 + margin 以内）：不取消暂停，直接步进过去
                self._resume()
                paused = False
            else:
                self.state = "完成"
                self._status()
                self.log(f"轴执行完：{end - start} 组" + ("（只做了一部分）" if end < len(self.groups) else "")
                         + ("，游戏停在暂停" if end > start else ""))
        except Abort as e:
            if e.code == "battle_over" and self.checkpoints:
                e = self.checkpoints.explains() or e
            result, self.end = f"停止：{e}", e.code
            self.state = "停止"
            self.log(result)
            evidence = self._evidence("stop")
        except StepError as e:
            result = f"出错停下（游戏留在暂停，可以手动接着打；从下一组接着跑用“从第几组”）：{e}"
            self.end = "step"
            self.state = "出错"
            self.log(result)
            evidence = self._evidence("error")
        except OSError as e:                                  # 系统拒绝了某个输入（以前这里不接，明细就不落盘了；审计 C02）
            result, self.end = f"出错停下：系统拒绝了输入（{e}）。游戏停没停、键有没有按着看下面的日志", "input"
            self.state = "出错"
            self.log(result)
            evidence = self._evidence("error")
        except BaseException:                                 # Ctrl+C、没料到的错：照原样往外抛，下面收尾时把明细存下来
            result, self.end = "中断：Ctrl+C 或程序出错，没正常收尾", "crash"
            try:                                              # 只留证据；这里再出什么事都不能盖掉原来那个错
                self.log(result)
                self._evidence("crash")
            except BaseException:  # noqa: BLE001
                pass
            raise
        finally:
            if self.checkpoints:
                self.checkpoints.stop()
            if self.s.smart_speed and self.end != "done" and (self.speed_now == 2 or (self._spd or {}).get("pending")):
                self.log("注意：停下时游戏可能还在 2X（智能倍速切上去还没切回来），接手前看一眼右上角")
            self._final_release()
            self._save_report(result)                         # 不管怎么结束都存一次：收尾查到的没松开的键、被打断那一组已经做过的操作
            self._status()                                    # 以前只在正常返回时存，Ctrl+C 时这些只进了文本日志（Dot 2026-12-11 B4）
        rep = self._report(result)
        rep["evidence"] = evidence
        self._save_report(result)
        if self.report_path is not None:
            save_report(self.report_path, rep)
        return rep


def save_report(path, rep):
    def conv(o):
        if hasattr(o, "__dict__"):
            return o.__dict__
        return str(o)
    path.write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=conv), encoding="utf-8")


def save_result(path, result):
    """运行没正常收尾（Ctrl+C、程序出错）、手里只有一句结果时用：明细文件里已经写下的（版本、轴、做过的组、没松开的键）
    留着，只改“result”。以前整份覆盖成一句话，出事时最需要的东西反而没了（第二次全量审计 C09）。返回写下去的那份。"""
    try:
        old = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = None
    rep = dict(old) if isinstance(old, dict) else {}
    rep["result"] = result
    save_report(Path(path), rep)
    return rep
