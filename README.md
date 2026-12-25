# Module Runner

让编码 agent 只在自己负责的模块副本里工作，结果经过检查后才通过 Git 合并回正式项目。

Python 标准库实现，无第三方运行时依赖；包含命令行和本地网页控制台。

![控制台总览](docs/dashboard.png)

## 解决什么问题

多个 agent 直接修改同一个仓库时，容易越界改动、互相覆盖，也难以追溯结果的来源。Module Runner 把一次任务拆成可检查的步骤：

```text
项目 Git 提交 -> 模块副本 + 获准阅读的公开指南 -> agent 执行
             -> 收集文件，形成候选提交 -> 范围、接口、依赖与项目检查 -> 合并发布
```

任何一步失败，正式项目都保持原样，日志仍可查看。

## 关键设计

| 设计 | 做法 | 代码 |
|---|---|---|
| 隔离执行 | 每个任务领取一个 500 MB 的空闲分区，以专属受限 Windows 账户运行，结束后清空 | `workspace_runner/volumes.py` |
| 进程回收 | 任务的全部进程归入同一个 Windows 作业，超时或运行器崩溃时由系统一并结束 | `workspace_runner/launch_agent.ps1` |
| 受控发布 | 拒绝越界改动、不兼容的接口变更和已过期的依赖 | `workspace_runner/publication.py` |
| 中断恢复 | 发布中断后可用 `recover` 完成，不抢占仍在运行的任务 | `workspace_runner/service.py` |
| 模块契约 | 每个模块用公开指南声明产物与版本，读取时附来源收据 | `workspace_runner/contracts.py` |
| 文档规范 | 内置 Inquiry 技能，新模块文档和本机 Codex 任务都使用它 | `workspace_runner/skills/` |

## 快速开始

需要 Windows、Python 3.11+ 和 Git。

1. 建立分区和受限账户。脚本默认只预览；实际建立需要管理员 PowerShell：

   ```powershell
   .\tools\setup_workspaces.ps1
   .\tools\setup_workspaces.ps1 -Apply
   .\tools\setup_workspaces.ps1 -LockDrives F,G   # 禁止 Agent 访问的数据盘
   ```

2. 将 `claude.exe` 放到 `C:\ProgramData\ModuleRunner\tools`，再运行 `tools/set_claude_token.ps1` 保存 Agent 的登录凭据。
3. 建立项目并运行任务：

   ```sh
   python -m workspace_runner doctor
   python -m workspace_runner init ../runner-demo --modules identity orders
   python -m workspace_runner run ../runner-demo orders --prompt "任务描述" --publish
   python -m workspace_runner ui ../runner-demo --open
   ```

一次任务的流程：领取空闲分区 -> 复制模块 -> Claude Code 工作 -> 在另一个分区检查结果 -> 合并到正式项目 -> 清空分区。检查不通过时不会合并。

也可以用 `--command-file` 执行普通命令，或在控制台选择“本机 Codex”。

## 测试

```sh
python tools/run_tests.py            # 跳过真实分区测试
python tools/run_tests.py --volumes  # 包含真实分区测试，以本地替身代替模型
```

## 当前限制

- 独立分区模式不限制网络；Agent 仍可读取 C: 和未锁定的分区，也能读取分配给它的登录凭据。
- 每个分区只有 500 MB；未限制任务的内存和 CPU。
- 本机 Codex 模式主要限制写入，读取隔离弱于独立分区。
- 每个任务独立执行，尚不支持多轮对话；控制台也不能中止运行中的任务。

## 文档

早期的设计、使用和验证记录保存在 [docs/history](docs/history/README.md)，其中的 Docker 说明已不适用。
