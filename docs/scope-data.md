# SCAN / BEAM 数值绘图

系统设置提供实时采集、模拟信号、导入数据。仍从主界面打开波形、标定、开始检测和导出结果。旧本地视频、USB 摄像头或 RTSP 配置启动时回到未选择数据的状态。旧配置不会自动接入模拟信号。

## 数据契约

保留已有账号权限和 /api/video 下的会话路径。/api/waveform/open 的 frame、/api/video/next、/api/video/seek、/api/video/snapshot、/api/recordings/view 和 /api/incidents/view 返回 display。原客户端必须和后端一起更新。只有历史异常的原图与标注图保留静态 PNG。

- xy-f32le-link-v1 的 bounds 顺序是 SCAN 最小、最大和 BEAM 最小、最大。batches 含 start、stop、paths。每条 path 用 Base64 封装，解码为 9N 字节，前 8N 按小端 float32 交错存放 N 对电压，末尾 N 个字节标明是否连接前一点。首点、消隐后、不同触发间必须断开。没有触发索引且连续性未知时仅画点。
- 首次打开和跳转置 reset，之后按 begin 清除过期批次并累加新数据。离线用采样位置，实时用主机单调时钟秒。实时待显示队列最多缓存 64 块，慢客户端可丢显示增量。算法和写盘独立于显示抽点。
- time-f32le-v1 的 values 为 Base64 封装的逐行小端 float32，同一行按 labels 顺序排列。cuts 指示新触发或断点，dots 表示禁止连线。分轨、叠加按画布每列保留最小值和最大值，事件复核另带 cursor 和 geometry。
- 监控目标刷新 30 Hz。分析按采样位置推进，原始判定仍按秒确认。七区域坐标保留 640 × 480，画布按至少两倍 CSS 尺寸和设备像素比绘制。显示窗口沿用统计窗口长度，避免标定和主画面覆盖不同时间段。局部线性拟合、亚像素亮度累积和余辉仅影响显示。换片保留基线，断流清空轨迹。

## 样例与验证

在 backend 目录执行以下命令，输入为 wave_demo_stability 的 samples 目录。

```sh
python tools/make_zwraw_samples.py /path/to/wave_demo_stability/samples /path/to/output
```

每组 10 秒，10 kSa/s。选择 metadata.json 或同目录 part_0001.zwraw。CH1 为 SCAN，CH2 为 BEAM，CH3 为 TTLB，低于 0.2 V 有效。合成门控和触发索引用于测试读取和断笔。不能从触发间隔推断硬件无死区，独立触发总状态保留 UNKNOWN，原始波形观测结果可在诊断明细查看。用 continuous.csv 在原始波形参与判定模式下核对总状态。样例及软件测量不能替代现场设备验收。
