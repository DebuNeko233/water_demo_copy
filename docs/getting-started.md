# 上手教程：从零启动到完成第一次修改

目标：**不需要读过之前的聊天记录，也能使用、理解和验证这个模板**。

## 0. 先了解你运行的是什么

这个仓库包含三个不同的运行部分：

- **Vue Renderer**：窗口里看到的页面，在 `src/renderer/src/`；不能直接访问 Node.js 和 Python。
- **Electron Main + Preload**：启动桌面窗口、控制系统权限、代理 API、连接 WebSocket，代码在 `src/main/`、`src/preload/`。
- **Python FastAPI**：执行真正的业务接口和任务，在 `backend/src/zhuru_wave_backend/`。

读代码建议顺序：`src/renderer/src/App.vue` → `views/HomeView.vue` →
`components/EchoDemo.vue` → `services/backend-api.ts` → `src/preload/index.ts` →
`src/main/index.ts` → `src/main/backend-manager.ts` →
`backend/src/zhuru_wave_backend/main.py` → `api/routes.py`。

完整的调用路径见 [通信协议](communication.md)。

## 1. 开发机首次运行

当前重点平台：Windows x64。安装 **Node.js 22.12+、pnpm** 即可，**uv 无需手工安装**：首次需要 Python 时自动执行 `uv self version` 检测系统 uv；系统没有 uv 才下载官方二进制到项目 `.tools/uv/`。首次下载需联网，且会校验官方 SHA-256。
在 PowerShell 的项目根目录执行：

~~~powershell
pnpm install
pnpm dev
~~~

- Windows 下 `pnpm dev` 打开两个独立终端，分别运行 Python、Electron/Vue；`pnpm dev:combined` 则使用一个终端统一运行两个进程。
- Python 环境缺失时，uv 自动创建 `backend/.venv` 并安装依赖；没有 uv 时先执行项目本地引导。
- 正常运行时页面显示 `Python ready`，侧边栏可以切换“应用概览、HTTP 示例、实时任务、IPC 示例”。
- 如果 Electron 先起来而 Python 尚未就绪，等待后点击界面里的“重新连接”。

想**手动分别启动前后端**时，请打开两个独立的 PowerShell 窗口，均从项目根目录执行：

**终端 1 · Python FastAPI 后端：**

~~~powershell
pnpm dev:backend
~~~

**终端 2 · Electron + Vue 前端：**

~~~powershell
pnpm dev:frontend
~~~

后端开发模式使用 `127.0.0.1:8765`；单独关闭 Electron **不会结束**后端进程，各终端可以用 `Ctrl+C` 结束。

如果希望**完全独立使用 uv 命令**启动 Python，也可以从 `backend/` 目录执行 `uv run python -m zhuru_wave_backend --dev`（不要直接运行 `main.py`）。
工作目录区别、Uvicorn 入口、未预装 uv 时的用法和 `Electron uninstall` 处理方法详见 [分别手动启动前后端](manual-start.md)。

## 2. 不读源码也能执行的四个实验

| 页面 | 操作 | 你应该观察到 |
| --- | --- | --- |
| 系统设置 → 账户管理 | 分别创建晶圆生产员和设备账号 | 各账号只绑定一个角色 |
| 系统设置 → 数据来源 | 选择实时模拟和异常后恢复场景，保存 | 主画面标记为模拟数据 |
| 生产员主界面 | 退出开发者后登录生产员，开始检测 | 能看到实时状态，无法进入设置 |
| 设备角色主界面 | 换用设备账号，停止并重新启动检测，查看异常记录和操作记录 | 可启停检测、复核异常图片和波形、查看操作记录，无法进入设置 |

开发模式自动登录开发者 `admin`，正式版要求登录。可在“系统设置 → 账户管理”创建其他账号，退出后验证不同角色的权限。详见[账户与异常复核](incidents-accounts.md)。

## 3. 第一次修改源码：沿已有示例学习

可以先查看 `src/renderer/src/components/settings/AccountSettings.vue`，核对界面操作与 `backend/src/zhuru_wave_backend/api/users.py` 的对应关系。

要新增一个自己的功能，请按 [业务扩展实战](extend-features.md)
依次修改后端 Service、API、前端 Service、Vue 组件和测试，而不是修改打包器。

修改后端 Python：开发模式支持 Uvicorn 自动重新加载。
修改 Vue 组件：Vite 负责页面热更新。
修改 Electron Main 或 Preload：开发服务器可能重启 Electron，需要重新验收相关 IPC。

## 4. 检查、测试、构建

项目根目录：

~~~powershell
pnpm test:backend
pnpm typecheck
pnpm test:scripts
~~~

在 **Windows x64** 构建正式版前，请安装 Visual Studio Build Tools 的“使用 C++ 的桌面开发”工作负载（含 MSVC x64 和 Windows SDK），再执行以下命令。

~~~powershell
pnpm build
~~~

正式版只交付构建成功后的完整 `dist/win-unpacked/` 目录，入口为 `ZeboVision.exe`。开发方式和工位启动命令保持不变。构建机按 `backend/pyproject.toml` 的 `build` 依赖组在临时环境安装 Nuitka，工位无需安装 Python、编译器或 Node.js。首次构建需联网，测试会启动隐藏的 Electron 窗口。

| 命令 | 输出 | 用途 |
| --- | --- | --- |
| `pnpm build` | `dist/win-unpacked/` | 正式版，编译、校验或启动失败即中止，不会退回源码打包 |
| `pnpm build:full` | `dist/win-unpacked/` | 跳过项目的原生扩展缓存，强制重新运行 Nuitka，成功后更新缓存 |
| `pnpm build:plain` | `dist/plain/win-unpacked/` | 仅供内部定位兼容性问题，包含业务源码，禁止交付 |

三条命令共用 `build/backend` 和 `out`，应依次运行。请勿单独运行 electron-builder 代替完整构建。

### 增量编译

`pnpm build` 默认复用本机上一次通过正式版校验的后端扩展。仅修改 Vue、样式或 Electron 代码时，日志应显示 `Native cache hit: skipping Nuitka and MSVC`，跳过临时编译环境、Nuitka 和该扩展的 C 编译与链接。每次仍重新组装 Python 运行时、复制资源、编译前端、打包并执行全部正式版校验。可选的 C++ 驱动和加速模块沿用原构建方式。

缓存位于项目的 `build/native-cache/`，只保留一份扩展、编译报告和摘要，不随发行包分发。生产 Python 源码、解释器、生产依赖清单、编译工具清单、编译脚本或已识别的编译选项发生变化时会重编。缓存缺件、摘要不符或报告覆盖不完整也会重编。后端仍为单个扩展，修改 Python 时由原有 C 编译缓存复用未变部分。

只使用本机可信的构建目录。更换工具链或需要排查缓存时使用 `pnpm build:full`，该命令仍允许编译器自身的缓存。`pnpm clean` 会清除项目缓存及已有构建输出。`pnpm build:plain` 不读写正式版缓存。

### 正式版校验

1. 在发行副本内核对已安装模块和仓库源文件。将后端生产模块编译为一个随 CPython 版本匹配的 `.pyd`，不编入开发登录模块。保留两个由构建生成的固定启动文件，兼容 `python -I -m zhuru_wave_backend`。标准库和第三方库仍可含 Python 源文件。
2. 压缩渲染资源，离线混淆主进程与预加载入口，保留预加载沙箱。从最终 EXE 回读五项开关，禁用 RunAsNode、Node 环境参数和命令行调试，启用 ASAR 完整性校验和仅加载 app.asar。
3. 检查 EXE 内嵌的 ASAR 摘要、逐文件及分块摘要、入口和原生扩展复制前后的摘要。拒绝业务源码、开发入口、非预期采集组件、源映射和调试符号。新增算法模块会自动纳入覆盖检查，新增非代码资源需要同步维护 `scripts/lib/compile-backend.py` 内的清单。
4. 对比编译前、编译后及最终包的模拟波形逐窗结果。验证角色权限、HTTP、WebSocket、未登录主界面、日志和进程退出。测试使用临时工位，不要求接入示波器。硬件采集仍需现场验收。

这些措施提高了分析和修改发行包的成本。ASAR 校验范围不包含外部 Python 运行时和厂商 DLL，构建时的摘要核对也不能代替数字签名或工位访问控制。

可在 [GitHub Actions](../.github/workflows/quality.yml) 查看自动化验证：
Python 测试、TypeScript、构建、打包的 Python 通信测试、打包的 Electron
通信和菜单测试、强制结束 Electron 后 Python 清理测试。

在 `refactor/waveform-data-pipeline` 分支上，可在提交说明中加入 `[build-check]` 触发 Windows 验证。该分支验证不上传软件包。主分支和拉取请求仍需完整回归通过后才上传。

## 5. 切换 Python 版本

先关闭单独运行的 Python 开发终端，再执行：

~~~powershell
pnpm python:use 3.11
pnpm python:info
pnpm dev
~~~

`python:use` 会**删除整个 `backend/.venv` 并重新创建环境**，
但不删除源码、用户数据、模型或 uv 缓存。
切回默认版本：

~~~powershell
pnpm python:use 3.12
~~~

依赖与锁文件的兼容性依然受实际 Python 版本和 Wheel 支持情况约束。

## 6. 什么时候算学会了这个样例？

- 能解释 Vue → Preload → Electron Main → FastAPI 的 HTTP 路径。
- 能解释 WebSocket 事件如何从 Python 返回 Vue。
- 能在 `api/` + `services/` 添加一个 API，并在 Vue 组件成功调用。
- 知道为什么开发版不杀后端、而绿色版退出时必须清理后端。
- 会运行 Python 测试和 TypeScript 检查，也会查看日志排错。
- 不依赖前述聊天记录，能独立添加、测试、打包一个小功能。

继续阅读：[uv 自动引导](uv-bootstrap.md) · [依赖管理](dependencies.md) · [目录约定](project-structure.md) · [通信协议](communication.md) ·
[业务扩展实战](extend-features.md) · [常见问题](troubleshooting.md)。
