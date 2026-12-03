# Current Development Status

## Branch
`feature/raw-scan-beam-demo`，基于 `waveform-monitor` 的 `474cbd1127d26ca751043e6faf10e2c0b68bf1c0`。

## Active task
2026-12-03：暂无实测数据，先构造原始同步 SCAN/BEAM 数值数据，在现有软件显示时域与 XY 图并进行离线分析。最新要求：界面尽量与原版一致，设置集中放进设置窗口。

## Completed
- 13 个带固定种子的模拟场景，默认 6 s / 20 kSa/s；正常参考为独立种子、8 s。
- 原始数据页为默认入口；沿用左侧检测画面、右侧结果/指标/记录、底部操作栏。默认 XY 白底图，时域图在设置中切换。
- 右上角齿轮打开同风格系统设置，数据源页集中模拟参数及 CSV 选择，显示页集中图形类型和显示窗；取消/Esc 撤销修改，打开设置暂停回放。
- 同步 CSV 导入和显式正常参考；无参考只看图，拒绝丢点、重复时间、非有限数值。
- 用户提供采集端 `DebuNeko233/wave_collector`。已适配其 `zhuru-wave-v1` 导出、CH1–CH4 映射、V/mV 换算和高采样率短片段；连续性未验证时仅显示，不使用正常参考。用户暂定 CH1 → SCAN、CH2 → BEAM；目前没有设备接入，只用模拟数据测试，设置中仍可修改。
- 全量数值检测与绘图抽稀分离；持续异常确认、恢复、缺失特征及不完整窗处理。
- 原有视频七区入口保留；两个模式切换时暂停离开页面的回放。

## Files changed
- `backend/src/sample_backend/services/raw_signal_*`：生成、检测、临时数据会话；`collector_csv.py` 与 `backend/tests/test_collector_csv.py`：采集端兼容。
- `backend/src/sample_backend/api/raw_signal.py`、`main.py`：装配原始数据 API。
- `src/renderer/src/components/RawSignalPanel.vue`、`RawSignalPlot.vue`、`services/raw-signal.ts`、`WaveformMonitor.vue`：显示与交互。
- `src/main/backend-manager.ts`：只给 CSV 路由增加有界请求容量。
- `backend/tools/generate_raw_samples.py`：13 场景 CSV、正常参考及清单生成器。
- `backend/tests/test_raw_signal.py`、`tests/raw-signal-bridge.test.mjs`：回归与请求边界测试。
- `docs/raw-scan-beam.md`、`docs/communication.md`、README：使用与接口说明。

## Verification
- `pnpm test:backend`：126 passed（含采集 CSV 格式、映射、单位、短片段及连续性限制回归）。
- `pnpm test:scripts`：107 passed、3 skipped（设置布局更新后）。
- `pnpm typecheck`：通过。
- `pnpm exec electron-vite build`：Main、Preload、Renderer 源码构建通过。
- Playwright + 实际 Python API + 构建后的 Vue 页面：原版布局、主界面无参数表单、设置中生成/导入、图形及时间窗切换、取消回滚、Esc、回放暂停、时间定位、CSV 参考隔离、下载及无效输入通过；1440 和 1024 像素宽度检查通过，无 JS 运行错误。测试仅将 Electron bridge 替换为适配器；实际桥另有 Node 测试。
- 生成并校验了 13 份待测 CSV + 1 份正常参考及结果清单。默认场景输出与说明一致。
- 使用采集仓库实际 C++20 mock 录制器生成 zwraw，再经其分割器导出 200000 行、4 通道、1 MSa/s、mV CSV（约 10.8 MB）；检测端解析通过。该真实导出文件还经过完整界面导入、通道映射、V 换算和连续性提示联调，非设备实采。

## Constraints
- 采集端当前按重复触发窗口工作，CSV 不含可验证的硬件连续性证据；不可把递增索引当作无间断采集。未修改采集仓库，未实现直接读取 zwraw 或合并采集分段。
- 当前没有设备原始数据。SCAN 假定为三角扫描、BEAM 假定为束流反馈，模拟单位为 a.u.，不能当作实际硬件电压或电流。
- 仅离线数值实验，无硬件采集、BLK、延迟校正或控制。当前不是长记录流式处理；每份数据最多 240000 点 / 12 MB。
- 数值页尚无可拖动七区；七区仍在视频模式。
- 容差用于开发仿真。没有现场准确率、误报率或长期运行结论。
- 临时数据和参考不持久化、不替换视频设备配置。后端重启需重新载入。
- Linux 上未运行 Windows `pnpm build` 或 Windows 安装包 smoke，不宣称完成 Windows 实机验收。

## Investigated / failed approaches
- 环境自带 Chromium 启动脚本没有可执行文件，Playwright 官方下载返回 403；改用临时安装的 Chromium 测试包完成本地浏览器联调，不增加项目依赖。
- 不同 shell 工具调用的 localhost 服务不可互通；UI 联调在同一 Node 进程内启动 Python 与静态服务。不要重复跨调用启动服务再连接。

## Next
1. 用户在 Windows 切换该分支，`pnpm install`、`pnpm dev`，验证界面和导出；需要安装包时执行 Windows `pnpm build`。
2. 获取实际同步 CSV 后确认通道物理含义、单位、采样率、极性、已知通道延迟及正常工况范围。
3. 用独立实测正常/异常记录评估参数；如需 1 MSa/s 长记录，再扩展文件流式导入和分块检测。
