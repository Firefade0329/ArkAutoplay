"""游戏内时钟。

- SealClock（默认）：在本进程里跑队友印章费用尺的 RulerEngine（截图后端 + OrangeClock），后台线程按 60 Hz 取样。
  涤墨里用顶部印章条当主时钟（1200 帧一圈）；别的关没有印章条，数右下角费用条走了几格（SURE、COVERED）。
- HttpClock：如果队友的尺子 exe 已经开着，读它的本地接口 http://127.0.0.1:2606/（totalElapsedFrames 等）。
- FakeClock：离线演练用，模拟一局在跑的游戏（每秒 30 帧，空格切换暂停），配合 inputs.NullInput 检查执行逻辑。

统一读数 Reading：frame（战斗开始为 0 的逻辑帧，含费用尺的计时平移；读不到为 None）、paused、in_battle、source、t（取样时刻）、
flaky（费用尺说这一读不稳，小窗圆点标红）、shift（这一读含的计时平移：认“是不是新的一局”时要先扣掉，用户 2026-12-22）、
speed（同一张图上右上角的倍速键，SpeedLook）、img_t（这张画面是游戏什么时候画出来的：游戏卡住时读数照样新，画面是旧的）。
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from collections import deque
from dataclasses import dataclass

from arkautoplay.logtext import Detail
from arkautoplay.paths import setup_ruler_path

setup_ruler_path()


@dataclass
class Reading:
    frame: int | None
    paused: bool | None
    in_battle: bool
    source: str
    t: float
    note: str = ""
    lost: bool | None = None        # 这张画面上有没有掉耐久的红标；只在启用实战检查点时取样
    flaky: bool = False
    shift: int = 0
    speed: int | str | None = None  # 1 / 2 / "hidden"（不在平常的战斗画面）/ "unknown"（在，认不出）；None 是没取样
    img_t: float | None = None      # 游戏画出这张画面的时刻（perf_counter）；None 是这个时钟说不出
    same_s: float = 0.0             # 同一张画面已经看了多久（Pictures.note 填）：游戏卡住、没画新的就一直涨


# 主时钟读得准的来源：涤墨是印章条，别的关是费用条（费用尺 core/cost_clock.py）；和它正好被挡住、只能推的来源
SURE = ("orange_seal", "cost_bar")
COVERED = ("orange_frozen", "cost_covered")
MAIN = SURE + COVERED


IDLE_AFTER_S = 1.0                  # 不在战斗这么久以后（菜单、编队、结算），时钟放慢
IDLE_PERIOD_S = 0.05                # 放慢到每秒 20 次：开局动画第 0 帧要站 1.4 秒以上，来得及


def raw_frame(r):
    """扣掉计时平移的帧：认开局（第 0～3 帧）、认重开（退到头一秒）时用，别的都用平移后的 r.frame。"""
    return None if r.frame is None else r.frame - (getattr(r, "shift", 0) or 0)


class SpeedLook:
    """从时钟的截图里读右上角倍速键（vision.speed_of），两种界面缩放各取一块。它和暂停键挨着，跟着时钟的行一起截，
    不用另外截整幅图（以前报轴时每秒另截 4 张，智能倍速每次要看也截一张）。"""

    def __init__(self, profile):
        from ark_costruler.types import Rect

        from arkautoplay.hud import Hud
        from arkautoplay.vision import speed_box
        w, h = profile.native_resolution.width, profile.native_resolution.height
        scales = [profile.capture.ui_scaler] + ([profile.alt_ui_scale.ui_scaler] if profile.alt_ui_scale is not None else [])
        self.size, self.at = (w, h), {}
        for s in scales:
            hud = Hud(w, h, s * 100)
            x0, y0, x1, y1 = speed_box(hud)
            self.at[s] = (hud, Rect(x0, y0, x1 - x0, y1 - y0))
        self.rows = tuple(Rect(b.x, y, b.width, 1) for _, b in self.at.values() for y in range(b.y, b.bottom))

    def read(self, frame, scale):
        from ark_costruler.core.color import extract_block

        from arkautoplay import vision as V
        hud, box = self.at.get(scale) or (None, None)
        if hud is None or (frame.width, frame.height) != self.size:
            return None
        px = extract_block(frame, box)
        if px is None or px.shape[:2] != (box.height, box.width):
            return None
        st, _ = V.speed_of(px[..., :3].min(axis=2) > V.SPEED_BRIGHT, hud)
        return "unknown" if st is None else st


class Pictures:
    """游戏最近一会儿的新画面是什么时候画出来的。游戏卡一下时没有新画面，截图却照样“成功”（给的是上一张）。
    按键能不能松、停没停住能不能算数，都要看按键以后游戏画过新的没有。"""

    FLOW_S = 0.045                                          # 平时新画面隔得比这短，才谈得上“卡住了”
    STALL_S = 0.05                                          # 两张新画面隔这么久就是卡了一下
    PAUSE_N = 15                                            # 停着时见过这么多张新画面，就知道这台电脑停着也一直画

    def __init__(self):
        self._at = deque(maxlen=24)
        self._new_t = None                                    # 最近一张新画面是哪一刻第一次截到的
        self._still = None                                    # 停在同一帧：(帧, 从什么时候起)
        self._seen = self._ticks = 0

    def note(self, r):
        """记一张读数，顺便填 r.same_s。同一张画面看了多久从第一次截到它算起，不拿截图时刻减上屏时刻：有的电脑画面一直晚几十
        毫秒才截得到，那是晚，不是卡（审查 2026-12-22：照后一种算，晚 65 毫秒以上的电脑一局都打不完）。"""
        new = bool(r.img_t) and (not self._at or r.img_t > self._at[-1])
        if new:
            self._at.append(r.img_t)
            self._new_t = r.t
        r.same_s = r.t - self._new_t if r.img_t and self._new_t is not None else 0.0
        if not (r.paused is True and r.in_battle and r.source in SURE):
            self._still = None
        elif self._still is None or self._still[0] != r.frame:
            self._still = (r.frame, r.t)
        elif r.t - self._still[1] > 0.2 and self._ticks < 10 * self.PAUSE_N:
            self._ticks += 1
            self._seen += new

    @property
    def in_pause(self):
        """暂停着的时候这台电脑是不是也一直有新画面：True / False；还没看够是 None。"""
        if self._seen >= self.PAUSE_N and self._seen >= 0.5 * self._ticks:
            return True
        return False if self._ticks >= 3 * self.PAUSE_N else None

    def stalled(self, since):
        """since 以后游戏卡过没有：有两张新画面隔得比 STALL_S 还久。"""
        a = list(self._at)                                    # 一次拷出来：时钟线程随时在往里加，边加边遍历会报错
        return any(y - x > self.STALL_S for x, y in zip(a, a[1:]) if y > since)

    def last(self):
        """最近一张新画面是什么时候画的；还没有给 0。"""
        return self._at[-1] if self._at else 0.0

    def flowing(self, now):
        """刚才一直在出新画面（现在可能正卡着）。"""
        a = list(self._at)
        if len(a) < 6 or now - a[-1] > 3.0:
            return False
        gaps = sorted(y - x for x, y in zip(a, a[1:]))
        return gaps[len(gaps) // 2] <= self.FLOW_S


NATIVE_SIZES = ((1920, 1080), (2560, 1440))


def near_native(w, h):
    """画面大小算哪一套配置：正好是，或者窗口边框吃掉了几个像素（1920 宽的屏幕上开 1920×1080 的窗口，画面是 1918×1080）。"""
    return next((s for s in NATIVE_SIZES if 0 <= s[0] - w <= 4 and 0 <= s[1] - h <= 4), None)


class NearNative:
    """截图后端外面包一层：画面比标准大小窄一两个像素时，把费用尺要看的地方挪到界面实际画的位置（界面贴着边画：右边的跟着右边走，
    中间的挪一半），费用尺看到的还是标准大小。只给没有印章条的关用（on）：费用条一帧走 5 个多像素，差一个没关系；印章条一帧
    不到一个像素，差一个就错一帧，照旧当成分辨率不对。"""

    def __init__(self, backend, size, native):
        self.backend, self.size, self.native, self.on = backend, tuple(size), tuple(native), False
        self._at = {}

    def __getattr__(self, name):
        return getattr(self.backend, name)

    def _moved(self, r):
        got = self._at.get(r)
        if got is None:
            (w, h), (nw, nh) = self.size, self.native
            dx = (nw - w) * (0 if r.right < nw / 3 else 2 if r.x > nw * 2 / 3 else 1) // 2
            got = self._at[r] = type(r)(r.x - dx, r.y - (nh - h if r.y > nh / 2 else 0), r.width, r.height)
        return got

    @property
    def rois(self):
        return self.backend.rois

    @rois.setter
    def rois(self, rows):
        self.backend.rois = tuple(self._moved(r) for r in rows) if self.on else rows

    def grab_frame(self):
        image = self.backend.grab_frame()
        if image is None or not self.on or (image.width, image.height) != self.size:
            return image
        from ark_costruler.core.color import extract_block, extract_row_rgb
        from ark_costruler.types import Frame
        return Frame(*self.native, image.timestamp_s, metadata=image.metadata,
                     row_sampler=lambda r: extract_row_rgb(image, self._moved(r)),
                     block_sampler=lambda r: extract_block(image, self._moved(r)))


class SealClock:
    """后台线程跑队友的 RulerEngine。profile：auto / pc_1080p / pc_1440p；backend：auto / wgc / dxgi / bitblt。
    seal_bar：这一关有没有印章条（只有涤墨有）；没有就只读费用条，ui 是游戏的界面缩放（0.9 / 1.0，没有印章条时认不出来，要告诉它）。"""

    def __init__(self, profile="auto", backend="auto", hwnd=None, frames_per_dp=None, hz=None, log=print, seal_bar=True, ui=None):
        self.profile_name = profile
        self.backend_name = backend
        self.hwnd = hwnd
        self.frames_per_dp = frames_per_dp
        self.hz = hz
        self.log = log
        self._lock = threading.Condition()                    # 有新读数时叫醒等着的（wait_new）
        self._latest = Reading(None, None, False, "idle", time.perf_counter(), "未启动")
        self.pictures = Pictures()
        self._stop = threading.Event()
        self._thread = None
        self.error = None
        self.engine = None
        self.life_probe = None
        self._stage = (bool(seal_bar), ui)

    def set_stage(self, seal_bar, ui=None):
        """换了关卡或者界面缩放：时钟线程下一张图起照新的读。"""
        self._stage = (bool(seal_bar), ui)

    def _client_size(self):
        """游戏画面（窗口客户区）多大；不知道窗口、读不到给 None。"""
        if not self.hwnd:
            return None
        try:
            from arkautoplay.winapi import client_rect
            return tuple(client_rect(self.hwnd)[2:])
        except Exception:  # noqa: BLE001
            return None

    def _window_profile(self):
        """profile 是 auto、知道窗口时：按窗口客户区大小挑 pc_1440p / pc_1080p（和费用尺 _auto_select_pc_profile 一样的规则）。
        费用尺自己挑时按标题找窗口，找不到日服窗口就退回看显示器分辨率；这里直接看窗口。挑不出来给 None，交给费用尺。"""
        size = self._client_size()
        if self.profile_name.lower() != "auto" or not size:
            return None
        return {(2560, 1440): "pc_1440p", (1920, 1080): "pc_1080p"}.get(near_native(*size))

    def _build(self):
        from ark_costruler.capture.registry import create_backend
        from ark_costruler.cli import _auto_select_pc_profile
        from ark_costruler.config import resolve_profile
        from ark_costruler.core.clock import OrangeClock
        from ark_costruler.core.engine import RulerEngine

        from arkautoplay.winapi import TITLES
        name = self._window_profile() or _auto_select_pc_profile(requested_profile=self.profile_name, hwnd=self.hwnd)
        profile = resolve_profile(name, None)
        # 费用尺的截图后端给了 hwnd 也按标题筛窗口，它默认只认“明日方舟”“Arknights”：把日服的“アークナイツ”一起传进去（不改费用尺）
        kwargs = {"hwnd": self.hwnd, "title_patterns": TITLES} if self.hwnd else {"title_patterns": TITLES}
        backend = create_backend(self.backend_name, profile=profile, **kwargs)
        backend.start()
        try:
            size = self._client_size()
            if size and near_native(*size) and size not in NATIVE_SIZES:
                backend = NearNative(backend, size, near_native(*size))
            lut, alt = RulerEngine._load_profile_luts(profile)
            from ark_costruler.core.costbar import CostBarFallback
            # 左端那段淡色渐变（cost_bar_lead_px）由费用尺的时钟设到 costbar 上（费用尺 42d8c74），这里不另外校准
            costbar = CostBarFallback(profile.cost_bar_roi, frames_per_dp=int(self.frames_per_dp or 30))
            clock = OrangeClock(profile, lut=lut, alt_lut=alt, costbar=costbar)
            clock.cost_frames_per_dp = int(self.frames_per_dp) if self.frames_per_dp else None   # 没写明：每局开头自己认
            engine = RulerEngine(profile=profile, backend=backend, clock=clock)
        except Exception:
            try:
                backend.stop()                                # 已经开了的截图后端要关掉（审计 F18）
            except Exception:  # noqa: BLE001
                pass
            raise
        return profile, backend, engine

    def _run(self):
        try:
            profile, backend, self.engine = self._build()
        except Exception as e:  # noqa: BLE001
            self.error = f"时钟启动失败：{type(e).__name__}: {e}"
            self.log(self.error)
            return
        period = 1.0 / float(self.hz or profile.capture.target_hz or 60.0)
        self.log(Detail(f"时钟：配置 {profile.name}，截图后端 {getattr(backend, 'name', '?')}"))
        # 分辨印章条涨落的那几行（费用尺 direction_cue）只在刚读钟、还没认准时才取。一直取的话，慢的那 5% 截图
        # 从 3 毫秒变成 8～18 毫秒（2026-12-20 量的），暂停会跟着晚
        from ark_costruler.capture.registry import _direction_cue_rois
        rows = tuple(getattr(backend, "rois", ()) or ())
        cue = _direction_cue_rois(profile) if rows else []
        base_rows = tuple(r for r in rows if r not in cue)
        cue_rows = tuple(r for r in rows if r in cue)
        from ark_costruler.capture.registry import cost_clock_rois
        cost_rows = tuple(cost_clock_rois(profile)) if rows else ()    # 没有印章条的关才取
        active = (None, True, False)                          # 现在取的是哪几行：（耐久取样，要不要看涨落，是不是只读费用条）
        try:
            look = SpeedLook(profile)
        except Exception as e:  # noqa: BLE001                 # 看不了倍速键不影响读钟
            look = None
            self.log(Detail(f"时钟：倍速键取样没建起来（{type(e).__name__}: {e}）"))
        if look is not None and rows:
            if isinstance(getattr(backend, "last_new_s", None), float):      # 能整块截的后端（WGC）才加，别的后端多一行就多截一次
                base_rows += look.rows
                active = None
            else:
                look = None
        idle_since = None                                     # 从什么时候起不在战斗：在菜单里慢点看，省占用
        said = 30                                             # 说过的每费帧数
        stage = (True, None)                                  # 费用尺现在照哪种关卡读
        try:
            while not self._stop.is_set():
                t0 = time.perf_counter()
                try:
                    if self._stage != stage:
                        stage = self._stage
                        if isinstance(backend, NearNative):
                            backend.on = not stage[0]
                        self.engine.clock.use_costbar_only(not stage[0], stage[1])
                    probe = self.life_probe
                    want = (probe, bool(cue_rows) and self.engine.clock.wants_direction_cue, not stage[0])
                    if rows and want != active:
                        # WGC 只取扫描线，在截图线程内切换。关掉检查点、认准涨落以后恢复原取样量。
                        backend.rois = (base_rows + (cue_rows if want[1] else ()) + (cost_rows if want[2] else ())
                                        + (probe.rows if probe else ()))
                        active = want
                    lost = speed = None
                    if probe is None and look is None:
                        snap = self.engine.tick()
                    else:
                        image = backend.grab_frame()
                        snap = self.engine.step_frame(image) if image is not None else None
                        if snap is not None:
                            if probe is not None:             # 掉耐久那一下整条闪红，时钟可能正好认不出在战斗：照样看
                                drawn = getattr(backend, "last_new_s", None)
                                at = snap.adjusted_total_frame if snap.reading.in_battle else None
                                lost = probe.sample(image, drawn if isinstance(drawn, float) else None, at)
                            if look is not None and snap.reading.in_battle:
                                speed = look.read(image, self.engine.clock.active_ui_scaler)
                                if speed in (1, 2):
                                    self.engine.clock.game_speed = speed   # 费用满着的时候没东西能数帧，只能按时间推
                except Exception as e:  # noqa: BLE001
                    with self._lock:
                        self._latest = Reading(None, None, False, "error", t0, f"{type(e).__name__}: {e}")
                        self._lock.notify_all()
                    time.sleep(0.2)
                    continue
                if snap is not None:
                    cost = getattr(self.engine.clock, "cost", None)
                    if not self.frames_per_dp and cost is not None and cost.frames_per_dp not in (None, said):
                        said = cost.frames_per_dp
                        self.log(f"时钟：这一局 {said} 帧回 1 费" + ("（回费减慢了）" if said > 30 else ""))
                    r = snap.reading
                    src = getattr(r.source, "value", str(r.source))
                    frame = snap.adjusted_total_frame if src != "idle" else None
                    raw = getattr(r, "total_frame", None)
                    shift = frame - raw if isinstance(frame, int) and isinstance(raw, int) else 0   # 这一读含的计时平移
                    img_t = getattr(backend, "last_new_s", None)
                    now = Reading(frame, bool(r.is_paused), bool(r.in_battle), src, t0, r.note, lost,
                                  bool(getattr(r, "is_flaky", False)), shift, speed,
                                  img_t if isinstance(img_t, float) and img_t > 0 else None)
                    self.pictures.note(now)
                    with self._lock:
                        self._latest = now
                        self._lock.notify_all()
                    idle_since = (idle_since or t0) if src == "idle" else None
                dt = time.perf_counter() - t0
                wait = IDLE_PERIOD_S if idle_since is not None and t0 - idle_since > IDLE_AFTER_S and not self.hz else period
                if dt < wait:
                    time.sleep(wait - dt)
        finally:
            try:
                backend.stop()
            except Exception:  # noqa: BLE001
                pass

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="seal-clock", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)

    def latest(self):
        with self._lock:
            return self._latest

    def wait_new(self, t, timeout):
        """等到有比 t 那一刻更新的读数，最多等 timeout 秒。读数一出来就醒，不用每 2 毫秒来问一次。"""
        with self._lock:
            self._lock.wait_for(lambda: self._latest.t != t, timeout)

    # —— 时差调整（小窗选单）：就是费用尺自己的计时平移，下一张读数起生效，跨局保留（和费用尺一样，用户 2026-12-22）——
    def timer_shift(self):
        return int(self.engine.timer_offset) if self.engine is not None else 0

    def adjust_timer(self, frames):
        if self.engine is not None:
            self.engine.adjust_timer(int(frames))

    def reset_timer(self):
        if self.engine is not None:
            self.engine.reset_timer()

    def undo_reset_timer(self):
        return bool(self.engine is not None and self.engine.undo_reset_timer())

    def can_undo_reset(self):
        return bool(self.engine is not None and self.engine.can_undo_reset)

    def ui_scaler(self):
        """队友时钟认出的界面缩放（0.9 / 1.0）；还没锁定给 None。"""
        try:
            return float(self.engine.clock.active_ui_scaler) if self.engine is not None else None
        except Exception:  # noqa: BLE001
            return None

    def trace(self, limit=600):
        """时钟最近的读数记录（出事时存下来排查）。"""
        try:
            return self.engine.get_trace(limit=limit) if self.engine is not None else []
        except Exception as e:  # noqa: BLE001
            return [{"error": str(e)}]


class HttpClock:
    """读外部费用尺 exe 的本机接口。读数来源取接口里的 sealClock.source（印章条 / 被挡住 / 费用条估算），
    读数时刻只在采样序号或截图时刻变了时才更新（尺子卡住时读数会变旧，执行器的过期检查才管用；第四轮审计 F05）。
    接口里没有这几个字段（原版尺子）时照旧：来源记 http，每次请求都当新读数。"""

    def __init__(self, url="http://127.0.0.1:2606/", timeout=0.2):
        self.url = url
        self.timeout = timeout
        self.error = None
        self._key = None
        self._fresh_t = None

    def start(self):
        pass

    def stop(self):
        pass

    def latest(self):
        t = time.perf_counter()
        try:
            with urllib.request.urlopen(self.url, timeout=self.timeout) as r:      # 只连本机
                s = json.loads(r.read().decode("utf-8"))
        except (OSError, ValueError) as e:
            return Reading(None, None, False, "error", t, str(e))
        st = str(s.get("battleState") or "")
        paused = True if "paus" in st.lower() else (False if st else None)
        seal = s.get("sealClock") if isinstance(s.get("sealClock"), dict) else {}
        source = str(seal.get("source") or "http")
        running = bool(s.get("isRunning"))
        frame = s.get("totalElapsedFrames") if running and st.lower() != "idle" and source != "idle" else None
        key = (s.get("sampleIndex", s.get("frameId")), s.get("captureTimestampNs"))
        if key == (None, None) or key != self._key or self._fresh_t is None:
            self._key, self._fresh_t = key, t
        return Reading(frame, paused, running, source, self._fresh_t, st)


class FakeClock:
    """模拟一局游戏：运行中按墙钟每秒 30×speed 帧，空格切换暂停。给离线演练和测试用。

    ideal_step=True 时模拟“理想的步进”：用快速按法（tap=True，执行器步进 / 选中时的按法）取消暂停、0.2 秒内又暂停，
    正好走 1 帧（不管 speed）；5 毫秒内又暂停（选中单位那一瞬间）不走帧。
    这只是为了检查执行器的流程；真游戏一次步进走几帧要真机测（docs/真机测试步骤.md 第 6 步）。"""

    def __init__(self, speed=1.0, start_frame=0, ideal_step=True, paused=False):
        self.speed = speed
        self.ideal_step = ideal_step
        self._frame = float(start_frame)
        self._paused = paused
        self._t = time.perf_counter()
        self._resumed_at = -1e9
        self._tap_resume = False
        self._frame_at_resume = self._frame
        self._lock = threading.Lock()
        self.error = None
        self.events = []

    def _advance(self):
        now = time.perf_counter()
        if not self._paused:
            self._frame += (now - self._t) * 30.0 * self.speed
        self._t = now

    def start(self):
        pass

    def stop(self):
        pass

    def toggle_pause(self, tap=False):
        with self._lock:
            self._advance()
            now = time.perf_counter()
            if self._paused:
                self._paused = False
                self._resumed_at = now
                self._tap_resume = tap
                self._frame_at_resume = self._frame
            else:
                if self.ideal_step and tap and self._tap_resume and now - self._resumed_at < 0.2:
                    if now - self._resumed_at < 0.005:            # “取消暂停—点单位—再暂停”那一瞬间：不走帧
                        self._frame = self._frame_at_resume
                    else:
                        self._frame = float(int(self._frame_at_resume) + 1)
                self._paused = True
            self.events.append(("pause" if self._paused else "resume", int(self._frame)))

    def latest(self):
        with self._lock:
            self._advance()
            return Reading(int(self._frame), self._paused, True, "fake", time.perf_counter())
