# Current Development Status

## Branch
`feature/raw-scan-beam-demo`，基于 `waveform-monitor` 的 `474cbd1127d26ca751043e6faf10e2c0b68bf1c0`。

## Active task
2026-12-03：暂无实测数据，先构造原始同步 SCAN/BEAM 数值数据，在现有软件显示时域与 XY 图并进行离线分析。

## Completed
- 13 个带固定种子的模拟场景，默认 6 s / 20 kSa/s；正常参考为独立种子、8 s。
- 原始数据页为默认入口；时域和 XY 白底图、时间窗、回放、原始及结果 CSV 导出。
- 同步 CSV 导入和显式正常参考；无参考只看图，拒绝丢点、重复时间、非有限数值。
- 全量数值检测与绘图抽稀分离；持续异常确认、恢复、缺失特征及不完整窗处理。
- 原有视频七区入口保留；两个模式切换时暂停离开页面的回放。

## Files changed
- `backend/src/sample_backend/services/raw_signal_*`：生成、检测、临时数据会话。
- `backend/src/sample_backend/api/raw_signal.py`、`main.py`：装配原始数据 API。
- `src/renderer/src/components/RawSignalPanel.vue`、`RawSignalPlot.vue`、`services/raw-signal.ts`、`WaveformMonitor.vue`：显示与交互。
- `src/main/backend-manager.ts`：只给 CSV 路由增加有界请求容量。
- `backend/tools/generate_raw_samples.py`：13 场景 CSV、正常参考及清单生成器。
- `backend/tests/test_raw_signal.py`、`tests/raw-signal-bridge.test.mjs`：回归与请求边界测试。
- `docs/raw-scan-beam.md`、`docs/communication.md`、README：使用与接口说明。

## Verification
- `pnpm test:backend`：114 passed。
- `pnpm test:scripts`：105 passed、3 skipped（添加本次说明文档前的全量运行）；新增说明文档随后单独通过 Markdown 链接检查。
- `pnpm typecheck`：通过。
- `pnpm exec electron-vite build`：Main、Preload、Renderer 源码构建通过。
- Playwright + 实际 Python API + 构建后的 Vue 页面：正常图、异常切换、20 ms 时间窗、回放及切页暂停、CSV 无参考隔离、显式参考、下载和无效输入清屏全部通过，无 JS 运行错误。测试仅将 Electron bridge 替换为适配器；实际桥的请求限额及认证头另有 Node 测试。
- 生成并校验了 13 份待测 CSV + 1 份正常参考及结果清单。默认场景输出与说明一致。

## Constraints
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
