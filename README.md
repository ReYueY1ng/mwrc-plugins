# mwrc-plugins

[![CI](https://github.com/ReYueY1ng/mwrc-plugins/actions/workflows/ci.yml/badge.svg)](https://github.com/ReYueY1ng/mwrc-plugins/actions/workflows/ci.yml)

`mwrc` 核心的插件合集。

核心本身（服务端、游戏内客户端、注入器）在另一个仓库里。这里只放插件：每个插件都是核心 `plugin_dir` 下的一个文件夹，由核心扫描、加载、启停。插件的**生产代码**（`plugin.py` 以及它导入的模块）只通过 `mwrc.api` 这一层门面跟核心打交道，不导入核心的内部模块，所以核心内部怎么重构都不影响它们。**测试代码不在这个约束里**：`mwrc.api` 没有给“注入一个 watch 事件”这类场景留接口，所以像 `miniworld-mcp/tests/test_hotreload_paths.py` 这样的内部集成测试会直接 import 核心内部，这是有意的。

仓库里同时有服务端插件（Python）和客户端插件（Lua）。一个插件可以只带一半，也可以两半都有：`type` 是 `server`、`client` 或 `both`。

## 使用插件：核心在它自己的安装位置

普通使用不需要把核心 clone 进这个仓库。核心用 pip / uv / pipx 装好后，让 `MWRC_PLUGIN_DIR` 指向这个 checkout，启动 `mwrc` 即可：

```bash
MWRC_PLUGIN_DIR=/path/to/mwrc-plugins mwrc
```

`mwrc` 指核心实际的可执行文件；核心装在 venv 里时就是 `/path/to/mwrc/.venv/bin/mwrc`。

插件带 Python 依赖时，装进**运行 mwrc 的那个环境**。插件目录有 `pyproject.toml` 就把目录本身装进去，只有 `requirements.txt` 时才用 `-r`；两者都有时以 `pyproject.toml` 为准：

```bash
# 核心跑在 uv 管理的 .venv 里
uv pip install --python /path/to/mwrc/.venv -e /path/to/mwrc-plugins/ChatRecorder
uv pip install --python /path/to/mwrc/.venv -r /path/to/mwrc-plugins/SomePlugin/requirements.txt

# 核心跑在普通 venv 里
/path/to/mwrc/.venv/bin/pip install -e /path/to/mwrc-plugins/ChatRecorder
/path/to/mwrc/.venv/bin/pip install -r /path/to/mwrc-plugins/SomePlugin/requirements.txt

# 核心由 pipx 安装
pipx runpip mwrc-console install -e /path/to/mwrc-plugins/ChatRecorder
pipx inject mwrc-console -r /path/to/mwrc-plugins/SomePlugin/requirements.txt
```

不要在插件目录里 `uv sync` 然后指望运行中的 mwrc 用它：那会建出插件自己的 `.venv`，而 mwrc 只认启动它的解释器。所有启用的服务端插件共享这一个环境，两个插件要求同一个包的不同大版本时会冲突，需要自己取舍。

## 开发本仓库：把核心 checkout 到 `mwrc/`

下面这一节是**改这个仓库、跑插件测试**时的布局。只使用插件的话按上一节做，核心不需要出现在这里。

本项目假定核心就放在**插件仓库根目录下的 `mwrc/`**：

```bash
git clone https://github.com/ReYueY1ng/mwrc.git mwrc
```

目录长这样：

```text
mwrc-plugins/
  mwrc/           核心，被 .gitignore 忽略，永远不进本仓库
  ChatRecorder/
  miniworld-mcp/
  pyproject.toml
  README.md
```

不想多占一份磁盘的话，把已有的核心 checkout 软链接过来也一样：

```bash
ln -s ../mwrc mwrc
```

### 为什么位置不能换

每个带 Python 的插件目录都有自己的 `pyproject.toml`，里面有一行：

```toml
[tool.uv.sources]
mwrc-console = { path = "../mwrc", editable = true }
```

从插件目录往上走一级就是仓库根，所以 `../mwrc` 正好落在核心上。仓库根自己的 `pyproject.toml` 写的是 `./mwrc`。这两个深度是 `uv` 唯一能解析的形状。

`uv` 的 source 配置不继承。写在根目录的 `[tool.uv.sources]` 只对根项目生效，插件目录里再怎么写 `mwrc-console` 依赖都不会继承过去。所以你会在每个插件的 `pyproject.toml` 里看到同一行，这不是重复，是必须。

写错了会怎样：在仓库根把路径写成 `../mwrc`，`uv sync` 直接报 `Distribution not found`，因为它指到仓库外面去了。核心放在别的位置也一样，找不到就是找不到，没有回退。

### 陷阱：这个 clone 会悄悄漂移

`mwrc/` 被 `.gitignore` 忽略了，所以它不归这个仓库管。`git status` 看不见它，`git pull` 也不会顺手更新它。它就一直停在当初 clone 的那个提交上，被遗忘得毫无声息。

核心往前走了，插件还按旧接口写，症状很难第一眼认出来：某次 `uv sync` 之后测试成片变红，报的是一个核心早就有、但这份 checkout 里还没有的函数。真事：一个服务端插件有 8 个测试同时失败，追下去发现就是这个 clone 停在缺 `register_command` 的旧提交上，而插件已经按新接口写好了。

更新核心之后，顺手同步这一份：

```bash
git -C mwrc pull

# 或者干脆重来一次
rm -rf mwrc
git clone https://github.com/ReYueY1ng/mwrc.git mwrc
```

想看它现在停在哪：

```bash
git -C mwrc log --oneline -1
```

把这条命令当成"插件测试莫名变红"的第一步排查。绝大多数这类问题都是从这儿来的。

**反过来也成立：绿色的本地测试同样会在骗你。** 漂移不只是把测试弄红，它也能让本该失败的测试变绿。测试是按旧克隆的行为写的，旧核心的 `_enable` 返回 `None`、`load()` 把失败吞掉，本地那一串通过只是复述了那份旧代码。真事：`mwrc-mcp` 有个用例断言 `manager.load(...) is True`，在停滞的 clone 上绿了几个月，换成当前核心后 `load()` 返回 `False` 并把插件移出 `loaded`，CI 一跑就红。所以在相信一次本地全绿之前，先跑 `git -C mwrc log --oneline -1` 和核心 `main` 对一下提交；CI 和本地结论打架时，先查这份 clone 停在哪，而不是先怀疑测试。

## 一个插件长什么样

文件夹插件最少两个文件，多则四个：

```text
MyPlugin/
  manifest.json    必需，插件身份、类型、是否启用
  plugin.py        服务端那一半，type 是 server 或 both 时必需
  client.lua       客户端那一半，type 是 client 或 both 时必需
  pyproject.toml   有 Python 依赖或要跑 pytest 时才需要
```

清单字段是闭合的，多一个未知键整个插件就判定无效，日志里会写清是哪个键。常用的几个：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `name` | 字符串 | 是 | 插件身份。`/pm` 命令用它，日志里也是它 |
| `type` | 字符串 | 否 | `server`、`client`、`both`，默认 `both`。别的值直接被拒 |
| `entry` | 字符串 | 否 | 要加载的 Python 文件，默认 `server.py`。带 `/` 或 `..` 会被拒，不能拿它跳出插件目录 |
| `enabled` | 布尔 | 否 | 初始启用状态，本地覆盖优先，见上文 |
| `min_mwrc_version` | 字符串 | 否 | 要求的最低核心版本，按数字段比较，`2.10` 比 `2.9` 大 |
| `dependencies` | 数组 | 否 | 依赖的插件名，按拓扑排序决定加载顺序 |

`entry` 有两种写法。只写文件名，加载器取文件里第一个 `BasePlugin` 子类；写成 `plugin.py:MyPlugin`，就点名要那一个类。前者更省事，后者在文件里放了多个插件类时才用得上。

加载成功时核心会打一行，这一行是契约不是随手写的日志：

```text
loaded plugin Echo (entry=plugin.py, subs=1)
```

`entry` 是实际加载的文件名，`subs` 是这个插件还活着的订阅数。某个订阅不生效，先看这个数字对不对，比翻代码快。

### 最小的服务端插件

```python
from mwrc.api import BasePlugin, logger, subscribe


class Echo(BasePlugin):
    def on_load(self) -> None:
        subscribe("chat", self.on_chat)

    def on_chat(self, data: dict) -> None:
        logger.info(f"[Echo] {data.get('playername')}: {data.get('message')}")
```

生命周期四个方法，都是可选的：`on_load` 建状态和订阅，`on_enable` 开始干活，`on_disable` 收手，`on_unload` 放资源。有一件事容易踩：`self.enabled` 是在 `on_enable` **返回之后**才置真的，所以在这两个方法里读到的一律是假。别拿它做判断。

### 内置事件

| 事件 | 数据里的字段 | 什么时候来 |
| --- | --- | --- |
| `chat` | `uin`、`playername`、`message`、`msgtype` | 游戏里有人说话 |
| `init` | `uin`，可选 `os` | 客户端连上并报到 |
| `print` | `tag`、`level`、`message`，可选 `chunk` | 游戏侧有输出 |
| `ListPlugins` | `plugins` | 客户端回报插件状态 |

除此之外，任何带字符串 `type` 的信封都会以同名事件发一次。插件和客户端自己约的私有消息就走这条总线，不需要在核心登记。两头的名字对上就行。

`print` 有个坑：总线交给你的是原始数据，带 `chunk` 的分片不会被预先拼好。要完整文本得自己按 `chunk.index`、`chunk.total` 拼，或者只处理不带分片的那种。拼装只发生在核心自带的日志处理器里。

### 最小的客户端插件

客户端那半边就是一段 Lua，返回一个 table，生命周期用同名方法：

```lua
local Echo = {}

function Echo:OnLoad()
    return true
end

function Echo:OnEnable()
    threadpool.env.sendprint('[Echo] enabled')
end

function Echo:OnDisable()
end

return Echo
```

服务端把 `client.lua` 的**原文**通过 `LoadPlugin` 消息发给游戏，游戏里 `loadstring` 之后跑起来。服务端不做语法校验，写错了只会在游戏侧报错，所以本仓库用 `luac5.1 -p` 提前兜一层。

插件目录在客户端侧看到的是 `plugin_path`，插件靠它定位自己的资源。Windows 游戏配 Linux 服务端时，核心会补一个盘符前缀，插件里别写死路径。

### 服务端和客户端怎么说话

两者之间没有神奇的通道，就是两条方向相反的自定义消息。服务端这边：

```python
from mwrc.api import send, subscribe

subscribe("my_request", self.on_request)

async def send_result(self, value):
    await send("my_result", {"value": value})
```

客户端这边用 `MWRCWebSocket:send` 发上行，用插件表里拿到的回调收下行。名字两边自己约定，核心只负责拆封和分发。

`send` 是协程，只能在协程里 `await`。同步回调里要发消息，用 `host_loop()` 把工作排回主循环，别在插件里自己调 `asyncio.get_running_loop()`，那个函数在非协程上下文里直接抛。

## 核心怎么找到插件

核心扫描一个目录，目录下每个带 `manifest.json` 的子目录算一个插件。目录位置由核心的 `plugin_dir` 决定，默认是核心运行根目录下的 `plugins/`（仓库模式是核心根，pip 安装后是平台数据目录）。想让它指向本仓库，在插件仓库根目录下这样启动：

```bash
MWRC_PLUGIN_DIR=$(pwd) uv run mwrc
```

这里的 `uv sync`、`uv pip install -e ./ChatRecorder` 和 `uv run mwrc` 都作用于本仓库根目录的 `.venv`，是同一个环境。不要再加 `--project ./mwrc`：那会切到核心自己的 `.venv`，插件依赖就装不进去。
核心 2.0 的 `config.json` 是严格 schema，不再接受 `plugin_dir` 键；插件目录用 `MWRC_PLUGIN_DIR` 指定。相对路径按核心的运行根目录解析，写绝对路径最不容易出错。

目录不存在时核心会创建它，打一条警告，然后一个插件也不加载。看到 `plugin directory ... did not exist` 就是路径没指对。

### 文件夹优先于同名扁平文件

一个插件可以有两种存在方式：`Foo/` 文件夹，或者 `Foo.py` 单文件。两者同名同时存在时，**文件夹赢**，被盖住的扁平文件在日志里留一条警告：

```text
flat plugin file Foo.py is shadowed by the folder plugin 'Foo'
```

看到这行说明有一份旧文件忘了删。本仓库里插件一律是文件夹，没有扁平 `.py` 插件，所以正常情况不该见到这条警告。

这条规则以前是反的：旧文档写"文件夹优先"，旧代码其实是单文件覆盖文件夹，而且一声不吭。现在代码和文档已经一致，但教训还留着：一个插件名只放一处，永远不要依赖同名时的胜负。

### 启用状态从哪来

`manifest.json` 里的 `enabled` 只是初始值。真正的状态存在核心的运行根目录下的 `pluginstate.json`（仓库模式是核心根，pip 安装后是平台数据目录）：

```json
{
  "enabled": {
    "ChatRecorder": true,
    "miniworld-mcp": true
  }
}
```

规则不多：

- 文件里没有某个插件，就用清单里的 `enabled`。
- 每次 `/pm enable`、`/pm disable` 都会写回这个文件。
- 重载不写它，重载只是卸载再加载，把原来的状态照原样应用回去。

所以本地启停永远不会改动本仓库里任何被跟踪的文件，`git status` 一直干净。反过来也有一层意思：改了清单里的 `enabled` 之后，如果你的 `pluginstate.json` 里已经有这个名字的旧值，旧值赢。

`/pm` 用的是清单里的 `name`，不是文件夹名。两者不一致时以清单为准。

## 开发时怎么把插件跑起来

### 一、把 `plugin_dir` 指向本 checkout

```bash
cd mwrc-plugins
uv sync
MWRC_PLUGIN_DIR=$(pwd) uv run mwrc
```

`uv sync` 把核心以 editable 方式装进本仓库根目录的 `.venv`，`uv run mwrc` 用的也是这个环境。核心读的是源码目录本身，你改一行 Lua 或一行 Python，热重载会接手。客户端那一半在游戏连上之后通过 `LoadPlugin` 消息下发进游戏。

`mwrc/` 没有 `manifest.json`，扫描时会当作普通目录跳过；但这是开发布局，不要把用户环境也布成这样。

这条命令不会替你装各个插件自己的依赖。某个插件在清单里是 `enabled`、而它的 Python 包没装进当前环境时，核心会把它记成 refused，`--check` 退出 1。

### 二、把插件的依赖装进同一个环境

```bash
uv pip install -e ./ChatRecorder
```

这会把 `ChatRecorder` 的 `pyproject.toml` 依赖和它自己一起装进本仓库根目录的 `.venv`；启动命令仍然是 `MWRC_PLUGIN_DIR=$(pwd) uv run mwrc`。插件代码还是从 `plugin_dir` 加载，安装只是为了让 `import` 找得到依赖。

只有带 `pyproject.toml` 的插件能这么装；只有 `requirements.txt` 的插件用 `uv pip install -r ./SomePlugin/requirements.txt`。纯 Lua 插件没有 Python 依赖，不用装。

每个插件目录里单独 `uv sync` 建出的是它自己的测试环境，不是运行时环境。运行时所有启用的服务端插件共享本仓库根目录的 `.venv`：`ChatRecorder` 要 `flet`、`miniworld-mcp` 要 `lupa`，要同时启用就把它们都装进这个环境。真需要互斥版本时，分成不同的 mwrc 实例和插件目录，而不是指望一个插件一个 venv。

## 插件一览

下表的类型对应清单里的 `type`：`client` 只有游戏内那一半，`both` 是服务端和客户端各有一半。依赖一栏问的是"除了核心之外还要不要装别的东西"。

| 插件 | 类型 | 用途 | 需要额外依赖 |
| --- | --- | --- | --- |
| `ChatRecorder` | both | 把聊天、好友、房间成员这些事件写进按账号分开的 SQLite，附带命令行、TUI 和图形界面三套查法 | 需要。默认 `loguru`；要图形界面装可选组 `gui`（flet），要 TUI 装 `tui`（textual） |
| `miniworld-mcp` | both | 把迷你世界的 UGC 编辑器通过 MCP 暴露给外部 AI 工具，工具调用经 MWRC 桥转发进正在跑的游戏 | 需要。`fastmcp`、`lupa`、`mcp`、`websockets`、`watchdog` 都在它自己的清单里 |
| `mwrc-mcp` | both | 把已连上的游戏客户端暴露成一个小型 MCP 服务，只提供两个工具：执行 Lua、看连接状态 | 需要。`fastmcp` |
| `CustomUIThrottle` | both | 对客机收到的 CustomUI 批量消息做去重和限频，缓解主机高频下发造成的 UI 卡顿，并定期打印汇总 | 不需要，只要 `mwrc-console` |
| `AsyncUIEvent` | client | 在拆包入口截住 CustomUI 消息，收进队列后按帧慢慢回放，避免一帧里塞进太多 UI 更新 | 不需要，纯 Lua |
| `TickTimeCheck` | client | 每次帧更新检查间隔，超过阈值就打一行，用来定位卡顿落在哪一帧 | 不需要，纯 Lua |
| `UIScale` | client | 按比例缩放整个游戏 UI，默认 0.85，适配高分屏或小窗口 | 不需要，纯 Lua |

没出现在这张表里的条目是有意留白的，下一节说明原因。

### 版本要求

带 Python 的插件在自己的清单里声明 `min_mwrc_version`，核心启动时按数字段比较，不够就拒绝加载并打一行 `plugin <名字> requires mwrc >= <x>, this is <y>`。现在有四个插件要求 `2.0.0`，核心正好也是 `2.0.0`，所以都对得上。其余插件把这一项留空，表示不限版本。

核心升级到新的大版本时，这条检查是第一道门。它不会帮你升级插件，只会把不兼容的那一个停下来，剩下来的照常加载。一个插件卡住不会连累其他插件，这也是它是单插件粒度而不是全局门禁的原因。

### 几个插件用起来是什么样

**`ChatRecorder`** 是这里面最重的一个：除了游戏内那一半，还带命令行、Textual TUI 和 Flet 图形界面。数据库按游戏账号分文件，`chat_records_{账号}.db`，切换账号时自动切库。它监听的事件包括 `chat`、`friend_list`、`friend_event`、`room_event`、`team_event`，并把好友在线状态、房间成员进出都记下来。图形界面里能按时间、玩家、房间筛选，也有统计和跨账号合并时间线。

它还带一个可选的 HTTP 接口，默认只绑 `127.0.0.1`，端口从 `CHATRECORDER_HTTP_PORT` 读，不给就是 8765；设 `CHATRECORDER_HTTP_DISABLE=1` 可以整个关掉。别的插件想读它的数据，走 `chatrecorder/api.py` 里那几个 JSON 安全的包装函数，不要直接开数据库连接。

**`miniworld-mcp`** 的定位和上一个不同：它不是给玩家用的，是给 AI 工具用的。它在本机起一个 MCP HTTP 服务，默认 `127.0.0.1:11460`，地址和端口可以用 `MWRC_MCP_HOST`、`MWRC_MCP_PORT` 覆盖。工具调用不会在本机执行，而是打包成消息发给游戏内那一半，由它调用 UGC 编辑器。没有客户端连着的时候，每个调用都会明确返回"未连接"，不会静默超时。

它的 `src/lua/` 才是真正的源码，`client.lua` 是构建产物，别手改。构建用 `python tools/build_client.py`，`--check` 只校验不写文件。

**`mwrc-mcp`** 是前者的轻量版：两个工具，一个执行 Lua，一个报连接状态。它同样起 HTTP 服务，默认 `127.0.0.1:11456`。如果 `MWRC_MCP_HOST` 不是回环地址，就必须同时设 `MWRC_MCP_TOKEN`，否则插件在启用阶段直接拒绝启动并记一条错误日志。这条检查是有意的：一个能在游戏里执行任意 Lua 的 HTTP 服务，不该在没人注意的时候暴露到局域网上。

**`UIScale`** 是纯客户端的小工具。它缩放的是 UI 根节点，不改游戏逻辑，开关一次就能肉眼确认。默认值写死在 `client.lua` 顶部的 `UIScale.config` 里，想换比例改那个数字。

**`TickTimeCheck`** 只在帧间隔超过 10 毫秒时打一行，平时完全安静。查卡顿时把它打开，看输出落在哪一帧，比盲目猜快得多。

## 安全性

插件对游戏客户端有**完全控制权**。

客户端插件是在游戏进程的 Lua 环境里执行的。它能调游戏的全局函数、改游戏状态、替换游戏自己的加载路径。服务端插件虽然跑在 Python 里，但它能往客户端下发任意 Lua，效果一样。`mwrc-mcp` 这类插件把"执行任意 Lua"直接做成 HTTP 工具，权限边界就更清楚：谁能连上那个端口，谁就能动你的游戏。

所以"装一个插件"就等于"让这段代码在你的游戏里随便跑"。装之前读一眼 `client.lua` 和 `plugin.py`，这个仓库里的代码都不长，读完不费多少时间。

仓库里确实带着一批会修改游戏行为的条目。它们默认关闭，**也不在这份 README 里给出名字和用法**。不给说明是有意的，不是漏写：源码留在仓库里可以读，助记、开关、教程都不提供，也不接受关于它们的支持请求。

想彻底不用，删掉对应目录就行。核心不会因为缺一个插件而报错，缺了就少一个功能。

## 另外两个不值得单独开一篇的东西

写新插件时有两件事会反复用到，放在这里比放进插件表更合适。

**控制台命令。** 插件可以把自己的功能挂到控制台上，不需要改核心：

```python
from mwrc.api import register_command


def on_enable(self) -> None:
    self.cmd = register_command(
        "myplug",
        self.run,
        usage="/myplug [参数]",
        description="一句话说明",
    )


def on_disable(self) -> None:
    self.cmd.remove()
```

命令名和内置命令抢同一个命名空间，重名就是后注册的盖掉先注册的。用自己的前缀，别用 `say`、`dump` 这些已经占了的。还有一件必做：在 `on_disable` 里 `remove()`，不然插件禁用之后命令还挂在控制台上，按下去就是一个已死的处理函数。

**不让自己的写入触发重载。** 插件如果会往 `plugin_dir` 里写缓存或导出文件，那些写入会被热重载当成改动，于是插件自己把自己重启一遍。用 `suppress_hot_reload()` 包起来：

```python
from mwrc.api import suppress_hot_reload

with suppress_hot_reload():
    (self.folder / "cache.json").write_text("{}", encoding="utf-8")
```

没有热重载在跑的时候，它退化成一个空上下文，不需要额外判断环境。

## 常见问题

| 现象 | 多半是 | 怎么办 |
| --- | --- | --- |
| `mwrc --check` 退出码 1，日志末尾是 `config check failed: refused plugins [...]` | 被列出的插件在清单里是 `enabled`，但它要的 Python 包没装进当前这个环境 | 把包装进运行 mwrc 的环境（见「使用插件」一节），或者先停掉它：`/pm disable <名字>`，或者把清单里的 `enabled` 改成 `false` |
| `uv sync` 报 `Distribution not found` | 相对路径深度写错了，或者核心不在 `mwrc/` | 核对插件目录里是 `../mwrc`，根目录里是 `./mwrc` |
| 测试成片变红，报某个核心函数不存在 | `mwrc/` 这份 clone 停在旧提交 | `git -C mwrc pull`，然后重跑 |
| 启动日志说 `plugin directory ... did not exist` | `plugin_dir` 指错了地方 | 用绝对路径，或者在插件根目录下 `MWRC_PLUGIN_DIR=$(pwd)` |
| 清单被跳过，日志写 `Extra inputs are not permitted` | 清单里多了个不认识的键 | 字段是闭合的，删掉那个键 |
| 清单被跳过，日志写 `entry ... does not exist` | `type` 是 `server` 或 `both`，但没有对应的 Python 文件 | 补上文件，或者把 `type` 改成 `client` |
| 改了 `enabled` 没反应 | `pluginstate.json` 里有旧值 | 在控制台用 `/pm enable <名字>`，或者删掉那条记录 |
| `flat plugin file ... is shadowed` | 同名文件夹和扁平文件同时存在 | 删掉不用的那一份 |
| 客户端插件没进游戏 | 游戏没连上，或者 `client.lua` 有语法错 | 先看服务端有没有连接成功的日志，再 `luac5.1 -p` |
| `uv run pytest -q` 退出码 5 | 这个插件还没有测试 | 不是失败，无需处理 |

## 怎么加一个新插件

四步：

1. 在仓库根建目录，名字随意，但建议跟清单里的 `name` 一致，免得以后查日志时要多绕一层。
2. 写 `manifest.json`，至少有 `name` 和 `type`。
3. 按 `type` 补文件：`server` 要 `plugin.py`，`client` 要 `client.lua`，`both` 两个都要。
4. 需要跑测试或带第三方依赖的话，再写一个 `pyproject.toml`，把 `mwrc-console` 和 `[tool.uv.sources]` 那一行带上。

然后跑一遍仓库级检查：

```bash
cd <新插件> && uv sync
cd .. && uv run pytest -q tests/test_manifests.py
```

别忘了把它加进上面的插件表，否则最后一个测试会失败。这是故意的：新插件没人写文档，比写了但写错的危害大。

一个名字只放一处也是硬规矩。不要同时留 `Foo/` 和 `Foo.py`，否则你以后每次都得想起到底哪一个在跑。

## 开发与测试

### 跑某个插件的测试

每个带 Python 的插件都是独立项目，测试在它自己的虚拟环境里跑：

```bash
cd ChatRecorder
uv sync
uv run pytest -q
```

`uv sync` 会顺带把 `../mwrc` 以可编辑方式装进来，所以你在核心里的改动立刻对插件生效。反过来也一样：核心换到不兼容的版本，这里会先红。

这个 `.venv` 只用于这个插件的测试；运行中的 mwrc 不会读取它，插件依赖仍要装进 mwrc 的环境。

有的插件暂时没有测试。`uv run pytest -q` 在收集为空时退出码是 5，这不是失败，是"没有测试可跑"。写新插件时别为了凑数加一个永远通过的测试，那比没有测试更难排查。
CI 的矩阵只列有测试的插件，所以在 CI 里退出码 5、或者收集阶段直接报错，都按失败处理。

客户端那一半用 Lua 5.1 语法检查。不要用裸 `luac`：这台机器上的 `/usr/bin/luac` 是 5.5，会接受游戏根本跑不了的语法，检查就白做了。用 `luac5.1`：

```bash
luac5.1 -p ChatRecorder/client.lua
```

`-p` 只解析不生成字节码，非常适合放进脚本或提交前检查。
CI 会对仓库里每一个 `client.lua` 跑一遍 `luac5.1 -p`，漏一个就红。

### 仓库级的清单检查

根目录有一套针对所有插件的契约测试：

```bash
uv run pytest -q tests/test_manifests.py
```

它做四件事：

- 用核心的 `mwrc.manifest.load_manifest` 校验每个 `manifest.json`，未知字段、类型错、缺 `entry` 文件都会在这里拦下；
- 有 `client.lua` 的插件，用 `luac5.1 -p` 过一遍语法；
- 有 `plugin.py` 的插件，在它自己的 `.venv` 里导入一次，确认能拿到 `BasePlugin` 子类；
- 拿这份 README 的插件表跟真实清单对一遍，类型和覆盖范围都必须对得上。

第三条依赖插件自己的 `.venv`。没装过的插件会被跳过并写明原因，所以先 `cd <插件> && uv sync` 再跑这套测试，结论才有意义。同理，`luac5.1` 不在 PATH 上时 Lua 检查会跳过，而不是假装通过。跳过和通过是两件事，这一点在 CI 里尤其要盯住。

最后一条值得一提：README 的表格是被测试盯着的。你新增一个公开插件却忘了写进表里，测试会失败并列出缺了谁；反过来，表里写了不存在的插件、或者类型写错，也一样失败。文档和代码之间那道最容易腐烂的缝，就这样被钉住了。

### CI 跑什么

CI 分三部分，和本地命令一一对应：

- 根目录的清单检查（`tests/test_manifests.py`，当前 33 个通过、7 个跳过，跳到的是没有服务端或客户端另一半的插件）；
- 五个带 Python 的插件目录（就是矩阵里列出的那五个）各自的 `uv sync && uv run pytest -q`，任何一个收集错误或失败都会红；
- 所有 12 个 `client.lua` 的 `luac5.1 -p`。

和核心一样，CI 先装 `luajit` 和 `lua5.1`，再跑测试；任何“因为没装 Lua 所以跳过”的理由都会让构建失败，而不是让它变绿。

### `uv sync` 和核心的耦合

`uv sync` 会把 `mwrc-console` 按 `[tool.uv.sources]` 里那条相对路径装进来，是**可编辑安装**。意思是插件用的是你磁盘上那份核心源码，不是某个发布版本。

好处是改核心立刻生效。代价是两边必须一起动：

- 核心往前走了，`mwrc/` 这份 clone 得跟着 `git pull`，否则插件对着旧接口报错；
- 插件改了自己的 `pyproject.toml`，`uv.lock` 要重新生成，别把过期的锁文件提交进去。

核心公开之后，CI 会改成从 git 取固定提交。每个 `pyproject.toml` 的 `[tool.uv.sources]` 下面都写好了那行注释，切换时取消注释、填上 `rev` 即可。

## 许可证

MIT，见 `LICENSE`。
