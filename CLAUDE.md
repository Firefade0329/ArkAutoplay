# ArkAutoplay（给 Claude）

这个文件会进公开仓库：不写本机路径、个人信息、令牌、客户端机器码地址、研究项目的文件路径。只在本机用的东西写在 `CLAUDE.local.md`（不进 git）。

## 这是什么

明日方舟 PC 客户端的逐帧轴执行器，给攻略组队友在真机上按轴打。读游戏画面上的时钟（队友写的印章费用尺，`ark-dimo-costruler/`），到目标帧前暂停，一帧一帧步进到目标帧，在暂停中部署、开技能、撤退，再继续。只用截图和 Windows 的 SendInput / 触摸注入，不读写游戏内存，不改游戏文件。

**现状不写在这里**，看：
- `README.md`：给队友的说明，含真机测试步骤（第 5 节）、验证过和没验证的（第 6 节）、出问题发回什么（第 7 节）。读者里有不写程序、也不用 AI 的人：步骤要能照着做，命令要能原样复制，少讲原理；
- `DEVELOPMENT.md`：模块、依据表（每条结论的来源和证据等级）、踩过的坑、还没做的；
- `audits/`：历次审计的逐条裁定；
- `git log`：每个提交说明写了改了什么、为什么。

## 规矩

- **公开内容**：推送和发 Releases 之前扫一遍，本机路径、真实姓名、邮箱、令牌、客户端机器码地址、研究项目的文件路径都不能进公开内容（提交说明也算）。exe 压缩包也要扫：PyInstaller 包里 Python 标准库、numpy 许可证里第三方作者的邮箱地址，和压缩数据里碰巧出现的几个字节，是已知的假命中。公开分支旧提交里还留着几处研究项目路径和内部编号（没有个人信息），用户定先不改写历史。
- 提交用仓库自己的 git 配置（作者 Firefade0329，GitHub noreply 邮箱），提交说明末尾带 Co-Authored-By 署名行。
- `ref/` 里是 GPL-3.0 的参考工具（不进 git）：只借思路，不抄代码。
- `ark-dimo-costruler/` 是队友的费用尺源码（作者同意随本仓库公开；上游 ArknightsCostBarRuler 是 MIT）：默认不改它，在外面包一层（`clock.py`），这样副本和队友的保持一样，换新版省事。确定是它的问题、外面又包不住时可以改这份副本（作者同意修改），改之前在 `DEVELOPMENT.md` 记下改哪几行、为什么。上游许可证原文随源码和 exe 包一起发。
- **界面行为以录像和客户端证据为准**：卡栏顺序、书刀挖字的帧数这类，不按“哪一版感觉对”回退。队友说哪版对哪版错时，先找录像核对再改（2026-12-08：队友说上一版的卡栏对，录像证明是最新版对）。
- 真机测试由队友做，反馈经用户转来。不启动游戏，不对游戏发输入；单元测试和 `--dry` 离线演练可以随便跑。修完照实写“没在真机上验证”。
- 外部审计：报告和复现脚本放 `work/audit/`（不进 git），逐条裁定（采纳 / 部分采纳 / 不采纳，带理由）写进 `audits/`。审计员的脚本先读过再跑。处理报告的默认做法：
  - 先整份核对完再定取舍。审计员引用的数字、我们自己文档里的数字，都从原始日志重数一遍——审计报告不等于改动清单，我们自己以前的结论也可能是错的。
  - 取舍看队友正常用会不会碰到、碰到了会怎样，不看能不能复现。游戏里的局面不算偏门：帧准和操作对不对是这个工具的本职。可以不改的是程序用法上的偏门情况，和缺真机证据、改法本身又带风险的；裁定里写“属实，不改，原因”。
  - 检查有代价：真机上出过游戏没问题、程序自己误停的事。新加一道“会停下”的检查前，拿手头的真机日志想一遍它会不会在正常运行里误停。
  - 能靠删掉一段逻辑解决的优先删；修复不顺手加新选项。
  - 键鼠卡在按下、急停停不住、日志包和公开内容里的隐私，这三样不放松。
- `dist` 里不放六人轴；`examples/six_7012.txt` 只当测试素材。
- 环境：Windows，PowerShell 5.1。含中文的文件用写文件的工具写，不用 `Set-Content` / 重定向；源码是 LF，`examples/six_7012.txt` 是 CRLF，改的时候保留原来的换行。

## 怎么验

在仓库根，PowerShell：

- 全部单元测试（约 4 分钟；模拟时钟的测试对机器负载敏感，别和别的重任务一起跑）：
  `$env:PYTHONPATH = "src"; .\.venv\Scripts\python.exe -m unittest discover -s tests`
- 自检（不连游戏，应为 20/20）：
  `$env:PYTHONPATH = "src"; .\.venv\Scripts\python.exe -m arkautoplay selftest`
- 轴检查、离线演练：`-m arkautoplay check <轴>`、`-m arkautoplay run <轴> --dry --speed 3`（加 `--fast-drag` 演练快速拖卡）。
- 打包：`.\.venv\Scripts\python.exe scripts\build_exe.py`，输出 `dist\ArkAutoplay\`（两个 exe、README、docs、examples、上游许可证）。打完跑 `dist\ArkAutoplay\ArkAutoplay-cli.exe selftest`，第一行要显示这次的提交号，应为 20/20。
- 发布：把 `dist\ArkAutoplay` 压成 `work\release\ArkAutoplay-<短提交号>.zip`（`work/` 不进 git），扫描后
  `gh release create build-<短提交号> <zip> --target <完整提交号> --prerelease --title "…" --notes-file <说明>`。
  `--target` 要写完整提交号，短的会被 GitHub 拒（422）。没在真机上验证的版本都标预发布。
