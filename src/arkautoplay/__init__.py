"""ArkAutoplay：按逐帧轴在明日方舟 PC 客户端上自动执行（截屏识别 + 模拟键鼠 / 触摸，不读内存、不往游戏里注入代码、
不改客户端文件）。

时钟复用队友的印章费用尺（ark-dimo-costruler，`ark-dimo-costruler/` 目录，从费用尺仓库整份同步，原样不改，外面不包一层），执行层来自明日方舟研究项目的
赛博塑料原型。
"""
import os

__version__ = "0.1.0"

# numpy 的数学库默认按 CPU 核数预留内存（20 线程的电脑上约 600 MB，只是预留，没真用）。这里只算很小的矩阵，一个线程就够。
# 要在第一次 import numpy 之前设。
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")


def build_label():
    """版本 + 打包时的提交号（scripts/build_exe.py 写进 exe 的 build_info.json）；从源码运行时写“源码运行”。
    用来确认手上的 exe 不是旧包。"""
    import json
    from arkautoplay.paths import DATA
    try:
        b = json.loads((DATA / "build_info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return f"{__version__}（源码运行）"
    return f"{__version__}（提交 {b.get('commit', '?')}{'，打包时有未提交的改动' if b.get('dirty') else ''}，打包于 {b.get('built', '?')}）"
