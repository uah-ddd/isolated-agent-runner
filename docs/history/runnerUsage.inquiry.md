---
description: Module Runner 的安装、运行、新建模块、持久日志、模块调用、Git 发布和当前限制
version: 0.4.0
updated: 2026-10-05
inquiry_version: 4.0.1
format_version: 1
---

# Module Runner 使用与实现状态

已提供 Docker 命令执行器和本机 Codex 执行器，以及模块快照、公开产物读取和 Git 回收发布。项目所有者可通过 UI 或 CLI 新建具名模块；本机 Codex 使用本机已有配置访问模型。

## 启动与项目 · 问者: 使用者

- **visual-dashboard** 是否可以在本地 UI 中启动模块执行器、调度 Docker 后端、查看日志并发布候选？
  - 源: 用户要求可视化 UI，并能直接启动 subagent、调度 Docker。
  - 答: 观察——运行 python -m workspace_runner ui demo-project --open，在 http://127.0.0.1:8765 打开控制台。包含项目总览、模块文件、公开指南、任务筛选与详情。点击“启动 Agent”，选择模块及执行器；Docker 模式填写命令，本机 Codex 模式填写任务描述。任务由后台线程交给 Runtime.run。页面每 3 秒更新状态，任务详情显示日志和 Codex 最终回复；ready 候选可检查并发布或取消。这个 UI 是项目所有者的控制台，可以查看所有模块正式文件。
    当前加载最新后端的地址为 http://127.0.0.1:8766，运行日志入口为 http://127.0.0.1:8766/#logs。默认端口仍是 8765，可用以下命令显式启动到 8766：
    ```powershell
    python -m workspace_runner ui demo-project --port 8766 --open
    ```
  - 据: workspace_runner/web.py § Dashboard.submit、make_server · 实现 · 已观察 — 本地 HTTP 入口、后台调度和项目数据 API。
    快照: 0.1.0 UI 增量，绑定 127.0.0.1；2026-10-04 Asia/Shanghai。
  - 据: workspace_runner/static/app.js § openLaunch、refreshJob · 实现 · 已观察 — 启动表单、任务详情、发布与日志轮询。
    快照: 本地静态 HTML/CSS/JS，无前端构建依赖；2026-10-04 Asia/Shanghai。
  - 验: tests/test_web.py 的 4 项 HTTP 测试通过；tools/check_ui.py 在 Microsoft Edge 中实际点击启动、读取容器日志并发布任务 a42addae94f04d86a77cbb1fc0523c4d，最终状态 completed；同时验证文件、指南及 390px 手机布局，JavaScript 错误为零。结果记录在 verification/ui-browser-results.json。
  - 状态: 通过

- **local-codex** 是否可以从 UI 启动本机已安装的 Codex CLI，以模块副本为工作目录，继承本机模型配置并返回事件日志、最终回复和 Git 候选？
  - 源: 用户要求 UI 连接本地机器的 Codex；OpenAI Docs [非交互执行](https://learn.chatgpt.com/docs/non-interactive-mode) 提供 CLI 参数与 JSON 事件流依据。
  - 答: 观察——启动面板选择“本机 Codex”，填写任务描述与可选模型名，模型留空继承用户配置。宿主通过 codex exec --json --ephemeral --sandbox workspace-write --skip-git-repo-check 启动，以 stdin 传递任务文本，不经过命令 shell；凭据由 CLI 自行读取，UI 不显示或复制凭据。复制本模块与允许公开指南到临时目录，收集成功结果后仍走原有候选、检查和 Git 发布流程。发布前的项目检查继续使用 Docker。CLI 登录状态与自定义 provider 是否可用并不等价，未登录不会自动禁止启动。可通过宿主 MODULE_RUNNER_CODEX 指定原生可执行文件。
  - 据: workspace_runner/codex_local.py § find_codex、LocalCodexSandbox · 实现 · 已观察 — 原生 CLI 查找、工作副本、进程执行、日志与回收。
    快照: 2026-10-04 Asia/Shanghai，codex-cli 0.160.0，本机已有自定义 provider 配置。
  - 据: workspace_runner/runtime.py § Runtime.run · 实现 · 已观察 — backend=codex-local 分支共用模块租约、输入收据和候选生成。
    快照: UI 增量，本机运行不要求先启动 Docker，但发布检查需要 Docker；2026-10-04 Asia/Shanghai。
  - 验: 本机真实任务 6c261240ff5e4fa6aa515867c946e871 成功返回 LOCAL_CODEX_CONNECTED，随后取消此探测候选；6 项适配器测试及 5 项 HTTP 测试通过。通过 UI 启动真实任务 51f272d09ca6427086a74dcc267bddaf，Codex 创建 identity/uiCodexProof.txt，内容为 FROM_UI_LOCAL_CODEX，随后实际通过 Docker 校验并 Git 发布，最终 completed；详情与 390px 手机布局没有 JavaScript 错误。结果见 verification/codex-ui-browser-results.json。
  - 状态: 通过

- **local-read-isolation** 本机 Codex 的文件读取范围是否与 Docker 模式达到相同的强制隔离？
  - 源: 原始设计要求仅允许看到本模块和公开指南；当前增加本机执行器后的能力边界。
  - 答: 观察——未达到相同保证。本机模式使用 Codex workspace-write 沙箱及独立模块副本，限制主要针对写入；用户配置的工具、MCP 与宿主文件读取能力不具有 Docker 容器的相同隔离。需要原设计的严格读取隔离时选择 Docker 模式。两种模式在 UI 中明确区分，不启用绕过审批与沙箱的危险参数。
  - 据: workspace_runner/codex_local.py § build_command · 证据 · 已观察 — 明确 workspace-write 与 approval_policy=never，未使用绕过沙箱参数。
    快照: 2026-10-04 Asia/Shanghai，本机 Codex 模式。
  - 状态: 未通过

- **requirements** 在 Python 3.11 及以上、Git 和 Linux Docker 可用且已有包含 Python 的可信镜像时，是否可以不安装第三方 Python 依赖直接运行 CLI？
  - 源: 第一阶段实现选择。
  - 答: 观察——在源码根目录运行以下命令；当前机器已拉取 python:3.12-alpine。自定义镜像必须预装 Python 和需要的 agent/工具；配置镜像是宿主管理者权限。
    ```powershell
    python -m workspace_runner doctor
    docker pull python:3.12-alpine
    python -m workspace_runner --help
    ```
  - 据: workspace_runner/cli.py § main · 实现 · 已观察 — CLI 入口和环境检测。
    快照: 0.1.0，源码模块入口 python -m workspace_runner；2026-10-04 Asia/Shanghai。
  - 验: 本机实际执行 doctor，返回 Git 2.52.0 和 Linux Docker 可用；CLI 帮助列出命令。
  - 状态: 通过

- **managed-project** init 是否只在空目录创建受运行器管理的独立 Git 项目，并保留具名模块和根目录公开指南的结构？
  - 源: 用户要求模块目录就是正式产物归属地。
  - 答: 观察——以下命令创建一个新项目；现有 demo-project 已有演示结果，不要在该非空目录再次 init。
    ```powershell
    python -m workspace_runner init my-project --modules identity orders
    ```
    ```text
    my-project/
    ├─ runner.json
    ├─ identity.inquiry.md
    ├─ identity/
    │  ├─ interface.inquiry.md
    │  ├─ dependencies.inquiry.md
    │  ├─ catalog.json
    │  └─ private.txt
    ├─ orders.inquiry.md
    └─ orders/
       ├─ interface.inquiry.md
       ├─ dependencies.inquiry.md
       ├─ catalog.json
       └─ private.txt
    ```
    private.txt 是隔离演示标记。运行日志、输入清单、候选结果与 SQLite 状态保存在项目 .git/module-runner 中，不复制到容器。
  - 据: workspace_runner/project.py § init_project · 实现 · 已观察 — 创建项目、初始提交与示例契约。
    快照: 0.1.0，默认模块 identity/orders；2026-10-04 Asia/Shanghai。
  - 验: 已实际创建 demo-project；初始版本和两次成功演示发布均可在其 Git 历史查看。
  - 状态: 通过

- **module-configuration** 模块是否通过 runner.json 明确容器镜像、允许读取的模块指南和发布前检查命令？
  - 源: 推断——权限和检查必须由受信配置明确提供。
  - 答: 观察——配置文件采用 JSON，代替初稿的 YAML，以保持标准库实现。每个模块至少配置一条检查命令；模块名固定映射到同名目录和同名 .inquiry.md。宿主修改配置后需自行提交 Git；未提交修改会阻止任务启动与发布。
    ```json
    {
      "formatVersion": 1,
      "modules": {
        "orders": {
          "image": "python:3.12-alpine",
          "readableModules": ["identity"],
          "checks": [["python", "checks.py"]]
        },
        "identity": {
          "image": "python:3.12-alpine",
          "readableModules": ["orders"],
          "checks": [["python", "checks.py"]]
        }
      }
    }
    ```
    上面的 checks.py 是自定义项目示意，需实际提供；init 生成的示例使用内联 JSON 契约检查，不依赖该文件。
  - 据: workspace_runner/core.py § parse_config · 实现 · 已观察 — 校验模块名、图像名、可读模块和检查命令。
    快照: 0.1.0，formatVersion=1；2026-10-04 Asia/Shanghai。
  - 验: demo-project 的 runner.json 已被成功执行任务读取；容器执行、允许的公开产物读取和配置检查命令均实际完成，任务记录见 run-command。
  - 状态: 通过

## 运行日志 · 问者: 使用者、模块维护者

- **persistent-log-page** 是否能在“运行日志”页面筛选历史任务，按来源查看持久日志，分页、搜索当前页、跟随末尾并下载完整资料？
  - 源: 用户要求日志系统和相关页面。
  - 答: 观察：左侧选择“运行日志”，或在任务详情点击“查看全部日志”。页面支持模块、执行器、状态和任务关键词筛选；选择任务后切换 agent.log、check-N.log、runner.log 等来源。默认每 3 秒刷新尾页；关闭跟随可翻阅前页，关闭自动刷新后可手动刷新。搜索只针对已加载页；下载图标取得请求开始时的完整已保存来源，不限于当前 64000 字节页。
  - 据: workspace_runner/static/app.js § logsPage、refreshLogsPage、renderLogContent、openLogs · 实现 · 已观察：筛选、来源、分页、搜索、刷新和下载入口。
    快照: logs 导航，logPageSize=64000；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/web.py § /api/logs、/api/log、/api/log-download · 实现 · 已观察：任务索引、字节分页和附件下载。
    快照: 页面读取不查询 Docker；2026-10-05 Asia/Shanghai。
  - 据: tools/check_logs_ui.py § main；verification/log-ui-browser-results.json § checks、pageErrors、fixtures · 验证 · 已观察：实际浏览器完成筛选、来源、分页、页内搜索、完整下载、错误恢复、任务入口、手机布局和服务重启检查。
    快照: 12 项检查通过，pageErrors=[]，1440×1000 与 390×844；Python 子进程替换 Codex CLI，无模型或 Docker 调用；2026-10-05 Asia/Shanghai。
  - 验: 主 agent 实际运行浏览器检查，389628 字节归档下载与原文件一致；追加夹具验证自动刷新开关及手动刷新，首页刷新后位置不变，迟到来源/筛选响应不覆盖当前结果。下载期间并发追加尚未单独检查。详细问题和边界见 logSystem.inquiry.md。
  - 状态: 通过

- **persistent-log-storage** 已保存的原始输出和生命周期记录是否留在项目 .git/module-runner，读取页大小不会截断保存内容，且旧资料与保留策略的限制已明确？
  - 源: 推断：查看日志必须能区分归档和页面显示。
  - 答: 观察：任务及检查日志保存在 jobs/任务编号，生命周期变化保存到 state.sqlite3 的 job_events；runner.log 为事件文本的虚拟导出。新增 Docker 采集直接附加容器输出到宿主日志，本机 Codex 继续保存原始 JSONL 与最终回复。64 KB 是默认显示页，不是归档上限；完整下载固定请求开始时的长度。旧 Docker 已截掉的前缀不能恢复；没有事件的旧任务只显示 legacy 状态快照。当前没有日志自动轮转、删除或磁盘配额。
  - 据: workspace_runner/core.py § Store.put、events；workspace_runner/task_logs.py § TaskLogs；workspace_runner/sandbox.py § DockerSandbox.execute · 实现 · 已观察：状态归档、读取范围与新输出采集。
    快照: jobs+job_events，Docker attach 输出独立于 local 驱动旋转；2026-10-05 Asia/Shanghai。
  - 据: verification/log-test-results.txt § LocalCodexTests、DockerLogTests、TaskLogTests、DashboardTests；verification/log-ui-browser-results.json § serverRestartPersistence · 验证 · 已观察：本机输出清理后保留、大归档分页、事件重载、旧库升级及 HTTP 下载通过，Docker 附加分支只用本地替身。
    快照: 完整回归 69 项、74.177 秒、54 通过/15 跳过、退出码 0；2026-10-05 Asia/Shanghai。
  - 验: 归档、事件、UTF-8、legacy 和 HTTP 检查通过，浏览器重启后输出及事件不丢失。Docker daemon 当前不可用，新增真实容器完整采集仍未证实，历史 Docker 测试不替代它；详见 logSystem.inquiry.md#docker-output-capture。
  - 状态: 通过

## 新建模块 · 问者: 项目所有者

- 据 [create-module-template, create-module-validation, create-module-clean-project, create-module-recovery, create-module-active-recovery, create-module-in-flight-task]: tests/test_modules.py § ModuleCreationTests · 验证 · 已观察 — 使用临时受管理项目验证模块登记、权限、文件保护、恢复与旧候选合并；旧候选测试替换实际 Codex 执行和 Docker 检查。
  快照: 最终 14 项 ModuleCreationTests；2026-10-05 Asia/Shanghai。
- 据 [create-module-template, create-module-permissions, create-module-validation, create-module-clean-project, create-module-recovery, create-module-in-flight-task]: verification/test-results.txt § ModuleCreationTests 与测试汇总 · 证据 · 已观察 — 主 agent 实际执行 python tools/run_tests.py --docker 的成功记录。
  快照: 42 项测试、186.986 秒、OK；2026-10-05 Asia/Shanghai，后续增量边界测试另记。
- 据 [create-module-recovery, create-module-active-recovery, create-module-in-flight-task]: verification/module-test-results.txt § 测试列表与汇总 · 证据 · 已观察 — 审阅者实际运行最终模块测试，含恢复时独立编辑与旧候选权限收缩、执行配置改变等边界。
  快照: python -m unittest discover -s tests -p test_modules.py -v，14 项、42.484 秒、退出码 0；2026-10-05 Asia/Shanghai。

- **create-module-ui** 在现有受管理项目的 UI 中，是否可以提交新模块名称、可选职责、Docker 镜像及调用权限，并在建立完成后从模块列表选择 Docker 或本机 Codex 执行器启动新模块任务？
  - 源: 用户要求“我们需要允许新的 agent 模块的建立”。
  - 答: 观察——点击“新建模块”，填写名称和职责，调整镜像与调用范围，再点击“建立模块”。UI 提交后台操作后进入模块页，每 3 秒刷新列表；完成提示为“模块已建立，可以启动 Agent”。新模块也会进入“启动 Agent”的工作区下拉列表。建立模块是项目管理操作，不启动 agent 或 Docker 容器；实际任务在建立后单独启动。
  - 据: workspace_runner/static/app.js § openCreateModule、create-module-form submit、refresh、openLaunch · 实现 · 已观察 — 建立表单、异步状态和启动列表使用最新项目模块。
    快照: 新建模块 UI 增量；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/web.py § Dashboard.submit · 实现 · 已观察 — create-module 返回 operationId，并由后台线程调用 Runtime.create_module。
    快照: action=create-module，后台状态 running/completed/failed；2026-10-05 Asia/Shanghai。
  - 据: verification/module-ui-browser-results.json § creationJob、runJob、state、checks、javascriptErrors · 证据 · 已观察 — 记录实际 UI 建立、启动新模块 Docker 任务和发布成功。
    快照: Microsoft Edge，1440px 与 390px 视口；2026-10-05 Asia/Shanghai。
  - 验: 主 agent 实际运行 tools/check_module_ui.py，通过 UI 建立 payments，管理任务 772697f11c2347e9b259ec501a86c251；选择本机 Codex 后任务输入可见，再用 Docker 更新 catalog 并手动发布任务 412bcb5c48a342efbfab96fb6adc8ff0，状态 completed，提交 c6c2b428c1eafab326a9b2a3533665724d8d947e。模块列表、启动选项、桌面与 390px 手机布局通过，JavaScript 错误为空；结果见 verification/module-ui-browser-results.json。
  - 状态: 通过

- **create-module-template** 新模块建立完成后，是否同时具备本模块目录、内部调用指南、依赖记录、空 catalog 产物、同内容的根目录公开指南和 runner.json 登记，并以同一 Git 提交对外生效？
  - 源: 用户要求模块目录为正式产物地址，同时维护内部与根目录两份调用指南。
  - 答: 观察——新模块以接口版本 1.0.0 起步，公开 catalog 对应 catalog.json；初始产物为 {"module":"模块名称","items":[]}。默认检查确认 module 值和 items 数组，建立模板不添加 private.txt 演示标记。模块职责存入调用指南的 description。
    ```text
    my-project/
    ├─ runner.json
    ├─ payment.inquiry.md
    └─ payment/
       ├─ interface.inquiry.md
       ├─ dependencies.inquiry.md
       └─ catalog.json
    ```
  - 据: workspace_runner/project.py § guide、module_spec、module_template · 实现 · 已观察 — 生成初始契约、依赖记录、产物及检查命令。
    快照: module_template 返回三个内部文件，catalog 初始 items=[]；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/runtime.py § Runtime.create_module · 实现 · 已观察 — 候选同时包含新增模块、根目录指南和配置，以 project-admin 任务发布。
    快照: state preparing/validating/publishing/completed；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/repository.py § Repository.registry_candidate · 实现 · 已观察 — 保留已有树条目，仅新增本模块内容并更新 runner.json。
    快照: 使用独立 registry.index；2026-10-05 Asia/Shanghai。
  - 验: tests/test_modules.py 的 test_creation_publishes_complete_module_and_permissions 已通过，核对完整模板、双方权限、原有文件未变和干净目录；真实 UI 同样确认内外指南一致、初始 catalog、无 private.txt 及原工作区内容未变。结果见 verification/test-results.txt、verification/module-ui-browser-results.json。
  - 状态: 通过

- **create-module-permissions** UI 新建表单是否默认允许新模块读取全部现有模块的公开指南，同时允许全部现有模块调用新模块，并可分别缩小这两个方向的权限？
  - 源: 推断——新模块加入原有平级协作结构，需要独立设置调用方和提供方的可见范围。
  - 答: 观察——“此模块可以调用”默认全选现有模块，可逐个取消；“允许现有模块调用此模块”默认开启，关闭后不增加现有模块的权限。两者都只影响 runner.json 的 readableModules，不授予其他模块内部目录读取权。新模块的 Docker 镜像默认沿用项目首个模块镜像，项目未提供时采用 python:3.12-alpine。
  - 据: workspace_runner/static/app.js § openCreateModule、create-module-form submit · 实现 · 已观察 — 全选现有模块、镜像默认值和 exposeToAll 勾选状态。
    快照: 首次打开表单时默认双向公开指南可见；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/runtime.py § Runtime.create_module · 实现 · 已观察 — 设置新模块 readableModules，expose_to_all 开启时向全部现有模块追加新名称。
    快照: 新增权限为公开模块级名单；2026-10-05 Asia/Shanghai。
  - 验: 2026-10-05 本 agent 在真实 Edge 打开新建表单，确认可读模块数量与项目模块数量相同且全部勾选、对外开放开启、镜像继承首模块；输出 PASS。主 agent 的真实 UI 建立只依赖 identity 的 payments，确认全部已有模块获得 payments 可见权限。test_private_module_does_not_expand_existing_permissions 测试关闭对外开放时不扩权。结果见 verification/module-ui-browser-results.json、verification/test-results.txt；默认表单断言结果记录于本问题。
  - 状态: 通过

- **create-module-cli** 是否可以通过 create-module CLI 为现有项目建立模块，使用 --readable 指定新模块可调用对象，并用 --private 阻止自动向现有模块开放？
  - 源: 推断——UI 以外需要相同的可重复项目管理入口。
  - 答: 观察——以下命令显式允许 payment 读取 identity 和 orders 的公开指南。CLI 未指定 --readable 时，新模块的可读名单为空；未指定 --private 时，现有模块都会获得新模块公开指南的读取权限。CLI 默认镜像固定为 python:3.12-alpine，可用 --image 修改。
    ```powershell
    python -m workspace_runner create-module my-project payment --description "处理支付订单与退款" --readable identity orders
    python -m workspace_runner create-module my-project internalTools --private --image python:3.12-alpine
    ```
  - 据: workspace_runner/cli.py § parser、main · 实现 · 已观察 — create-module 参数和 Runtime.create_module 调用。
    快照: --readable nargs=* 默认空列表，expose_to_all=not args.private；2026-10-05 Asia/Shanghai。
  - 验: 2026-10-05 本 agent 通过 subprocess.run 在 TemporaryDirectory 创建 identity/orders 项目，实际执行上述两种 create-module 参数组合。两条退出码均为 0、任务均 completed；payment 可读 identity/orders 且对现有模块开放，internalTools 可读名单为空且未加入现有模块权限；内外指南、依赖记录和 catalog 均核对成功。执行输出 result=passed、createModuleCli=2、defaultVisibility=expanded、privateVisibility=preserved、guides=synchronized，结果记录于本问题。
  - 状态: 通过

- **create-module-validation** 新模块名称是否限定为小写字母开头、其后仅英文字母或数字、长度 1–64，并在大小写不敏感的名称重复、目标目录或公开指南已存在、描述超过 500 字符或所选调用模块不存在时拒绝建立且保留原文件？
  - 源: 用户要求具名模块；推断——名称同时构成目录和公开指南地址，需要防止覆盖和歧义。
  - 答: 观察——例如 payment、userProfile 有效，含连字符、下划线、空格或中文的名称无效。UI 提供名称格式、长度和重复提示，运行器再次校验。镜像还要通过 runner.json 的镜像名校验；依赖名单必须是无重复的已存在模块名数组。
  - 据: workspace_runner/static/index.html § create-module-name、create-module-description · 实现 · 已观察 — 表单长度及格式约束。
    快照: pattern=[a-z][a-zA-Z0-9]*、maxlength=64/500；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/static/app.js § create-module-form submit · 实现 · 已观察 — 客户端名称格式和重复提示。
    快照: 对已有名称按 toLowerCase 检查重复；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/runtime.py § Runtime.create_module · 实现 · 已观察 — 校验名称、目标地址、描述和调用名单。
    快照: 名称正则 [a-z][a-zA-Z0-9]{0,63}、重复名称 casefold；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/core.py § parse_config · 实现 · 已观察 — 校验新增模块的镜像名及完整配置。
    快照: 镜像正则 [a-zA-Z0-9][a-zA-Z0-9_./:@-]*；2026-10-05 Asia/Shanghai。
  - 验: test_invalid_or_duplicate_creation_preserves_head、test_existing_empty_directory_is_not_overwritten 通过，覆盖已有名称、非法路径、65 字符名称、空镜像、未知或重复依赖、501 字符描述以及空目录保护。真实 UI 与 API 均拒绝 payments 重复名称，HEAD 未变。结果见 verification/test-results.txt、verification/module-ui-browser-results.json。
  - 状态: 通过

- **create-module-clean-project** 项目含未提交、未跟踪或忽略文件，或有待恢复的发布时，新建模块是否停止并保留当前项目，不直接覆盖或自动提交独立编辑？
  - 源: 推断——新建模块会更改项目配置与 Git 正式目录，需要沿用发布保护。
  - 答: 观察——建立前持有项目锁，并检查待恢复发布及 Git 干净状态；成功时自动提交新增模块和配置。项目被外部改动时，操作报错。
  - 据: workspace_runner/runtime.py § Runtime.create_module · 实现 · 已观察 — 复用项目锁、待恢复检查与脏目录保护。
    快照: 发布前再次检查 clean 与 HEAD；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/repository.py § Repository.clean · 实现 · 已观察 — 将未跟踪与忽略文件也列入干净状态检查。
    快照: status --untracked-files=all --ignored=matching；2026-10-05 Asia/Shanghai。
  - 验: test_dirty_project_is_preserved 已通过，存在独立 user-edit.txt 时拒绝建立，文件内容与 HEAD 不变且不生成新模块；脏目录发布保护由原有 test_dirty_checkout_never_overwritten 覆盖。结果见 verification/test-results.txt。
  - 状态: 通过

- **create-module-recovery** 新模块发布在更新 Git 引用前或同步目录阶段中断时，是否能恢复到配置、内外指南和模块文件一致的完成状态，而不重复发布或覆盖独立编辑？
  - 源: 推断——新建模块需要沿用已有 Git 发布中断恢复机制。
  - 答: 观察——管理任务进入 needs_recovery，可在任务详情点击“恢复模块建立”，或执行 python -m workspace_runner recover my-project JOB_ID。恢复校验当前分支、发布意图与文件状态，不能确定独立编辑安全时保留文件并报错。
  - 据: workspace_runner/runtime.py § Runtime.record_failure、Runtime.recover · 实现 · 已观察 — 发布中失败归类为 needs_recovery，并校验分支和意图提交后恢复目录。
    快照: 新建模块的 resources=[]，恢复不创建容器；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/static/app.js § refreshJob · 实现 · 已观察 — project-admin 任务仅在 needs_recovery 显示“恢复模块建立”。
    快照: 管理任务完成后可查看模块或启动 Agent；2026-10-05 Asia/Shanghai。
  - 验: 最终 14 项模块测试实际通过。test_interrupted_registration_can_recover 和 test_interrupted_registration_before_ref_update_can_recover 分别注入目录同步与引用更新前中断，恢复后 completed、配置和指南一致、项目干净；test_registration_recovery_before_ref_update_preserves_user_edit 与 test_registration_recovery_after_ref_update_preserves_user_edit 确认两阶段独立编辑均被保留，冲突未解决前保持 needs_recovery。结果见 verification/module-test-results.txt。
  - 状态: 通过

- **create-module-active-recovery** 新模块建立仍在执行时，恢复操作是否无法抢占该模块、取消活跃建立任务或改变其状态？
  - 源: 推断——避免运行中建立任务与人工恢复竞争，需明确任务所有权。
  - 答: 观察——建立过程同时持有模块锁和项目锁；恢复操作需要取得同一模块锁，活跃建立时返回资源占用错误。
  - 据: workspace_runner/runtime.py § Runtime.create_module、Runtime.recover · 实现 · 已观察 — 两入口使用同一模块锁保护任务所有权。
    快照: create_module 使用 with self.module_lock(module), self.project_lock()；2026-10-05 Asia/Shanghai。
  - 验: test_recovery_cannot_preempt_active_registration 在 preparing 候选生成期间触发 recover，确认资源占用错误、原状态不变，随后正常完成并同步正式目录。结果见 verification/module-test-results.txt。
  - 状态: 通过

- **create-module-in-flight-task** 新模块登记仅增加模块或公开指南读取权限、旧模块的执行配置和原有依赖未改变时，登记前已运行或已就绪的旧任务是否仍可正常发布，同时保留新模块及其配置？
  - 源: 推断——允许项目持续增加模块时，独立模块工作不应因单纯增量登记而失效。
  - 答: 观察——发布旧任务使用最新配置，只允许其原有 readableModules 的集合扩大；镜像、检查命令等执行配置必须相同，原可读权限不能减少。旧任务曾可见的依赖指南或输入产物改变时，仍会报冲突并要求重跑。新增模块的指南不会补进已经启动的旧快照。Git 三方合并保留新增模块与 runner.json，仅回收旧任务所属模块的变化。
  - 据: workspace_runner/runtime.py § Runtime._publish · 实现 · 已观察 — 比较本模块执行配置、原权限子集和启动时可见指南，沿用产物摘要检查。
    快照: 增量模块与 readableModules 扩大可发布；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/repository.py § Repository.integrate · 实现 · 已观察 — 三方合并当前项目与旧候选，并核对最终变化只属于旧任务模块。
    快照: current!=base 使用 merge-tree；2026-10-05 Asia/Shanghai。
  - 验: test_existing_candidate_can_publish_after_new_module 已通过，保留 orders 旧候选后建立 payments，再发布 orders，确认旧任务内容与新模块、配置保留。test_old_candidate_rejects_removed_read_permission、test_old_candidate_rejects_changed_image、test_old_candidate_rejects_changed_checks 均通过，确认权限减少或执行配置改变时拒绝发布，旧候选保留、正式 HEAD 和已有编辑不变。旧候选测试替换 Codex 执行和 Docker validate，仅证明登记后的候选合并和配置门禁；原有真实 Docker 发布由其他测试及浏览器验证覆盖。结果见 verification/module-test-results.txt。
  - 状态: 通过

## 执行与发布 · 问者: 模块维护者

- **run-command** 命令是否从本模块目录启动，成功时形成可检查的 Git 候选，并仅在指定 publish 后更新正式项目？
  - 源: 用户要求先在沙箱工作，完成后用 Git 回收。
  - 答: 观察——命令文件是 JSON 字符串数组，避免跨 PowerShell、Docker 和容器 shell 的多层转义。例子中用 Python 脚本作为确定性执行适配器。
    ```powershell
    python -m workspace_runner run my-project orders --command-file examples/updateOrders.json
    python -m workspace_runner status my-project
    python -m workspace_runner publish my-project JOB_ID
    ```
    希望任务成功后立即检查并发布时：
    ```powershell
    python -m workspace_runner run my-project orders --command-file examples/updateOrders.json --publish
    ```
    未指定 --publish 的任务停留在 ready，并继续占有该模块的候选名额。可用 git -C my-project show refs/module-runner/jobs/JOB_ID 查看候选。模块任一时刻只有一个未处理任务，不同模块可并行执行，发布按项目串行。
  - 据: workspace_runner/runtime.py § Runtime.run、Runtime.publish · 实现 · 已观察 — 快照执行、候选生成与发布。
    快照: 0.1.0，image 解析并固定到镜像 ID；2026-10-04 Asia/Shanghai。
  - 验: demo-project 任务 d7ef0eec490f4e848d430e040e54db27 已完成；其检查日志位于项目 .git/module-runner/jobs/该任务编号/check-0.log，正式 Git 提交为 04c90af6c3bce699ea7b2d0e98b8525c886c56d5。
  - 状态: 通过

- **sandbox-boundary** 在本版本威胁模型内，任务是否只能修改本模块副本，无法读取其他模块私有目录、宿主 Git 或任意外网？
  - 源: 用户要求 agent 的可见范围由运行器控制。
  - 答: 观察——每任务使用两个新 Docker 卷：可写模块副本、只读公开指南。容器非 root，根文件系统只读，无宿主目录与 Docker socket 挂载，network=none。任务获得 /tmp 与 /home/agent 临时空间。该隔离依赖可信宿主、可信配置/镜像和 Docker；本测试不证明抵抗内核漏洞。
  - 据: workspace_runner/sandbox.py § DockerSandbox.prepare、DockerSandbox.execute · 实现 · 已观察 — 装配权限和容器限制。
    快照: 0.1.0，Docker 29.8.1 Linux 后端；2026-10-04 Asia/Shanghai。
  - 验: tests/test_docker.py 的 test_isolation_and_publication 在真实容器内探测私有目录、Git、socket、只读指南、根目录写入和外网连接；结果见 verification/test-results.txt。
  - 状态: 通过

- **scoped-recovery** 文件路径、类型和大小是否在回收时检查，并且正式项目的未提交修改、Git 合并冲突和检查失败均不会被直接覆盖？
  - 源: 用户要求只回收所属模块及其公开指南。
  - 答: 观察——运行器按初始提交生成候选，用三方合并整合，核对实际变化范围，再在独立容器执行配置检查。符号链接、硬链接、特殊文件、大小写路径冲突、路径穿越和若干凭据/缓存路径被拒绝。失败保留日志及已生成候选，不自动重试任意任务。
  - 据: workspace_runner/repository.py § Repository.candidate、Repository.integrate · 实现 · 已观察 — 构造候选并限制最终变化范围。
    快照: 0.1.0，临时 Git index，不使用共享暂存区；2026-10-04 Asia/Shanghai。
  - 验: tests/test_core.py 的合并、冲突、未提交保护测试及 tests/test_docker.py 的链接和失败校验测试；结果见 verification/test-results.txt。
  - 状态: 通过

- **job-recovery** 就绪候选是否可取消，且 Git 引用更新后目录尚未同步的中断是否能恢复而不重复发布或覆盖独立编辑？
  - 源: 推断——需要管理未完成任务与部分发布状态。
  - 答: 观察——cancel 仅取消 ready 候选。活动 CLI 可用 Ctrl+C 中断，随后通过 recover 清理遗留资源；仍活跃的运行器持有模块锁，恢复操作无法抢走任务。needs_recovery 会阻止新任务，直到正式目录与发布提交一致。无法判定的外部修改保留并报错。
    ```powershell
    python -m workspace_runner cancel my-project JOB_ID
    python -m workspace_runner recover my-project JOB_ID
    ```
  - 据: workspace_runner/runtime.py § Runtime.recover、Runtime.cancel · 实现 · 已观察 — 持久化发布意图、恢复与候选取消。
    快照: 0.1.0，文件锁与 SQLite 任务状态；2026-10-04 Asia/Shanghai。
  - 验: Git 恢复与用户编辑保护、完整运行器发布中断注入、重复恢复及候选取消测试均通过；结果见 verification/test-results.txt。
  - 状态: 通过

## 模块调用与兼容 · 问者: 调用方 agent

- **public-artifact** 第一版是否可以按公开模块和产物标识取得副本，且不开放提供模块的内部目录？
  - 源: 用户要求只按公开指南调用。
  - 答: 观察——第一版仅实现公开文件读取。宿主可用 read 查看含 Base64 内容和来源收据的 JSON；run --input 在启动前将公开产物复制到本模块 inputs/提供模块/产物标识。调用方在自己的 dependencies.inquiry.md 记录用途，运行器管理 dependencyReceipts.json。
    ```powershell
    python -m workspace_runner read my-project orders identity:catalog
    python -m workspace_runner run my-project orders --command-file examples/consumeIdentity.json --input identity:catalog --publish
    ```
    run --input 是受信宿主入口；目前没有向容器开放动态调用服务，也没有让容器调用这些宿主 CLI。文件副本在工作期间可被尝试修改，但回收会核对摘要并拒绝被改动的输入；刷新已有输入需再次指定 --input。
  - 据: workspace_runner/runtime.py § Runtime.artifact、Runtime.run · 实现 · 已观察 — 权限检查、产物解析、复制与来源收据。
    快照: 0.1.0，公开产物类型为文件；2026-10-04 Asia/Shanghai。
  - 验: demo-project 任务 928bfecd0cf2483db4492a3702511a7b 已成功消费 identity:catalog，发布提交 8122d18aa6c214bf4bbae13337ce2bef38708206；收据保存在 demo-project/orders/dependencyReceipts.json。
  - 状态: 通过

- **interface-compatibility** 内外指南是否同次发布，且本版本是否拒绝已公开产物的删除、改名、路径变更和主版本变更？
  - 源: 用户要求内部、外部两份指南和兼容更新。
  - 答: 观察——内部 interface.inquiry.md 含唯一 runner-interface JSON 代码块，字段为 module、version、artifacts。外部指南由运行器复制生成；Markdown 链接限制为 module:、锚点或 Web URL，以避免复制后相对路径改变。产物契约有变化需提升版本。兼容检查目前覆盖结构加项目配置的检查命令，不能证明任意语义变化兼容。读取过的其他模块公开指南变化时采用保守策略，拒绝旧候选发布并要求重跑。
  - 据: workspace_runner/core.py § interface_contract、validate_interface · 实现 · 已观察 — 契约解析及兼容门禁。
    快照: 0.1.0，保持同一主版本与旧产物映射；2026-10-04 Asia/Shanghai。
  - 验: 契约删除拒绝测试、演示内外指南同步和依赖变化测试，结果见 verification/test-results.txt。
  - 状态: 未证实

## 当前边界与后续 · 问者: 项目所有者

- **repeat-tests** 是否可用单条命令重跑代码测试和真实容器测试，并生成 UTF-8 测试结果文件？
  - 源: 推断——交付需要可重复验证。
  - 答: 观察——从源码根目录执行 python -X utf8 tools/run_tests.py --docker；省略 --docker 时 Docker 测试会跳过，不代表隔离已经验证。结果写入 verification/test-results.txt，会覆盖上一次同名报告。
  - 据: tools/run_tests.py § 主入口 · 验证 · 已观察 — 加载 unittest 用例并同时输出到终端和文件，以测试结果设置退出码。
    快照: 0.1.0，使用 python:3.12-alpine 已存在镜像；2026-10-04 Asia/Shanghai。
  - 验: 现存历史 verification/test-results.txt 记录 42 项测试、186.986 秒、OK，含当时真实 Docker 验证。本轮以 inline unittest discovery 执行并另存 verification/log-test-results.txt，69 项中 54 项通过、15 项真实 Docker 跳过，74.177 秒、退出码 0；没有覆盖历史报告。
  - 状态: 通过

- **resource-limits** 当前版本的容器与输出预算、Git 管理范围和磁盘限制分别是什么？
  - 源: 现有实现的可用范围。
  - 答: 观察——执行容器为 1 CPU、256 MiB 内存、128 进程；默认任务期限 120 秒，可设 0 到 3600 秒之间。单文件 4 MiB、单次文件集合 32 MiB、1000 文件；完整项目 Git 快照也受该预算约束。当前只管理本地新建项目，不自动导入已有项目、推送远端或管理 Git LFS。Docker 卷尚未配置硬磁盘配额，输出预算在回收时执行，不能阻止运行期间写满 Docker 磁盘。Docker 自身 local 日志驱动按 1 MB × 2 旋转；宿主完整输出归档没有自动轮转或磁盘配额，64 KB 分页预算不限制归档大小。
  - 据: workspace_runner/core.py § MAX_FILE、MAX_TOTAL、MAX_FILES · 实现 · 已观察 — 文件预算。
    快照: 0.1.0，预算为代码常量；2026-10-04 Asia/Shanghai。
  - 据: workspace_runner/sandbox.py § DockerSandbox.execute · 实现 · 已观察 — 容器资源及 local 驱动旋转参数；附加输出写入独立宿主日志。
    快照: 无卷容量配额，宿主归档不按容器驱动旋转；2026-10-05 Asia/Shanghai。
  - 状态: 待验

- **next-agent-integration** Docker 内的在线模型代理、运行中动态模块调用、提供方修改任务和递归工作区是否已实现并验证？
  - 源: 完整设计与本次第一阶段范围的区别。
  - 答: 观察——这些完整目标尚未实现。本机 Codex 已能沿用本机配置访问模型；Docker 通用执行器仍默认 network=none。容器内在线模型访问需要增加受控网络与凭据代理。后续再增加动态调用、提供方程序/修改任务与等待图，最后考虑递归。
  - 据: workspace_runner/sandbox.py § DockerSandbox.execute · 证据 · 已观察 — 当前固定 network=none，未提供模型网关。
    快照: 0.1.0，仅命令执行入口；2026-10-04 Asia/Shanghai。
  - 状态: 未证实
