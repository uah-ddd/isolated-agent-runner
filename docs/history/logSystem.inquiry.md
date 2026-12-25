---
description: Module Runner 持久运行日志、生命周期事件、日志页面与读取边界
version: 1.0.0
updated: 2026-10-05
inquiry_version: 4.0.1
format_version: 1
---

# Module Runner 日志系统

本文件说明项目所有者可用的日志系统，区分磁盘归档、页面读取范围及历史资料限制。

## 入口与查看 · 问者: 使用者

- **log-page-entry** 是否能从左侧“运行日志”或任务详情的“查看全部日志”进入同一日志页面，并按模块、执行器、状态和任务关键词选择历史任务？
  - 源: 用户要求日志系统和相关页面。
  - 答: 观察：列表显示任务名称、状态、编号、执行器和已保存日志大小；关键词匹配任务编号、模块、任务描述、命令和错误。详情跳转会清除筛选，确保目标任务可见。
  - 据: workspace_runner/static/index.html § logs 导航；workspace_runner/static/app.js § logsPage、refreshLogList、openLogs、refreshJob · 实现 · 已观察：导航、筛选和详情入口。
    快照: view=logs，筛选通过 /api/logs 读取；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/task_logs.py § TaskLogs.listing · 实现 · 已观察：列出已登记任务及日志来源，不读取原始输出到列表响应。
    快照: query 使用 casefold，modules 来自任务记录；2026-10-05 Asia/Shanghai。
  - 据: tools/check_logs_ui.py § main；verification/log-ui-browser-results.json § filtersAndFailureHistory、jobDetailLink、pageErrors · 验证 · 已观察：真实浏览器检查导航、详情跳转、四类筛选和无匹配结果。
    快照: Microsoft Edge，1440×1000 与 390×844；12 项检查通过、pageErrors=[]；2026-10-05 Asia/Shanghai。
  - 验: 主 agent 实际运行 tools/check_logs_ui.py，两个任务按模块、执行器、状态及关键词正确筛选，详情可跳回目标日志；结果见 verification/log-ui-browser-results.json。
  - 状态: 通过

- **log-source-view** 选择任务后，是否能按日志来源切换原始输出、检查结果和生命周期记录，并看见对应保存位置和空、加载、错误状态？
  - 源: 推断：不同输出来源需要可辨认的查看入口。
  - 答: 观察：来源标签按保存文件生成，例如 agent.log、check-0.log 和虚拟 runner.log；Codex 的 agent.log 显示原始 JSONL，并标注 JSONL，其他来源标注 TEXT。未找到 agent.log 时默认 runner.log。页面显示 .git/module-runner/jobs/任务编号；runner.log 的实际来源是状态数据库，不是同名磁盘文件。
  - 据: workspace_runner/task_logs.py § TaskLogs.sources、page · 实现 · 已观察：来源、默认选择及格式字段。
    快照: agent.log + backend=codex-local 时 format=jsonl；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/static/app.js § renderLogContent、loadLogPage · 实现 · 已观察：来源标签、位置和状态视图，不富解析 Codex 事件。
    快照: 显示原始文本，使用 HTML 转义；2026-10-05 Asia/Shanghai。
  - 据: tools/check_logs_ui.py § main；verification/log-ui-browser-results.json § sourcesAndEmptyOutput、errorRecovery · 验证 · 已观察：切换 agent/runner/check/empty 来源，注入读取错误并恢复。
    快照: check-0.log 为来源切换夹具，不是真实 Docker 检查输出；2026-10-05 Asia/Shanghai。
  - 验: 实际浏览器显示各来源标记及空日志，HTTP 400 错误可见、恢复后错误消失；结果见 verification/log-ui-browser-results.json。
  - 状态: 通过

- **log-view-controls** 页面是否能独立开关自动刷新与跟随末尾，翻到前页后保留阅读位置，并只在当前加载页搜索文字？
  - 源: 推断：需要兼顾实时观察和历史排查。
  - 答: 观察：默认每 3 秒刷新任务与当前日志，并显示尾页；可停止自动刷新。上一页、下一页及跳到开头会关闭跟随，跳到末尾重新开启。页内搜索不查询整份归档，显示匹配数并高亮前 1000 处。异步响应按请求序列核对，旧任务或旧来源的迟到内容不能覆盖当前选择。
  - 据: workspace_runner/static/app.js § renderLogContent、refreshLogsPage、loadLogPage、日志控件事件、setInterval · 实现 · 已观察：刷新、分页、搜索与迟到响应检查。
    快照: logPageSize=64000，自动刷新/跟随初始 true；2026-10-05 Asia/Shanghai。
  - 据: tools/check_logs_ui.py § main；verification/log-ui-browser-results.json § defaultTail、pagination、pageSearchAndFullDownload、autoRefreshAndReadingPosition、lateSourceResponseIgnored、lateFilterResponseIgnored · 验证 · 已观察：验证尾页、分页、搜索、自动/手动刷新、保持位置和迟到响应。
    快照: agent.log 为 389628 字节，live-fixture.log 由测试追加；实际延迟旧来源与旧筛选响应；2026-10-05 Asia/Shanghai。
  - 验: 默认尾页及分页首尾标记正确，搜索高亮一处；自动刷新读取夹具新增内容，关闭后等待 3.5 秒不显示新内容，手动刷新后可见；首页开启刷新后范围不变；故意迟到的旧来源和旧筛选响应没有覆盖当前选择。结果见 verification/log-ui-browser-results.json。
  - 状态: 通过

## 持久化与执行输出 · 问者: 模块维护者、运行器维护者

- **lifecycle-events** 新任务的状态、错误、清理错误和发布提交变化是否与任务快照一起保存为有序事件，重启读取时仍可导出 runner.log？
  - 源: 推断：最终状态不足以排查任务经过的阶段。
  - 答: 观察：Store.put 在同一 SQLite 事务更新 jobs 和 job_events；仅资源等无关字段更新时不重复记录生命周期事件。job_events 的 seq 为全局递增编号，按任务及 seq 查询。数据库为 .git/module-runner/state.sqlite3；runner.log 根据事件即时生成 UTF-8 文本，时间为 UTC ISO 格式，精确到毫秒。
  - 据: workspace_runner/core.py § Store.__init__、put、events · 实现 · 已观察：建表、原子更新和有序事件查询。
    快照: watched=state/error/cleanupErrors/publishedCommit；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/task_logs.py § TaskLogs.events、runner_bytes · 实现 · 已观察：事件读取和虚拟 runner.log 导出。
    快照: 不保存独立 runner.log 文件；2026-10-05 Asia/Shanghai。
  - 据: tests/test_logs.py § test_events_are_persistent_ordered_and_not_duplicated；tests/test_web.py § test_logs_survive_new_dashboard_and_failed_task；verification/log-test-results.txt § TaskLogTests、DashboardTests · 验证 · 已观察：重建存储及控制台后读取有序状态/错误事件，无关资源更新不重复。
    快照: TaskLogTests 8 项、DashboardTests 8 项均通过；2026-10-05 Asia/Shanghai。
  - 验: 实际回归中 preparing/running/failed 事件顺序、失败原因和最终快照一致；浏览器重启后读取 preparing/running/collecting/ready/cancelled。cleanupErrors/publishedCommit 使用相同 watched 判定和事务写入，已人工读实现，未声称独立注入这两字段的浏览器场景。
  - 状态: 通过

- **native-codex-output** 本机 Codex 原始 stdout/stderr 是否在任务执行时持续写入宿主 agent.log，任务副本清理后仍可分页和下载？
  - 源: 用户需要能追溯 agent 工作过程的日志。
  - 答: 观察：本机进程直接将 stdout/stderr 写入任务目录的 agent.log，避免管道缓冲；Codex 最终回复另存 response.txt。清理只针对临时模块副本，不删除归档。日志保存不表示模型会话可续接，当前仍是独立单轮执行。
  - 据: workspace_runner/codex_local.py § LocalCodexSandbox.execute、cleanup · 实现 · 已观察：进程输出、最终回复和临时目录生命周期。
    快照: stdin 输入任务，agent.log 不属于模块产物；2026-10-05 Asia/Shanghai。
  - 据: tools/check_logs_ui.py § execute、main；verification/log-ui-browser-results.json § outputBytes、pageSearchAndFullDownload、serverRestartPersistence、fixtures · 验证 · 已观察：LocalCodexSandbox 启动真实 Python 子进程，归档 stdout/stderr，清理副本和重启服务后仍可分页及完整下载。
    快照: 原生 CLI 与命令构造被替换；输出 389628 字节；无模型或 Docker 调用；2026-10-05 Asia/Shanghai。
  - 据: tests/test_codex_local.py § test_output_is_live_complete_and_survives_workspace_cleanup；verification/log-test-results.txt § LocalCodexTests · 验证 · 已观察：真实本地子进程运行中可读输出，超 1 MB 首尾及 stderr 保存，清理后归档保留。
    快照: 7 项本机适配器测试通过，无新增模型调用；2026-10-05 Asia/Shanghai。
  - 验: 本轮真实子进程走本机适配器，运行中读取、完整归档、清理后保留及重启后下载相同均通过；这验证输出保存路径，不证明新增真实模型调用。历史 verification/codex-ui-browser-results.json 保留真实 Codex JSONL/最终回复证据。
  - 状态: 通过

- **docker-output-capture** 新 Docker 任务及发布检查是否从容器启动时接入输出，将 stdout/stderr 完整写到宿主日志，而不以容器最终旋转日志替代归档？
  - 源: 推断：容器删除或旋转后仍需保留任务完整输出。
  - 答: 观察：DockerSandbox.execute 通过 docker start --attach，将输出写到 agent.log 或 check-N.log。Docker local 驱动仍有自身 1 MB × 2 的旋转设置，宿主附加输出文件独立保存且不截去开头。退出状态和附加进程失败单独检查；采集失败不能称为完整成功。Docker daemon 当前不可用，本轮真实容器覆盖待恢复环境后补验。
  - 据: workspace_runner/sandbox.py § DockerSandbox.execute · 实现 · 已观察：启动前附加、输出文件和失败处理。
    快照: stdout=log、stderr=STDOUT；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/runtime.py § Runtime.run、validate · 实现 · 已观察：任务输出位置和 check-N.log 检查来源。
    快照: 检查容器与任务共用采集实现；2026-10-05 Asia/Shanghai。
  - 据: tests/test_docker.py § DockerLogTests、DockerIntegrationTests；verification/log-test-results.txt § 对应用例与汇总 · 验证 · 已观察：6 项本地附加进程替身测试通过，15 项真实 Docker 集成测试跳过。
    快照: 包括新增真实容器完整输出、失败和超时归档用例，均未执行；2026-10-05 Asia/Shanghai。
  - 验: 本地替身覆盖运行中输出、超 1 MB 首尾、stderr、超时、失败及附加异常；不能证明真实容器附加行为。恢复 Docker 后需执行 tools/run_tests.py --docker 补验新采集分支。
  - 状态: 未证实

## 分页、下载与读取范围 · 问者: 使用者、API 调用方

- **log-page-contract** API 是否以字节游标读取默认 64000、最大 128000 字节页，保持 UTF-8 字符边界及活动末尾分段字符的游标，并返回当前位置、下一位置、总大小和剩余标识而不截断磁盘归档？
  - 源: 推断：大输出需要有界页面，同时保留完整资料。
  - 答: 观察：GET /api/log 支持 id、source、offset、limit 或 tail=1，返回 content、offset、nextOffset、totalBytes、hasMore、truncated、sources 和 events。offset 必须非负，limit 为 1–128000。UTF-8 字符边界可能使实际读取比 limit 多几个字节；活动任务的末尾字符未写完整时不消耗对应游标，等待后续字节。truncated 仅表示当前页未覆盖整份内容，不表示已删除前后内容。UI 的上一页和下一页是字节分页，不按行号分页。
  - 据: workspace_runner/task_logs.py § PAGE_BYTES、MAX_PAGE_BYTES、TaskLogs.page · 实现 · 已观察：预算、UTF-8 边界和游标字段。
    快照: 增量解码结束当前字符；活动状态包含 Runtime 使用的 validating，覆盖检查日志末尾分段写入；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/web.py § Handler.do_GET 的 /api/log 分支 · 实现 · 已观察：解析范围参数并返回页面。
    快照: 无 Docker 调用；2026-10-05 Asia/Shanghai。
  - 据: tools/check_logs_ui.py § main；verification/log-ui-browser-results.json § pagination、outputBytes · 验证 · 已观察：389628 字节含中文输出上实际浏览器完成字节翻页及尾页读取。
    快照: 页面默认预算 64000；2026-10-05 Asia/Shanghai。
  - 据: tests/test_logs.py § test_full_output_can_be_paged_after_executor_cleanup、test_utf8_pages_preserve_characters_and_cursor、test_live_utf8_character_is_not_consumed_until_complete、test_invalid_sources_ranges_and_links_are_rejected；verification/log-test-results.txt § TaskLogTests · 验证 · 已观察：大归档、UTF-8 拼接、分段写入和非法范围检查通过。
    快照: running/agent.log 与 validating/check-0.log 分段中文均不提前消耗游标；终止后无效结尾产生替代字符；2026-10-05 Asia/Shanghai。
  - 验: 实际 8 项 TaskLogTests 通过；1.2 MB 归档保留首尾，4 字节预算逐页拼接中文和四字节字符一致，活动末尾分段追加后游标恢复正确，非法 offset/limit 被拒绝；实际浏览器完成分页和尾页读取。
  - 状态: 通过

- **log-full-download** “下载完整日志”是否返回请求开始时已保存的完整来源，而不只下载当前页面或等待日志无限增长？
  - 源: 用户需要从页面取得完整日志资料。
  - 答: 观察：GET /api/log-download?id=任务编号&source=日志名 在打开来源后确定长度，返回附件并分块输出；请求开始后新增的字节不加入本次下载。runner.log 下载来自该次读取的事件文本。这里是长度确定的读取，不是文件系统事务快照；独立修改归档不属于追加输出的保证范围。
  - 据: workspace_runner/web.py § Handler.download_log · 实现 · 已观察：Content-Length、附件名称和 remaining 字节数。
    快照: 每块最多 64000 字节；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/task_logs.py § TaskLogs.open_source · 实现 · 已观察：磁盘文件或 runner.log 内存导出。
    快照: 读取器仅访问已登记任务日志；2026-10-05 Asia/Shanghai。
  - 据: tools/check_logs_ui.py § main；verification/log-ui-browser-results.json § pageSearchAndFullDownload、serverRestartPersistence · 验证 · 已观察：实际浏览器下载与静态归档逐字节一致，服务重启后完整下载内容不变。
    快照: 下载对象 389628 字节，不只尾页；2026-10-05 Asia/Shanghai。
  - 据: tests/test_web.py § test_log_pages_filters_and_full_download；verification/log-test-results.txt § DashboardTests · 验证 · 已观察：HTTP 附件头正确，130 KB 静态来源下载与原始字节相同。
    快照: 阅读未调用 Docker；2026-10-05 Asia/Shanghai。
  - 验: 静态归档完整下载在 HTTP 和真实浏览器均通过；“下载期间追加不延长本次响应”由 remaining 限制的源码审阅支撑，尚未做并发追加下载检查，故原问题整体仍未证实；已通过子范围见 log-static-download。
  - 状态: 未证实

- **log-static-download** 对执行已结束且不再改写的来源，“下载完整日志”是否包含全部已保存字节而不只包含当前显示页？
  - 源: log-full-download 的已执行验收子范围，保留原问题的活动追加要求。
  - 答: 观察：静态来源的完整附件与原始字节相同，服务重启后内容不变。
  - 据: tests/test_web.py § test_log_pages_filters_and_full_download；tools/check_logs_ui.py § main；verification/log-test-results.txt § DashboardTests；verification/log-ui-browser-results.json § pageSearchAndFullDownload、serverRestartPersistence · 验证 · 已观察：HTTP 与真实浏览器完整下载检查。
    快照: HTTP 130 KB 夹具与浏览器 389628 字节输出；2026-10-05 Asia/Shanghai。
  - 引: log-full-download
  - 验: HTTP 附件头和完整字节相同，浏览器下载及重启后再次下载与原归档逐字节一致。
  - 状态: 通过

- **log-read-boundary** 日志读取是否只允许已登记任务的合法日志来源，拒绝路径穿越、链接及非普通文件，并且不在每次请求时调用 Docker？
  - 源: 推断：日志 API 不能成为任意宿主文件读取入口。
  - 答: 观察：任务 ID 和来源名有限定格式，目录及文件通过 lstat 校验，符号链接、Windows 重解析点、硬链接和特殊文件不作为普通日志读取；runner.log 为受控虚拟来源。HTTP 仍只绑定本机并校验 Host。日志页面属于项目所有者控制台，可读取该项目所有任务，不作为模块 agent 的权限接口。
  - 据: workspace_runner/task_logs.py § TaskLogs.ordinary、folder、sources、open_source · 实现 · 已观察：任务归属、来源和路径校验。
    快照: 来源正则仅允许 *.log，忽略非普通归档；2026-10-05 Asia/Shanghai。
  - 据: workspace_runner/web.py § Dashboard.job、task_logs、Handler.valid_host、do_GET · 实现 · 已观察：持久文件读取代替即时 docker logs。
    快照: 页面与详情均不依赖 Docker 进程查询；2026-10-05 Asia/Shanghai。
  - 据: tests/test_logs.py § test_invalid_sources_ranges_and_links_are_rejected；tests/test_web.py § test_log_pages_filters_and_full_download、test_mutation_requires_token_and_same_origin；verification/log-test-results.txt § 对应用例 · 验证 · 已观察：路径/范围拒绝、硬链接拒绝、token/Origin 保护及无 Docker 读取检查通过。
    快照: 8 项 TaskLogTests 与 8 项 HTTP 测试通过；Host、符号链接、重解析点和特殊文件拒绝条件另经人工源码审阅；2026-10-05 Asia/Shanghai。
  - 验: 穿越路径、response.txt、注入字符、未知任务及硬链接被拒绝；HTTP 在 core.command 被设为失败的情况下仍能读索引、页面和下载，确认未调用 Docker；token/Origin 写入保护测试通过。不是任意宿主并发恶意改写路径的隔离证明。
  - 状态: 通过

## 历史资料与保留边界 · 问者: 项目所有者、运维者

- **legacy-log-boundary** 对新增事件表之前的任务，是否只呈现已知状态快照和现存文件，而不声称重建此前完整时间线或已截掉的 Docker 日志前缀？
  - 源: 推断：升级后的完整归档能力不能倒推历史任务资料完整。
  - 答: 观察：没有 job_events 的任务以 seq=0、legacy=true 的当前状态快照导出；之后新增变化开始记录，过去未存的变化不会补造。旧版本已截掉的 Docker 前缀无法恢复，页面和完整下载只包含现存归档。来源文件缺失时 runner.log 仍可呈现已知状态。
  - 据: workspace_runner/task_logs.py § TaskLogs.events、sources · 实现 · 已观察：legacy 回退且不制造历史事件。
    快照: updatedAt 优先，否则 createdAt；2026-10-05 Asia/Shanghai。
  - 据: tests/test_logs.py § test_old_jobs_do_not_get_invented_history、test_existing_jobs_database_is_upgraded_without_losing_jobs、test_filters_and_default_source；verification/log-test-results.txt § TaskLogTests · 验证 · 已观察：旧库升级保留 jobs，不补历史；缺少 agent.log 默认 runner.log。
    快照: legacy=true、seq=0 的单条快照，新变化才加入事件；2026-10-05 Asia/Shanghai。
  - 验: 上述测试实际通过；人工核对旧前缀恢复未提供实现，下载仅包含现存归档。
  - 状态: 通过

- **log-retention-boundary** 当前实现是否明确没有日志自动轮转、删除和磁盘配额机制，需要项目所有者自行管理累计磁盘使用？
  - 源: 推断：完整归档与磁盘保留策略是不同责任。
  - 答: 观察：运行器不会自动删除任务日志或生命周期事件，也未实现日志归档压缩、保留期限或磁盘配额。Docker 自身 local 驱动旋转不等于宿主归档轮转。页面有读取预算，保存文件没有对应的 64 KB 截断预算。
  - 据: workspace_runner/task_logs.py § 全文件；workspace_runner/core.py § Store；workspace_runner/sandbox.py § execute、cleanup · 实现 · 已观察：文件仅被读取，数据库事件追加，容器清理不删除宿主归档。
    快照: 全文件阅读确认未提供归档删除/轮转入口；2026-10-05 Asia/Shanghai。
  - 验: 人工核对读取器、状态写入和清理路径；不把缺少自动管理解释为已验证无限可靠存储。
  - 状态: 通过

- **log-verification-scope** 本次验收是否分别记录归档与 HTTP 测试、真实浏览器操作和 Docker 采集限制，不将本地进程替身或历史 Docker 成功结果当作新增完整容器采集证明？
  - 源: 推断：日志能力由持久化、读取页面和运行采集共同组成。
  - 答: 观察：本轮完整回归执行 69 项、74.177 秒，54 项通过、15 项真实 Docker 集成跳过，退出码 0；分组为 7 本机 Codex、11 core、21 Docker（6 本地替身通过、15 真实容器跳过）、8 TaskLogs、14 模块、8 HTTP。tools/check_logs_ui.py 在 Microsoft Edge 完成 12 项检查，pageErrors=[]。输出由真实 Python 子进程通过本机适配器产生，原生 Codex CLI 被替换；check-0.log、empty.log 和 live-fixture.log 是手工 UI 夹具。本轮没有模型或 Docker 调用，Docker daemon 当前不可用，历史真实 Docker 结果不能覆盖新采集分支。
  - 据: tools/check_logs_ui.py § execute、main；verification/log-ui-browser-results.json § 全文件 · 证据 · 已观察：保存检查结果、错误列表、数据量及夹具边界。
    快照: 12 项检查、389628 字节归档、两视口及服务重启；2026-10-05 Asia/Shanghai。
  - 据: verification/log-test-results.txt § 全文件 · 证据 · 已观察：本轮完整回归列表及汇总；历史 verification/test-results.txt 和 verification/module-test-results.txt 未覆盖。
    快照: 主 agent 以 inline unittest discovery 执行并另存报告，69 项、74.177 秒、OK (skipped=15)、退出码 0；没有运行会覆盖历史报告的 tools/run_tests.py；2026-10-05 Asia/Shanghai。
  - 验: 人工对照新增实现与最终结果，分别标注直接、替身及未验证的行为。
  - 状态: 通过
