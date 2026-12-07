# Current Development Status

## Branch
`feature/raw-scan-beam-demo`，基于 `waveform-monitor` 的 `474cbd1127d26ca751043e6faf10e2c0b68bf1c0`。

## Active task
2026-12-07：生成中央隆起形态异常数据，使用原七区算法搜索阈值，独立留出验证后内置为设置中的“模拟测试默认值”。已完成，使用与检出边界见 [模拟阈值报告](simulation-thresholds.md)。

历史范围：
2026-12-03：暂无硬件和实测数据，先构造同步 SCAN/BEAM 数值供导入测试。用户最新确认：保留原来的界面、操作流程和整套七区域检测；不要分成原始数据/视频检测，不要另做数值检测页面。参数全部放在原设置窗口。采集端为 `DebuNeko233/wave_collector`，暂定 CH1 → SCAN、CH2 → BEAM。

## Completed
- 240 组候选仅在训练集搜索并冻结；40 条/408 s/10200 帧模拟数据经原渲染和原检测器验证。独立验证 12 段持续形态异常 11 段 NG，1 段强不对称 UNKNOWN；两段信号丢失 UNKNOWN，4 ms 尖峰未触发持续 NG。正常评价帧 0 NG、5.47% WARMUP；不宣称实测准确率。
- 设置 → 检测参数新增“使用模拟测试默认值”，以配套量程/.04 s 窗口/七区域/阈值整体应用，保存走原管理员接口。保留已有配置；读取/取消不覆盖用户值，不新增界面模式。具体数值及限制见报告。
- `backend/tools/calibration/` 可重现数据、240 组搜索和留出验证；可导出 30 s / 600 万点混合异常 CSV、事件时间表、逐帧结果和原配置格式 ZIP。生成的大文件留在忽略目录，不提交 Git。
- 新增长数据导入：普通本机三列 CSV 最多 600 万点 / 256 MB，Python 直接读取经管理员批准的 CSV 文件；保留原文件选择、设置和检测流程。已生成连续 30 s / 200 kSa/s 正常模拟数据，未重复拼接短片段。
- 去掉两个模式切换和独立 RawSignalPanel/RawSignalPlot；恢复唯一原主界面、结果卡片、趋势和底部控制。
- 原数据来源设置中增加模拟 SCAN/BEAM、导入 CSV；13 种模拟场景、通道映射、显示窗和固定量程都在此设置。
- `RawWaveCapture` 将同步数值映射到固定 640×480 绿色 XY 画布，经原有 `PythonVideoStream` / `WaveformDetector` / 七区标定流程分析；播放、跳转、开始/停止检测、最近正常样本和结果导出共用原接口。
- 保留六框联动、独立 R7、空间熵、镜像对称性、基线入侵、持续确认/恢复、正常参考、管理员权限和配置 ZIP。
- 固定坐标量程，不逐帧自动缩放；修改量程、窗长、通道或输入类型后清空熵值参考，保留框并提示核对。相同参数下更换模拟场景或 CSV 保留参考供对比。
- CSV 经管理员验证后保存于应用数据目录，重启可重新打开；导入失败保留旧数据。内置模拟默认 6 s / 20 kSa/s / 种子 42。
- `zhuru-wave-v1` 通道映射、V/mV 换算和高采样率短片段支持继续保留。未验证连续性时，在同一界面显示七区指标但总体 UNKNOWN，不累计异常持续时间、不学习正常参考。
- 本地视频、RTSP、USB 功能继续保留；未修改采集端仓库。

## Key files
- `backend/src/sample_backend/resources/rising_merge_defaults.json`、`services/waveform_defaults.py`：带配套布局的模拟测试预设。
- `backend/tests/test_waveform_defaults.py`：原 API 导入、默认值应用、NG/恢复、UNKNOWN、配置 ZIP、窗长变更失效和管理员权限。
- `docs/simulation-thresholds.md`、`docs/validation/rising-merge-report.json`：实验设计、实际结果、遗漏和复现命令。
- `backend/src/sample_backend/services/raw_wave_capture.py`：原始数值到统一画布的离线采样源。
- `services/video_source.py`、`services/video_stream.py`、`api/video.py`：批准来源、持久化、原播放协议及参考失效处理。
- `src/renderer/src/WaveformMonitor.vue`、`services/video-source.ts`：原界面中的设置扩展。
- `backend/tests/test_unified_wave_sources.py`：实际 API 的正常学习、NG、恢复、重启、映射、固定坐标和连续性回归。
- `backend/tools/generate_raw_samples.py`：生成可导入的同步 CSV。
- 之前的 `raw_signal_detection.py`、`raw_signal_session.py` 和 `/api/raw-signal/{demo,csv,view,export}` 仅保留供开发兼容，不参与桌面检测；生成器附带的数值结果不能当作七区结果。

## Verification
- 2026-12-07：原 132 项后端测试通过，另新增 2 项默认值集成测试通过；`pnpm typecheck` 通过；Node 测试 107 passed/3 skipped；Electron/Vue 源码构建通过。实际 API 验证 CSV→NG→恢复与配置持久化；本次未做浏览器交互或 Windows 实机测试。
- 真实 30 s / 200 kSa/s / 600 万行 / 206.6 MB CSV 通过构建后 Vue + 实际 Python 完成导入（本环境约 9.5 s）、七区域标定、开始/暂停检测、跳转至 25 s；桥只传路径，无整份 CSV JSON。浏览器测试替代了 Electron 的 File→路径桥，未做 Windows 实机验收。
- `pnpm test:backend`：132 passed，原视频/摄像头回归也通过。
- `pnpm test:scripts`：107 passed、3 skipped。
- `pnpm typecheck`：通过。
- `pnpm exec electron-vite build`：Main、Preload、Renderer 源码构建通过。
- Playwright + 实际 Python API + 构建后的 Vue：单一主界面、无模式切换、七框拖动（含独立 R7）、保存标定、最近正常样本学习、模拟及普通 CSV 的 OK/NG、停止/回放、导出、设置取消/Esc、无效 CSV 保留旧数据、实际采集端导出 CSV 与 CH3/CH4 映射均通过；1440 和 1024 宽度检查通过，无 JS 运行错误。测试用适配器替代 Electron bridge，真实 Main HTTP 方法另有脚本测试。
- 已用采集端实际 C++20 mock 录制器生成 zwraw，再导出 200000 行 / 4 通道 / 1 MSa/s / mV 的约 10.8 MB CSV，并成功通过当前统一界面导入。不是设备实采。
- 原算法正常参考建立后，模拟 `intermittent` 的正常、2–4 s 基线下降、恢复分别验证 OK → NG → OK；信号丢失会表现为无效轨迹，不强制所有模拟场景输出 NG。

## Constraints
- 采集端 CSV 缺少可验证的跨触发窗口连续性及窗口边界。不能把同步通道标记或递增索引当作连续记录；当前不直接读取 zwraw 或拼接分段。
- 模拟 SCAN 假定三角扫描，BEAM 为形态示意，单位 a.u.；不是硬件电压、电流或束流物理模型。
- 普通本机 CSV 最多 600 万点 / 256 MB / 120 s；采集格式及兼容文本导入仍限 24 万点 / 12 MB。采用有界整份 NumPy 数组，尚非无限长记录流式处理。没有硬件连接、控制、BLK 或通道延迟补偿。
- 固定栅格空间指标的结果受采样显示窗、量程和区域设置影响，不能替代频率等原始时域测量；无现场准确率或长期运行结论。
- Linux 上未运行 Windows `pnpm build` / Windows 安装包 smoke，没有 Windows 设备验收。

## Environment notes
- 环境自带 Chromium 无可执行文件、Playwright 官方下载 403；UI 联调用临时 Chromium 测试包，不增加项目依赖。
- 不同 shell 工具调用的 localhost 不互通；联调需在同一 Node 进程启动 Python 和静态服务器。

## Next
0. 更新当前分支，在原设置导入新的中央隆起 CSV，然后检测参数 → 使用模拟测试默认值 → 保存；该预设不用于旧内置演示形态或摄像头视频。后续优先评估现场正常数据的 WARMUP、轻微幅度下降漏报、强不对称 UNKNOWN 和短尖峰盲区。
1. 用户在 Windows 切换此分支，`pnpm install`、`pnpm dev`；按设置来源 → 区域标定 → 正常参考 → 检测进行体验。
2. 获取实测正常/异常数据及通道物理含义、单位、采样率、极性、连续性和延迟信息后，核对量程和阈值。
3. 如需安装包，在 Windows 执行 `pnpm build` 和打包版 smoke；如需 1 MSa/s 长记录，再扩展分块处理。
