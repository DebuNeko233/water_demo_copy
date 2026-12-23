# 依赖管理：不提交 lock 文件的模板模式

此仓库定位为可以直接复用的**起始模板**。按你的要求，优先使用 **兼容版本范围**，而不是把某次安装的全部间接依赖锁死并提交到 Git。

## 实际策略

| 部分 | 声明位置 | Lock 文件策略 | 安装方式 |
| --- | --- | --- | --- |
| Vue / Electron / Node 依赖 | `package.json` | **禁用** `pnpm-lock.yaml`（`pnpm-workspace.yaml` 中设置 `lockfile: false`） | `pnpm install` |
| Python 运行时依赖和测试依赖 | `backend/pyproject.toml` | 不提交 `backend/uv.lock`；uv 项目命令在本地**可能自动生成**，并由 `.gitignore` 忽略 | `uv sync --project backend` |
| Python 编译工具 | `backend/pyproject.toml` 的 `[dependency-groups].build` | 读取同一次构建生成的本地锁文件 | `pnpm build` 缓存未命中时自动安装至临时环境 |
| Python 解释器版本 | `backend/.python-version` | 与依赖锁文件无关 | `pnpm python:use 3.12` |
| 绿色软件 | `scripts/build.mjs` | 采用**构建时解析的依赖集合**；构建期间的 `uv.lock` 只用于保持同一次构建内的解析一致 | `pnpm build` |

`pnpm install` 不读取、也不生成 `pnpm-lock.yaml`。
`uv sync` / `uv run` / `uv export` 仍是 uv 的标准项目命令，会维护本地 `backend/uv.lock`；它不属于需要提交的源码。
如果要**连本地 uv.lock 都不生成**，就需要放弃 uv 的项目同步工作流，改用另一套 pip 接口；本模板没有这样做，以免破坏现有版本切换和打包。

### 后端编译环境

Nuitka 的版本只在 `build` 组中维护。普通 `uv sync --project backend` 和测试用的 `--group dev` 都不会安装该组。生产依赖仍包含波形压缩库 `zstandard`。

正式构建用 `uv export --locked --only-group build` 读取编译工具清单，清单参与缓存校验。需要重新编译时，脚本在临时目录创建独立虚拟环境，用 `uv pip sync` 安装这份清单。运行时校验会检查发行包可导入 `zstandard` 且不包含 Nuitka。

## 添加依赖

前端：

~~~powershell
pnpm add <package>
pnpm add -D <dev-package>
~~~

后端：

~~~powershell
uv add --project backend <package>
uv add --project backend --dev <test-package>
~~~

仅提交 `package.json` 或 `backend/pyproject.toml` 及代码修改。
日志、缓存、`node_modules`、`.venv`、本地 uv 锁文件不进入 Git。

## 升级到兼容范围内的新版

~~~powershell
pnpm update
uv lock --project backend --upgrade
uv sync --project backend --group dev

pnpm test:backend
pnpm typecheck
pnpm build
~~~

如果某个最新版修改了最低 Node/Python 版本或导致接口不兼容，就停留在已验证的版本范围，**不要无条件执行 `pnpm up --latest` 并直接发布**。

目前建议以 Node.js 22 为开发基线；Python 声明支持 3.10 及以上，但对自己要支持的目标版本仍应逐一运行测试。更新框架主版本时先看 `vue-tsc`、TypeScript、Vite 和 Electron 的兼容性。

## 不使用 lock 文件的代价

此策略适合快速创建新项目和试用较新的兼容依赖；但需要知道：

- 同一提交在不同日期解析到的补丁/次版本，**可能不同**。
- 离线重新安装不一定成功；它依赖本机已有缓存。
- 只运行测试不能证明未来所有未发布/新版依赖都兼容。
- 有供应链、审计和严格可复现要求的正式项目，应考虑恢复仓库级 lock 文件、依赖审计及发布时产物归档。

模板的 Git Tag 只能固定**源码**，不保证不带锁文件时每次重新构建出的二进制完全一致；如果需要长期保存一个稳定发行版本，应同时归档当时通过测试的构建产物。

## 测试门槛

`quality.yml` 每次在 Windows 和 Linux 重新解析依赖，验证后端接口、类型检查；Windows 还构建独立 Python 与 Electron 绿色软件、执行 HTTP/WebSocket/菜单/进程清理的完整测试。

## uv 如何安装？

开发机无需预装 uv：由 `scripts/uv-bootstrap.mjs` 先执行 `uv self version`，缺失时自动下载官方 uv 二进制到被 Git 忽略的 `.tools/uv/`。详情见 [uv 自动引导](uv-bootstrap.md)。目标电脑只运行内置 Python，不依赖 uv。

Windows 绿色包的 `scripts/verify-runtime.mjs` 根据构建清单的 `python_version` 检查对应主次版本的 CPython DLL（例如 3.13 → `python313.dll`），并以隔离模式核对实际解释器版本；指定补丁版本时也核对补丁版本。仍需通过原生扩展导入和 AVI/MP4 解码检查，不可通过复制或重命名其他版本 DLL 绕过。

构建时用 `sys.base_prefix` 定位真实解释器安装，通过 Windows GetModuleFileNameW 查询已加载的 CPython DLL；保留其相对目录，记录在清单 `python_dll`。在初次复制、依赖安装后和最终资源目录三个阶段检查 DLL，缺失或大小不一致时仅从已验证的同一 uv 安装恢复。最终隔离校验必须实际加载包内对应 DLL，而不是系统 PATH 中的 DLL。若源安装缺少文件，构建会明确报错，不会从其他 Python 安装中混用 DLL。

Windows 打包直接在 `build/backend` 组装独立 Python，避免在 Python 或 uv 刚退出后将整个运行时目录重命名造成 EPERM。每次构建先清除该生成目录（对短暂文件占用有限重试），复制缓存的解释器并安装正式依赖，写入清单后执行原有完整性校验。校验失败不会继续 Electron 打包。旧版本遗留的 `build/backend-staging` 不再使用；可在确认无进程占用后通过 `pnpm clean` 清除生成产物。无需清理 uv 缓存，也无需关闭系统安全软件。若目录仍被长期占用，关闭对应的开发/发行程序后重试。

即使从已激活 `backend/.venv` 的终端运行 `pnpm build`，发行版也必须选取 uv 管理的基础解释器。离线查找使用 `uv python find --system --managed-python --no-project --no-python-downloads <version>`；`--system` 排除虚拟环境，保留 uv 自定义安装目录与缓存。构建仍核对 `sys.prefix` 与 `sys.base_prefix`；失败时输出实际路径供排查。不要复制开发虚拟环境或绕过校验。
