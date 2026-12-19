"""本机实验：代理（agent）。用户用管理员身份开一次 `ArkAutoplay-cli agent --live`，它一直等工作文件夹 agent/ 里的指令文件，
照白名单执行，把经过写进 events.jsonl。Claude 那边是普通权限（游戏是管理员权限，普通权限的程序发的键鼠会被 Windows 挡掉），
只能写指令、读结果。

指令文件：agent/cmd-<编号>.json，一份一个指令，按文件名顺序做，一次只做一个。
  {"do": "restart"}
  {"do": "run", "axis": "七人.txt", "from": 63, "resume": true, "exit_at_pause": true, "stop_at": 70, "slow_drag": true}
  {"do": "run", "axis": "七人.txt", "restart": true, "exit_at_pause": true}   同一个程序里先重开、马上从第 1 组打
  （从头打、不带 restart 时加 --no-skip：开始时已经过了第 1 组就停，不跳着打）
  {"do": "shot"}                       截图，存到 agent/shots/<编号>.png
  {"do": "clock", "seconds": 5}        读几秒时钟（1～30 秒）
只认这几种、这几个字段；轴只能是 axes/ 文件夹里的文件名（不带路径）。别的一律拒绝，不执行。
每个指令的终端输出另存 agent/out-<编号>.txt。
做完的指令文件改名成 .done（拒绝的改成 .rejected），不会再做一次。

events.jsonl 每行一个 JSON：
  {"t": 时刻, "id": 编号, "event": "accepted" | "rejected" | "done", ...}
  done 带 exit（退出码：0 成功，1 出错 / 停止，2 用法不对，3 停在关键点）、result（日志里“结果：”那一行）、out、log（日志文件）。
  代理自己开、关时写 {"event": "agent_start"} / {"event": "agent_stop"}。

停下正在跑的指令：建 STOP 文件（每个指令都带 --stop-file，走急停收尾）。关代理：建 agent/QUIT，或在代理窗口按 Ctrl+C。
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

POLL_S = 0.5
NAME_RE = re.compile(r"^cmd-([A-Za-z0-9_-]{1,40})\.json$")
RUN_KEYS = {"do", "axis", "from", "resume", "exit_at_pause", "stop_at", "slow_drag", "restart"}


class Rejected(ValueError):
    pass


def _int(d, k, lo, hi):
    v = d.get(k)
    if v is None:
        return None
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise Rejected(f"{k} 要是 {lo}～{hi} 的整数")
    return v


def _bool(d, k):
    v = d.get(k, False)
    if not isinstance(v, bool):
        raise Rejected(f"{k} 要是 true / false")
    return v


def build_argv(cmd, cid, folder, axis_dir):
    """白名单：把指令翻成 ArkAutoplay-cli 的参数。不认的一律 Rejected。"""
    if not isinstance(cmd, dict):
        raise Rejected("指令要是一个 JSON 对象")
    do = cmd.get("do")
    if do == "restart":
        if set(cmd) - {"do"}:
            raise Rejected(f"restart 不带别的字段：{sorted(set(cmd) - {'do'})}")
        return ["restart", "--live", "--stop-file"]
    if do == "shot":
        if set(cmd) - {"do"}:
            raise Rejected(f"shot 不带别的字段：{sorted(set(cmd) - {'do'})}")
        out = Path(folder) / "shots" / f"{cid}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        return ["shot", "-o", str(out)]
    if do == "clock":
        if set(cmd) - {"do", "seconds"}:
            raise Rejected(f"clock 只认 seconds：{sorted(set(cmd) - {'do', 'seconds'})}")
        return ["clock", "--seconds", str(_int(cmd, "seconds", 1, 30) or 5)]
    if do == "run":
        extra = set(cmd) - RUN_KEYS
        if extra:
            raise Rejected(f"run 不认这些字段：{sorted(extra)}")
        name = cmd.get("axis")
        if not isinstance(name, str) or not name or name != Path(name).name or name in (".", ".."):
            raise Rejected("axis 要是 axes 文件夹里的文件名（不带路径）")
        p = Path(axis_dir) / name
        if not p.is_file():
            raise Rejected(f"axes 文件夹里没有 {name}")
        argv = ["run", str(p), "--live", "--stop-file"]
        f = _int(cmd, "from", 1, 10000)
        s = _int(cmd, "stop_at", 2, 10000)
        if f is not None:
            argv += ["--from", str(f)]
        if _bool(cmd, "restart"):
            if f is not None:
                raise Rejected("restart（先重开）只能从第 1 组打，不能和 from 一起用")
            argv.append("--restart-first")
        elif f is None:
            argv.append("--no-skip")                       # 从头打：开始时已经过了第 1 组就停，不跳着打
        if s is not None:
            argv += ["--stop-at", str(s)]
        for k, flag in (("resume", "--resume"), ("exit_at_pause", "--exit-at-pause"), ("slow_drag", "--slow-drag")):
            if _bool(cmd, k):
                argv.append(flag)
        return argv
    raise Rejected(f"不认的指令 do={do!r}（只认 restart / run / shot / clock）")


class Tee:
    """终端照常显示，同时写进这个指令的输出文件。"""
    encoding = "utf-8"

    def __init__(self, a, f):
        self.a, self.f = a, f

    def write(self, s):
        self.a.write(s)
        self.f.write(s)
        return len(s)

    def flush(self):
        self.a.flush()
        self.f.flush()


def _result_line(text):
    for line in reversed(text.splitlines()):
        i = line.find("结果：")
        if i >= 0:
            return line[i + 3:]
    return None


def _new_log(logs, before):
    if logs is None or not Path(logs).exists():
        return None
    new = [p for p in Path(logs).glob("*.txt") if p.name not in before]
    return str(max(new, key=lambda p: p.stat().st_mtime)) if new else None


class Agent:
    def __init__(self, folder, axis_dir, runner, logs=None, log=print, sleep=time.sleep, now=time.time):
        self.folder, self.axis_dir, self.runner, self.logs = Path(folder), Path(axis_dir), runner, logs
        self.log, self.sleep, self.now = log, sleep, now
        self.folder.mkdir(parents=True, exist_ok=True)
        self.axis_dir.mkdir(parents=True, exist_ok=True)
        self.events = self.folder / "events.jsonl"

    def event(self, **kw):
        kw = {"t": round(self.now(), 3), **kw}
        with self.events.open("a", encoding="utf-8") as f:
            f.write(json.dumps(kw, ensure_ascii=False) + "\n")

    def pending(self):
        out = []
        for p in self.folder.glob("cmd-*.json"):
            m = NAME_RE.match(p.name)
            if m:
                out.append((p.name, m.group(1), p))
        return [(cid, p) for _, cid, p in sorted(out)]

    def handle(self, cid, p):
        try:
            cmd = json.loads(p.read_text(encoding="utf-8"))
            argv = build_argv(cmd, cid, self.folder, self.axis_dir)
        except (ValueError, OSError) as e:                 # Rejected 也是 ValueError；JSON 坏了是 ValueError
            p.replace(p.with_suffix(".rejected"))
            self.event(id=cid, event="rejected", why=str(e))
            self.log(f"[代理] 拒绝 {p.name}：{e}")
            return
        taken = p.with_suffix(".taken")
        p.replace(taken)
        self.event(id=cid, event="accepted", argv=argv)
        self.log(f"[代理] 开始 {p.name}：ArkAutoplay-cli {' '.join(argv)}")
        out = self.folder / f"out-{cid}.txt"
        before = {q.name for q in Path(self.logs).glob("*.txt")} if self.logs and Path(self.logs).exists() else set()
        code = None
        with out.open("w", encoding="utf-8") as f:
            old = sys.stdout
            sys.stdout = Tee(old, f)
            try:
                code = self.runner(argv)
            except SystemExit as e:                        # 参数不对（argparse）、settings_from 里的 SystemExit
                code = e.code if isinstance(e.code, int) else 2
                if not isinstance(e.code, int) and e.code:
                    print(e.code)
            except Exception as e:                         # noqa: BLE001  一个指令出错不让代理整个退出
                code = 1
                print(f"出错：{type(e).__name__}: {e}")
            finally:
                sys.stdout = old
        text = out.read_text(encoding="utf-8")
        taken.replace(p.with_suffix(".done"))
        self.event(id=cid, event="done", exit=code, result=_result_line(text), out=str(out), log=_new_log(self.logs, before))
        self.log(f"[代理] 做完 {p.name}：退出码 {code}")

    def serve(self, once=False):
        self.event(event="agent_start")
        self.log(f"[代理] 开着：等 {self.folder} 里的 cmd-*.json（轴放 {self.axis_dir}）；建 {self.folder / 'QUIT'} 或按 Ctrl+C 关掉")
        quit_file = self.folder / "QUIT"
        if quit_file.exists():
            quit_file.unlink()
        try:
            while True:
                if quit_file.exists():
                    quit_file.unlink()
                    self.log("[代理] 看到 QUIT，关掉")
                    break
                todo = self.pending()
                for cid, p in todo:
                    self.handle(cid, p)
                    if quit_file.exists():
                        break
                if once:
                    break
                if not todo:
                    self.sleep(POLL_S)
        except KeyboardInterrupt:
            self.log("[代理] Ctrl+C，关掉")
        finally:
            self.event(event="agent_stop")
