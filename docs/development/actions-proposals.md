# GitHub Actions 的三种改进方案

## 要提前发现什么问题

v1.4.2 的 [PR 测试](https://github.com/yan-xiaoo/XJTUToolBox/actions/runs/52774505712)全部通过，
[两种 macOS 构建](https://github.com/yan-xiaoo/XJTUToolBox/actions/runs/52774505636)却都在严格签名校验时失败。
精简 Qt 框架时留下了失效的软链接，只有真正生成应用包才容易发现。
[修复后的构建](https://github.com/yan-xiaoo/XJTUToolBox/actions/runs/52776489703)验证了两种架构。

参考 [DZHZ 的 PR Gate](https://github.com/xjtu-dzhz/dzhz/blob/dev/.github/workflows/pr-gate.yml)，
保留稳定的汇总检查。测试、构建和审查共用同一份 PR 合并结果，发版权限单独管理。

## 三种选择

以当前五个测试域、六种测试环境和三个固定任务为基准，原有 PR Tests 共 33 项。
下表仅计算 PR Tests 中的任务，Issue 提示单独运行。任务数不等于排队时间或计费分钟。

| 方案 | 每次 PR 的构建范围 | 任务数 | 适用条件和代价 |
| --- | --- | ---: | --- |
| A 先覆盖已知故障 | macOS 双架构加一项审查 | 36 | 能复现本次签名故障。Windows 和 Linux 打包问题仍可能留到发版时才发现。 |
| **B 五个目标全部构建（本次采用）** | Windows x64、Linux x64/ARM64、macOS Apple 芯片/Intel 加一项审查 | **39** | 任何 PR 都有相同的证据。纯文档也会占用 macOS 和 ARM64 资源。 |
| C 按文件选择构建 | 独立判断影响范围，再选 0 到 5 个目标，审查常开 | 35–40 | 排队明显时再考虑。需维护路径映射，公共代码、锁文件、构建脚本、未知变更一律全跑，Gate 还需验证计划和执行结果一致。 |

选择 B 可以直接回答合并前五个目标能否构建。先观察连续几周的排队时间、最慢任务和纯文档 PR 占比，
再决定是否切换 C。切换时应先对照全量结果，防止漏掉跨平台依赖。

## 当前检查范围

- `pr-tests.yml` 先检查测试清单和工作流合同，再并行启动分片、历史回归、构建和审查。任何必需任务失败、取消或跳过，`CI Gate` 都不能通过。
- `pr-builds.yml` 在五个原生 runner 上执行 `build.py`。Windows 检查主程序、更新器与版本文件。Linux 在隔离目录离屏启动冻结程序，要求存活到超时。macOS 用一次性公钥占位，执行严格签名检查、封装 DMG 和 `hdiutil verify`。Apple 芯片用 `macos-latest`，Intel 保留 `macos-15-intel`。
- `pr-review.yml` 用 [Ruff](https://docs.astral.sh/ruff/integrations/) 检查语法和未定义名称等错误，用 [actionlint](https://github.com/rhysd/actionlint) 检查工作流定义。在 PR 上用 [Dependency Review](https://github.com/actions/dependency-review-action) 比较依赖变化，新增高危或严重漏洞会使审查失败。推送到 main 时没有 PR 差异，只执行前两项。
- 构建和审查只读，不继承发布密钥。PR 不上传安装包，不调用 Sparkle 私钥，也不覆盖 Linux 发行格式、真实更新和安装测试。标签构建统一先创建预发布，维护者核对附件与签名后再转正式。

## 关联 Issue

在 PR 正文中可以写“已修复启动闪退，Closes #12，另一个改动 Fixes #34”。关键词可以在句中，大小写不限。
支持 [GitHub 的九种关闭关键词](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/linking-a-pull-request-to-an-issue)，
每个编号单独写关键词。只想提及请写 `Refs #12`。举例时请用代码格式，避免匹配。

1. 创建、重开、更新提交、转为待审或编辑正文时，`Linked issues` 在摘要和注解中提示本仓库的引用及 GitHub 已关联的情况。只改正文不触发构建，提示不进入 Gate。
2. 合入默认分支 main 后，`pull_request_target: closed` 才能使用 `issues: write`。它只检出可信基线上的脚本，以事件中的正文快照为准，不执行贡献者代码，不读取合并后的正文编辑。
3. 逐一核对编号，仅补关仍打开的本仓库 Issue。跳过 PR、已关闭、已转移和跨仓库对象。代码、引文、HTML 注释和删除线里的示例也会跳过。超过十个不同编号时整批停止，留给维护者复核。

GitHub 自己解析的关闭指令仍按平台规则执行。以上范围只约束本仓库的补关脚本。

## 上线与验收

- 确认 Actions 中的五项 Build、审查、测试和 CI Gate 全部通过。管理员可将 `CI Gate` 设为 main 的必需状态检查，避免维护者绕过失败任务。
- `.coderabbit.yaml` 预设中文自动评审，需仓库所有者安装并授权 [CodeRabbit](https://github.com/apps/coderabbitai)。待评估误报和源码访问权限后，再决定是否接入 CodeFactor 或 SonarQube Cloud。外部机器人不参与 Gate。
- 合入后可用专门的测试 Issue 做一次完整验收。先确认句中引用出现在摘要，再确认不合并直接关闭 PR 时 Issue 保持打开，最后只在解决该 Issue 的 PR 合并后确认关闭结果。
- 如补关行为异常，在 Actions 暂停 `Linked issues`，保留 GitHub 原生关联及 PR Tests，核对运行摘要后手动恢复误关项。
