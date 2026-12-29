# 本地 MCP 服务

在支持 MCP stdio 的 AI 客户端里，你可以问“第 8 周周二有什么课？”或“最近有哪些关于选课的通知？”。客户端会启动一个本地进程，读取你指定的百宝箱缓存。服务不监听网络端口，不登录学校系统，也不修改缓存。查询时可以关闭百宝箱。

::: warning 授权前请确认数据去向
客户端可能把查询结果发给模型服务商，或保存在对话记录中。请只给可信客户端开放需要的数据，并在客户端开启工具调用确认。账户加密保护的是登录信息，已缓存的课程和成绩等数据可以独立读取。
:::

## 先试用公开通知

1. 在百宝箱的[通知查询](./notice.md)页面刷新一次通知。
2. 按[开发环境搭建](../development/setup.md)中的说明取得项目源码并安装 uv。MCP 服务独立于桌面安装包，已有桌面版的用户也需要保留源码目录。只运行 MCP 时无需安装 Qt 或启动源码版桌面应用。
3. 在源码根目录运行下面的命令，预先安装服务依赖并检查启动参数。

```bash
uv run --frozen --only-group mcp python -m xjtu_mcp --help
```

在客户端的 MCP 配置中添加服务。下面是使用 `mcpServers` 的 JSON 示例。把 `/path/to/XJTUToolBox` 换成包含 `pyproject.toml` 的目录绝对路径。Windows 可以写成 `D:/projects/XJTUToolBox`。如果客户端找不到 `uv`，请将 `command` 改为 uv 的完整路径。

```json
{
  "mcpServers": {
    "xjtu": {
      "command": "uv",
      "args": [
        "--directory", "/path/to/XJTUToolBox",
        "run", "--frozen", "--only-group", "mcp",
        "python", "-m", "xjtu_mcp", "--allow", "notices"
      ]
    }
  }
}
```

重新连接后，工具列表中应只有 `get_notices`。试着问“用百宝箱查询最近 3 条通知，告诉我缓存更新时间”。如果在终端直接启动服务，它会等待客户端发来的协议消息，可按 Ctrl+C 退出。

## 添加个人数据

先在百宝箱中登录目标账户，打开需要的页面并刷新数据。在「账户」页点击该账户右侧的「更多」→「复制账户 UUID（MCP）」。旧版没有这个菜单时，可以在源码根目录列出缓存目录中的 UUID。列表不显示用户名，若有多个账户且无法确认对应关系，请使用菜单复制。

```bash
uv run --frozen --only-group mcp python -m xjtu_mcp --list-accounts
```

例如，只开放课表和考试时，把上面配置里的 `args` 替换为下面的数组，并填入复制的 UUID。不要填学号、密码或 Cookie。

```json
[
  "--directory", "/path/to/XJTUToolBox",
  "run", "--frozen", "--only-group", "mcp",
  "python", "-m", "xjtu_mcp",
  "--account", "替换为账户 UUID",
  "--allow", "schedule", "exams"
]
```

每个服务固定一个账户，切换百宝箱当前账户不会改变它。按需在 `--allow` 后列出下表中的授权项。修改授权后重启客户端中的服务。要停止访问，请移除该服务配置并结束对应进程。

| 授权项 | 工具 | 查询范围 |
| --- | --- | --- |
| `notices` | `get_notices` | 公开通知的标题、来源和日期，按日期倒序。可用 `keyword` 搜索标题或来源，无需账户 |
| `schedule` | `get_schedule` | 课程、教师、地点和节次，不含考勤状态 |
| `exams` | `get_exams` | 已同步到课表的考试时间、地点和座位号 |
| `scores` | `get_scores` | 成绩页上次缓存的学期和课程。可用 `keyword` 筛选课程名，统计覆盖全部匹配课程 |
| `attendance` | `get_attendance` | 上次查看的一页考勤流水，可用 `on_date` 按日期筛选，如 `2026-01-05`。不能据此判断缺勤 |

课表和考试默认使用课表页选定的学期。可传入 `term`（如 `2025-2026-1`）选择其他学期。查询某一天时用 `on_date`（如 `2026-01-05`），也可以改用 `week`（教学周）和 `weekday`（周一至周日为 1 至 7）筛选。未设置开学日期时只能按教学周和星期筛选。

每次调用都会重新读取缓存。`cache_modified_at` 表示本机文件修改时间。每次默认返回 20 条，`limit` 可设为 1 到 50。若 `next_offset` 非空，将它作为下一次调用的 `offset` 并保留原筛选条件。

如果提示缓存不可用，请确认客户端与百宝箱运行在同一台电脑、同一系统用户下，核对账户并刷新对应页面。空结果只表示缓存中没有匹配记录。
