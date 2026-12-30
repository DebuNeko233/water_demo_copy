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
| GET /api/users/status | 返回 admin_configured |
| POST /api/users/setup | 首次提交 password 创建固定开发者 admin 并登录 |
| POST /api/users/login | username、password，成功返回 username、role、admin_token。重新登录撤销旧会话 |
| POST /api/users/logout | 提交 admin_token 并撤销会话，保留主界面布局，清空监控显示并禁用检测操作 |
| POST /api/users/accounts | 开发者提交 admin_token，返回 id、username、role、protected |
| POST /api/users/accounts/create | 开发者提交 admin_token、username、password、role。角色为 operator（晶圆生产员）、supervisor（设备）、developer（开发者）之一 |
| POST /api/users/accounts/delete | 开发者提交 admin_token、username、id。禁止删除 admin 或自己，拒绝过期账号 ID |
| POST /api/users/password | 开发者提交 admin_token 和 password 修改本人密码 |
| POST /api/users/operations | 设备账号或开发者提交 admin_token、可选 before 和 limit（1 至 100），返回 rows 和 more。记录含 id、at（UTC）、role、username、account_id、action、status |
| POST /api/incidents/list | 设备账号或开发者提交 admin_token、可选 before 和 limit（1 至 50），按事件 ID 倒序分页 |
| POST /api/incidents/detail | 同上权限，提交 admin_token、id，返回事件详情和邻近操作，含可选的 display、layout、baseline_bad、reconstructed 和 replay（pending、ready 或 null）。仅开发者 can_view_rules 为 true，可查看判定依据和诊断读数 |
| POST /api/incidents/replay | 同上权限，仅提交 admin_token、id。例如 `{"admin_token":"<当前凭据>","id":1}`。写入中返回 `{"pending":true}`，无片段返回 `{"pending":false}`。完成后返回 frames、warmup、batches。time 为相对首次 NG 的秒数，indices 指向共享显示块。warmup 只初始化余辉。文件损坏或离线返回 404 |
| POST /api/incidents/view | 同上权限，提交 admin_token、id，可选 start、count、cursor 和 mode（split 或 xy），仅限该事件的波形 |
| GET /api/waveform/algorithms | 返回 key、title、requires、default、decision_allowed。配置使用 v5 settings.algorithm_modes，按稳定 ID 选择 decide、observe 或 off。缺省使用目录默认值，未标定第七区的旧配置默认停用基线 |
| POST /api/waveform/alarm | 已登录角色提交当前 session_id 和 after（上次取得的提醒编号，初始 0）。按序返回缓存中一条更新的提醒或 null。仅限当前会话，不读取历史归档。 |
| POST /api/waveform/open | 开启检测用 detecting=true、start_time_s=0。三个角色均可启动检测。只预览或指定非零起点需开发者 admin_token |
| POST /api/video/next、/api/video/seek、/api/video/detection/start、/api/video/detection/stop | 波形 session_id 以 wave- 开头。登录后各角色均可读取数值窗口和启停检测，跳转和关闭会话需开发者。更换来源或配置后重新打开 |

开发者向 `POST /api/video/source/config` 提交 `{"admin_token":"<token>","include_profiles":true}` 可一次读取三组设置。响应中的 `active` 指向 `profiles.hantek`、`profiles.csv` 或 `profiles.demo` 的组名，模拟组的 `kind` 为 `demo` 或 `live_demo`。省略 `include_profiles` 时仍只返回当前来源的完整配置。桌面端通过 `POST /api/video/source/save` 提交选中组的完整 `source` 和 `keep_import:true`。切换至模拟或实机时，导入副本及其映射留在 `profiles.csv`。切回导入可原样提交该组数据，重新导入成功后才清理旧副本。旧调用方省略 `keep_import` 并以空 `raw_id` 切离导入时仍会释放副本。

开发者通过 `POST /api/video/source/config` 读取 `capture_window_ms`，通过 `POST /api/video/source/save` 提交完整来源配置。例如 `{"admin_token":"<token>","source":{"kind":"hantek","capture_window_ms":250}}` 使用其余字段的默认值。该字段只接受 20 至 2000 的整数，旧配置缺省为 250。它只控制 HT6004BX 主画面的显示时长，单独调整不会使参考失效。

同一配置的 `import_window_ms` 独立控制 `kind="csv"` 的主画面，适用于 CSV 和 ZWRAW（含 metadata.json）。同样只接受 20 至 2000 的整数，缺省为 250。修改已导入数据的窗口时，沿用 config 返回的完整 source 和 raw_id，无需重新提交文件。该值不参与参考失效判断，标定快照和异常证据仍使用 `raw_window_s` 对应的形态窗。

实时会话的 `time_s` 表示帧处理时相对会话起点的秒数。帧、检测结果和对应历史条目共用时间戳。同一高精度时钟刻度内按处理顺序取下一个可表示的秒值，下一刻度仍从原点计算。重新打开会话会重置计时，启停检测不会重置。该值不替代硬件触发时间 `host_ms`，也不用于证明连续采样。连续模拟流的检测计时仍取采样位置，文件回放仍用帧号与帧率。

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

## 波形区间与数值绘图

主画面请求 `/api/waveform/open`、`/api/video/next` 和 `/api/video/seek` 可携带 `scope_view`。首次打开可仅发 `{"level":1}`，后续附上当前 bounds、previous、checked、end 和 min_height。level 取 0 至 3。点击「适应当前波形」后还可传 `fitted_ratio`，范围为 1.20 至 3.00，表示本次手动取景已应用的目标比例，供异常画面复现。未手动取景时省略，使用 4∶3 画布。previous、checked 保留以兼容旧数据，不再触发自动收缩。显示状态不参与检测。首次确认异常及后续新提醒都发出 `reset=true` 的完整显示窗，`display.capture.view` 保存上述状态，`display.capture.restart` 标记是否同时重置自动取景。批量回放可在报警提醒帧提前返回，实际帧数见 performance.frames。实时检测独立运行，最近 150 ms 内优先交付尚未显示的提醒帧，超时直接恢复当前显示窗。

主监控的打开、跳转和下一帧响应在 XY 显示包中增加可选布尔字段 `display.protect_crossings`。例如 `"protect_crossings": true` 表示该包覆盖的结果中有 NG 或内部交叉命中，画布应保留完整实测轨迹。观察模式也生效。批量回放和实时队列在发送前合并保护标记，发送后清除。缺省时按显示点检查交叉，旧客户端可以忽略此字段。接口路径、权限和检测结果结构不变。

原始主判定开启跟踪时，XY 包的可选字段 `display.tracking` 保存当前显示窗的纵向边界。`top`、`bottom` 是主体框上下沿，`baseline`、`baseline_bottom` 是下框上下沿，单位均为 BEAM 电压，数值依次递减。前端按当前画布视野直接投影，主体和基线的横向位置及宽度仍取标定布局。为容纳框号，下框显示高度最小为画布高度的 4%，只向下延伸。固定标定、无有效定位或旧包没有这些值时，沿用布局投影。此字段随显示关键帧一起保留，独立于检测端的 `active_layout`、`tracked_bounds` 和原始判定。

详细模式使用可选的 `display.tracking.crown_center` 和 `crown_half`，两者均为 BEAM 电压。区域 5、6 上下沿分别是中线加、减半高。下沿投影后直接作为区域 1–4 的上沿。可选的 `crown_left` 和 `crown_right` 为两肩外侧的 SCAN 电压。两者有效且有序时，以标定中心为轴，按较远一肩等宽扩展顶框，范围不超过主体外边界。缺少这两个值时沿用布局半宽。旧数据缺字段或半高无效时按标定比例分割主体框。新自动标定的 `height_anchor[0]` 是平台中线在标定图中的行号。固定标定不依赖这些跟踪字段。

主监控 XY 包提供 `display.viewport`，其中 `auto` 固定为 false，旧来源设置 `auto_expand` 仍可读取，`span` 与 begin、end 同单位。各批次 `ranges` 的每行依次为 SCAN 和 BEAM 的最小值、最大值，用于区分基线的四个同序稳定边界，以及有效样点数。1 至 7 个有效点的稀疏批次直接复用完整边界。客户端在绘图前用完整极值容纳当前窗口，包括门控后超出初始范围的点。客户端忽略旧包的自动取景开关，只有主监控的手动按钮能按目标比例收紧视野。

见[传输格式与跨批次连线](scope-data.md)。XY 的首个链接标记可指向前一批末点，可选的 display.sample_rate 与 batches[].steps 提供原始采样时间，步长 0 强制断开。batches[].thinned 与 paths 逐条对应，标明显示抽稀。可选 batches[].seams 是与 paths 对齐的二维整数数组，每个索引指向触发交界右端点。步长仍为 0，原始折线始终断开，渲染器可另画候选弧线。字段缺失时不推算。可选的 display.trail_span 与 begin 同单位，缺省不额外保留余辉。时域数据按采样时间连线并用 cuts 标记实际缺口。主监控、标定、回放和异常详情均使用 display 字段。异常详情的 reconstructed 为真时，数据来自归档判定窗。缺少可绘制样点时 display 为空。详情接口不返回 images。异常 XY 设置 protect_crossings，分轨游标仍按全量样点定位。旧水流、工位和视频打开接口已移除。

## 检测配置版本

V5 默认由 `settings.raw_check.mode = "decide"` 决定总状态和异常事件。启用的七区规则在结果中标为 observe，保存的七区设置留作手动切换。旧 V1–V4 本地配置和 ZIP 会一次性升级为原始主判定。新导出的 ZIP 使用 `waveform-profile-v5.json`，导入仍兼容 V1–V4。

原始规则 v7 保留 V5 配置和旧阈值。`raw_check` 和 `raw_check.windows[]` 的可选字段 `early=true` 标记已提前确认的异常。常规整窗可能与该窗共享样点，统计耗时和样点数时不能将两者直接相加。详见[提前确认](raw-window-detection.md#独立触发的提前确认)。

原始规则 v6 沿用 V5 配置和原权限，新增中央内弧交叉与肩部尖峰，旧档案仍保留各自的算法版本。GET `/api/waveform/profile/defaults` 增加 `sample_rules[]`，每项含 key、title、group、default 和 extra。extra 是附加阈值键名和标题的二元组列表。主阈值与检测项同名。`settings.raw_check.check_modes` 按 key 保存 off、observe、decide，缺项从注册表补齐，拒绝未知键。`sections` 是 20 至 80 间的 5 的倍数，至少三个且不重复，保存时升序排列。原始主判定没有开启项时，有效完整波形返回 UNKNOWN 和 quality=no_rules。无效数据保留质量原因。

`raw_check` 和各完整窗可携带 `checks[key]`，字段为 title、mode、level 和 hit。level 是相对阈值的读数，hit 包含一致性等额外判据，观察命中不参与确认。`core_sections` 给出低中高三层的实际百分数，按顺序对应历史 n30、n50、n70 字段，CSV 新增 raw_core_sections 列，每个窗口内以斜线分隔。`cross_levels` 为左右两侧内部交叉轨迹占比与配置限值之比。无读数时不填充虚假零值。

原始规则 v4 在 `raw_check` 和 `raw_check.windows[]` 上补充可选的削顶证据，详见[原始波形检测](raw-window-detection.md)。`quality=top_clipped` 和 `quality=legacy_sides` 表示仅复核侧边。证据充足时 `side_bounds` 含三个截面的左右交点中位数。单窗 `hit` 取 true、false 或 null。两窗稳定时 `status=OK`、`phase=sides_ok`，原始主判定返回 `reason=RAW_SIDES_OK`，开发者诊断明细注明「仅判断侧边」。旧录制 `inferred_blocks=true` 时通过 `first_sample` 和 `end_sample` 定位，省略主机秒 `start` 和 `stop`，不显示持续时长。缺索引且不符合复核条件时仍为 UNKNOWN。接口路径、权限和配置版本不变。

`raw_check.side_levels` 和 `raw_check.windows[].side_levels` 为可选的 [左侧值, 右侧值]。完整和削顶波形共用这个字段。值来自采样窗内同高度外轨交点的离散程度，默认仅用于区域 3、4 观察，启用轨迹异常离散后可参与判定。无可比数据时字段为 null 或缺省，前端显示“--”。详见[分区显示](raw-scan-beam.md)。

## 波形自动标定

- POST `/api/video/align` 通过桌面白名单执行一次手动对框。请求示例 `{"session_id":"wave-…"}`，权限同开启检测。仅原始主判定可用。返回 `active_layout`、`tracked_bounds`，会话失效返回 409，无法定位或模式不支持返回 422，不修改已存配置。布局可选的 `projection` 顺序为 SCAN 最小、最大和 BEAM 最小、最大。该字段只用于把框投影至显示视野，不应写入标定配置。
- 监控和回放将既有 1–6 区的外包框绘制为框 1，原 7 区绘制为框 2。原始窗新增 `center_offset_pct`、`central_cross_arcs`、`central_cross_pairs`、`central_cross_share`、`central_cross_p80`、`shoulder_count`、`shoulder_votes`。证据不足时可缺省。两项新规则通过原有 `sample_rules` 和 `check_modes` 配置。

- 导入文件（`kind="csv"`）保存成功后，主界面用开发者令牌调用 `POST /api/waveform/open`，请求 `{"admin_token":"…","start_time_s":0,"detecting":false}`。允许无标定预览。返回的 `frame` 只绘制，不计入判定和报警。暂停期间不轮询 `/api/video/next`。在首帧调用 `POST /api/video/detection/start` 后，下一次读帧从选区第一个采样点开始。其他位置沿用原进度。
- 原始主判定且 `track_points=true` 时，`POST /api/waveform/open` 的 `detecting=true` 允许没有已保存的布局。直接打开检测和 `POST /api/video/detection/start` 从停止转入检测都会请求一次会话内标定。等待首个可靠定位期间，无已保存框时 `active_layout` 可缺省，分区指标为空。原始判定照常推进。就绪后直接从 `active_layout` 取两框，无须另存配置。重复 start、seek 和断流恢复不重新定框。固定框及七区主判定在没有标定时启动检测返回 422。实时与模拟来源预览仍要求已保存布局。

- POST `/api/video/snapshot` 首次只需传 `admin_token` 和 `time_s`。刷新可带上次快照的 `previous_bounds`，例如 `[-3,3,-0.2,2.2]`，顺序为 SCAN 最小值、最大值和 BEAM 最小值、最大值。响应中的 `original_bounds` 对应保存的布局，`display.bounds` 对应该次快照及自动标定建议。两者不一致时编辑器按电压位置换算已有布局。保存时将扩展后的范围随布局写入 `profile.calibration_bounds`，缺省或 null 时沿用来源的初始范围。每轴必须为递增的有限数值对，端点在 ±1000000 内。
- POST `/api/video/snapshot` 返回 `auto_calibration`。原始波形主判定直接从同步电压点生成 `layout`、`height_anchor`，定位失败时建议为 null。`tracked_layout` 是顶框与侧框高度联动的当帧布局，仅用于显示。标定编辑使用已保存布局或显式请求的完整建议。读取不会修改配置。
- POST `/api/waveform/profile/save` 保留高度和中心锚点，并以 `settings.width_anchor` 记录外框、主体、顶部的原始半宽。为兼容历史配置保留这些字段，运行时保持标定的中心和区域 1–4 的宽度，自动跟踪可向外扩展顶框以覆盖两肩。原始主判定下 `settings.track_points` 缺省为 true，无锚点时让顶框中线对准顶端。重置为固定框并保存会关闭跟踪。旧七区主判定由 `height_anchor` 启用顶框跟随。
- 预览和检测返回 `active_layout`，区域 5、6 的纵向范围是 `[top_y, split_y)`，区域 1–4 的纵向范围是 `[split_y, bottom_y)`。两者共用分界线，分界行只计入区域 1–4。旧结果中的 `side_top_y` 不再使用。旧字段 `active_rows` 和 `active_center_x` 继续保留。`tracked_bounds` 表示测得的顶端与基线行。仅基线或定位失败时可沿用上次布局，此时测量值为 null。两种模式均固定区域 7，原始算法的基线判据独立于跟踪结果。
- 数据来源设置的 `ttlb_channel` 为空字符串时关闭门控。原生 ZWRAW 可选 X1、Y1、X2、Y2，映射物理 CH1–CH4，必须存在且与 SCAN、BEAM 不同，低于 0.2 V 有效。更换门控通道会使旧参考失效。

## Wave Collector 录制元数据

管理员在数据来源中选择本机录制文件。沿用 `getPathForFile` 和受限 HTTP 桥，只传路径与所选分段名。

- `/api/video/source/recording-info` 的 path、`/api/video/source/save` 的 csv_path 和 `/api/recordings/open` 的 selected 支持 .zst、.zstd、.tzst。可直接选 `event.tar.zst` 或单个 `part_0001.zwraw.zst`。压缩文件与解压后数据各限 1 GiB。tar 仅接受根目录白名单普通文件，拒绝链接、重复名称和路径跳转。预览和保存完成后清理临时文件，独立回放在句柄淘汰或退出时清理。
- POST `/api/video/source/recording-info` 接收 `{admin_token, path, part?, manual_channels?}`。选择 `metadata.json` 或其任一成员文件时默认预览整次录制。指定 `part` 为清单内的文件名可预览单段。无清单的独立 ZWRAW 文件只预览该文件。返回 `parts`、`part`、`channels`、`rate_hz`、`duration_s`、`mapping` 和 `ranges`。无可靠自动映射时 `mapping` 为 null，冲突返回 422。单段预览只读 JSON 和文件头。整次录制还会核对所有分段与可选的采集索引。
- POST `/api/video/source/save` 保留 `source.kind="csv"` 和 `csv_path`，增加 `recording_part` 和 `manual_channels`。保存时重新解析映射。显式设置的坐标范围优先，未提供的轴采用元数据建议范围。手动匹配时使用 `source` 中的通道，跳过自动通道匹配。使用有效清单时始终验证所选范围的分段和头部。
- JSON 单文件最多 2 MiB。清单分段只接受同目录中由 `part_`、数字和 `.zwraw` 构成的文件名，拒绝重复项、路径跳转和链接。验证采样率、通道掩码、首采样索引和帧数。三路映射成功不代表跨触发窗口的连续性已验证。

## 原始采样统计

预览整次录制时将 `part` 设为 `"*"`，保存时将 `recording_part` 设为 `"*"`。选择清单或清单内的分段时，省略这些字段也会打开整次录制。`duration_s` 是所选范围的样本数除以采样率。无清单时应省略这两个字段。录制清单中的物理通道、采样率、起始序号、长度必须匹配，分段之间的会话开始时间须相同。完整索引的结构为 8 字节 ZWIDX01 加尾零的文件标志，随后为小端 uint64 三元组，依次记录全局起点、长度、主机完成时间（Unix 毫秒）。没有索引的采集数据不估算周期。

检测开启后，原始来源的 open、next、seek 以及批内 samples 的结果增加可选 `signal`。导出 CSV 末尾追加同名列，空值表示缺少依据。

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

模拟、CSV 与 ZWRAW 的检测结果在 `signal` 中追加下列字段。批量读取和跳转沿用原接口。按同一次回放内的起止时间去重，不能按返回帧数累计候选数。提示不改变总状态。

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

数据来源增加 live_demo、hantek。设备采样请求使用 device_rate（默认 1,250,000 Sa/s），device_ranges 为对应 CH1 至 CH4 的四个 0 至 11 档位。scan_channel、beam_channel 和 ttlb_channel 延用现有物理通道编号，空字符串关闭 TTLB。打开、下帧和检测启停沿用现有接口，实时源 is_live=true，禁止 seek。仅开发者可配置来源。

HT6004BX 来源的 `device_block_size` 表示每次触发每通道的点数，只接受整数 8192 和 4096。旧配置缺省时按 8192 处理。采样率、单次点数和画面叠加时长分别保存。切换点数后重新打开采集会话。ZVB1 头保持 48 字节，实时接收要求 rows 与本次请求一致，长度异常的块不进入显示、检测或录制。

Wave Collector 独立预览和独立录制使用 `RecordingConfig.blockSize`，主进程校验后传给 `zw_acq --block-size`。跟随检测时复用已有采集进程，`/api/recordings/preview` 的 `frames` 为该块的实际行数。录制清单新增 `requested_block_size` 和 `actual_block_size`，混合块长时后者为空。回放仍以触发索引为准，旧清单无需补字段。

POST /api/waveform/acquisition/status 请求体为 {"session_id":"wave-…"}。只读，不消耗显示帧。旧会话返回 409，非实时波形源返回 422。返回 frame_index、detecting、failed 和以下健康字段。帧结果通过 result.acquisition 附带同一组健康字段。

| 字段 | 含义 |
|---|---|
| sequence、sample_start、sample_rate | 块序号、全局样点起点、采样率。重连后可重新起算 |
| host_ms、received_ms、analyzed_ms | 主机完成 Unix 毫秒，接收与分析完成为本会话单调时钟毫秒。不同时间基准不能直接相减 |
| queue_ms、processing_ms | 从接收到开始消费、从接收到分析完成的毫秒数。显示端另记帧请求与解码耗时，两者不代表采样到屏幕的端到端测量 |
| queued、capacity、dropped、gaps、restarts、offline | 排队块数、容量、丢块、断点、重试次数、断线状态 |
| received_blocks、queue_peak | 当前会话已发布给检测队列的总块数、入队后深度的历史最大值。模拟源 16 块，硬件 8192 点为 160 块、4096 点为 320 块 |
| dropped_full、dropped_expired、dropped_restart | 队满淘汰、超龄过期（硬件持续入队时 2 秒，其余 500 ms）、重连清空的累计块数，三项之和等于 dropped。与录制队列分开计数 |
| quality | 正常可用时为空。等待为 ACQUISITION_WAITING，离线为 ACQUISITION_OFFLINE，缺口为 ACQUISITION_GAP，窗口未满为 ACQUISITION_FILLING，触发连续性未证实为 ACQUISITION_CONTINUITY_UNVERIFIED。停检显示 PAUSED |

例如，接收 20 块后因队满淘汰 4 块，随即消费 1 块，此时 `received_blocks=20`、`queue_peak=16`、`queued=15`、`dropped_full=4`、`dropped=4`。状态查询返回实时深度，帧内为该块出队时的快照。

帧结果的 `continuity_unverified` 标记独立触发或采集端导入数据。该标记不覆盖 `status`、`reason`、异常计时或归档。结果导出包含此类数据时，追加同名 CSV 列。真实缺口 ACQUISITION_GAP 会重置检测历史。

采集程序到后端的私有管道使用小端 48 字节头（Python struct 格式 <4sIIIQQQd）。依次为 ZVB1、版本 1、物理通道位掩码、行数、序号、起始样点、主机完成 Unix 毫秒、实际 Sa/s，随后按通道位从低到高交错排列 float32 伏特。详见[实施与验证](realtime-acquisition.md)。

## 第三阶段录制与回放

通用桌面桥只允许以下八个 POST，路径均以 `/api/recordings/` 开头。所有请求都要携带当前开发者的 `admin_token`。后端逐次检查，禁止额外参数。查看、打开、列目录和导出共用两个并发名额，满载返回 429。操作审计记录开始、停止、打开和导出请求的岗位、时间、动作和 HTTP 状态。写盘是否完成以录制状态及清单为准。

| 操作 | 请求 | 返回与约束 |
|---|---|---|
| preview | session_id、after（上次 serial，首次为 0） | 最新只读块，返回 serial、epoch、hardware、mask、mapping、rate、start 和 values。values 为 Base64 编码的按行交错小端 float32，列为 mask 中的物理通道升序。无更新返回 null，断线返回 offline=true。不可将相邻预览视为连续采样 |
| start | session_id、pre（默认 true） | 限当前实时会话，返回新录制 id 和状态 |
| stop | id | 仅结束匹配的录制。返回 stopping 后继续查询 |
| status | 无业务参数 | state、reason、frames、blocks、pre_blocks、gaps、queued、capacity、native、hardware_connected、disconnected 和 id |
| list | 无业务参数 | 本机清单摘要。录制中和收尾中的条目暂不显示，未发布清单的目录标为不可读 |
| open | id 或 selected，二选一 | 外部 metadata.json 可传 physical=true 按物理通道回看，不自动应用显示角色和 TTL。 selected 为开发者选择的绝对路径。清单与其中任一分段共用整次录制的样点序号。返回只读 handle、采样率、通道映射、行数、段数、单位和完整性标志。最多保留 16 个句柄，重启后需重开 |
| view | handle、start、count、mode 和通道 | split / overlay 用 channels，xy / crt / monitor 用 x、y 和可选 ttl。monitor 最长 2 秒且不超过 2500 万行，其他视图至多 250,000 行，尾窗可短。返回数值 display 和区间摘要 |
| export | handle、start、count | 每次最多 1,000,000 行，越过文件尾则拒绝。返回文件名和行数，不能指定写入路径 |

区间从所选录制的第 0 行起，包含 start，不含 start + count。CSV 的 sample_index 沿用原始文件头的全局序号，time_s 按当前选择的起点从零折算，block_start 和 host_ms 来自触发索引，缺失时为 -1。各通道按物理顺序输出，后缀为 V 或 au。桌面 `system:open-recordings` 复核发送者和开发者身份，只能打开当前数据文件夹下的 recordings 目录。详见[录制说明](recording-playback.md)。


### 数据文件夹

`system:data-folder` 检查发送者和开发者身份，接受 read、choose、open 和 reset。主进程调用 `POST /api/recordings/storage` 读取当前目录，通过 `POST /api/recordings/storage/save` 传入原生选择器返回的 directory，恢复默认时明确传 null。两个接口都需要 admin_token，不加入通用请求白名单。目录配置独立保存，不随检测参数导入导出。见[目录规则](incidents-accounts.md#数据文件夹)。

### Wave Collector 桌面桥

顶栏「打开录制文件夹」在跟随检测及录制回放页使用 `window.desktop.system.openRecordings(token)`，打开当前数据文件夹下的 `recordings`。独立采集调用 `window.desktop.collector.openOutput(form.output)`，通过 `collector:open-output` 只打开当前开发者会话已授权的输出目录。默认目录为系统文档下的 `ZhuruWaveRecordings`，首次打开时可创建。文件、符号链接和未授权路径均拒绝打开。

开发者共享预览示例为 `POST /api/recordings/preview`，请求体 `{"admin_token":"<token>","session_id":"wave-…","after":0}`。只读预览不移除检测或录制队列中的块。跟随检测的默认画面复用主界面的 WaveScope，首次进入或重连时借用 preview 获取来源信息，持续显示沿用主界面唯一的读帧循环。其他实时预览视图可见时串行轮询采样块，切页或切换来源时丢弃迟到的响应。录制状态由开发者入口独立轮询。采集源下的“断开监控设备”按钮向已有 `POST /api/video/stop` 传递 admin_token 与 session_id。

独立工具使用 `window.desktop.collector`。预加载注入当前账户凭据。主进程校验主窗口、主 frame 和开发者后处理 `collector:` 下的 status、capabilities、directory、open-output、input、replay-file、record、display、stop、crt-update、replay、export。目录与输入文件授权分开，限本次开发者登录，注销或页面销毁时撤销。固定的采集程序直接接收参数数组。CRT 显示通过 `collector:event` 和 `collector:ack` 限制为一张传输中和一张待发送的快照。硬件打开前检查监控连接，主进程也禁止在独立采集占用设备时重新打开监控来源。独立工具事件显示在本页，不写入生产检测结果。


### 回放显示范围

共享录制在 metadata.json 中保存 display_window_ms，open 响应通过同名字段给出建议显示时长。检测画面请求示例为 `POST /api/recordings/view`，请求体 `{"admin_token":"<token>","handle":"<handle>","mode":"monitor","x":"X1","y":"Y1","ttl":"X2","start":0,"count":312500}`。显示包沿用导入检测的 viewport、ranges、steps、seams 和 trail_span，原映射量程只用于初始取景。下一次顺播带上上次响应的 cursor，仅取增量。跳转、换通道或游标失效时重建整窗。独立回放不创建生产检测会话。

XY 和 CRT 回放使用共享录制的 bounds 和 raw_window_s。录制 open 响应的 recorded_scale 表示原映射是否有可复用的量程，window_s 为建议窗口秒数。view 可传 recorded_scale=true。服务端只在 X、Y 对应录制的原映射时使用已验证的显示范围，先做 TTLB 和视野过滤，再按时间顺序编码。未请求或映射不匹配时继续按当前窗口自动适配。采样数据与区间导出不变。

### 检测报警

检测帧和实时采集状态的 `alarm_id` 是最新提醒编号，缺省或 0 表示暂无提醒。暂停实时画面时，前端仍从采集状态查询中获取编号。收到更大编号时，以当前波形会话及上次取得的提醒编号请求 `POST /api/waveform/alarm`，例如 `{"session_id":"wave-…","after":7}`。返回缓存中第一条 `id > 7` 的提醒，没有时返回 null，失效会话返回 409。

- `id` 随新提醒递增，`incident_id` 取同一事件首次提醒的编号，供弹窗合并标签和后台关联存档。查询异常历史时仍使用异常记录列表返回的数据库编号。
- 提醒另含 `titles`、`regions`、`clock`（实时本地时分秒，回放为 null）、`time_s`、`layout` 和可选的 `display`。弹窗沿用 WaveScope 和触发帧视口。取图失败时保留问题描述。
- 提醒、归档和回放的 `regions` 沿用原区域编号。1–6 合并到框 1（主体），7 对应框 2（基线）。原始判定只标记参与判定且命中的项，中央内弧交叉和肩部尖峰均标记主体。首个异常窗的 `hits` 和框号随归档固定，旧档可从保存的检测证据还原定位点标注，不重新检测。设备账号仍可看到异常现象、框号和回放，详情不下发规则、阈值读数或配置版本。
- 首次确认 NG 立即提醒。原始判定仅对新完成且实际命中的 NG 窗再次提醒。重复显示同一结论、采样缺口和等待恢复时保持的 NG 都不会重报。旧分区判定按照检测时间持续命中时每秒最多提醒一次。
- 首次 OK 启动 10 秒合并窗口，以检测帧 `time_s` 计时，重复 OK 不改变起点。10 秒内（含边界）再次确认 NG 会发出新提醒，沿用原 `incident_id`。超过 10 秒则建立新事件。每次重新恢复 OK 后单独计时。归档保留事件首次确认的波形与回放锚点，累计各段 NG 时长，扣除中间的 OK 时段。重提醒不重复打包。
- 后端缓存最近 4 个事件各自的最新提醒，编号可能跳跃。停检、切换会话或跳转回放会清空缓存。前端最多保留 12 条未读报警，同一事件原位更新问题、时间和波形，其他事件追加左侧标签。已读只处理当前项，之后若同一事件再次命中仍会弹窗。超过缓存的事件可按原有权限在已开启的异常归档中查看。
- 「1分钟内不再提醒」仅作用于前端报警队列。关闭全部标签，忽略在途取图结果，按实际时间计时 60 秒。期间继续跟进收到的 `alarm_id`，不取报警图，到期只处理更新的提醒。异常归档与记录未读状态不受影响。
