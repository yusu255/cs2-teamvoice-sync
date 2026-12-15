# 第一阶段技术调研

## 实时 Tick 的候选路径

- **cs2-demo-input-viewer** 的网络层对回环 TCP 发送以换行结尾的文本命令。示例中的 demo_info 输出包含当前播放 Tick、总 Tick，可能还有相对时间和倍速。源码的持续采样路径实际优先使用 demo_marktick，并将返回值视作可与 demoparser2 缓存匹配的文件 Tick。其同步器根据连续 Tick 推断暂停和速度，并带有默认时间基准及预测。我们首先用 demo_info 验证原生播放时间轴，另开一轮验证 demo_marktick，并记录每条样本的来源。两个坐标是否相同、各自与文件事件的偏移，都要用同一场 Demo 的多个锚点验证。[网络控制台客户端](https://github.com/liker0704/cs2-demo-input-viewer/blob/118b8975730930522a9b73822ba8e8e467b26d56/src/network/telnet_client.py) · [暂停与速度推断](https://github.com/liker0704/cs2-demo-input-viewer/blob/118b8975730930522a9b73822ba8e8e467b26d56/src/core/smart_tick_sync.py)
- **CS Demo Manager** 的控制条分开显示整场时间、当前 Tick 和回合计时，并提供进度跳转、倍速和视角切换。源码将暂停、恢复和倍速操作映射到引擎命令，跳转另有落点处理。其时间和暂停状态来自游戏内插件。这个项目借鉴控制行为和交互，当前探针完全在 CS2 进程外运行。[播放 UI 指南](https://cs-demo-manager.com/docs/guides/cs2-demo-playback-ui) · [控制映射源码](https://github.com/akiver/cs-demo-manager/blob/b46fe0d8879a07210359df47756e4ce99644187d/cs2-server-plugin/cs2-server-plugin/playback_overlay.cpp) · [跳转源码](https://github.com/akiver/cs-demo-manager/blob/b46fe0d8879a07210359df47756e4ce99644187d/cs2-server-plugin/cs2-server-plugin/playback_seek.cpp)
- **Windows 启动选项有分歧。** Input Viewer 文档使用 -netconport 2121 -insecure。CS Demo Manager 的开发文档和 Valve GitHub 上的用户问题报告 Windows 可能需要 Workshop Tools 和 -tools。以当前 Windows 构建的监听结果、回环连接和实际输出为准，优先试普通启动方式。[Input Viewer README](https://github.com/liker0704/cs2-demo-input-viewer/blob/118b8975730930522a9b73822ba8e8e467b26d56/README.md) · [CS Demo Manager 开发文档](https://cs-demo-manager.com/docs/development/cs-server-plugin) · [Valve 仓库问题 #3603](https://github.com/ValveSoftware/csgo-osx-linux/issues/3603)
- 第三方命令转储可帮助定位候选命令。运行中的游戏是否注册命令、是否接受参数、输出是否经 TCP 返回、实际画面是否改变，分别记录。[CS2 命令转储](https://github.com/SteamTracking/GameTracking-CS2/blob/master/DumpSource2/commands.txt)

## 探针如何使用这些线索

- TCP 建连和控制台通信分别验证。探针先等待 echo 的随机标记回显。每条命令加前后两个独立于游戏数据的边界标记，同一时刻只等待一条命令。它重组 TCP 拆包并保留回复区间外的原始输出。echo 输出形式和命令输出顺序仍需实测，异步消息可能落在标记内外。若握手失败，可使用单次原始采集核对 demo_info 究竟有没有经 TCP 输出。
- 默认每 0.5 秒查询 demo_info，缺失或冲突的输出给出 null Tick。可选 demo_marktick 会更新游戏的当前位置标记，控制台回包带文件名时会保存 Demo 身份。总长度可另从 demo_info 读取。首次打开、跳转落点和视角切换时请结合原生画面。该模式会覆盖游戏内的回到标记位置。
- 首次观测为 sampling。有连续的有效递增样本时为 playing_inferred，已经观察过播放且连续 Tick 停滞至少 0.8 秒时为 pause_inferred。只有静止样本时为 tick_stalled。加载消息和已到末尾的样本有独立状态。没有加载提示的短暂卡顿，可能和暂停留下相同的 Tick 痕迹。
- 回退和相对近期采样速率明显超前的变化为 seek_candidate。探针发送倍速设置后，用随后几次采样重新判断速率。此时来自原生 UI 的向前跳转可能需要操作标记辅助识别，探针发出的明确跳转指令会结束这个观测窗口。Demo 变化、缺样或断线会清除比较历史。已观察过播放后的恢复会记录 resumed_inferred。
- 播放器报告的倍速、观测到的 Tick 每秒和据此推断的倍速是不同字段。只有显式提供并独立核对 tick_rate_hint 后才换算推断倍速。校准时可用多个正常倍速区间的 Tick 差与单调时钟差复核，再与原生整场时间和离线事件位置交叉对照。
- 每个样本保存原始来源和真实接收时刻。采样频率、命令回程、Tick 行到达延迟和采样间隔用于选取轮询节奏。频率提高时还要目测相同 Demo 片段有没有新增卡顿。音频端到端误差和跳转重同步时间留待第二阶段测量。

## 已观察到的 Windows 响应

已在用户的离线 CS2 会话确认 TCP 握手和 demo_info 回复。未打开 Demo 时，游戏回复 Error - Not currently playing back a demo.。打开 Demo 后，已检查的 demo_info 回复包含 Demo 文件头、总 Tick 和总帧数。探针将这两类响应分别显示为 no_demo 和 demo_loaded_tick_unavailable。TrueView 输出里的 sim tick 和 Snapshot tick 属于异步诊断消息。

用户报告同一份 Demo 用 Steam 播放时，画面能播放但观战视角停住。Steam 无启动项时仍复现，在游戏控制台设为 cl_demo_predict 0 后视角恢复正常。这确认了该 Demo 的原生视角可以正常观看。带网络控制台参数重测时沿用这一设置，继续验证实时 Tick 和暂停、跳转等操作。

在 2026-12-13 的真实会话 20261213-105302Z-0af3d0a1 中，demo_marktick 返回 Marked tick 18 in 'teamvoice_test.dem'，随后连续递增。已检查的稳定 5 秒窗口为每轮 10/10 个有效样本，约 1.97–1.99 Hz，完整回复的窗口 p95 约 22–24 ms。首次加载期间曾有一段 Tick 为 0。

同一会话从 TCP 发送 demo_pause 后，播放 Tick 停在 10639，约 1.06 秒后判为暂停。发送 demo_resume 后，约 65 ms 采到恢复后的首个递增样本。发送 demo_gototick 1000 后，约 312 ms 读到目标 Tick，随后读到 1011 并继续增长。这些用时基于本次控制台发送与回包时刻。语音重同步时间尚未测量。

跳转回包同时标记 Demo Tick 1000 和 game Tick 6216，偏移 5216 与文件头 server_start_tick 一致。暂停及恢复的 CGameRules Tick 与最近的标记 Tick 在这个偏移上还有 1 Tick 差异。同步位置以 demo_marktick 返回的 Demo Tick 为准。两段约 29 秒的常速样本分别约为 63.97 和 63.92 Tick/s，文件元数据 109480 Tick 与 1710.625 秒的比值为 64 Tick/s。这是该样例的时间基准，回合事件坐标和其他 Demo 仍需复核。

用户报告切换两名队员的第一人称视角均正常。倍速操作前约 27 秒的连续播放日志里，Tick 持续递增。日志没有单独标记切视角的具体时刻。三次倍速命令的直接回复均无文本，倍速由画面操作观察和 Tick 斜率共同确认。各区间从发令至少 1 秒后取样。

| 倍速 | Tick 范围 | 有效样本 | 实测 Tick/s |
| --- | --- | --- | --- |
| 0.5× | 11590 → 11850 | 17/17 | 32.01 |
| 2× | 11993 → 13810 | 29/29 | 128.02 |
| 切回 1× | 13920 → 14795 | 28/28 | 64.01 |

原探针曾在 0.5× 切到 2× 时把一次连续增长误标为 seek_candidate。修正后，探针发出的倍速命令会开启短暂速率观测窗口，继续保留真实 Tick 样本和速率变化事件。该窗口不影响后跳判定。

会话 20261213-110622Z-e16883a0 补测了 TCP 发起的 playdemo、两次 demo_togglepause、前跳、原生面板操作、自然结束和断线重连。发送 demo_gototick 30000 后约 0.99 秒读到中间位置 29379，约 1.24 秒读到目标 30000，随后继续增长。Demo 播完后读到 no_demo。第一次 TCP 连接关闭后，CS2 重启，探针在连接 5 重新握手并读到新 Demo 的递增 Tick。TCP 的 version 与不带参数的 demo_timescale 没有直接文本，倍速设置由前一轮画面与 Tick 斜率验证。

在该会话重连并稳定播放后的七个完整窗口，2 Hz 目标得到 70/70 个样本，实际约 1.97–1.98 Hz。

## 第一阶段验收结论

2026-12-13，两轮 45 秒的性能会话均完整结束，播放 Tick 持续递增。丢样按实际发出的轮询请求中未取得有效 Tick 的数量计算。延迟 p95 按整轮会话计算。

| 轮询目标 | 日志目录 | 实际采样率 | 有效样本 | 丢样 | 控制台回复 p95 | Tick 到达 p95 | 最长采样间隔 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2 Hz | 20261213-111450Z-65ff55f3 | 1.977 Hz | 89/89 | 0 | 24.625 ms | 24.496 ms | 528.279 ms |
| 4 Hz | 20261213-111551Z-2f21f636 | 3.844 Hz | 173/173 | 0 | 22.643 ms | 22.643 ms | 283.829 ms |

用户现场对照无探针基线，确认两个轮询配置都没有明显新增卡顿。结合前述功能实测，第一阶段在本次 Windows CS2 和 teamvoice_test.dem 环境中通过，可以进入第二阶段。第二阶段以 demo_marktick 和 0.25 秒轮询间隔作为起始配置。稳定播放的音频误差及跳转后的音频恢复时间在接入音频后继续测量。

## 未通过时的降级方案

| 实测结果 | 可继续验证的做法 | 能力限制 |
| --- | --- | --- |
| demo_info 有输出但无稳定 Tick | 先保留原始字节，核对解析格式，再测试 demo_marktick 及其坐标映射 | 根据真实输出决定能否修订解析或替换数据源 |
| 控制命令有效但两个 Tick 来源都不可用 | 评估外部面板统一发起暂停、恢复、跳转和倍速，使用本地单调时钟估算进度。打开 Demo、跳转或失步后，用原生界面读数手动校准 | 需要用户确认首帧与跳转落点，原生 UI 操作无法自动跟随，可能随墙钟漂移 |
| 两种启动方式均无可用回环控制通道 | 保留 CS2 原生 Demo 和独立本地语音播放器，用已知回合事件作为双边锚点 | 两边需手动操作，自动同步目标仍未通过 |

## 开源参考

两份参考仓库均为 MIT。探针根据公开的命令名称和已描述的输出格式独立编写，仓库中没有复制参考项目的实现。若后续引入第三方源码，保留原始版权行和 MIT 授权文本。[Input Viewer 许可证，© 2025 liker0704](https://github.com/liker0704/cs2-demo-input-viewer/blob/118b8975730930522a9b73822ba8e8e467b26d56/LICENSE) · [CS Demo Manager 许可证，© 2014–present AkiVer](https://github.com/akiver/cs-demo-manager/blob/b46fe0d8879a07210359df47756e4ce99644187d/LICENSE)
