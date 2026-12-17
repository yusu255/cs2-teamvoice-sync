# CS2 TeamVoice Sync

Windows 本地复盘项目。最终由 CS2 原生 Demo 播放器负责第一人称画面、队员视角和游戏声音，外部软件负责播放同步的车队录音。

第一阶段探针已在本次 Windows CS2 环境通过验收。第二阶段已提供 **命令行音频同步核心**，以 demo_marktick、0.25 秒轮询跟随原生 Demo。接入真实录音后测量同步误差和跳转恢复时间。

第二阶段的安装、导入录音、同步锚点和误差测量见[本地音频同步指南](docs/phase2-local-test.md)。命令行入口为 voice_sync.py。

第三阶段已实现中文窄栏桌面窗口。本机可双击 start-teamvoice.cmd，也可运行 teamvoice_gui.py。连接、打开测试项目和本地实测步骤见[桌面使用指南](docs/phase3-gui.md)。

## 最新源码更新

- **新版界面**。复盘、项目和校准页采用统一的深色卡片、青绿色控件和耳机准星标识。
- **Demo 闪白透明度**。在「复盘 → 叠加显示」读取并调整 CS2 的观战闪白设置，支持 20%–100%。
- **内置录音试听与一键建锚点**。在「校准」页试听 WAV、MP3 或 FLAC，找到同步位置后用当前录音时间和 Demo Tick 添加锚点。
- **继续上次复盘**。按项目记住上次看到的 Tick。连接 CS2 后点「继续上次复盘」，软件会打开对应的 Demo 并跳回记录位置。
- **素材重新定位**。打开项目时遇到缺失的 Demo 或录音，可以重新选择同一份素材，保留已有回合、锚点和续播位置。

这些更新已合入 `main`，可通过 `start-teamvoice.cmd` 启动源码版体验。Windows 便携测试版当前为 [v0.2.0](https://github.com/yusu255/cs2-teamvoice-sync/releases/tag/v0.2.0)。

## Windows 便携版

在 GitHub Releases 下载 Windows x64 ZIP，完整解压后双击 `TeamVoice Sync.exe`。保留同目录下的 `_internal` 文件夹。便携版包含运行所需的 Python、Qt、LibVLC 和 FFmpeg。

## 快速开始

在项目目录打开 PowerShell。准备好本地 Demo，按[本地测试步骤](docs/phase1-local-test.md)启动离线 CS2 并检查监听端口，然后运行：

~~~powershell
py -3.11 probe.py --offline-demo --interactive
~~~

在探针窗口输入 :help 查看可用指令。用 version 记录游戏版本，输入 playdemo teamvoice_test.dem 打开已准备好的样例，随后按步骤测试暂停、跳转、倍速和切换视角。用 :quit 或 Ctrl+C 停止。探针只连接 IPv4 回环地址 127.0.0.1，默认端口为 2121。日志保存在本项目的 logs 下。

探针运行只用 Python 标准库。自动化测试使用 pytest：

~~~powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
~~~

这些测试使用明确标记的模拟数据与本地模拟 TCP 服务。真实游戏验证由[本地测试步骤](docs/phase1-local-test.md)单独覆盖。

## 项目目录

| 路径 | 用途 |
| --- | --- |
| probe.py | 第一阶段探针入口 |
| voice_sync.py | 本地同步项目创建、命令行播放和日志统计 |
| teamvoice_gui.py、start-teamvoice.cmd | Windows 窄栏桌面入口与双击启动器 |
| src/connection | 回环 TCP 连接、收发和回复区间 |
| src/demo | 控制台输出解析和播放状态推断。离线 Demo 文件解析在后续阶段接入 |
| src/audio、src/sync | LibVLC 音频后端、项目与锚点映射、同步控制和日志统计 |
| src/ui | 中文窄栏界面与同步后台线程 |
| tests | 模拟数据与回环 TCP 自动化测试 |
| docs | [技术调研](docs/feasibility.md)、[开发计划](docs/development-plan.md)、[实测步骤](docs/phase1-local-test.md) |
| requirements.txt、requirements-gui.txt、config.example.json | 音频与测试依赖、Qt 界面依赖和可选探针配置 |

仅在离线 Demo 会话运行探针。复盘结束后退出 CS2，并在 Steam 恢复原启动项。Demo、原始控制台日志和录音都留在本机。
