# 第一阶段 Windows 实测步骤

**验收状态：第一阶段已通过。** 核心功能与轮询开销由用户在真实 CS2 上对照验证。自动化测试用模拟 TCP 服务和合成控制台输出验证程序。

## 本轮验收结果

已完成无轮询、2 Hz 和 4 Hz 对照，用户未观察到 2 Hz 或 4 Hz 有明显新增卡顿，两轮发出的请求均取得有效 Tick。详见[实测记录](feasibility.md)。以下步骤保留供复测。性能命令可以从项目目录运行，也可以使用脚本的绝对路径。

## 1. 准备 Demo 与无轮询基线

1. 准备一份你能在当前 CS2 构建上正常播放的本地 .dem。英文、数字、下划线或短横线命名最方便，例如 teamvoice_test.dem。
2. Steam 库 → 右键 Counter-Strike 2 → 管理 → 浏览本地文件。若使用文件名播放，把 Demo 的**副本**放到安装目录的 game\csgo 下，避免覆盖同名文件。也可以从游戏比赛记录打开并先检查画面，之后仍需单独验证 playdemo。
3. 在 Steam 的 CS2 属性 → 通用中记下原有启动选项。打开 CS2 后，设置 → 游戏 → 启用开发者控制台。按控制台键（通常是 Esc 下方的反引号键）。
4. 仅在离线环境播放 Demo。在游戏控制台逐条输入 version、playdemo teamvoice_test.dem、demoui。等待画面加载。记下版本、地图和原生时间轴上可用的 Tick 读数。选一个动作明显的片段，以 1× 播放约 30–60 秒，记录画面流畅度及可用的 FPS 基线，供第 5 节比较。退出这次 CS2。

## 2. 验证 Windows 启动参数

1. Steam 库 → Counter-Strike 2 → 属性 → 通用 → 启动选项。先使用：

   ~~~text
   -netconport 2121 -insecure
   ~~~

2. 启动 CS2，停在主菜单。用 PowerShell 查看监听地址与进程：

   ~~~powershell
   Get-NetTCPConnection -State Listen -LocalPort 2121 -ErrorAction SilentlyContinue |
     Select-Object LocalAddress, LocalPort, OwningProcess,
       @{Name='Process';Expression={(Get-Process -Id $_.OwningProcess).ProcessName}}
   ~~~

   若看到占用该端口的是其他程序，先解决端口冲突。若地址为 0.0.0.0、:: 或非回环地址，CS2 的监听可能覆盖其他网络接口。保持本机脱离外部网络，或先用 Windows 防火墙阻断该端口的非回环入站访问。不要添加公网映射、转发规则或放行端口。探针连接 127.0.0.1，Steam 保持离线，测试期间只打开本地 Demo。

3. 在项目目录打开 PowerShell，运行：

   ~~~powershell
   py -3.11 probe.py --offline-demo --interactive --show-raw
   ~~~

   日志出现 tcp_connected 说明 TCP 已建立，console_ready 说明收到前后 echo 回显。可在探针窗口输入 version，确认结果来自预期构建。探针启动后持续重试连接。

4. 如果第一组参数没有可用控制台，保留日志，停止探针并完全退出 CS2。先记录现象：无监听、拒绝连接、TCP 已连接但缺少 echo 回显、还是有回显但命令没有输出。然后检查 Workshop Tools。
   - 在 CS2 设置 → 游戏中搜索 **Install Counter-Strike Workshop Tools**，切为是。退出游戏，等待 Steam 下载完成。也可在 Steam 的 CS2 属性 → DLC 中检查安装状态。
   - 把启动选项换成 -tools -netconport 2121 -insecure。若 Steam 弹出启动方式选单，选择 Workshop Tools 对应的入口，进入游戏客户端。
   - 重做监听和探针检查。用另一个日志目录保留这轮证据。[Workshop Tools 安装步骤](https://www.source2.wiki/Basics/installS2Sdk?game=cs2) · [Valve Workshop FAQ](https://www.counter-strike.net/workshop/workshopfaq/)
5. 两组都失败时，可在游戏内控制台手输 echo teamvoice_local_check、version、demo_info 做对照，保存实际输出。若 2121 是 CS2 的监听端口，而且只卡在 echo 握手，先在游戏内打开同一份 Demo，然后另跑一次未加边界的原始采集。它只查询一次 demo_info，保留原始数据，不把收到的文本当成已归属的 Tick 样本。

   ~~~powershell
   py -3.11 probe.py --offline-demo --raw-info --show-raw
   ~~~

   结合两份日志区分传输无响应与 echo 边界格式不兼容。若已看到 console_ready，则进入下一节。

## 3. 逐条验证七个命令

在**探针窗口**输入下表命令。每次输入后按 Enter，等约 2–3 秒并观察原生画面。加载或跳转可能更久。命令前可以输入 :mark 加英文标签，例如 :mark pause_begin。测试前把倍速置为 1×。

| 命令 | 操作与真实证据 |
| --- | --- |
| demo_info | 主菜单一次、播放中一次、暂停后一次。保留 manual_reply 和自动 poll_reply。核对 Tick 是持续增长、静止，还是缺失。若显示整场时间、总 Tick 或倍速，一并记录。 |
| playdemo teamvoice_test.dem | 在主菜单运行。确认原生播放器确实打开、加载并显示画面。若失败，在游戏内控制台重复并保存输出，检查 Demo 路径、版本和文件本身。 |
| demo_pause | 在稳定播放几秒后发送。确认画面暂停、Tick 多次保持相同，观察 pause_inferred。 |
| demo_resume | 在暂停后发送。确认画面与 Tick 恢复推进，观察 resumed_inferred。 |
| demo_togglepause | 分两次执行。第一次应切换当前状态，第二次应切回。每次用画面和 Tick 记录实际结果。 |
| demo_gototick TICK | 用原生时间轴或自动样本选两个 Demo 范围内的相隔较远位置。用实际整数替换 TICK，一次向前、一次向后。记录目标、跳转后的第一个有效 Tick、最终画面位置和耗时。播放中落地后还会继续推进，原生 UI 与后续样本应相互吻合。 |
| demo_timescale | 先发送不带参数的命令，看当前版本是否打印值。再分别发送 demo_timescale 0.5、demo_timescale 2、demo_timescale 1。每档稳定播 8–10 秒。对比 speed_reported、原生画面和 observed_ticks_per_second。 |

探针输出 no_direct_output 表示命令区间内无直接文本。用原生画面和随后 Tick 确认是否生效。unknown_command、error_or_usage 和超时分别保留。playdemo 可能把加载信息作为异步输出写到 console_unsolicited。原生控制台接受命令与通过 TCP 发送成功是不同的检查。如果某个 TCP 命令失败，请在游戏内手动重试并分别记下结果。

## 4. 验证原生交互、加载与重连

如果 Demo 时间轴推进但第一人称视角停住，在 CS2 游戏内控制台输入 cl_demo_predict 查看并记下当前值，再用 cl_demo_predict 0 关闭 TrueView 后重开同一份 Demo。这个设置已在本次样例上恢复正常视角。结束对照测试后可恢复原值。

1. 以 1× 播放一段有多名存活队员的回合。在探针窗口输入 :mark pov_switch，然后切回游戏。用原生观战控制切到至少两名队员的第一人称。确认枪声、脚步等游戏音仍来自 CS2，Tick 持续推进且没有因换人归零或倒退。
2. 在探针记下 :mark native_pause_seek 后，用原生 Demo 界面各做一次暂停、恢复和跳转。记录实际画面动作发生的大致时间。这样可以验证状态变化来自 Tick 证据，单靠探针发出的命令无法覆盖这条路径。
3. 重开同一份 Demo，或切到另一份 Demo，观察加载期间网络控制台是否仍能返回 Tick。记录 loading_candidate、telemetry_unavailable 或 TCP 超时，以及加载完成后的首个有效 Tick。再让一份短 Demo 播到自然结束，记录末尾和主菜单分别返回什么。
4. 探针保持运行，正常退出 CS2。确认日志有 disconnected，停机期间没有新 Tick。用相同离线启动参数重新打开 CS2，等新 connection_id 出现，再打开 Demo，确认重新采样。连接重置时历史 Tick 会清空。
5. 如果 demo_info 无稳定 Tick，停止这一轮后，单独测试备用来源：

   ~~~powershell
   py -3.11 probe.py --offline-demo --interactive --source demo_marktick --show-raw
   ~~~

   再做播放、暂停、跳转和视角测试。在几个**已暂停位置**分别用探针手动查询 demo_info，并对照自动 demo_marktick 样本、原生位置和文件事件，记录两种坐标的关系。demo_marktick 会反复改写游戏的 Demo 标记。该模式可测试 Tick 是否可读，但里程碑仍需要确认坐标、变化和命令实际效果。

## 5. 测量轮询延迟和开销

在同一 Demo、同一片段和同一倍速比较。保留各次日志目录。先把探针停掉并重播无轮询基线，再依次运行 2 Hz 和 4 Hz 请求目标。若 4 Hz 无明显影响，再考虑 8 Hz。请在包含 probe.py 的项目目录打开 PowerShell，或用绝对路径调用脚本并用 --log-dir 指定日志目录。性能测试不要加 --show-raw，以免终端打印影响测量。

~~~powershell
py -3.11 probe.py --offline-demo --source demo_marktick --interval 0.5 --duration 60
py -3.11 probe.py --offline-demo --source demo_marktick --interval 0.25 --duration 60
py -3.11 probe.py --offline-demo --source demo_marktick --interval 0.125 --duration 60
~~~

以上命令分三轮执行，分别将原生播放器置于同一片段起点。起播和采样开始会存在少量人工操作时差，比较时选各轮稳定的中间区间。

- events.jsonl 中的 metrics_window 每约 5 秒出一条。记录稳定时段的 tick_samples / polls_attempted、tick_sample_hz、reply_latency_ms.p95、tick_latency_ms.p95。前者的延迟包含前后 echo 区间，后者指从发送到 Tick 文本所在数据块被读取。run_finished 给出整轮统计，包含加载、断线和主菜单等待。
- sample 记录 tick_delta、sample_gap_ms、接收时刻和状态。看异常长间隔、实际帧率或新增卡顿。原生画面无明显变化、采样可靠且能及时定位，才能把相应轮询设置作为下一阶段候选。
- 在独立的 1× 稳定区间，选至少两个相隔 15–30 秒且远离跳转和加载的区间，用 Tick 差除以接收时间差。再对照原生整场时间差和已知 Demo 事件坐标。若最终手动传入 --tick-rate-hint，日志会保存这个值并用于推断。当前项目未选择一个固定 Tick Rate。

查看最近一轮的事件：

~~~powershell
$run = Get-ChildItem .\logs -Directory | Sort-Object LastWriteTime -Descending | Select-Object -First 1
$events = Get-Content -LiteralPath (Join-Path $run.FullName 'events.jsonl') | ConvertFrom-Json
$events | Where-Object { $_.event -in 'console_ready','manual_reply','disconnected','metrics_window','run_finished' } |
  ConvertTo-Json -Depth 5
~~~

## 6. 回传验收证据并退出离线模式

| 验收项 | 请记录 |
| --- | --- |
| 构建与启动 | version 输出、参数、Workshop Tools 是否安装、监听地址和 console_ready 状态 |
| 七个命令 | 游戏内与 TCP 的原始输出、是否改变原生画面及 Tick |
| Tick 来源与位置 | 使用来源、播放/暂停/跳转样本、切视角是否连续、末尾状态和重连结果 |
| 性能 | 选用间隔、实际 Tick Hz、p95 延迟、丢样数量、与无探针时的卡顿差异 |
| 证据路径 | 对应 events.jsonl 与 console.rx.bin，附关键操作时刻或 :mark 标签 |

console.rx.bin 是原始 TCP 接收字节。events.jsonl 的 raw_rx 给出字节偏移和长度，poll_reply、manual_reply 保留解码后的文本。原始记录可能含本地路径、玩家昵称或控制台内容。只需回传相关日志片段或本地文件位置，不需要上传 Demo 或录音。

用 :quit 或 Ctrl+C 停止探针，退出这次 CS2，恢复测试前的 Steam 启动选项。重新开始正常游戏前确认测试进程已经退出。如果实测未达到验收标准，先确定阻塞点或重新评估降级方案，再决定是否进入第二阶段。
