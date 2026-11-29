# mwrc-mcp

MCP (Model Context Protocol) 服务端插件。把已经连上 MWRC 的迷你世界客户端暴露成一个
MCP 服务，让支持 MCP 的 AI 客户端（Cursor、Claude Code、Claude Desktop 等）通过
MWRC 的 WebSocket 桥在游戏里执行 Lua。

## 安装

插件的生产代码运行时只通过 `mwrc.api` 这一个门面跟核心打交道：
`mwrc.pluginmgr`、`mwrc.context`、`mwrc.server` 都不导入。测试代码不受这条约束，
可以直接 import 核心内部来驱动 `mwrc.api` 没有暴露的场景。

```bash
cd mwrc-mcp
uv sync
```

依赖写在 `pyproject.toml` 里（`mwrc-console>=2.0`、`fastmcp`、`loguru`），
不再有 `requirements.txt`。

## 启用

清单默认 `"enabled": false`，确认无误后改成 `true`，或在控制台里执行：

```text
/pm enable mwrc-mcp
```

`/pm` 用的是清单里的 `name`（`mwrc-mcp`），不是文件夹名。

## 监听地址与鉴权

默认只监听回环地址 `127.0.0.1:11456`。两个环境变量可以覆盖：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `MWRC_MCP_HOST` | `127.0.0.1` | 监听地址 |
| `MWRC_MCP_PORT` | `11456` | 监听端口 |
| `MWRC_MCP_TOKEN` | 空 | 客户端需要带的 bearer token |

`MWRC_MCP_HOST` 不是回环地址（`127.0.0.1`、`127.x`、`::1`、`localhost`）时，
**必须**同时给 `MWRC_MCP_TOKEN`；否则插件在启用阶段拒绝启动并记一条错误日志，
不会静默地开一个无鉴权的公网端口。

```bash
MWRC_MCP_HOST=0.0.0.0 MWRC_MCP_PORT=11456 MWRC_MCP_TOKEN='s3cret' python -m mwrc
```

给了 token 之后，MCP 客户端要带 `Authorization: Bearer s3cret`。

## 配置 AI 客户端

先在另一个终端启动核心，插件启用后 MCP 服务随之启动。

### Cursor

项目根的 `.cursor/mcp.json`：

```json
{
  "mcpServers": {
    "mwrc-mcp": {
      "url": "http://127.0.0.1:11456/mcp/"
    }
  }
}
```

带 token 时（非回环地址才需要）：

```json
{
  "mcpServers": {
    "mwrc-mcp": {
      "url": "http://127.0.0.1:11456/mcp/",
      "headers": { "Authorization": "Bearer s3cret" }
    }
  }
}
```

### Claude Code

`~/.claude/claude_desktop_config.json` 里加同样的 `mcpServers` 条目。

### Claude Desktop

`~/Library/Application Support/Claude/claude_desktop_config.json`（macOS）或
`%APPDATA%\Claude\claude_desktop_config.json`（Windows）。

## 工具

| 工具 | 说明 |
| --- | --- |
| `execute_lua` | 在连着的迷你世界客户端上执行一段 Lua |
| `get_state` | 报告 MWRC 当前的连接状态 |

### 例子

**算个数：**

```text
execute_lua(code="return 1 + 1")
```

**取玩家坐标：**

```text
execute_lua(code="local x, y, z = MiniWorld.player.getPos() return {x=x, y=y, z=z}")
```

**看连接状态：**

```text
get_state()
```

## 排查

### MCP 服务没起来

- 先看 MWRC 启动日志里 `MwrcMcp enabled - MCP server starting on ...` 这一行。
- 日志里写 `refusing to bind MWRC MCP to non-loopback host` 说明
  `MWRC_MCP_HOST` 不是回环地址而 `MWRC_MCP_TOKEN` 是空的。

### `No client connected`

游戏客户端还没连上 MWRC 服务端（默认 `127.0.0.1:11455`）。确认注入器已经把
客户端脚本投递进游戏。

### AI 客户端连不上

- 端口被占用或被防火墙挡住时换 `MWRC_MCP_PORT`。
- 改完配置要重启 AI 客户端。

### `Request timed out after 30s`

`execute_lua` 发出去后 30 秒内没等到客户端回应。客户端掉线或那段 Lua 卡住都会这样。

## 测试

```bash
uv run pytest -q
```
