"""游戏内时钟。

- SealClock（默认）：在本进程里跑队友印章费用尺的 RulerEngine（截图后端 + OrangeClock），后台线程按 60 Hz 取样。
  涤墨里用顶部印章条当主时钟（1200 帧一圈），别的关卡、非原生分辨率时它自己退回右下角费用条（要给每费帧数）。
- HttpClock：如果队友的尺子 exe 已经开着，读它的本地接口 http://127.0.0.1:2606/（totalElapsedFrames 等）。
- FakeClock：离线演练用，模拟一局在跑的游戏（每秒 30 帧，空格切换暂停），配合 inputs.NullInput 检查执行逻辑。

统一读数 Reading：frame（战斗开始为 0 的逻辑帧；读不到为 None）、paused、in_battle、source、t（取样时刻）。
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request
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


def guarded_costbar(roi, frames_per_dp=30):
    """队友费用尺的费用条读取器，外面包一层：费用条整条看不见、再原样回来时，不把它当成“往前走了一小段”。

    队友真机（2026-12-09，1920×1080，界面缩放 100%）：暂停中部署，收尾时画面暗了约半秒，印章条和费用条都读不到
    （费用条读成 0 像素）；恢复后两条都和之前一模一样，可费用条从 0 变回 1～5 像素，费用尺按“被挡住时费用条走了”
    给帧数加了 1（时钟记录里标的是 costbar_assist_occlusion）。游戏没动，程序却读到帧变了，停在“继续前游戏不在暂停”。
    只在费用条很短时出（开局头几帧、每点费用刚回零的头几帧）：长的时候 0 → 几十像素跳得太大，费用尺自己不认。
    这里只拦一种情况：白条从没满的长度直接变成 0（真的费用条只会从接近满的地方回零），之后回来时长度和消失前一样。
    回来时长度不一样（消失期间游戏真的在走）照原样交给费用尺。

    变成 0 还有一种是真的：攒满一点费用、从头来过。只有消失前离满不到 WRAP_FRAMES 帧的长度才当成这种（last_step 记 1，
    wrap_from 记下消失前的长度，回来还是那么长的话 guarded_clock 再退掉）；离得远的是整条看不见了，不数（外部审计 2026-12-13 A06）。"""
    from dataclasses import replace

    from ark_costruler.core.costbar import CostBarFallback

    class GuardedCostBar(CostBarFallback):
        _gone_from = None                                     # 白条消失前的长度（像素）；没在“消失中”为 None
        last_step = 0                                         # 最近一次取样数了几帧（guarded_clock 用）
        wrap_from = None                                      # 最近一次取样正好回零：回零前的长度

        def reset(self):
            super().reset()
            self._gone_from = self.wrap_from = None

        def observe_step(self, frame, *, master_committed_delta=0):
            prev = self._last_white_px
            r = super().observe_step(frame, master_committed_delta=master_committed_delta)
            if r.total_px <= 0:
                return r
            if r.white_px == 0:
                if self._gone_from is None and prev and prev < int(r.total_px * 0.80):
                    self._gone_from = prev
                rate = self.estimated_px_per_frame or r.total_px / self.frames_per_dp
                if r.wrapped and r.total_px - prev <= WRAP_FRAMES * rate:
                    self.last_step, self.wrap_from = r.step_frames, prev
                return r
            came_back_same = self._gone_from is not None and r.white_px == self._gone_from
            self._gone_from = None
            if came_back_same and r.step_frames > 0:
                r = replace(r, step_frames=0)
            self.last_step = r.step_frames
            return r

    return GuardedCostBar(roi, frames_per_dp=frames_per_dp)


WRAP_FRAMES = 2.0                                         # 费用条离满不到这么多帧时变成 0，才当成攒满一点费用
REANCHOR_AHEAD = 6                                        # 印章条重新对准时，比费用条数出来的帧最多超前这么多帧
REANCHOR_AHEAD_RATIO = 0.25                               # 再加上被挡住期间数了的帧的这个比例（费用涨得慢时费用条会少数几帧）
BAR_STILL_S = 0.25                                        # 费用条这么久没动（费用满了、也被挡住了）就不拿它当依据
REANCHOR_INSIST_S = 1.0                                   # 同一个“超前”的位置这么久以后还在：不是一闪而过的数字，照费用尺的认
PAUSED_ASSIST_S = 0.25                                    # 停住超过这么久，费用条再“走”也不是游戏走了（真机：真走的那一下在停住后 0.02 秒内）


def guarded_clock(profile, lut=None, alt_lut=None, frames_per_dp=30):
    """队友的 OrangeClock 外面包一层，补两处印章条被挡住时的毛病（队友真机 2026-12-13，2560×1440；费用尺源码没动）。
    被挡住时费用尺靠右下角费用条一帧一帧往前数，这本来是准的。

    1. 重新对准时认错（GuardedSolver）：敌人和橙色的伤害数字盖在印章条上，数字的边缘一直在往右飘，费用尺看它走了 8 帧
       就当成印章条，帧一下多了 18 / 22，程序按“时钟帧跳了”停下。现在：费用条正在走、而新位置比费用条数出来的超前太多，
       就不认，接着找。真机 26 次正常的重新对准只差 0～3 帧。另外，一直停着的时候还在动的边肯定不是印章条（游戏停着、
       数字的动画照样在飘），那一段走的不算数。
    2. 被挡住时少数（GuardedClock.tick）：游戏走一帧同时停住，画面上已经是暂停，费用尺就不数费用条的这一下。步进每次都是
       这样停的，所以爆炸盖住印章条时时钟落后 1～2 帧，程序多步进，实际做晚了（而且日志里看不出来）。现在：上一次取样
       还在跑、这一次刚停住时，费用条走了的照数。一直停着时费用条变了（界面盖住又回来）仍然不数。
    3. 停着时拖卡盖住费用条，多数 1 帧（GuardedClock.tick）：印章条停在几帧长得一样的位置时，费用尺看费用条往前走了
       就补 1 帧（costbar_assist_plateau），停着也补。队友真机 2026-12-17（1920×1080）连着三局在第 3216 帧停住部署
       最右边那张卡，拖卡经过费用条，白条被盖住又露出来，时钟读成 3217，程序停在“部署前游戏不在暂停”；印章条一直没动、
       停下截图里游戏也停着。现在：停住超过 PAUSED_ASSIST_S 以后这样补的 1 帧退掉。步进停住的那一下照补（真机那次是停住后
       0.016 秒）。"""
    from dataclasses import replace

    from ark_costruler.core.clock import OrangeClock
    from ark_costruler.core.solver import MonotonicSolver
    from ark_costruler.types import ClockSource

    class GuardedSolver(MonotonicSolver):
        _hint = None                                          # 时钟现在的帧（费用条数着的也算）
        _hint_still = 0.0                                     # 它多久没动了（只算在跑的时间）
        _ahead = None                                         # 没认的那个位置比费用条超前几帧
        _ahead_s = 0.0                                        # 这样的位置一共看见了多久（看不见候选的时候不算）
        _ahead_gap = 0.0                                      # 中间多久没看见任何候选了
        _paused = False                                       # 上一次取样是不是停着
        _held = False                                         # 上一次和这一次都停着

        def reset(self):
            super().reset()
            self._hint, self._hint_still, self._ahead, self._ahead_s, self._ahead_gap = None, 0.0, None, 0.0, 0.0
            self._paused = self._held = False

        def observe(self, candidates, *, is_paused, hint_frame=None, dt_s=0.0, **kw):
            if hint_frame != self._hint:
                self._hint, self._hint_still = hint_frame, 0.0
            elif not is_paused:
                self._hint_still += dt_s
            if self._ahead is not None and not is_paused:
                if candidates:
                    self._ahead_s, self._ahead_gap = self._ahead_s + dt_s, 0.0
                else:
                    self._ahead_gap += dt_s
                    if self._ahead_gap > BAR_STILL_S:          # 断了这么久就不是“一直在”：从头看起（外部审计 2026-12-13 A16）
                        self._ahead = None
            self._held, self._paused = self._paused and is_paused, is_paused
            return super().observe(candidates, is_paused=is_paused, hint_frame=hint_frame, dt_s=dt_s, **kw)

        def _commit(self, sol):
            super()._commit(sol)
            self._ahead, self._ahead_s, self._ahead_gap = None, 0.0, 0.0

        def _accumulate_pending(self, best, *, hint_frame):
            if self._held and self._pending_latest is not None and best.total_frame != self._pending_latest.total_frame:
                self._clear_pending()                         # 停着时动了：从现在这个位置重新看起
            ok = super()._accumulate_pending(best, hint_frame=hint_frame)
            if not ok or hint_frame is None or self._anchor_frame is None or self._hint_still > BAR_STILL_S:
                return ok
            counted = hint_frame - self._anchor_frame         # 对准丢了以后费用条数了几帧
            ahead = best.total_frame - hint_frame
            if counted <= 0 or ahead <= REANCHOR_AHEAD + REANCHOR_AHEAD_RATIO * counted:
                return ok
            if self._ahead is None or abs(ahead - self._ahead) > 4:
                self._ahead, self._ahead_s, self._ahead_gap = ahead, 0.0, 0.0
            elif self._ahead_s >= REANCHOR_INSIST_S:
                return ok
            self._clear_pending()
            return False

    class GuardedClock(OrangeClock):
        _was_running = False
        _wrap = None                                          # 停住那一下按“费用条回零”数了几帧：（回零前的长度, 几帧）
        _run_t = None                                         # 最近一次读到“在跑”的取样时间（秒）

        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.solver = GuardedSolver(self.lut, self.fsm, confirm_advance=self.profile.solver.confirm_advance)

        def tick(self, frame):
            before, self.costbar.last_step, self.costbar.wrap_from = self.latest_frame, 0, None
            r = super().tick(frame)
            held = self._run_t is None or frame.timestamp_s - self._run_t > PAUSED_ASSIST_S
            if r.note == "costbar_assist_plateau" and r.is_paused and held and r.total_frame is not None:
                self.latest_frame -= 1                         # 停了一阵子了：费用条是被盖住又露出来，不是走了一帧
                self._secondary_assist_frames -= 1
                self._plateau_assist_frames -= 1
                r = replace(r, total_frame=self.latest_frame, subframe_offset=r.subframe_offset - 1,
                            oc=None if r.oc is None else (r.oc - 1) % self.lut.period_frames, note="costbar_plateau_paused_ignored")
            if r.is_paused is False:
                self._run_t = frame.timestamp_s
            if self._wrap is not None and r.costbar_px:        # 又看得见费用条了
                px, n = self._wrap
                self._wrap = None
                if r.is_paused and r.costbar_px == px and r.total_frame is not None and r.total_frame == self.latest_frame == before:
                    self.latest_frame -= n                     # 还是回零前那么长：刚才是整条闪没了，不是走了一帧
                    r = replace(r, total_frame=self.latest_frame)
            elif r.is_paused is False:
                self._wrap = None
            just_stopped, self._was_running = self._was_running and bool(r.is_paused), r.is_paused is False
            n = self.costbar.last_step
            if just_stopped and n > 0 and r.source is ClockSource.ORANGE_FROZEN and before is not None and r.total_frame == before:
                self.latest_frame += n
                self._secondary_assist_frames += n
                self._flaky = True
                self._wrap = (self.costbar.wrap_from, n) if self.costbar.wrap_from is not None else None
                r = replace(r, total_frame=self.latest_frame, is_flaky=True, fusion_used=True, note="costbar_assist_occlusion")
            return r

    return GuardedClock(profile, lut=lut, alt_lut=alt_lut, costbar=guarded_costbar(profile.cost_bar_roi, frames_per_dp=frames_per_dp))


class SealClock:
    """后台线程跑队友的 RulerEngine。profile：auto / pc_1080p / pc_1440p；backend：auto / wgc / dxgi / bitblt。"""

    def __init__(self, profile="auto", backend="auto", hwnd=None, frames_per_dp=None, hz=None, log=print):
        self.profile_name = profile
        self.backend_name = backend
        self.hwnd = hwnd
        self.frames_per_dp = frames_per_dp
        self.hz = hz
        self.log = log
        self._lock = threading.Lock()
        self._latest = Reading(None, None, False, "idle", time.perf_counter(), "未启动")
        self._stop = threading.Event()
        self._thread = None
        self.error = None
        self.engine = None

    def _window_profile(self):
        """profile 是 auto、知道窗口时：按窗口客户区大小挑 pc_1440p / pc_1080p（和费用尺 _auto_select_pc_profile 一样的规则）。
        费用尺自己挑时按标题找窗口，找不到日服窗口就退回看显示器分辨率；这里直接看窗口。挑不出来给 None，交给费用尺。"""
        if self.profile_name.lower() != "auto" or not self.hwnd:
            return None
        try:
            from arkautoplay.winapi import client_rect
            size = tuple(client_rect(self.hwnd)[2:])
        except Exception:  # noqa: BLE001
            return None
        return {(2560, 1440): "pc_1440p", (1920, 1080): "pc_1080p"}.get(size)

    def _build(self):
        from ark_costruler.capture.registry import create_backend
        from ark_costruler.cli import _auto_select_pc_profile
        from ark_costruler.config import resolve_profile
        from ark_costruler.core.engine import RulerEngine

        from arkautoplay.winapi import TITLES
        name = self._window_profile() or _auto_select_pc_profile(requested_profile=self.profile_name, hwnd=self.hwnd)
        profile = resolve_profile(name, None)
        # 费用尺的截图后端给了 hwnd 也按标题筛窗口，它默认只认“明日方舟”“Arknights”：把日服的“アークナイツ”一起传进去（不改费用尺）
        kwargs = {"hwnd": self.hwnd, "title_patterns": TITLES} if self.hwnd else {"title_patterns": TITLES}
        backend = create_backend(self.backend_name, profile=profile, **kwargs)
        backend.start()
        try:
            lut, alt = RulerEngine._load_profile_luts(profile)
            clock = guarded_clock(profile, lut, alt, frames_per_dp=int(self.frames_per_dp or 30))   # 不改费用尺，外面包一层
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
        try:
            while not self._stop.is_set():
                t0 = time.perf_counter()
                try:
                    snap = self.engine.tick()
                except Exception as e:  # noqa: BLE001
                    with self._lock:
                        self._latest = Reading(None, None, False, "error", t0, f"{type(e).__name__}: {e}")
                    time.sleep(0.2)
                    continue
                if snap is not None:
                    r = snap.reading
                    src = getattr(r.source, "value", str(r.source))
                    frame = snap.adjusted_total_frame if src != "idle" else None
                    with self._lock:
                        self._latest = Reading(frame, bool(r.is_paused), bool(r.in_battle), src, t0, r.note)
                dt = time.perf_counter() - t0
                if dt < period:
                    time.sleep(period - dt)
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
