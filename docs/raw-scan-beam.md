# 原始 SCAN / BEAM 数值实验台

本次以 `waveform-monitor` 的 `474cbd1` 为基础，增加原始数值模式。
启动后默认显示“原始数据”，原有视频检测可从标题栏切换。

## 使用

1. `pnpm install`，然后 `pnpm dev`。
2. 原始数据页选择场景、种子、时长、采样率，点击“生成并检测”。默认 6 s、20 kSa/s、120000 对同步点。
3. 上方显示同步时域波形和 SCAN 横轴 / BEAM 纵轴的 XY 点图。拖动时间轴或点击逐秒结果切换位置，可选择 20 ms、100 ms、500 ms、1 s 显示窗并离线回放。
4. “导出原始 CSV”保留全量数值；“导出检测结果”输出逐秒特征和状态。
5. “导入原始 CSV”可选择待测数据和独立正常参考。正常参考必须由使用者确认，至少有 4 个完整有效的 1 s 窗。未提供正常参考时只显示图像，不沿用模拟参考。导入失败时界面清除旧结果，防止误读。

正常参考、数据与检测结果为临时实验状态，不修改管理员批准的视频配置，也不连接设备。后端重启后需要重新生成或导入。切换到原始数据页会暂停视频；切换到视频页会暂停数值回放。

## 数据格式与单位

CSV 首行严格为 `time_s,scan,beam`，可含 UTF-8 BOM；每行是一对同时采样的通道值。
时间单位是秒，要求递增、等间隔、无缺口、无 NaN/Inf。不会静默补点、排序整份时序或改变通道极性。
单份支持 100–240000 行、1–120 s、最多 12 MB（界面以文件字节检查，服务以字符检查）；暂不适合直接导入长时间 1 MSa/s 记录。

模拟信号为任意单位 `a.u.`，不代表 V、mA 或设备真实量程。导入时保留数值，图上标为 `CSV unit`；待测与正常参考的通道接线、单位、量程必须一致。
当前假设 SCAN 是三角形扫描信号，BEAM 是束流反馈，不是 X/Y 两路偏转电压。尚未实现 BLK 门控、锯齿回扫、延迟补偿、硬件采集和设备控制。

## 13 个场景

| 场景 | 设置 |
| --- | --- |
| normal | 动态宽度、轻微幅度和频率差异、小噪声 |
| noise | 提高测量噪声 |
| small_shift | 小幅位置扰动 |
| center_shift | 全部轮廓横移 |
| inner_shift | 仅窄轮廓横移 |
| baseline_down | BEAM 基线下降 |
| beam_drop | BEAM 有效幅值下降 28% |
| ripple | 平台出现纹波 |
| scan_gain | SCAN 幅值增加 15% |
| frequency | SCAN 频率增加 15% |
| delay | BEAM 延迟增加 0.4 ms |
| signal_loss | BEAM 只剩基线与微小噪声 |
| intermittent | 2–4 s 基线下降，前后恢复正常 |

几何生成器采用变化弦长与平滑边缘响应构造束流轮廓。该模型仅用于测试数据链路与特征响应，不是对设备电路、真实束流分布或屏幕轨迹形成机理的证明。
模拟正常参考固定为种子 20261203、8 s；默认待测种子 42。

## 算法与图形

- 从 SCAN 的滞回转折划分单调扫描段，每段至少 25 点；每 1 s 至少 20 个有效扫描段。
- 用固定正常参考量程归一化，分别计算 SCAN 幅值/频率、BEAM 幅值/基线、外部及内部轮廓位置/对称性、平台起伏及正反扫位置差。不逐条归一化消除幅值或基线异常。
- 参考中心为正常窗中位数，容差为 `max(6 × 1.4826 × MAD, 工程下限)`。下限在源码 `FEATURES` 中；目前是开发参数，不是已标定工艺阈值。
- 一个完整窗超限为 `SUSPECT`；两个连续完整窗超限为 `ALARM`；完整、特征齐全且无超限为 `REFERENCE_LIKE`。恢复窗立即回到接近参考。窗不完整或特征不足且无明确超限时为 `UNASSESSABLE`。仅有全量无效数据不会输出正常。
- 前景熵和绿色像素算法只用于原有视频模式；原始数值检测不先渲染图片再识别像素。
- 时域绘图每桶保留两通道极值，XY 最多保留 12000 对同步点且只画点，避免错误连线。检测始终用全量数据。回放是离线浏览，不是采集实时性测试。
- 当前仅按原始数值生成 XY 图，尚未在数值页添加可拖动的七区域；原有七区域仍属于视频页。

## 批量生成文件

在仓库根目录执行（Python 环境需已有项目依赖）：

```powershell
uv run --project backend python backend/tools/generate_raw_samples.py --out samples/raw-scan-beam
```

输出 13 份待测 CSV、独立正常参考 CSV、逐窗 JSON、summary.csv 和 manifest.json。
目录已存在时拒绝覆盖，请选择新目录。数据可重现，不提交大体积 CSV 到 Git。

## HTTP

沿用 Renderer → Preload → Main → Python；发行版会话令牌继续有效。

| 路径 | 请求 / 返回 |
| --- | --- |
| GET /api/raw-signal/scenarios | 场景列表 |
| POST /api/raw-signal/demo | `{case, seed, duration, sample_rate}` → 数据元信息、临时 session_id、参考、逐窗结果、初始图形窗 |
| POST /api/raw-signal/csv | `{csv, reference_csv?}` → 同上；无参考时 windows 为空 |
| POST /api/raw-signal/view | `{session_id, start_s, window_s}` → 有界图形点集、固定坐标范围 |
| POST /api/raw-signal/export | `{session_id}` → `{csv}`，完整数值 |

后端仅保留一份当前数据；重新载入会使旧 session_id 失效，返回 409。输入错误返回 422。
CSV 通过用户选择的浏览器 File 内容传输，不接受服务端文件路径。
仅 `/api/raw-signal/csv` 的 Main JSON 字符上限扩到 26000000，以容纳待测及参考两个 12 MB CSV；其余原有请求限制保留。没有新增 Preload 方法、权限或依赖。

## 验证与限制

```powershell
pnpm test:backend
pnpm test:scripts
pnpm typecheck
pnpm exec electron-vite build
```

仿真测试是开发回归，不是独立现场准确率评估。Windows 安装包和实机采集需在 Windows 设备验证；Linux 源码构建不能代替这些验收。
