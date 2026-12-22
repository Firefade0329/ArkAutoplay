"""本机普通权限文件代理。一次只收一份新指令。任何失败、急停或分段退出都结束会话。"""
from __future__ import annotations

import ctypes
import hashlib
import json
import re
import time
from contextlib import redirect_stdout
from pathlib import Path

from arkautoplay import winapi
from arkautoplay.feedback import _plain

ID = re.compile(r"cmd-([A-Za-z0-9_-]{1,40})\.json")
RUN_FIELDS = {"do", "axis", "from", "resume", "exit_at_pause", "stop_at", "slow_drag", "restart", "smart_speed", "speed_up",
              "speed_back"}


def elevated():
    return bool(ctypes.WinDLL("shell32").IsUserAnAdmin())


def _folder(path):
    path.mkdir(exist_ok=True)
    if not _plain(path, directory=True):
        raise ValueError("代理目录不能是链接")
    return path


def _digest(path):
    if not _plain(path):
        raise ValueError("轴必须是普通文件")
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Session:
    def __init__(self, folder, hwnd, stop):
        self.folder = _folder(Path(folder))
        self.axes = _folder(self.folder / "axes")
        self.hwnd, self.pid, self.stop = hwnd, winapi.window_pid(hwnd), stop
        if not self.pid:
            raise ValueError("无法核对游戏进程")
        self.known = {p.name: _digest(p) for p in self.axes.iterdir()
                      if p.suffix.lower() in (".txt", ".csv", ".tsv", ".json") and _plain(p)}

    def valid(self):
        return (not self.stop.is_set() and winapi.window_pid(self.hwnd) == self.pid
                and not (self.folder / "QUIT").exists() and not (self.folder.parent / "STOP").exists()
                and _plain(self.folder, directory=True) and _plain(self.axes, directory=True))

    def event(self, event, **fields):
        path = self.folder / "events.jsonl"
        if path.exists() and not _plain(path):
            raise ValueError("代理事件文件不能是链接")
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(dict(t=time.time(), event=event, **fields), ensure_ascii=False) + "\n")

    def argv(self, cmd, cid):
        """只组装已知的命令行参数。路径从启动时的清单取，不接受调用方传来的目录。"""
        if not isinstance(cmd, dict):
            raise ValueError("指令需要 JSON 对象")
        op = cmd.get("do")
        if op == "shot" and set(cmd) == {"do"}:
            out = _folder(self.folder / "shots") / (cid + ".png")
            if out.exists() or out.is_symlink():
                raise ValueError("截图编号已用过")
            return ["shot", "-o", str(out)]
        if op == "clock" and set(cmd) <= {"do", "seconds"}:
            seconds = cmd.get("seconds", 5)
            if type(seconds) is int and 1 <= seconds <= 30:
                return ["clock", "--seconds", str(seconds)]
        if op == "restart" and set(cmd) == {"do"}:
            return ["restart", "--live"]
        if op != "run" or set(cmd) - RUN_FIELDS:
            raise ValueError("指令或参数不支持")
        name = cmd.get("axis")
        if not isinstance(name, str) or name not in self.known or not _plain(self.axes, directory=True):
            raise ValueError("轴必须是启动前放在 axes 目录的文件名")
        path = self.axes / name
        if _digest(path) != self.known[name]:
            raise ValueError("启动后轴已修改")
        flags = {"resume": "--resume", "exit_at_pause": "--exit-at-pause", "slow_drag": "--slow-drag",
                 "restart": "--restart-first", "smart_speed": "--smart-speed"}
        if any(type(cmd.get(k, False)) is not bool for k in flags):
            raise ValueError("开关只能填 true 或 false")
        start = cmd.get("from", 1)
        if type(start) is not int or start < 1 or (start > 1) != cmd.get("resume", False):
            raise ValueError("中途开始必须与存档一起使用")
        if cmd.get("restart") and "from" in cmd:
            raise ValueError("重开不能指定起始组")
        args = ["run", str(path), "--live"]
        if start > 1:
            args += ["--from", str(start)]
        if "stop_at" in cmd:
            end = cmd["stop_at"]
            if type(end) is not int or end <= start:
                raise ValueError("停止组要晚于起始组")
            args += ["--stop-at", str(end)]
        for k in ("speed_up", "speed_back"):                  # 智能倍速的两个帧数，范围由 run 自己检查
            if k in cmd:
                if type(cmd[k]) is not int or not cmd.get("smart_speed") or not 1 <= cmd[k] <= 9999:
                    raise ValueError(f"{k} 填整数帧数，只能和 smart_speed: true 一起用")
                args += ["--" + k.replace("_", "-"), str(cmd[k])]
        return args + [flag for k, flag in flags.items() if cmd.get(k)]

    def pending(self):
        return list(self.folder.glob("cmd-*.json"))

    def handle(self, runner):
        todo = self.pending()
        if not self.valid() or len(todo) != 1:
            return 1
        path, = todo
        m = ID.fullmatch(path.name)
        if not m or not _plain(path) or path.stat().st_size > 8192:
            return 2
        cid = m[1]
        taken = path.with_suffix(".taken")
        out = self.folder / f"out-{cid}.txt"
        if any(p.exists() or p.is_symlink() for p in (taken, out, path.with_suffix(".done"), path.with_suffix(".rejected"))):
            return 2
        path.rename(taken)
        try:
            if not _plain(taken):
                raise ValueError("指令文件不能是链接")
            with taken.open("rb") as f:
                raw = f.read(8193)
            if len(raw) > 8192:
                raise ValueError("指令过长")
            args = self.argv(json.loads(raw), cid)
        except (ValueError, RecursionError, OSError) as e:
            taken.rename(path.with_suffix(".rejected"))
            self.event("rejected", id=cid, why=str(e))
            return 2
        self.event("accepted", id=cid, action=args[0])
        print(f"处理指令 {cid}（{args[0]}），输出见 {out.name}", flush=True)
        with out.open("x", encoding="utf-8") as f, redirect_stdout(f):
            try:
                code = runner(args) if self.valid() else 1
            except SystemExit as e:
                print(e)
                code = 2
            except (Exception, KeyboardInterrupt) as e:
                print(f"指令中断：{e}")
                code = 1
        taken.rename(path.with_suffix(".done"))
        self.event("done", id=cid, exit=code)
        return code

    def serve(self, runner):
        if self.pending() or any(self.folder.glob("cmd-*.taken")) or not self.valid():
            print("请先核对未处理的指令、停止文件和游戏窗口，代理没有启动")
            return 2
        print(f"代理等待新指令（可执行 {len(self.known)} 份轴、重开、截图、读时钟）。按急停或建 STOP 退出。", flush=True)
        self.event("agent_start")
        try:
            deadline = time.monotonic() + 600
            while self.valid() and time.monotonic() < deadline:
                if not self.pending():
                    self.stop.wait(0.1)
                    continue
                code = self.handle(runner)
                if code or self.pending():
                    return code or 1
                deadline = time.monotonic() + 600
            return 1
        finally:
            self.event("agent_stop")
