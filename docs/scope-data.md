# SCAN / BEAM 数值绘图

系统设置提供实时采集、模拟信号、导入数据。仍从主界面打开波形、标定、开始检测和导出结果。旧本地视频、USB 摄像头或 RTSP 配置启动时回到未选择数据的状态。旧配置不会自动接入模拟信号。

## 数据契约

保留已有账号权限和 /api/video 下的会话路径。/api/waveform/open 的 frame、/api/video/next、/api/video/seek、/api/video/snapshot、/api/recordings/view 和 /api/incidents/view 返回 display。原客户端必须和后端一起更新。只有历史异常的原图与标注图保留静态 PNG。

- xy-f32le-link-v1 的 bounds 顺序是 SCAN 最小、最大和 BEAM 最小、最大。batches 含 start、stop、paths。每条 path 用 Base64 封装，解码为 9N 字节，前 8N 按小端 float32 交错存放 N 对电压，末尾 N 个字节标明是否连接前一点。标记 1 表示连接前一个可见点，包括上一批的末点。TTLB 过滤隐藏点后按采样顺序平滑连线。触发边界、文件分段和缺少触发索引均不打断显示。跳转、断流、明确丢块及录制中的 break_offsets 重新起笔。
- 首次打开和跳转置 reset，之后按 begin 清除过期批次并累加新数据。离线用采样位置，实时用主机单调时钟秒。实时待显示队列最多缓存 64 块，慢客户端可丢显示增量。算法和写盘独立于显示抽点。
- time-f32le-v1 的 values 为 Base64 封装的逐行小端 float32，同一行按 labels 顺序排列。cuts 只指示实际采集断点。分轨、叠加的密集数据按时间顺序保留每列首尾和极值，事件复核另带 cursor 和 geometry。
- 监控目标刷新 30 Hz。分析按采样位置推进，原始判定仍按秒确认。七区域坐标保留 640 × 480，画布按至少两倍 CSS 尺寸和设备像素比绘制。显示窗口沿用统计窗口长度，避免标定和主画面覆盖不同时间段。每个可见显示点保持原位。对 X 和 Y 分别按样本顺序做保形三次 Hermite 插值，相邻增量同号时取调和平均作为切线，转向处该轴切线为零。插值不超出相邻端点的各轴范围。跨批次读取相邻点，新增和过期时只重绘受影响的边界线段。插值、亚像素亮度累积和余辉仅影响显示，检测、记录与导出仍使用采样值。换片保留基线，断流清空轨迹。

## 样例与验证

在 backend 目录执行以下命令，输入为 wave_demo_stability 的 samples 目录。

```sh
python tools/make_zwraw_samples.py /path/to/wave_demo_stability/samples /path/to/output
```

每组 10 秒，10 kSa/s。选择 metadata.json 或同目录 part_0001.zwraw。CH1 为 SCAN，CH2 为 BEAM，CH3 为 TTLB，低于 0.2 V 有效。合成门控和触发索引用于测试跨触发连线。不能从触发间隔推断硬件无死区，独立触发总状态保留 UNKNOWN，原始波形观测结果可在诊断明细查看。用 continuous.csv 在原始波形参与判定模式下核对总状态。样例及软件测量不能替代现场设备验收。
