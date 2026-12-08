# Current Development Status

## Branch
`feature/raw-scan-beam-demo`，基于 `waveform-monitor` 的 `474cbd1127d26ca751043e6faf10e2c0b68bf1c0`。

## Active task
2026-12-08 左右面板可拖动：中间14px分隔条调整检测画面与数据面板宽度，画面占比限制35%–75%，同时保护左侧360px/右侧300px最小宽度（窄窗口自动收紧范围）；保持原默认约64.3%比例，双击恢复默认，方向键每次调整2%、Home/End到上下限。窗口变化重新约束比例，指针捕获避免拖出分隔线丢失操作。类型检查与Electron/Vue源码构建通过；执行实际组件处理函数验证980/1404/1764px宽度下的比例/像素限制、指针归属与释放、键盘及缩窗约束。浏览器交互验证未完成（环境缺少Chromium，下载返回403），未做Windows实机验证。

2026-12-08 标题精简：主界面镜像对称性标题去掉“（辅助）”，区域1–7指标名称去掉职责解释，仅显示区域编号。类型检查及Electron/Vue源码构建通过。

2026-12-08 文案统一：指标卡、趋势图例、对称性标签、检测提示和设置中的 R1–R7 改为“区域1–区域7”。保留内部编号及数据协议。类型检查及Electron/Vue源码构建通过，未做Windows实机验证。

2026-12-08 最新界面小改：指标趋势图例改为图内右侧竖排悬浮、垂直居中，使用半透明深色底；熵值R1–R6、对称性R1–R2/R3–R4/R5–R6仍随原按钮切换，图例与曲线共用标签/颜色。图表最小高度180px以容纳六行图例，极小高度允许图例滚动。`pnpm typecheck`及Electron/Vue源码构建通过；未重复运行算法测试或Windows实机验证。

2026-12-07 最新：新版区域分工算法成为应用默认，旧配置启动/导入/保存自动迁移并持久化，不再依赖“使用模拟测试默认值”启用。保留用户框、提取参数、已建立的新版参考和自定义参数；旧熵参考不冒充轮廓参考。界面与操作入口未修改。

截图标定 v4：5/6 窄顶条，1–4 下沿在基线上方，7 紧贴基线下，见 [截图标定 v4](screenshot-calibration.md)。

上一轮 v3：按分工重写检测并模拟标定，历史结果见 [v3 布局与验证](region-role-detection.md)。

历史范围：
2026-12-03：暂无硬件和实测数据，先构造同步 SCAN/BEAM 数值供导入测试。用户最新确认：保留原来的界面、操作流程和整套七区域检测；不要分成原始数据/视频检测，不要另做数值检测页面。参数全部放在原设置窗口。采集端为 `DebuNeko233/wave_collector`，暂定 CH1 → SCAN、CH2 → BEAM。

## Completed
- 默认算法：`WaveSettings` 直接启用区域分工，出厂阈值96/1.5/4/12，确认.20s/恢复.32s。应用配置入口把旧`role_detection=false`迁移为true，并采用新版区域阈值；已有显式持续时间和提取参数保留。
- 迁移只执行一次并原子写盘，不改用户框、不套模拟量程、不擅自学习当前数据。已有新版参考及自定义阈值不变；仅旧熵参考的配置需按原“使用最近正常样本”建立一次轮廓参考，以后保存沿用。
- v4 当前：默认布局 640×480，center=320，top/split/bottom=86/107/362，外/内/顶半宽262/186/168，R7=(62,388,512,21)。前端重置和后端模拟预设一致；原拖动、播放和设置流程保留。
- 侧框下沿距 R7 上沿至少8px时使用完整框，不再排除底部15%；旧重叠布局保留排除带。窄顶框长期空白格允许 null 参考，仍要求≥60%覆盖；v4 ZIP兼容读入v1–v3，旧布局和已有阈值不自动覆盖。
- 新种子252组搜索，训练21/22、留出22/22持续异常NG；留出5532正常评价帧0误报。丢失UNKNOWN，4ms尖峰未确认。阈值仍96像素/1.5px/4px/12像素，确认.20s、恢复.32s；参考已按新框重建，不能沿用旧参考。
- 147项Python测试、110项Node测试（3跳过）、类型检查和源码构建通过；先前14个10秒CSV回读复测通过（11个持续异常NG、正常OK、丢失UNKNOWN、短尖峰未确认）。未做Windows实机验证。

以下为前序阶段记录，v3布局与实验不代表当前默认值：
- 新分工：1/2正常为空的扩展保护带，3/4逐行外包络，5/6逐列上包络，7固定基线侵入。1–4排除底部15%基线带；内半宽从140调整为196，独立R7仍位于y=389。熵/镜像对称保留辅助显示。
- 252组候选仅用训练集选择；共60条/568 s/14200帧。留出正常5532评价帧0 NG/UNKNOWN/WARMUP；22段持续异常20段NG，两个较弱侧边异常未持续确认。信号丢失UNKNOWN、4 ms尖峰不报。强不对称由4/6确认NG。
- 新默认值：扩展96像素、侧边1.5 px、顶部4 px、R7 12像素、确认.20 s、恢复.32 s；含4×16格正常包络。设置保存时成套采用.04 s窗口、固定量程和布局。
- 保持原主界面和控制流程，仅原分区卡片显示对应指标/原因，参数集中在设置。原“使用最近正常样本”按钮学习包络；来源/几何/提取参数变更使参考失效。v3配置读入兼容v1/v2，旧配置不静默替换算法。
- 上一版统一熵/对称性实验（已由v3替代）：240组候选，40条/408 s；相关历史报告保留但不再是当前默认值。
- 设置 → 检测参数新增“使用模拟测试默认值”，以配套量程/.04 s 窗口/七区域/阈值整体应用，保存走原管理员接口。保留已有配置；读取/取消不覆盖用户值，不新增界面模式。具体数值及限制见报告。
- `backend/tools/calibration/` 可重现数据、v3 的 252 组搜索和留出验证；可导出 30 s / 600 万点混合异常 CSV、事件时间表、逐帧结果和原配置格式 ZIP。生成的大文件留在忽略目录，不提交 Git。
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
- `services/waveform_roles.py`：扩展、侧边/顶部包络特征、正常参考与职责判定。
- `backend/tools/calibration/calibrate_roles.py`、`plot_region_layout.py`：分工标定和定框示意图；`export_mixed.py --roles`生成配套30秒异常数据。
- `backend/tests/test_waveform_roles.py`、`docs/region-role-detection.md`：分区独立回归、框坐标和灵敏度边界。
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
- 默认算法迁移：153项Python测试通过、111项Node测试通过（3跳过）、TypeScript检查通过。覆盖旧v1–v4配置自动迁移/重启不重复写盘、新版参考和自定义阈值保留、无模拟预设调用的视频及原始数据正常学习→NG→恢复。界面源码未改，本轮未重复构建/Windows实机测试。
- v3发布：143项Python测试、109项Node测试（另3项跳过）、TypeScript检查、Electron/Vue源码构建通过；原30 s正常数据8帧启动WARMUP+742帧OK。配套混合CSV回读6百万行并逐帧检验，右侧凹陷由R4识别且R7无误入。新轮廓参考随原配置导出/保存并正确失效。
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
0. 更新当前分支并重启，新版算法自动启用。已有新版参考继续使用；旧配置没有轮廓参考时，在确认正常的数据上用原“使用最近正常样本”建立一次并保存。“使用模拟测试默认值”仅为可选整套模拟预设，不是算法开关；它会重置框、显示量程和参考。该预设不用于旧内置演示形态或任意摄像头视频。现场重点核对扩展保护带间隙、弱侧边形变、极局部变化及短尖峰盲区；不再把1/2简单当作左右对称检测。
1. 用户在 Windows 切换此分支，`pnpm install`、`pnpm dev`；按设置来源 → 区域标定 → 正常参考 → 检测进行体验。
2. 获取实测正常/异常数据及通道物理含义、单位、采样率、极性、连续性和延迟信息后，核对量程和阈值。
3. 如需安装包，在 Windows 执行 `pnpm build` 和打包版 smoke；如需 1 MSa/s 长记录，再扩展分块处理。
