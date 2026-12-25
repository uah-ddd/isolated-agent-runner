---
description: 上下文整理后的开发恢复入口、当前快照、实现约束与待办
version: 1.0.0
updated: 2026-10-05
inquiry_version: 4.0.1
format_version: 1
---

# Module Runner 开发交接

供下一轮恢复工作使用；运行状态是观察快照，开始新工作前应重新核对。

## 目标与恢复入口 · 问者: 用户、接手 agent

- **retained-goal** 整理上下文后，哪些产品目标和已经采用的工作区规则仍应保留？
  - 源: 用户要求具名模块工作区、调用指南、复制沙箱、Git 回收，先做一层；后续要求可视化 UI、本机 Codex、新建模块和运行日志。
  - 答: 观察：模块目录是正式产物地址，每个任务在本模块副本中工作；项目根目录公开指南是调用入口，模块内部 interface.inquiry.md 是维护入口，发布时同步两份。调用意图保存在调用方模块内。普通任务只回收所属模块及对应公开指南；创建模块是受信项目管理操作。当前为平级模块。用户要求可以实际操作的 UI。
  - 答: 观察：Docker 提供当前强制读取隔离；本机 Codex 使用 workspace-write 和模块副本，但不具备 Docker 的同等读取隔离。项目所有者的 UI 可以查看所有模块，不能将控制台权限视为模块 agent 权限。
  - 据: agentWorkspaceRunner.inquiry.md § project-layout、module-ownership、single-level；runnerUsage.inquiry.md § managed-project、local-read-isolation · 证据 · 已观察：目标、目录和两种执行器边界。
    快照: 平级具名模块，使用文档 0.4.0；2026-10-05 Asia/Shanghai。
  - 验: 人工对照现有设计、使用说明和用户已提出的目标。
  - 状态: 通过

- **resume-reading** 下一轮从哪些文档和源码恢复，才能区分现有功能、设计目标和后续提议？
  - 源: 用户准备整理上下文继续开发。
  - 答: 观察：先读本文件，再按任务阅读下表；功能清单和多轮方案已有记录，不需要根据聊天重新推导。

    | 位置 | 用途 |
    |---|---|
    | projectDevelopment.inquiry.md | 当前功能清单、开发阶段、验证范围、多轮对话提议 |
    | runnerUsage.inquiry.md | 启动方式、UI/CLI 操作和当前限制 |
    | logSystem.inquiry.md | 日志存储、API、页面、保留策略及验证缺口 |
    | agentWorkspaceRunner.inquiry.md | 原始完整目标；其中设计不等于已实现 |
    | workspace_runner/core.py、runtime.py | 路径和契约、SQLite、锁、任务及模块登记生命周期 |
    | workspace_runner/repository.py | 候选、三方合并、受限发布和恢复 |
    | workspace_runner/sandbox.py、codex_local.py | Docker 与本机 Codex 执行、收集、清理 |
    | workspace_runner/task_logs.py、web.py | 持久日志读取、本地 API、后台操作 |
    | workspace_runner/static/ | index.html、app.js、style.css；无前端构建流程 |
    | verification/ | 保留的测试汇总和浏览器验收报告；截图等过程产物已清理 |

  - 据: projectDevelopment.inquiry.md § implemented-features、multi-turn-current、next-development-order；workspace_runner/runtime.py § Runtime；workspace_runner/web.py § Dashboard · 证据 · 已观察：现有清单、后续提议与入口。
    快照: 开发记录 1.1.0，软件包仍为 0.1.0；2026-10-05 Asia/Shanghai。
  - 验: 人工核对路径和表中责任，已实现与提议分别保留。
  - 状态: 通过

## 当前可用状态 · 问者: 接手开发者

- **running-snapshot** 当前项目、服务和任务处于什么状态，服务失效后如何重新启动？
  - 源: 推断：上下文整理不能保证后台进程和端口仍存活。
  - 答: 观察：源码根目录为 <项目目录>；演示项目为其中的 demo-project。当前有 identity、orders、payments、test0new 四个模块和 16 个任务。UI 在 http://127.0.0.1:8766，日志页为 http://127.0.0.1:8766/#logs。交接时运行中操作、活跃任务、ready 候选、needs_recovery 任务均为 0。
  - 答: 操作说明：先检查服务是否可达及当前任务状态；需要重新启动时，从源码根目录执行以下命令。端口占用时核对已有服务或选择其他空闲端口，不依据旧 PID 终止未知进程。

    ```powershell
    & 'C:\ProgramData\miniconda3\python.exe' -m workspace_runner ui demo-project --port 8766
    ```

    本机 Python 为 3.14.7，前端可用 node --check 检查语法，浏览器验证使用 Playwright 和 Microsoft Edge。Docker 上次核查无法连接 dockerDesktopLinuxEngine；Docker 任务及发布检查需先恢复该环境，本机 Codex 任务生成候选不依赖 Docker。原生 Codex 的任务描述入口在 UI/Runtime；当前 CLI run 仍是 Docker 命令入口。
  - 据: workspace_runner/cli.py § parser、main；workspace_runner/web.py § overview、submit、make_server · 实现 · 已观察：启动参数、执行器入口和状态查询。
    快照: 2026-10-05 Asia/Shanghai 实际 GET /api/logs 返回 4 模块/16 任务，GET /api/overview 中上述四类未完成状态均为 0；本轮仅查询服务，未重启。
  - 验: 本次实际读取本地 API 并核对 CLI 参数；环境版本和 Docker 限制来自日志阶段已执行检查，下一轮需重新确认可用性。
  - 状态: 通过

- **data-and-git-boundaries** 哪些目录保存源码、正式产物和任务证据，整理时哪些内容不能被当作可重建缓存？
  - 源: 推断：清理目录或误用演示 Git 历史会丢失后续开发所需资料。
  - 答: 观察：源码根目录目前没有 Git 仓库，源码修改没有相应提交历史；demo-project 是独立的受管理 Git 项目，其提交证明演示产物变化。交接时演示工作树干净。保留已有模块、用户文件及源码目录；不能用演示项目的 Git 回退操作恢复运行器源码。
  - 答: 观察：运行证据位于 demo-project/.git/module-runner。jobs/<任务ID>/ 保存 agent.log、check-N.log、response.txt、manifest.json 和候选相关资料；state.sqlite3 保存 jobs/job_events。runner.log 是数据库事件的虚拟导出，不是同名文件。日志和状态不会随沙箱清理删除；.git 不是可以直接删掉的日志缓存。
  - 据: workspace_runner/repository.py § Repository.__init__、git、candidate；workspace_runner/core.py § Store；workspace_runner/task_logs.py § TaskLogs · 实现 · 已观察：管理目录、候选引用、状态和日志位置。
    快照: Repository.git 使用精确项目路径的命令级 safe.directory，避免当前沙箱用户与项目所有者不同导致读取失败，不修改全局 Git 配置；2026-10-05 Asia/Shanghai。
  - 据: projectDevelopment.inquiry.md § development-history、development-baseline；logSystem.inquiry.md § lifecycle-events、log-retention-boundary · 证据 · 已观察：源码与产物历史边界、持久数据和保留方式。
    快照: 本次已实际读取目录列表及演示 git status --short，后者无输出；2026-10-05 Asia/Shanghai。
  - 验: 人工核对保存位置、Git 管理边界及当前演示工作树；未对文件做删除、回退或重新初始化。
  - 状态: 通过

## 实现约束与验收依据 · 问者: 实现者、审阅者

- **task-lifecycle-invariants** 后续修改调度、恢复或多轮时，哪些现有状态和资源规则必须先理解？
  - 源: 推断：新会话能力需要复用任务与发布机制，不能把状态名称当作普通展示标签。
  - 答: 观察：ready 仍占用模块，需发布或取消后才能另起同模块任务；普通 recover 不会取消 ready。不同模块可并行，发布串行。模块锁和项目锁保护正在执行的任务及登记操作，恢复不能抢占活跃任务。
  - 答: 观察：record_failure 目前作用于整份 job，普通 failed 是终态且不可直接发布；recover 处理 Git 发布意图、资源或孤儿任务，不代表恢复模型对话或继续本机进程。已有独立用户编辑需保留。
  - 答: 观察：日志阶段修复了活动任务 UTF-8 末尾半个字符的游标提前消费，running 和 validating 阶段均有测试；Windows 超时路径补了本机进程 kill/wait 兜底，Docker attach 最终等待退出。页面请求有序列检查，迟到来源和筛选响应不能覆盖当前选择。
  - 据: workspace_runner/runtime.py § TERMINAL、run、record_failure、recover、cancel；workspace_runner/repository.py § recover_materialization · 实现 · 已观察：占用、恢复和独立编辑保护。
    快照: 当前只有 jobs 与生命周期事件，没有 session/turn；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/task_logs.py § page；workspace_runner/codex_local.py § stop_process_tree；workspace_runner/sandbox.py § execute；workspace_runner/static/app.js § refreshLogList、loadLogPage · 实现 · 已观察：日志阶段的边界修复。
    快照: UTF-8 活动状态含 validating，按详情/列表各自请求序列核对；2026-10-05 Asia/Shanghai。
  - 验: 本次人工复核上述入口，运行验收沿用下述保存报告，不在文档交接时重新跑完整测试。
  - 状态: 通过

- **verification-evidence** 后续验收可引用哪些已执行结果，哪些能力仍缺少证据？
  - 源: 推断：整理上下文后仍需区分真实执行、替身和未执行测试。
  - 答: 观察：日志阶段 verification/log-test-results.txt 记录 69 项、74.177 秒、退出码 0，其中 54 项通过、15 项真实 Docker 集成跳过；不能说 69 项全部执行通过。verification/log-ui-browser-results.json 的 12 组检查通过，pageErrors=[]，包含筛选、分页、搜索、完整静态下载、刷新、迟到响应、移动端及重启读取。该浏览器使用真实 Python 子进程替换 Codex CLI，没有调用模型或 Docker。
  - 答: 观察：verification/test-results.txt、verification/module-test-results.txt 和前三份 UI 浏览器报告是历史证据，不能替代新 Docker attach 采集测试。下载期间并发追加尚未专项验证；日志没有自动轮转、压缩、删除或磁盘配额；旧截断前缀和未记录的旧时间线无法补造。
  - 答: 操作说明：普通代码回归可用 python -X utf8 -m unittest discover -s tests -v；日志浏览器检查可用 python -X utf8 -m tools.check_logs_ui。tools/run_tests.py --docker 会覆盖 verification/test-results.txt，下一轮应先确定本轮报告保存方式，保留历史引用的对应关系。
  - 据: verification/log-test-results.txt § 汇总；verification/log-ui-browser-results.json § checks、fixtures；logSystem.inquiry.md § docker-output-capture、log-full-download、log-verification-scope · 证据 · 已观察：实际结果及限制。
    快照: 54 通过/15 跳过，12 组浏览器检查通过；2026-10-05 Asia/Shanghai。
  - 验: 本次直接核对已保存报告及边界说明；没有新模型调用、完整回归或真实容器执行。
  - 状态: 通过

## 下一轮方向 · 问者: 用户、接手 agent

- **next-work-scope** 下一轮有哪些已讨论但尚未实现的工作，哪些只是方案而非已确定的开发顺序？
  - 源: 用户此前询问多轮对话，本次准备整理上下文继续开发。
  - 答: 观察：下一轮具体开发目标尚未在本次交接中选定。现有多轮方案是优先本机 Codex，增加 session/turn、持久草稿、明确 thread ID、轮次检查点和聊天 UI；发布或取消关闭第一版草稿会话。它仍是提议，当前 --ephemeral、临时副本和结束清理不支持续聊。
  - 答: 提议：开展多轮时沿用 projectDevelopment.inquiry.md 的多轮章节，先解决持久状态及草稿占用，再接入每轮执行、发布/失败/恢复和 UI。不能仅去掉 --ephemeral 或直接使用全局 --last；现有单份 job 候选引用会被下一次 candidate 覆盖，需要每轮独立引用或可靠快照。失败 turn 应保留此前成功草稿，不能直接照用整 job 的失败语义。
  - 答: 提议：如果下一轮继续完善日志，候选工作是恢复真实 Docker 采集验收、并发追加下载验证及保留策略；具体需求和默认策略仍需按下一轮指令确定。动态跨模块调用、Docker 在线模型代理和递归工作区仍未实现。
  - 据: projectDevelopment.inquiry.md § multi-turn-current、multi-turn-model、multi-turn-lifecycle、multi-turn-ui、next-development-order · 证据 · 已观察：已保存的方案和当前缺口。
    快照: 多轮实现问题均保持待验，当前仍独立单轮；2026-10-05 Asia/Shanghai。
  - 验: 人工对照开发记录与当前代码；未把提议计入现有功能，也未在本次启动新功能开发。
  - 状态: 通过
