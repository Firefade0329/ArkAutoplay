# 开发说明

给接手改代码的人。用法看 README.md，轴格式看 docs/轴格式说明.md。

## 目录

| 路径 | 内容 |
|---|---|
| `src/arkautoplay/` | 本产品的代码 |
| `src/arkautoplay/data/` | 内置数据：`names.json`（卡名 ↔ id、部署位置）、`stages/`（关卡几何）、`examples/`（写法示例） |
| `ark-dimo-costruler/` | 队友的印章费用尺完整源码（队友授权随意使用和修改；模块清单和队友 exe 里恢复出的一致，只多 `__main__.py`）。**原样保留，不在这里改**；要改的地方在本产品里包一层。真要改它，照它自己的 `AGENTS.md`：`core/` 里不引入 Windows API / ADB / Qt，算法改动补单元测试，核心测试只用标准库（加可选 PyYAML）能跑 |
| `tests/` | 单元测试（标准库 unittest）；`test_safety.py` 是第二轮审计的回归测试 |
| `audits/` | 外部审计的原文和逐条裁定（不随包发） |
| `examples/` | 仓库里的真轴（不随包发） |
| `scripts/build_exe.py` | 打包 |
| `scripts/gen_direction_table.py` | 从研究项目的预制体重新生成“哪些卡要选朝向”表（客户端更新后跑一次，加卡时也跑；要有研究项目从客户端解出的预制体目录，路径作参数给） |
| `recovered/` | 早先从队友 exe 里还原的字节码，只作对照，不进 git |
| `ref/` | 参考仓库（帧操小助手，GPL-3.0），只读、不运行，不进 git；**不要把它的代码复制进本产品**（本产品要发给队友，GPL 代码会带上 GPL 义务） |
| `work/` | 源码运行时的输出（日志、截图、标定），不进 git；打包后是 exe 旁边的 `ArkAutoplay_work/` |

## 模块

| 模块 | 做什么 |
|---|---|
| `axis.py` | 读轴（文本 / CSV / 引擎 JSON）、时间和格子写法、`格子写法:` 换算、转回文本 |
| `names.py` | 卡名、别名、部署位置；召唤物 → 主人（转换器草稿用） |
| `bar.py` | 卡栏记账（模板认不到时的后备） |
| `hud.py` | 战斗界面元素位置（暂停键、费用条、卡栏） |
| `camera.py` | 透视相机、格子 → 屏幕投影、普通视角和侧视的位姿、拟合 |
| `vision.py` | 截图识别：绿格、卡宽、卡片模板、暂停图标、费用条 |
| `sidecal.py` | 拖卡时用绿格自动标定侧视（ICP + Nelder-Mead），以及手工点对标定 |
| `clock.py` | 时钟：`SealClock`（在本进程跑队友的 RulerEngine）、`HttpClock`（读开着的尺子 exe）、`FakeClock`（演练和测试） |
| `capture.py` | 整幅截图（队友的 WGC / PrintWindow 后端） |
| `winapi.py` | 找窗口、客户区、前台、SendInput 键鼠、触摸注入、急停看门（读键盘状态 `key_pressed`，键可改，默认 P）、面板鼠标穿透 |
| `inputs.py` | 输入层：`PcInput`（带前台 / 急停 / 左上角检查）、`NullInput`（只记录）、`AdbInput`（模拟器，没做完） |
| `executor.py` | 执行器：等帧 → 暂停 → 步进 → 暂停中做完同帧的步 → 继续 |
| `draw.py` | 格子图、叠格线、演示标注、截图读数 |
| `cli.py` | 命令行；`panel.py` 小面板；`selftest.py` 自检；`paths.py` 源码 / 打包两种运行方式的路径 |

## 从源码运行

在仓库根目录里（Windows、Python 3.12；tkinter 用系统 Python 自带的）。第一次先建环境、装依赖：

```powershell
py -3.12 -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

自检、测试：

```powershell
$env:PYTHONPATH = "src"; .\.venv\Scripts\python.exe -m arkautoplay selftest
```

```powershell
$env:PYTHONPATH = "src"; .\.venv\Scripts\python.exe -m unittest discover -s tests
```

依赖见 `requirements.txt`：numpy、PyYAML（队友代码读配置用），打包要 PyInstaller。

## 打包

```powershell
.\.venv\Scripts\python.exe scripts\build_exe.py
```

结果在 `dist/ArkAutoplay/`。队友的配置按它自己代码找的位置放进 exe（`configs/profiles`、`configs/lut`），本产品的数据放 `arkautoplay_data`（见 `paths.py`）。

## 数据和结论从哪来

| 内容 | 来源 | 可信度 |
|---|---|---|
| 战斗界面位置（`hud.py`） | 客户端 2.7.81 `battle/[pack]common.ab` 里 `UI` 预制体的 RectTransform；本机录像（720p、界面 90%）核对 | 客户端数据 + 录像核对 |
| 卡宽范围 109–178 | `UICardList._cardWidthRange` | 客户端数据 |
| 相机（视角 40°、俯角 30°、涤墨相机位置 (0, −6.1, −9.76)） | 关卡场景和客户端数据；普通视角录像目测核对 | 客户端数据 + 录像核对 |
| 侧视（拖卡时）位姿 | 引擎已搬的 SideBy 逻辑做初值，录像第 30840 帧拟合，最大误差 0.22 格 | 录像核对 |
| 第 10 秒 31 帧 | 队友 `ark_costruler.compat.timeline` | 队友文档 |
| 印章条 1200 帧一圈、开局偏移 540 | 队友代码；和本项目机器码读出的印章打印时刻 600 + 1200k 一致 | 队友 + 机器码 |
| 棋子部署位置 = 全部位 | PRTS 原文（并注明游戏内显示的仅近战位不对）；`character_table` 写 MELEE | 页面原文，和客户端数据冲突，按实际用法取 PRTS |
| PC 键位（空格暂停、E 技能、Q 撤退） | 录像画面上的按键提示；开跑前从注册表 `HKCU\Software\HyperGryph\Arknights` 的 `KEYBOARD_SETTING_V*` 读实际键位（`gamesettings.py`），本机读出来就是这三个 | 注册表实读 |
| 游戏帧率 | 同一处的 `common_setting_*`：`fpsStrategy` 0/1/2 = 30/60/120，`enableVSync` 开时按显示器刷新率；本机读出 120、垂直同步关 | 注册表实读 |
| 步进用“ESC 按下取消暂停、暂停键按下再暂停”，战斗里 ESC 也切换暂停 | 帧操小助手（CloudTracey/arknights-frame-assistant，GPL-3.0）的过帧实现，只借做法 | 社区工具（推断，没实测） |
| 暂停时直接点单位选不中，要“取消暂停—点单位—再暂停”一瞬间做完 | 帧操小助手的“暂停选中 / 暂停技能 / 暂停撤退”实现：触摸注入点暂停键左半、点单位、点暂停键右半。默认 `--select touch` 照这个做（`winapi.touch_tap`，自己按微软文档写的结构体，布局和它一致：144 字节）；`mouse` 是我们按同样意思改成 ESC + 鼠标 + 暂停键；`click` 暂停中直接点 | 社区工具（推断，没实测） |
| 哪些卡放下后要选朝向（`data/build_direction.json`） | `scripts/gen_direction_table.py` 从研究项目导出的预制体（客户端资源 26-10-22-13-56-52-86025105，游戏 2.7.81）读 `_buildCondition.needSpecifyDirection`；客户端代码读这个字段，为 0 时直接按朝左（3）调 `_OnDirectionSelected`，不进选朝向 | 客户端数据 + 机器码（研究项目读的） |
| 卡栏顺序：开局按（是否预设 → 是否助战 → 当前费用 → 职业枚举 → 卡键）升序排一次，关卡给的卡算预设；屏幕从左往右只摆可见卡（剩 0 张、状态 NONE / USING、召唤物主人不在场的不显示）；挂卡组光环、费用又变了才按 `Deck.Compare` 重排 | 研究项目读的客户端机器码：`DefaultGameMode.SortDeck`（开局排序）、`UICardList._RefreshCardList`（摆卡）、`HorizontalLayoutGroup` 可见槽 0 在最左、`Deck.Card.get_isHiddenByCardState`、`Deck.TokenCard`；开局费用表取自研究项目模拟器开局那一帧；2026-12-08 用攻略组七人录像核对三处（指挥中心出现在最左；挖出财字后 无人机 → 棋子 → 可露希尔 → 财字 → 书刀；助战的真言排在酒神后面） | 机器码 + 客户端数据 + 录像实测（三处）；棋子和伊内丝的先后没在录像里见到 |
| 召唤物剩 0 张时卡不显示 | `TokenCard.readyToSpawn` 先看 `isMaxDeployed`，剩 0 张 `isHiddenByCardState`（研究项目的界面审计） | 机器码（审计转述） |
| 指挥中心撤退后不离场 | `RallyPoint.Withdraw`：召唤物形态撤退 = 转战术点形态，单位不结束、卡不回收（同一审计）；模拟器回放 7457 轴四次撤回都没离场 | 机器码（审计转述）+ 模拟器 |
| 书刀用完回卡栏、每次挖出一张字卡；字卡开局 0 张，用掉并进格子 | 模拟器回放 7457 轴的每秒快照（书刀剩余一直是 1；财字 0 → 1 → 0）；书刀 `_withdrawable` 0 不能撤（研究项目的撤退审计） | 模拟器（照客户端还原）；字卡 id 按 `trap_<数字>_zi…` 认，只核对过财字 |
| 书刀挖字期间卡不在卡栏上，挖完字卡和冷却中的书刀同一帧出现（`DIG_FRAMES` 32） | 引擎回放：2309 放下、2341 财字到手；试打录像：费用尺计时 2833 放下，2863 财字和书刀一起出现 | 模拟器 + 录像实测（差 2 帧，计时比画面晚至少 1 帧） |
| 快速拖卡（`fast_drag`）：按卡 → 光标两下跳到目标格 → 停 `fast_hold_ms` 220 → 松手 → 等 150 → 3 下 45 毫秒划朝向 → 等 250 | 参考录像（网上的 AI 打图视频，60 帧逐帧看）：按卡后 1–2 帧光标就到目标格，停约 0.2 秒等镜头转侧视，松手后约 0.18 秒开始划、2–3 帧划完，一次部署约 0.55 秒 | 录像观察（推断，没实测）；游戏认不认跳过去的光标没验证 |
| 提前量自动调：每次暂停量“停住的帧 − 触发暂停的帧”，取最近 5 次最大值 + 2（4–30） | 队友 2026-12-08：提前 20 帧时一帧一帧步进很久、画面一直闪；参考录像（AI 打图视频）大约提前 4 帧暂停 | 推断；延迟多少要真机日志看（日志“提前量 a → b 帧”、执行报告每组的 `lead`、`trigger_seen`、`paused_at`） |
| 选中单位后时钟读数 `orange_frozen` | 队友费用尺 `OrangeClock`：印章条完全被挡住时冻结在上一个帧（`ark_costruler/core/clock.py`） | 队友代码；什么会挡住印章条没实测 |
| 点中单位、打开操作菜单时游戏进慢动作，关菜单恢复 | 研究项目读机器码：`UICharacterMenuState.OnEnter` 调 `SetSlowMotion(MENU_STATE)`，关菜单时恢复。选中后截图看菜单开 / 关（`executor.menu_diff`，默认只记日志），每段运行的帧速记进 `info.run_segments`（只记，不据此停或按键） | 机器码（研究项目读的）；截图界限 0.10 是估的，分不清菜单和特效 |
| 暂停键点击体 140×150（参考单位），触摸两下点在中心左右各 35 | `toggle_pause/collider`（研究项目原型的说明） | 客户端数据 |
| 游戏 keyId 的写法（`alphaE`、`keySpace`、`charSemicolon`、`keypadPlus`…） | 帧操小助手的映射表（只看数据格式），本机注册表实读 | 社区工具 + 注册表实读 |
| 朝向选择器 = ETC 静态摇杆，跟着放下的单位走。半径 = 预制体 `joystick` 的 sizeDelta.x 426 × 0.5 = 213；偏移 = 取整(手指当前 − 按下位置)，**屏幕像素、不按画布缩放**，超过半径按半径截；送给 `OnJoystickMove` 的值 = 偏移 / 半径；先看 x 超没超 ±0.5（右 / 左），再看 y（上 / 下），都没超松手什么也不做 → 主方向要划过 106.5 像素，和分辨率无关；点底板 = 取消 | `ETCJoystick.GetRadius`（radiusBase 0 = 按宽）、`OnDrag`（isNoReturnThumb / isNoOffsetThumb 为 0 走 position − pressPosition）、`UpdateJoystick`（thumb 位置 / 半径 → `ETCAxis.UpdateAxis`，预制体参数下原样传）、`UIDirectionSelector.OnJoystickMove`、`OnJoystickUp`（机器码）；`battle/[pack]common.ab` 的 `panel_direction_selector`（`_follower`、底板按钮 OnClick → `OnCancelled`、缩放 2.5）、`joystick`（`joystickType` 1，sizeDelta 426，onMove → `OnJoystickMove`，onTouchUp → `OnJoystickUp`）、子物体 `collider`（426 见方转 45°，可按范围）、`Thumb`（客户端数据）。可按范围在屏幕上多大、松手后镜头（`CameraController.PutDown` 转给子控制器的虚函数）没读完 | 机器码 + 客户端数据 |

## 关卡数据

`data/stages/<level_id>.json`：宽高、高台格、可部署格（MELEE / RANGED）、相机世界坐标。由 `stagegen.build(level_json, camera_world)` 从游戏数据的关卡 JSON 生成（ArknightsGameData 的 `levels/…/level_*.json`）。相机位置要从客户端读，或者用普通视角截图拟合（`camera.fit_pose`）。现在只有涤墨这一关。

## 踩过的坑

- **同名函数互相覆盖**：856e33f 在 `winapi.py` 里加了发送按键的 `key_down`，和 6c61778 读键盘状态的 `key_down` 重名，后定义的覆盖了前一个。结果急停看门每 15 毫秒往前台窗口发一次 F12 按下（从不松开），急停键也从没生效（鼠标甩左上角不受影响）。后来把读状态的改名为 `key_pressed`，并加了两个测试：`tests/test_gamesettings.py` 的 `NoShadowing`（扫所有模块的顶层同名定义）和 `test_watcher_only_reads_keyboard`（看门线程发任何输入就失败）。
- **急停键和程序自己按的键**：`GetAsyncKeyState` 也读得到 SendInput 发出的键，所以急停键不能是暂停、ESC、技能、撤退键（`cli.stop_key_problem` 开跑前查，也查游戏里所有绑了的键）。
- **成对动作做到一半**：第二轮审计时改成后一半带 `force=True` 照发（怕游戏一直在跑）；第三轮审计（研究项目的代码审计）指出这会在失焦以后把输入发给别的窗口、急停以后还在发。现在后一半照样查前台、急停、甩角；被拦下时 `_pause_if_running` 只在游戏还在前台、读数新鲜、明确在跑时补按一次暂停（`force` 只越过急停和甩角，不越过前台），否则什么都不发、日志如实写。测试在 `tests/test_safety.py`（真的 `PcInput` + 能分清前台的假 winapi；NullInput 没有保护，测不到这条路）。
- **清理松开**：急停时原地松开鼠标（不移动），拖卡停在有效格上时游戏可能当成放下了；日志写“可能已经放下”。游戏里的取消拖卡手势没试过。
- **状态门槛**：`Executor._gate` 在每个新输入前查读数有效、新鲜（`fresh_s`）、在战斗、来源没从印章条退回费用条，需要暂停的动作还要求帧没动。
- **朝向手势按像素，不按格**（队友真机反馈：高台的可露希尔朝向拖不动，地面的伊内丝正常）：摇杆比的是屏幕像素（主方向过 106.5），按格算的长度随窗口大小、远近变，往上划最短（1280×720 下 1ea436c 的 1.5 格：可露希尔 (3,3) 往上约 99 像素，伊内丝 (4,3) 往右约 119 像素）。cdfd522 试过“终点和起点同一高度、2 格”，1280×720 下最上一行往上仍不够。现在 `executor.direction_swipe` 沿屏幕横竖方向划 `swipe_px`（260，超过半径 213），截到 `SWIPE_MIN_PX`（130）以下就不划；`--save-shots` 时划之前存一张标了按下点和终点的截图。测试 `tests/test_safety.py` 的 `HighlandSwipe` 照客户端判法逐步算悬停方向，两种窗口大小、所有可放格、四个方向都要选中。是不是队友遇到的原因没在真机上验证（推断）。
- **计划帧不是执行帧**：引擎计划表的 `frame` 是请求帧，`after_prev`、重试会让实际执行晚；执行报告（`settled` / `attempt_log`）才有实际帧。`axis.load_engine_json` 分两种导入。只带 `after_prev`、紧跟同一帧且自己不带条件的上一步，不标【待改】（`axis._plain_same_frame`；分享包的“实际执行帧”计划表里有 3 步这样，以前会被 check 挡住）。
- **旧包**：第二轮审计发现 dist 里的 exe 还是修急停之前打的。现在打包时把提交号写进 exe，面板标题和 `selftest` 第一行会显示。审计记录在 `audits/`。

## 还没做的

- 真机验证（README 第 5 节）。真机测完要定的数：截图核对界限 `menu_diff_limit`（要么换成看菜单固定位置的锚点）、mouse 选中两下之间的间隔、拖卡的取消手势。
- 部署 / 撤退是否做成的确认（看卡栏、菜单）：现在只记“已发输入”，记账照轴记。
- 从截图数出卡栏上有几张卡（第四轮审计 F02）：有了它，记账少算一张、多出来的又正好是认不出的新卡时也能拦住。试过卡片上沿那条边当特征，七人录像里分不开卡和战场背景（地图上的白色方块那一格 30.2，真卡 27–42），要换别的特征。
- 公开分支旧提交里的研究项目路径和内部编号（第四轮审计 F06，只是路径和编号、没有个人信息）：要清得改写公开历史、强推；2026-12-08 问过，用户定先不改。
- 游戏设置读不到时退回默认键位（空格 / E / Q）：Dot 2026-12-09 建议留作下一轮安全审查项。现在读不到会在日志里写明用的是默认键，照常开跑；要不要改成“读不到就不开跑”还没定。
- 轴文件在一次运行之后被改掉时，`pack-logs` 只能说“改过”，拿不回当时那份（明细里只记了哈希）。要拿回来得在开跑时把轴复制一份到工作目录，没做。
- 菜单没关时自动关掉：点空地还是 ESC 哪个安全没试过，现在只停下。真机测出来以后再决定要不要做。
- 区服自动识别：现在几个区服键位不同时要人指定。参考工具按游戏 exe 所在目录判断，要的话可以照这个思路做。
- 从帧操小助手还能借的做法（等真机测完再看要不要）：
  - 开局自动暂停：它识别“进了关卡”就立刻按暂停，我们第一步在第 6 帧时可能用得上；
  - 一键打包脱敏日志：队友远程反馈时方便。
- 模拟器（ADB）输入：技能、撤退要点按钮，没做。
- 选目标的技能。
- **卡栏顺序**（队友真机：以为召唤物在最右，其实最右是书刀；之后两版猜的位置也不对，研究项目从客户端机器码读出了规则）：`bar.BarTracker` 先排出开局牌组（`deck`：干员照“卡栏:”，召唤物按 `DECK_COST` 插进干员里，关卡卡最后按（费用、卡键）），`visible` 是属性，每次按状态现算（干员在场不显示；召唤物要有张数且主人在场；字卡要有张数；书刀除了挖字那 `DIG_FRAMES` 帧都显示；轴里没用到的字卡记成 `UNKNOWN`）。记账要知道帧：`deploy` / `retreat` 带 `frame`，`at(帧)` 推进时间（执行器步进到目标帧后、拖卡前调；`check`、`draw` 用轴里的帧）；不给帧时当书刀放下就挖完。干员费用不知道时当它比召唤物贵、同费用不比职业，这两条是记账的简化。转换器的“卡栏:”草稿也按费用排干员（`DECK_COST` 里都有才排）。`executor._find_card`：召唤物 / 关卡卡第一次出现时，截图里唯一一张认不出的卡和记账位置不一致，信截图（干员卡照旧信记账）。`save_shots`（面板“存排查截图”）时每次拖卡前存 `*_card_行号.png`，红框是要拖的卡。测试 `TeamBookkeeping.test_card_order_follows_deck`、`test_card_order_matches_footage`、`test_book_knife_off_bar_while_digging`、`test_new_token_card_trusts_screenshot`。
- **轴里写卡位**（2026-12-08，队友提的：自动找卡出错时自己指定）：`axis.Step.slot`（右数第几张，从 0 数；文件里写 `卡位N`，N = slot + 1），文本格式由 `axis.take_slot` 从整行里取，表格多认一列（`COL_ALIASES["slot"]`），`dump_text` 原样写回。只有部署能写。`executor._deploy` 里写了卡位就走 `_written_slot`，不进 `_find_card`：模板、记账和它不一致只写日志，卡位那一格在画面外才停。`check` 把“写的和记账不一样”列成提示并打出记账的整条卡栏；`draw.demo` 画写的那张。没写卡位的步一行逻辑都没动。队友自己改过一版（基于 af49275，没进本仓库）：每步部署必须写卡位，模板认卡和记账的排序全删了；这里的写法和它兼容（`卡位N`、`卡位:N`、`slot=N`，列名 卡位 / 卡栏位置 / slot），他按那版写的轴能直接用。他当时遇到的“棋子 财字 书刀 时程序以为财字在最左”没复现出来：10 个历史版本回放 7457 轴，15:12 起记账都是 棋子 → 财字 → 书刀；试打录像 9 帧上两版的认卡代码没有认错的（找已知卡 6 对 3 没认到，认新卡 2 对 3 放弃）。录像里看到冷却中的卡整张盖着红色倒计时、被选中的卡变亮，这两种状态模板都认不出，那时靠的是记账。原因要等他那次的日志（后来查到了，见下面“字卡的主人写成书刀”）。测试 `tests/test_axis.py` 的 `CardSlot`、`tests/test_executor.py` 的 `test_written_slot_*`、`test_check_hints_when_slot_differs_from_bookkeeping`。
- **字卡的主人写成书刀**（队友真机 2026-12-09，build-9af4f14，繁中服 1920×1080，用 `pack-logs` 发回）：“棋子 财字 书刀 时程序以为财字在最左”的原因。他的轴“召唤”写的是 `财字=书刀:1 兵字=书刀:1`（文档写法是 `=关卡:0`）。`BarTracker._deck_order` 只要召唤物写了主人就按费用插进干员那一段，0 费的字卡就排到了 2 费的棋子左边。他那条轴每步都手写了卡位（照游戏里看到的），33 个部署步里 `check` 提示 8 处和记账不一样；发回的选中截图（第 3297 帧）上卡栏是 棋子 → 兵字 → 书刀，和他写的一致、和记账相反。把主人改成“关卡”后 8 处提示全没了；冒号后的库存写 0 写 1 没区别（字卡一律按开局 0 张），书刀写在“卡栏:”还是“召唤:”也没区别。我们自己转出来的轴都写 `=关卡`，所以之前复现不了。改法：`_deck_order` 里关卡卡（`trap_` 开头）不进“有主人的召唤物”那一组，主人写谁都排在最后那一段。字卡显示不显示本来就不看主人，没动。测试 `TeamBookkeeping.test_dig_card_owned_by_knife_sorts_as_level_card`（三种写法整条轴都没有卡位提示；不带这个改动时失败，算出来的是 财字 → 棋子 → 书刀）。这次运行里 30 个部署步都照手写的卡位发了输入，最后停在“时钟帧倒退”，停下截图是作战失败的结算画面。
- **暂停中部署后时钟多数 1 帧**（另一位队友真机 2026-12-09，build-9af4f14，1920×1080，界面缩放 100%，Windows 缩放 125%，国服 120 帧和繁中服 144 帧都有）：33 次运行里 13 次停在“继续前游戏不在暂停（时钟读到第 N+1 帧，原来停在第 N 帧）”，都在第 1 组第一次部署之后，轴的第一步在第 5～8 帧。证据：13 张停下截图喂给费用尺都读成暂停，11 张印章条像素还是第 N 帧的（另 2 张两帧同一个像素，分不出）；后来用 `pack-logs` 补来的 5 份时钟记录里经过一模一样——部署收尾时印章条和费用条同时读不到约 26 次取样（`transient_full_occlusion`，费用条读成 0），回来后印章条像素、费用条像素都和之前相同，帧却加了 1，标注 `costbar_assist_occlusion`。原因在费用尺：印章条被挡住（`reanchor_pending`）时费用条有一小段正向变化就补 1 帧，而费用条从 0 回到 1～5 像素正好算“一小段”。同一包里第一步在第 30 帧的轴也消失了同样长的时间，费用条 40 像素，0 → 40 超过费用尺的上限，没补帧。所以只在费用条很短时出：开局头几帧，以及每点费用刚回零的头几帧（后一种三次长运行里没碰到）。画面为什么暗半秒没查（那段时间顶上的敌人图标还认得出、暂停图标读成暂停，推断是整屏压暗）。改法：不改费用尺，`clock.guarded_costbar` 继承它的 `CostBarFallback`，白条从没满的长度直接变 0、回来时长度和消失前一样，那一下不算走帧；`SealClock._build` 把时钟里的读取器换成它。回来时长度不同、接近满时回零、正常增长都照原样（测试里逐一和原读取器比）。用真实停下截图离线回放（压暗 26 次再恢复）：原读取器 7 → 8 帧，包了一层后不变，3 次取样后回到正常读印章条。测试 `tests/test_clock_guard.py`（合成画面，数值照时钟记录）。没在真机上验证。那位队友的 AI 写的摘要里有三处和核对结果不符，记一下免得以后再被带偏：“ESC 打开了暂停菜单”——8 次“时钟帧倒退”是他自己开菜单重开关卡（截图里鼠标停在“重新开始”上，那几次程序没发过输入）；“时钟基本没读到印章条”——只有开局第 0 帧锁定那一下是费用条，每段运行都是印章条，日志里那句“本该读印章条”是误报，已改成只在分辨率不对时才说；“144 帧、提前量导致多 1 帧”——13 次里 3 次是 120 帧，截图上游戏没多走。同一批里还有一次没查清：第 41 组凯尔希开技能，按了 E 技能还是 READY、菜单没关，程序随后判断不了状态停下（前一位队友同一步成功）。
- **Dot 外部审计（2026-12-09，审到 9a0cf10）四条**，逐条裁定在 `audits/2026-12-09-dot.md`，都采纳：
  - 松开失败不再当成松开了：`PcInput.key_up` 发成了才从 `held` 里去掉；`_release` 每样最多试 3 次、隔 10 毫秒，成了才忘，返回没松开成的名字；`stuck()` 给出还记着的。执行器 `_release_inputs` 把没松开成的写进日志；`run()` 收尾的 `_final_release` 再试一次，还不行写进日志和明细 `info.stuck_inputs`。
  - `pack-logs --no-shots`：明细里点名的停下截图也不放了（时钟记录是文本，照放）。
  - 不同文件夹里同名的轴各放各的（`axis/2/…`）；`axis.load` 记读入时文件的 SHA-256（`Axis.sha256`），明细写 `axis_sha256`，打包时和现在的文件比，说明里写“一样 / 之后改过 / 旧日志没记”。
  - 每次运行自己记版本：明细加 `build`（`build_label()`），面板的运行日志第一行也写（命令行本来就写）；说明第一行改成“打包用的程序：…”，每次运行下面写它自己的版本，旧日志写“没记”。
  - 测试 `ReleaseOnError` 里 4 个、`PackLogs` 里 3 个；7 个在没改的代码上都不过。
- **助战**（用户 2026-12-09：助战排在书刀左边、除书刀外最靠右；和研究项目读的开局排序第二键“是否助战、同组内非助战在前”一致）：轴的设置行 `助战: 名字`（`Axis.support`），`convert --support 名字`。用在三处：转换器的“卡栏:”草稿把它排到干员最后；`check` 核对“卡栏:”里它是不是干员的最后一个（不是只提示），不在“卡栏:”里报问题；`BarTracker(…, support=)` 给召唤物插位时不越过它（自己的召唤物再贵也在助战左边）。助战干员自己的召唤物带不带助战标记没读过，照旧按费用推（没核对）。测试 `TeamBookkeeping.test_support_operator_sorts_last_among_operators`。
- **check --list 列出推算的卡栏**：`check_axis(…, trace=字典)` 记每个部署步之前的 `(右数第几张, 卡栏)`，`cmd_check --list` 在部署步下面多打一行。给队友对照用：哪一步和游戏里不一样，就在哪一步写卡位。测试 `test_check_trace_gives_the_inferred_bar`。
- **一键打包日志**（`pack-logs`，`feedback.py`）：按 `logs/` 里文件的修改时间取最近 N 次运行（同名不同后缀算一次），放进：那几次的日志和明细、明细里点名的轴和停下证据、`shots/` 里修改时间落在“开始前 10 秒到结束后 120 秒”的文件、工作目录根下的小 json。文本文件先把本机路径换成占位符（工作目录、它的上一层、轴所在目录、用户目录；反斜杠、双反斜杠、`\uXXXX` 转义、正斜杠四种写法都换）。输出 `ArkAutoplay_work/ArkAutoplay-feedback-时间.zip`，里面有一份 `说明.txt`。只读不改原文件，不连游戏。测试 `tests/test_feedback.py`。面板上没加按钮。`--run` 按名字里的一段筛：筛出几次打几次，最多 `RUN_MATCH_MAX`（20）次，超了会打印一共多少次、怎么全打；同时给 `--count` 就是筛出来的里面最近几次。原先筛出多次也只打最新 1 次（队友真机：按时间段筛 10 次只打出 1 次，得另加 `--count`）。`--list` 也认 `--run` 和 `--count`，并打印总次数。
- **选中后印章条被面板盖住、暂停图标读成“在跑”**（队友真机 2026-12-09，他自己改的版本，触摸注入，界面缩放 100%）：经过和证据写在 README 第 6 节“选中单位后”那一条。要点：选中后的确认（`_select_unit` 里的 `_settle`）在面板滑进来之前就看到了“停着”，返回时没走被挡住那条路；等到按键前的门槛，印章条已经被盖住（填充只有 140 像素），费用尺退回看暂停图标亮度（`BattleStateDetector` 第三条：中间一行平均亮度小于 110 算暂停；他的截图上量出来 115.2），读成在跑。第四轮审计 F04 加的“门槛当场按费用条确认”正好管这种情况；用 cd73438 的 `executor.py` 跑新加的回归测试，报错和他日志里那句一字不差，现在的代码通过。暂停图标那条兜底在界面缩放 100% 下不准这件事在队友的费用尺里（不改它），本产品只在外面绕开。触摸注入本身没查出问题（单位选中了、游戏停着）。测试 `SelectOccluded.test_seal_visible_at_first_then_covered_by_the_unit_panel`。
- **快速拖卡**（用户 2026-12-08 要的，参考网上的 AI 打图视频）：`Settings.fast_drag` 默认关；`InputBackend.jump(points, gap_ms)` 按住时光标直接跳过几个点（`PcInput` 是绝对坐标 SendInput，`NullInput` 记一条 `jump`）。`_deploy` 里 `fast` 为真时先用已接受的侧视位姿（没有就默认侧视模型）算好目标格、出画面外就不按卡，然后按卡 → 跳 [提一下, 目标格] → 停 `fast_hold_ms` → 松手；朝向用 `fast_swipe_wait_ms` / `fast_swipe_ms` / `fast_swipe_steps`，部署后等 `fast_after_deploy_ms`。有截图、开着自动标定、还没有标定好的侧视时，第一次照常提卡、截图标定，标定试过（过没过都算，`_fast_ready`）之后都走快速，不再每次标定。执行报告每步记 `fast`。测试 `FastDrag`。
- **提前量**（队友 2026-12-08：提前 20 帧就开始步进，画面一直闪）：`Settings.lead` 默认 6，`auto_lead` 开着时 `Executor._note_lag` 每次暂停后记“停住的帧 − 触发暂停的帧”（最近 `lead_window` 次），`self.lead` = 最大值 + `lead_margin`，限在 `lead_min`–`lead_max`；“下一组很近就不取消暂停”用 `self.lead + lead_margin`（离线演练里提前量 3、两组隔 5 帧时取消暂停再停，晚了 2 帧）。命令行 `--fixed-lead`、面板“自动调”取消勾选时固定用设的值。面板配置改存 `lead_start`，旧配置里的 `lead`（默认 20）不再读。只在这次真按了暂停键时量（`_pressed_pause`）；开始等时已经过了触发点（开局第一组）就从读到的帧算。游戏本来就停着、离目标不到 `paused_step_max`（20）帧时直接步进过去，不等人取消暂停（和以前提前 20 帧时一样）。模拟时钟 6 倍速下暂停延迟按帧算放大 6 倍、忽大忽小，所以别的测试固定用 20 帧。测试 `AutoLead`。
- **记账和轴对不上时信轴**（队友真机反馈，c7a3dd3 之后）：`bar.py` 的规则见文件开头；`check` 里“卡栏上没有这张卡”除了“召唤物的主人还没上过场”都降为提示；撤退的格上没有自己放的单位时照轴里的格去点。测试 `tests/test_safety.py` 的 `TeamBookkeeping`。
- **选中后时钟被挡住**（队友真机反馈）：选中单位后印章条可能被单位面板挡住，读数来源变 `orange_frozen`、帧冻结；队友费用尺这时只要图标说在跑，就按右下角费用条的走动推帧（`ark_costruler/core/clock.py` 的 ORANGE_FROZEN 一支、`CostBarFallback.observe_step`）。`_select_unit` 用 `_settle(occluded_ok=True)`：被挡住的读数不看图标，帧连续 `occluded_still_ms`（400）不动算停着（记 `_occl_still_at`，`_gate` 按技能键前据此放行），帧在涨才补按暂停。`_pause_if_running` 仍然只在有帧走动的证据时补按（`_occluded_only`）。盲区：费用满了费用条不走，会把在跑看成停着（推断）。测试 `SelectOccluded`。
- 非 1080p / 1440p 时钟：队友的尺子只有这两套配置。
