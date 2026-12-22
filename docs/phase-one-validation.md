# 第一阶段交付与代码审计

2026-12-14 · [整体架构](monitor-architecture.md) · [分阶段计划](monitor-roadmap.md) · [接口](communication.md)

## 第一阶段工作站操作（历史）

现行账号、登录入口与权限以[账户与异常复核](incidents-accounts.md)为准。

1. 首次部署由负责调试的人初始化开发者密码。已有设备继续使用原管理员密码。进入系统设置的岗位管理页，设置与开发者不同的主管密码。交付生产前退出开发者。
2. 晶圆生产员启动后看原主画面、状态和趋势，按开始或停止检测。标定、任意文件、定位、导出与设置仅对开发者开放。主管登录后只读，打开操作记录不会暂停监测。退出后恢复生产员。
3. 开发者在检测参数页选择每个算法的模式。保存会重建检测会话，重新累计确认时间。更改前可导出设备配置 ZIP。更换提取条件后重新学习轮廓。七区操作和主界面布局保留。

本阶段区分工位岗位，尚无具名账号。首个开发者密码须在交付前完成初始化。权限边界是单机桌面进程，不能防止拥有本机文件权限的人员直接修改文件。主管当前可读操作记录。按事件查看异常原图、标注图和原始同步波形属于第四阶段。

## 增减算法

判据在 backend/src/zhuru_wave_backend/services/waveform_algorithms.py 注册。每个会话创建一次 AlgorithmPlan。可用输入包括 features（外扩与轮廓）、masks（六个区域的布尔视图）、baseline_bad（固定警戒区证据）和 signal（原始采样摘要，视频可能缺失）。这些对象按只读约定共享。每帧不加载外部代码。未实现任意第三方模块的进程隔离。

| 稳定 ID | 默认模式 | 说明 |
|---|---|---|
| expansion | decide | 1、2 区外扩 |
| contour | decide | 3 至 6 区侧边和顶端，依赖正常轮廓 |
| baseline | decide | 第七区固定警戒带。旧六区配置缺省跳过，显式启用却无标定时报告缺输入 |
| multi_trace | observe | 同步采样的多轨迹复核，未开放主判定 |

**新增**　实现接收 inputs 和 settings 的函数，返回 Evidence，再在 BUILTINS 中追加一个 Algorithm。常规开关和状态由目录生成。新增原始输入需在数据层统一生成并更新输入白名单。只有需要专属图表或参数时才扩展界面。以下示例仅演示没有区域编号的整体判据，阈值由独立验证确定。

~~~python
def overall(inputs, settings):
    result = evaluate_shape(inputs['masks'], settings)
    if result is None:
        return Evidence(reason='INVALID_TRACE')
    return Evidence(abnormal=bool(result.detected), scores=(float(result.score),))

# 将此项加入 BUILTINS，默认 observe
Algorithm('overall', '整体轮廓', ('masks',), overall)
~~~

**切换**　observe 仅显示，decide 进入统一确认与恢复计时，off 跳过调用。辅助算法抛错只影响自己的证据，主算法异常和无主判据均返回 UNKNOWN。异常按模块每会话限报一次。输出必须可 JSON 序列化，区域为 1 到 7 的整数，分数为有限数值或空值。无需编造命中区域，整体命中会进入 triggered_algorithms。停用某个判据后，趋势、参考学习和七区显示仍需公共特征。多轨迹独有的诊断计算随开关停用。

**移除**　现场停用直接选 off。代码退役前先替换各设备和备份中的主判据，在原版本完成保存与验收。随后从 BUILTINS 删除并在 RETIRED 登记旧 ID。旧辅助或已关闭项迁移时清掉，仍依赖退役主判据的配置拒绝加载，需用原版本迁移。禁止复用 ID。未知 ID、重复 ID、错误依赖和未授权的主判模式均拒绝。每个新增算法至少测试正常、异常、缺输入、禁用、辅助不影响结果和运行失败。

## 审计发现与处理

| 核查项 | 已落实的措施 |
|---|---|
| 直接调用和会话混用 | Electron 按方法和完整路径放行，文件对话框校验来源和开发者令牌。后端限制主管启停、预览和跳转。旧视频与波形分别持有会话，关闭旧工位不释放波形会话。 |
| 凭据和操作审计 | 修复主管密码摘要无法写入 JSON 的问题，分盐散列，重登或退出撤销原令牌。校验错误不回传输入原文。SQLite 只写固定动作、时间、当前岗位与结果，无样点、路径、令牌和密码。写失败记录错误，已执行动作不重放。 |
| 算法故障与兼容 | 修复旧六区配置被误判缺输入，保留离线工具使用的 judge_roles。主判错误清空连续累计。辅助异常单独报告。旧采集片段连续性未核实仍为 UNKNOWN。 |
| 大数据路径 | 生产员、主管及直播的前端结果缓存限制到约 3000 条。开发者离线导出仍保留本次结果。仅对满足类型、维度、连续性和对齐约束的缓冲区调用 C++，同步返回，不持有指针。数值越界点不写入邻行。 |

## 验证与复现

Linux x64，Python 3.12。先安装项目依赖。在 backend 目录执行以下命令，Windows 原生编译需使用 x64 MSVC 开发者终端。

~~~powershell
$env:PYTHONPATH = 'src'
uv run python native/build.py
uv run python -m pytest -q
uv run python tools/benchmark_projection.py
$env:ZEBO_DISABLE_NATIVE = '1'
uv run python -m pytest -q
Remove-Item Env:ZEBO_DISABLE_NATIVE
~~~

仓库根目录执行 node --test、pnpm exec vue-tsc --noEmit -p tsconfig.web.json、pnpm exec tsc --noEmit -p tsconfig.node.json、pnpm exec electron-vite build。Windows 发布构建可在运行 pnpm build 前设置 ZEBO_BUILD_NATIVE=1，构建脚本将编译、复制并在隔离 Python 中检查 DLL。缺失库、符号不匹配和不满足输入条件时使用 NumPy。启动前设置 ZEBO_DISABLE_NATIVE=1 可强制回退。原生崩溃不能靠 Python 捕获，需在 Windows 实机验证后再启用。

| 测试 | 本次结果 |
|---|---|
| 后端含可选原生库 | 257 项通过 |
| 强制 NumPy | 254 项通过，跳过 3 项仅验证原生内核的用例 |
| Node | 120 项通过，3 项 Windows 环境用例跳过 |
| Web、Node 类型与构建 | 两套类型检查及主进程、预加载、渲染进程构建通过 |
| 界面联测 | Vue 服务端渲染配合 FastAPI 临时工位，验证初始化、设置主管、生产员启停、切换主管保持监测、返回开发者和算法列表。未启动真实 Electron 窗口 |
| 录制复核 | 6 次录制、22 段、212,873,216 行同步采样。1,050 个窗口的轨迹掩膜与画面提取在区域点数、基线点数、命中区域、跟踪边界上差异为 0。另检查跨段重复定位 |

录制通过 backend/tools/verify_recording.py 读取各次 metadata.json。原始录制留在测试环境，未写入代码库。上表验证读取与几何结果一致性。缺少逐窗现场异常标签，不能据此给出误报率、漏报率或工艺验收结论。

投影微基准使用固定种子、三通道交错 float32 与相同门控。每组执行 24 次，去掉前 3 次后取中位数并逐格校验累计值。

| 每块同步采样行数 | NumPy | C++ | 加速比 |
|---:|---:|---:|---:|
| 4,096 | 0.061 ms | 0.026 ms | 2.32× |
| 50,000 | 1.143 ms | 0.479 ms | 2.38× |
| 500,000 | 12.492 ms | 4.550 ms | 2.75× |

本次测量限于 Linux 本机的 XY 投影，未计采集、文件、门控、诊断、编码和刷新。现有播放仍由前端拉帧驱动，开发者打开设置会暂停播放。第二阶段再把检测调度与刷新分离，并验证硬件持续交付、断线和积压。Windows DLL、打包、真实采集及长时间稳定性待现场验证。
