# 通信契约：IPC / HTTP / WebSocket / 进程生命周期

SCAN/BEAM 通过原有源设置、标定、播放和检测接口接入；扩展字段、CSV/原生ZWRAW大小限制、ZWRAW查看时间范围、连续性处理及开发兼容接口见 [数据来源接口](raw-scan-beam.md#http)。会话认证和受限 HTTP 桥保持不变。

**这是当前实现的接口契约，不是计划中的未来架构。**
修改接口时同步更新前端类型、代码、测试与本文件。

## 波形监控入口与岗位

以下为现行监控契约。后文保留旧样例的直接接口说明。桌面入口按 src/main/monitor-api.ts 精确匹配方法和路径，未放行的旧示例、工位和水流接口不能经渲染进程调用。文件对话框和打开日志由主进程校验发送方并调用 POST /api/users/developer/check 验证开发者。该检查不对渲染进程直接开放。参数校验错误返回 HTTP 422，详情仅含错误类型。

正式版保留进程间的 x-session-token。登录后，Preload 在内存中保存本次账号凭据，Main 逐次设置 x-account-token。直接 HTTP 客户端也可使用同站 HttpOnly Cookie zv_account。受保护的监控接口需要登录，未登录返回 403 LOGIN_REQUIRED。部分接口还要求请求体携带同一凭据，沿用字段 admin_token，由后端根据账号确定权限。

开发启动使用独立 IPC backend:dev-login。未打包的 Main 从项目虚拟环境读取临时随机密钥，向 --dev 后端请求 admin 会话。通用请求白名单不开放此路径，打包版 Main 不读取密钥，托管后端不注册开发登录。

| 接口 | 请求与行为 |
|---|---|
| GET /api/users/status | 返回 admin_configured，已登录开发者还可获取 settings |
| POST /api/users/setup | 首次提交 password 创建固定开发者 admin 并登录 |
| POST /api/users/login | username、password，成功返回 username、role、admin_token。重新登录撤销旧会话 |
| POST /api/users/logout | 提交 admin_token 并撤销会话，保留主界面布局，清空监控显示并禁用检测操作 |
| POST /api/users/accounts | 开发者提交 admin_token，返回 id、username、role、protected |
| POST /api/users/accounts/create | 开发者提交 admin_token、username、password、role。角色为 operator、supervisor、developer 之一 |
| POST /api/users/accounts/delete | 开发者提交 admin_token、username、id。禁止删除 admin 或自己，拒绝过期账号 ID |
| POST /api/users/password | 开发者提交 admin_token 和 password 修改本人密码 |
| POST /api/users/operations | 主管或开发者提交 admin_token、可选 before 和 limit（1 至 100），返回 rows 和 more。记录含 id、at（UTC）、role、username、account_id、action、status |
| POST /api/incidents/list | 主管或开发者提交 admin_token、可选 before 和 limit（1 至 50），按事件 ID 倒序分页 |
| POST /api/incidents/detail | 同上权限，提交 admin_token、id，返回事件详情和邻近操作 |
| POST /api/incidents/view | 同上权限，提交 admin_token、id，可选 start、count、cursor 和 mode（split 或 xy），仅限该事件的波形 |
| GET /api/waveform/algorithms | 返回 key、title、requires、default、decision_allowed。配置使用 v4 settings.algorithm_modes，按稳定 ID 选择 decide、observe 或 off。缺省使用目录默认值，未标定第七区的旧配置默认停用基线 |
| POST /api/waveform/open | 开启检测用 detecting=true、start_time_s=0。主管只读。只预览或指定非零起点需开发者 admin_token |
| POST /api/video/next、/api/video/seek、/api/video/detection/start、/api/video/detection/stop | 波形 session_id 以 wave- 开头，独立于旧视频。登录后各角色均可读帧，跳转和关闭会话需开发者，主管不能启停。更换来源或配置后重新打开 |

检测结果 algorithms 以 ID 索引 mode、hits、invalid、scores、triggered 和 reason。triggered_algorithms 只含主判据的当帧命中，最终状态仍由质量检查与连续确认决定。可用原因包括 INPUT_UNAVAILABLE、ALGORITHM_ERROR 和 NO_DECISION_RULE。signal.trace_state 增加 disabled、error，这两种情况下其余 trace 字段可以缺省。原 CSV 列顺序保留。[使用及测试](phase-one-validation.md)

## 一张总览图

~~~text
Vue 组件
  ├─ services/backend-api.ts
  │     ↓ window.desktop.backend.request(...)
  │   preload/index.ts
  │     ↓ ipcRenderer.invoke('backend:request', ...)
  │   Electron Main: ipcMain + BackendManager.request()
  │     ↓ HTTP（仅 localhost；发行模式由 Main 添加会话令牌）
  │   FastAPI: api/routes.py → services/demo_jobs.py
  │
  ├─ composables/useBackendEvents.ts
  │     ↑ window.desktop.backend.onEvent(...)
  │   preload/index.ts ← webContents.send('backend:event', ...)
  │   Electron Main: EventStream（单连接，ws 库）
  │     ↑ WebSocket /ws/events
  │   FastAPI: api/websocket.py → services/event_hub.py
  │
  └─ services/desktop.ts
        ↓ window.desktop.system.selectFile()
      preload/index.ts → IPC system:select-file
        ↓
      Electron Main → Windows 系统文件对话框
~~~

结论：**前端 Vue 不需要知道 Python 的端口、PID、密钥或解释器路径**。
不要在组件里硬编码 `http://127.0.0.1:8765`：那只在开发模式成立。

## HTTP：现有请求

| 方法与路径 | 请求 | 返回 | 实现 |
| --- | --- | --- | --- |
| `GET /api/health` | 无 | `{status, version}` | `api/routes.py` |
| `POST /api/echo` | `{message: string}` | `{message, from}` | `api/routes.py` |
| `POST /api/tasks/demo` | 无 | `{task_id, status}` | `api/routes.py` |
| `GET /api/tasks/{job_id}` | 无 | `{task_id, status, progress}` | `api/routes.py` |
| `POST /api/tasks/{job_id}/cancel` | 无 | `{task_id, status, progress}` | `api/routes.py` |

未知任务返回 HTTP 404 / `TASK_NOT_FOUND`；输入为空的 echo 返回 422。

前端使用 `window.desktop.backend.request<T>('GET' | 'POST', path, body?)`，
封装示例位于 `src/renderer/src/services/backend-api.ts`。
**当前转发器仅允许 GET / POST 和不带查询参数的 `/api/...` 路径。**
若业务需要 PATCH、DELETE、上传文件或 URL 查询参数，先明确扩展
`src/main/backend-manager.ts` 的请求校验与处理，并补充测试。
不要偷偷绕过主进程直连 Python。

## WebSocket：单向事件与任务进度

连接地址是 `/ws/events`，Electron Main 的 `src/main/event-stream.ts`
持有一个连接；Vue 通过 Preload 事件订阅，不自己建立额外连接。

消息结构：

~~~json
{
  "event": "task.progress",
  "sequence": 7,
  "data": {"task_id": "example-job-id", "progress": 40}
}
~~~

当前事件包括：

| 事件 | 用途 |
| --- | --- |
| `system.connected` | 接入后收到的第一条事件 |
| `system.heartbeat` | 后端周期性心跳 |
| `task.progress` | 任务进度 |
| `task.completed` | 任务完成 |
| `task.cancelled` | 任务取消 |

`sequence` 是**Python 进程内**的递增序号，重启后重置。
这个示例的事件保存在内存中，没有数据库重放、严格送达保证或跨重启恢复。
断线后 Electron Main 自动重连；Vue 应再发 HTTP 请求获取**当前权威状态**，
参照 `TaskDemo.vue` 的 `refresh()`。

新增事件时，使用 `request.app.state.events.publish(name, payload)`
或通过 Service 注入的 `publish` 回调发送，而不是直接修改 Vue DOM。

## IPC：受限系统操作

`src/shared/bridge.ts` 是 TypeScript 契约；
`src/preload/index.ts` 执行有限的 IPC 转发；
`src/main/index.ts` 里的 `registerIpc()` 验证消息确实来自应用主窗口。

目前公开的方法：

| Vue API | 作用 |
| --- | --- |
| `backend.request()` | 请求 Python HTTP 接口 |
| `backend.onEvent()` | 订阅 Python 推送，返回取消订阅函数 |
| `backend.onStatus()` | 订阅 Python 状态 |
| `backend.status()` | 获取 Python 当前状态 |
| `backend.diagnostics()` | 获取后端诊断信息 |
| `backend.retry()` | 重新连接/重启受托管后端 |
| `system.selectFile()` | 打开文件选择对话框 |
| `logging.write(level, source, message)` | Renderer 经认证 IPC 写入 Electron 文件日志 |
| `system.openLogs('electron' / 'python')` | 分别打开前端或后端日志目录 |
| `system.closeWindow()` | 关闭应用窗口 |

不要将整个 `ipcRenderer`、文件系统对象、Node.js 或 Python 控制密钥暴露给 Vue。

## 开发模式 vs 发行模式

| 项目 | 开发 | Windows 绿色发布 |
| --- | --- | --- |
| Python 谁启动 | 单独的终端（`pnpm dev:backend`） | Electron Main `BackendManager` |
| Python 端口 | `127.0.0.1:8765` | Python 监听 localhost 的动态端口 |
| 后端就绪 | Main 检查健康接口 | Python 写临时 ready JSON，Main 验证 PID/session/port 后健康检查 |
| 会话认证 | 模板开发后端不设置会话令牌 | Main 生成随机 `APP_SESSION_TOKEN`，在 HTTP/WS 请求中使用 |
| 关闭 Electron | 不关闭独立 Python | 优雅关闭自己启动的 Python，超时强制结束 |
| Python 意外残留 | 开发者自行管理 | Python 监测父进程句柄并在父进程退出时尝试停止 |

发行版另有仅限 localhost、要求 `APP_CONTROL_TOKEN` 的
`POST /internal/shutdown`，由 Electron Main 请求；它**不是**供 Vue 使用的业务接口。

进程启动路径：`src/main/index.ts` → `backend-manager.ts` → Python `__main__.py`
→ `main.py`（FastAPI 生命周期创建事件中心与 DemoJobs）。
资源组装由 `scripts/build.mjs`、`electron-builder.yml` 完成。

生产主进程在 `APP_DATA_DIR` 指向的数据目录保存 Python 日志和其他数据。
相关日志接口、级别与敏感信息处理见 [日志指南](logging.md)，路径和排错见 [常见问题](troubleshooting.md)。

## 不属于当前模板的保证

- 没有可靠事件队列或跨重启任务存储。
- 没有自动更新、完整业务认证、数据库迁移或 GPU 安装。
- 没有对任意硬件设备的安全停机保证；安全动作需要业务/硬件实现。
- 没有自动为任意 Python 原生依赖收集额外 DLL 的机制。
- 打包版的主进程生命周期回归测试不等于所有 Windows 机型的离线兼容性认证。

## 设备标定 ZIP 备份（新增）

管理员在标定页面选择「导出设备配置 ZIP」或「导入设备配置 ZIP」：
- Renderer → Preload → Main：白名单 IPC `system:save-profile-archive` / `system:choose-profile-archive` 调用 Electron 原生保存/打开文件窗口，只返回用户选择的路径，不暴露任意文件读写接口。
- Renderer → Main → Python：`POST /api/stations/archive/export` 与 `POST /api/stations/archive/import`，请求包含 `file_path` 和 `admin_token`。Python 使用现有的 `x-session-token` 会话保护和 `LocalUserAccess` 管理员校验；普通操作员返回 403。
- ZIP 包采用固定清单：`manifest.json`（格式和版本）、`stations/profile.json`（三个工位标定及 P3 喷头分组）、`stations/references/<id>.png`（所有无损参考图）、`detector/settings.json`（已批准的算法参数）。不包含管理员密码哈希、令牌、日志、视频源。
- 导入先检查 ZIP 文件数量和大小、路径是否严格匹配参考 ID、标定格式、PNG 可解码性及图像尺寸，并在同目录写入暂存文件。校验通过后才替换配置目录及算法设置；后者失败时回滚原目录。导入成功会关闭旧的视频检测会话，界面重新选择标定后再启动。
- 发行版标定位置为 `app.getPath('userData')/data/stations`，开发 Python 默认 `~/.python-electron-vue-sample/stations`；也可通过 `APP_DATA_DIR` 指定根目录。

## 波形自动标定

复用管理员接口和原检测结果，不增加 IPC 权限。

- POST `/api/video/snapshot` 新增 `auto_calibration`。成功时包含标准七区 `layout` 和以原图像素计的 `height_anchor: [top_y, baseline_y]`，不可用时为 null。读取快照不会写配置。
- POST `/api/waveform/profile/save` 在 `profile.settings.height_anchor` 保存锚点，例为 `[91,389]`。缺省或 null 表示固定框。自动标定需要合法区域7和图像内至少相隔24像素的两个锚点。
- 检测结果中的 `tracked_bounds` 为当前顶部、基线行，`active_rows` 为实际绘制的顶部、分界和底部行。不可用时为 null。定位失败返回 `HEIGHT_UNAVAILABLE`，不输出可学习的轮廓特征。基线越界或采集连续性未验证时保留原有优先级。
- 数据来源设置的 `ttlb_channel` 为空字符串时关闭门控。原生 ZWRAW 可选 X1、Y1、X2、Y2，映射物理 CH1–CH4，必须存在且与 SCAN、BEAM 不同，低于 0.2 V 有效。更换门控通道会使旧参考失效。

## Wave Collector 录制元数据

管理员在数据来源中选择本机录制文件。沿用 `getPathForFile` 和受限 HTTP 桥，只传路径与所选分段名。

- POST `/api/video/source/recording-info` 接收 `{admin_token, path, part?, manual_channels?}`。选择 `metadata.json` 后默认预览首段，可指定 `part`，例如 `part_0002.zwraw`。直接选择原生文件时只预览该文件。返回 `parts`、`part`、`channels`、`rate_hz`、`duration_s`、`mapping` 和 `ranges`。无可靠自动映射时 `mapping` 为 null，冲突返回 422。单段预览只读 JSON 和文件头。整次录制还会核对所有分段与可选的采集索引。
- POST `/api/video/source/save` 保留 `source.kind="csv"` 和 `csv_path`，增加 `recording_part` 和 `manual_channels`。保存时重新解析映射。显式设置的坐标范围优先，未提供的轴采用元数据建议范围。手动匹配时使用 `source` 中的通道，直接选择原生文件可以跳过同目录配置。选择清单时始终验证分段和头部。
- JSON 单文件最多 2 MiB。清单分段只接受同目录中由 `part_`、数字和 `.zwraw` 构成的文件名，拒绝重复项、路径跳转和链接。验证采样率、通道掩码、首采样索引和帧数。三路映射成功不代表跨触发窗口的连续性已验证。

## 原始采样统计

预览整次录制时将 `part` 设为 `"*"`，保存时将 `recording_part` 设为 `"*"`。只适用于 metadata.json。预览返回的 `duration_s` 是整次录制的样本数除以采样率。旧请求缺省仍选择首段。录制清单中的物理通道、采样率、起始序号、长度必须匹配，分段之间的会话开始时间须相同。完整索引的结构为 8 字节 ZWIDX01 加尾零的文件标志，随后为小端 uint64 三元组，依次记录全局起点、长度、主机完成时间（Unix 毫秒）。没有索引的采集数据不估算周期。

检测开启后，原始来源的 open、next、seek 以及批内 samples 的结果增加可选 `signal`。原有视频结果不含该字段。导出 CSV 末尾追加同名列，空值表示缺少依据。

| 字段 | 定义 |
| --- | --- |
| start_index, samples | 当前新增采样的全局起点和行数。按半开区间切分，顺序回放不重计 |
| valid, outside, mean_scan, mean_beam | 门控通过行数、其中超出形态视野的行数、门控通过的两路均值 |
| triggers, host_first_ms, host_last_ms | 本步相交的触发窗数量与首末窗的主机完成时刻。一个触发窗可跨步，数量不可跨步直接求和 |
| rail_samples | HT6004BX 有量程信息时，按标称换算触及 ADC 端点的行数 |
| periods, period_s | 同一触发窗和分析步内 SCAN 带滞回上穿零点的间距个数及中位数（秒）。模拟与普通 CSV 使用连续时间轴。没有足够上穿时周期为空 |
| geometry_start, geometry_samples, peak_hits | 七区前向形态窗全局起点、行数、单格命中峰值。离线形态窗可能包含本步之后的点 |
| geometry_updated | 是否产生新的形态判断。尾部为 false 时保留上次形态结论与时长，学习和历史不重复计入 |

示例请求可分别向 `/api/video/source/recording-info` 与 `/api/video/source/save` 发送以下对象。

```json
{"admin_token":"<token>","path":"D:/record/metadata.json","part":"*"}
```

```json
{"admin_token":"<token>","csv_path":"D:/record/metadata.json","recording_part":"*","source":{"kind":"csv","recording_start_s":0,"recording_duration_s":0}}
```

### 多轨迹辅助诊断

模拟、CSV 与 ZWRAW 的检测结果在 `signal` 中追加下列字段。原有视频路径不含 signal，CSV 导出为这些列保留空值。批量读取和跳转沿用原接口。按同一次回放内的起止时间去重，不能按返回帧数累计候选数。提示不改变总状态。

| 字段 | 含义 |
|---|---|
| trace_state | candidate 表示疑似，no_evidence 表示未达到条件，insufficient 表示证据不足 |
| trace_begin_s, trace_end_s | 相对所选回放范围的名义时间，左闭右开，每窗最长 0.5 秒 |
| trace_count | 通过方向、完整性和宽度筛选的轮廓数 |
| trace_gap | 最小相邻中心间距，双组时仍为两组中心间距，原生录制为 V，模拟为任意单位，普通 CSV 沿用输入单位 |
| trace_fraction | 最小组占全部可比轮廓的比例，0–0.5 |
| trace_switches | 靠近组中心的轮廓按采集顺序切换组别的次数 |
| trace_groups | 识别到的可分辨中心组数，候选为 2、3 或 4，其余为 0 |
| trace_centers, trace_shares | 中心位置升序数组及同序各组占比数组 |
| trace_gaps | 各相邻中心的间距，长度为组数减一，单位与 trace_gap 一致 |
| trace_repeats | 按轮廓顺序三等分后，全部组都有清晰样本的段数，0–3 |
| trace_confidence | high、medium、low，仅评估分组证据，不表示异常概率 |

无候选时，三个数组均为空，trace_gap、trace_fraction、trace_switches、trace_repeats、trace_confidence 均为 null。导出 CSV 保留前 50 列顺序，追加上述 6 列，数组以分号分隔。内置场景支持 dual_trace、triple_trace 和 quad_trace。可向 /api/video/source/save 提交如下对象后沿原流程标定并打开检测。

```json
{"admin_token":"<token>","source":{"kind":"demo","demo_case":"dual_trace"}}
```

## 第二阶段实时波形接口

数据来源增加 live_demo、hantek。设备采样请求使用 device_rate（Sa/s），device_ranges 为对应 CH1 至 CH4 的四个 0 至 11 档位。scan_channel、beam_channel 和 ttlb_channel 延用现有物理通道编号，空字符串关闭 TTLB。打开、下帧和检测启停沿用现有接口，实时源 is_live=true，禁止 seek。仅开发者可配置来源。

POST /api/waveform/acquisition/status 请求体为 {"session_id":"wave-…"}。只读，不消耗显示帧。旧会话返回 409，非实时波形源返回 422。返回 frame_index、detecting、failed 和以下健康字段。帧结果通过 result.acquisition 附带同一组健康字段。

| 字段 | 含义 |
|---|---|
| sequence、sample_start、sample_rate | 块序号、全局样点起点、采样率。重连后可重新起算 |
| host_ms、received_ms、analyzed_ms | 主机完成 Unix 毫秒，接收与分析完成为本会话单调时钟毫秒。不同时间基准不能直接相减 |
| queue_ms、processing_ms | 从接收到开始消费、从接收到分析完成的毫秒数。显示端另记帧请求与解码耗时，两者不代表采样到屏幕的端到端测量 |
| queued、capacity、dropped、gaps、restarts、offline | 排队块数、容量、丢块、断点、重试次数、断线状态 |
| quality | 正常可用时为空。等待为 ACQUISITION_WAITING，离线为 ACQUISITION_OFFLINE，缺口为 ACQUISITION_GAP，窗口未满为 ACQUISITION_FILLING，触发连续性未证实为 ACQUISITION_CONTINUITY_UNVERIFIED。停检显示 PAUSED |

采集程序到后端的私有管道使用小端 48 字节头（Python struct 格式 <4sIIIQQQd）。依次为 ZVB1、版本 1、物理通道位掩码、行数、序号、起始样点、主机完成 Unix 毫秒、实际 Sa/s，随后按通道位从低到高交错排列 float32 伏特。详见[实施与验证](realtime-acquisition.md)。

## 第三阶段录制与回放

桌面只允许以下七个 POST，路径均以 `/api/recordings/` 开头。所有请求都要携带当前开发者的 `admin_token`。后端逐次检查，禁止额外参数。查看、打开、列目录和导出共用两个并发名额，满载返回 429。操作审计记录开始、停止、打开和导出请求的岗位、时间、动作和 HTTP 状态。写盘是否完成以录制状态及清单为准。

| 操作 | 请求 | 返回与约束 |
|---|---|---|
| start | session_id、pre（默认 true） | 限当前实时会话，返回新录制 id 和状态 |
| stop | id | 仅结束匹配的录制。返回 stopping 后继续查询 |
| status | 无业务参数 | state、reason、frames、blocks、pre_blocks、gaps、queued、capacity、native、disconnected 和 id |
| list | 无业务参数 | 本机清单摘要。录制中和收尾中的条目暂不显示，未发布清单的目录标为不可读 |
| open | id 或 selected，二选一 | selected 为开发者选择的绝对路径。返回只读 handle、采样率、通道映射、行数、段数、单位和完整性标志。最多保留 16 个句柄，重启后需重开 |
| view | handle、start、count、mode 和通道 | split / overlay 用 channels，xy / crt 用 x、y 和可选 ttl。每窗至多 250,000 行，尾窗可短。仅返回 PNG 和区间摘要 |
| export | handle、start、count | 每次最多 1,000,000 行，越过文件尾则拒绝。返回文件名和行数，不能指定写入路径 |

区间从所选录制的第 0 行起，包含 start，不含 start + count。CSV 的 sample_index 沿用原始文件头的全局序号，time_s 按当前选择的起点从零折算，block_start 和 host_ms 来自触发索引，缺失时为 -1。各通道按物理顺序输出，后缀为 V 或 au。桌面 `system:open-recordings` 复核发送者和开发者身份，只能打开应用数据目录下固定的 recordings 目录。详见[录制说明](recording-playback.md)。
