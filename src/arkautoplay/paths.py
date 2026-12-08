"""资源路径：源码运行和打包成 exe 后各在哪。也负责把队友的 ark_costruler 加进 import 路径。

源码运行：仓库根是本文件往上三级，队友源码在 ark-dimo-costruler/src。
打包运行：PyInstaller 把数据解到 sys._MEIPASS；队友的配置放在 _MEIPASS/configs（它自己的代码就在那里找），
本产品的数据放在 _MEIPASS/arkautoplay_data。用户产生的文件（侧视标定、卡片模板、日志、截图）放在 exe 旁边的 ArkAutoplay_work。
"""
from __future__ import annotations

import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
MEIPASS = Path(getattr(sys, "_MEIPASS", "")) if FROZEN else None
REPO = Path(__file__).resolve().parents[2]

if FROZEN:
    DATA = MEIPASS / "arkautoplay_data"
    WORK = Path(sys.executable).resolve().parent / "ArkAutoplay_work"
else:
    DATA = Path(__file__).resolve().parent / "data"
    WORK = REPO / "work"

RULER_SRC = REPO / "ark-dimo-costruler" / "src"


def setup_ruler_path():
    """源码运行时把队友的 src 放进 sys.path（打包时 PyInstaller 已经收进去了）。"""
    if not FROZEN and RULER_SRC.is_dir() and str(RULER_SRC) not in sys.path:
        sys.path.insert(0, str(RULER_SRC))


_work_root = None


def _writable(d):
    try:
        d.mkdir(parents=True, exist_ok=True)
        t = d / ".write_test"
        t.write_text("ok", encoding="utf-8")
        t.unlink()
        return True
    except OSError:
        return False


def work_root():
    """输出目录：exe 旁边的 ArkAutoplay_work；那里不能写（比如放在 Program Files）就退到用户目录下的 ArkAutoplay_work。"""
    global _work_root
    if _work_root is None:
        import os
        _work_root = WORK
        if not _writable(WORK):
            alt = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "ArkAutoplay_work"
            if _writable(alt):
                print(f"注意：{WORK} 不能写，日志和截图改放到 {alt}")
                _work_root = alt
    return _work_root


def work_dir(*parts):
    p = work_root().joinpath(*parts)
    p.mkdir(parents=True, exist_ok=True)
    return p


def stage_file(level_id):
    return DATA / "stages" / f"{level_id}.json"
