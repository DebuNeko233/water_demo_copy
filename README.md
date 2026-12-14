# ZeboVision 注入机波形检测系统
[监测系统整体架构](docs/monitor-architecture.md) · [分阶段实施方案](docs/monitor-roadmap.md) · [当前进度](docs/current-status.md)


基于 Electron + Vue 3 + TypeScript + Python FastAPI + OpenCV 的桌面应用。保留原来的单一主界面、七区域标定和检测流程，支持在系统设置中选择模拟 SCAN/BEAM、导入 CSV、ZWRAW 录制、本地视频、RTSP 或 USB 来源。

## 录制与回放

开发者连接实时模拟或 HT6004BX 后，点击主界面的“录制与回放”，按需启用预录后开始录制。关闭面板、冻结显示和停止检测都不会结束录制。点击“停止录制”并等待保存完成。可直接从本机列表回看，或选择外部录制的 metadata.json。在回放面板切换分轨、叠加、XY 和 CRT，按样点导出全通道 CSV。回看不改变监测来源或七区设置。

[第三阶段操作说明、审计与验证](docs/recording-playback.md)

## 实时波形采集

开发者在系统设置的数据来源页选择“实时模拟 SCAN/BEAM”或“HT6004BX 实时采集”。模拟源可在无设备环境验证独立监测、冻结画面和重新填窗。硬件源需额外构建 Windows x64 采集组件。独立触发的跨窗连续性未经证实，硬件模式只展示波形和复核证据，总状态保持 UNKNOWN。

[第二阶段实施、设备构建及测试](docs/realtime-acquisition.md)

## 第一阶段

默认以晶圆生产员进入，可查看状态、启停检测。主管只读，可查看操作记录。开发者沿用原管理员凭据，在系统设置中管理岗位和算法。七区沿用原布局。算法分别支持参与判定、仅观察或停用，多轨迹暂限辅助。全部主判据停用会显示 UNKNOWN。

[第一阶段使用说明、算法扩展、代码审计与测试](docs/phase-one-validation.md)

## 使用原始 SCAN/BEAM 数据

登录开发者 → 系统设置/数据来源 → 模拟 SCAN/BEAM 或导入 CSV → 区域标定 → 开始检测。用已确认正常的数据在设置的检测参数页建立正常轮廓参考，再切换待测数据。原来的结果卡片、播放/暂停、进度条、停止检测和导出结果继续使用。标题栏没有单独模式切换，所有新增参数放在设置中。

内置 16 个可复现模拟场景，明确标为非实测数据。支持 [Wave Collector](https://github.com/DebuNeko233/wave_collector) 的 `zhuru-wave-v1` CSV，默认 CH1 → SCAN、CH2 → BEAM，支持通道修改和 V/mV 换算。采集格式连续性未验证时，在同一画面显示分区指标，总体状态为 UNKNOWN。

在数据来源选择 Wave Collector 的 `metadata.json`，可选择“整次录制”或单个分段。继续支持直接导入 `.zwraw`。采集窗口索引只用于识别触发边界，连续性未验证时总体状态保持 UNKNOWN。

在“模拟 SCAN/BEAM”选择“双轨迹轻微重叠”“三轨迹重叠”或“四轨迹重叠”，完成标定并开始检测。右侧“多轨迹辅助诊断”显示当前半秒区间、可比轮廓数、各组中心、占比和相邻间距。分组置信度反映组内离散、样本量和复现情况，无法换算为故障概率。此项只提示复核，不改变七区总状态。缺少采集索引或可比轮廓过少时显示“证据不足”。参阅[判据及验证结果](docs/multi-trace.md)。

详见 [SCAN/BEAM 接入说明](docs/raw-scan-beam.md)。

## 检测功能

- 模拟/CSV 的固定坐标 XY 画布与原本的视频帧共用七区域检测器；本地视频、RTSP、USB 的读取功能保留。
- 六区域联动标定：1/2 外侧、3/4 中间、5/6 顶部；整组拖拽、共享边界、镜像约束。
- 6 个独立空间熵与 3 组宽容镜像对称性；默认对称性 75%，位置容差为 ROI 短边 5%，不是工艺验收阈值。
- 正常样本建立轮廓包络，熵和对称性保留为辅助指标；无参考或无有效轨迹时不输出 OK。
- 连续状态确认、异常区域高亮、最近五秒趋势、CSV 导出。
- 开发者标定及设置，晶圆生产员只运行已批准配置；设备配置 ZIP 导入导出不包含凭据或原视频。

## 开发运行

Windows x64，Node.js 22+，pnpm。原有 uv 自动引导和独立 Python 运行机制保留。

~~~powershell
git clone -b refactor/waveform-data-pipeline https://github.com/DebuNeko233/water_demo_copy.git
cd water_demo_copy
pnpm install
pnpm dev
~~~

先登录开发者 → 设置数据来源 → 区域标定 → 开始检测。播放已确认正常的数据后，在设置的检测参数页使用最近正常样本建立正常轮廓参考，保存后再开展正式检测。

~~~powershell
pnpm test:backend
pnpm test:scripts
pnpm typecheck
pnpm build
~~~

Windows 绿色程序仍输出 `dist/win-unpacked/ZeboVision.exe`，发布时需保留整个目录。

详见 [波形改造与算法说明](docs/waveform-migration.md)、[原有开发运行指南](docs/getting-started.md)。

本分支已切换默认桌面入口及视频检测业务；旧水流模块和测试仍保留，待后续清理。现场阈值和实机可靠性需要正常及异常数据验证。本软件不作为晶圆剂量验收或安全联锁。
