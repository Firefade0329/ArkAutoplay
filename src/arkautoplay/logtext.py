"""日志分两级：给人看的，和排查用的。

面板视窗只给队友看必要的事（每步做了什么、要他动手的、出错停下的原因）；排查用的细节（提前量、步进间隔、时钟来源、
认卡、截图……）照样写进日志文件（`run-*.txt`，打包发回来查问题靠它），不进视窗。命令行照旧全打出来。

排查用的那一行写成 `log(Detail("……"))`；视窗里想留一句短的，写 `Detail("全文", brief="短的")`。
Detail 就是 str，只接一个参数的 log（`print`、`list.append`）照常能用。
"""


class Detail(str):
    """排查用的一行：日志文件写全文；面板视窗只显示 brief，没有 brief 就不显示。"""

    def __new__(cls, text, brief=None):
        s = super().__new__(cls, text)
        s.brief = brief
        return s


def shown(msg):
    """面板视窗里这一行该显示的文字；None 是不显示。"""
    return msg.brief if isinstance(msg, Detail) else msg
