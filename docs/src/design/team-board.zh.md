# 团队看板

看板是一个 Pulsing actor，持有**一个团队的任务**和**这些任务发生过什么**的记录。它是信箱层的另一半：
信箱运信件，看板运工作。

## 任务与租约

- `open(task, brief)` 把任务放到看板上。同样的任务、同样的说明再开一次是空操作；说明不同则报错。
- `claim(task, by, ttl_seconds)` 领取任务并返回一个令牌。只有这个令牌能 `renew`、`release`、`finish`。
- 租约到期，任务回到待领列表，尝试次数加一；下一个 worker 领到的是第 2 次尝试，旧令牌不能再动它。
- `finish(task, token, outcome, evidence, artifacts)` 记下结果和可核对的东西。`completed`
  至少要有一件：非空的 evidence，或一个 artifact。`failed` 是正常结果，两样都不需要。

## 记录

领取、续租、交回、过期、完成都会成为条目。团队还可以在旁边写有类型的笔记：`FACT`、`FAIL`、
`PATCH`、`NOTICE`。`PATCH` 没有证据或 artifact 会被拒绝；条目正文最多 300 字节，更长的内容放
`detail`。

## 工件

`evidence` 是给人看的摘要；`artifacts` 是给机器核对的引用，有上限。

- `kind` 是 `patch`、`commit`、`file`、`test`、`review`、`url`、`note` 之一。
- `ref` 指向那个东西（路径、提交号、URL）。
- `file` 和 `patch` 还要 64 位十六进制的 `sha256`。
- `test` 还要 `command` 和整数 `exit`。
- `review` 还要 `verdict`（`CLEAN`、`NEEDS_FIX` 或 `unclear`）。

一个任务最多 20 条，每条 1000 字节、总计 4000 字节。看板不运行命令、也不读文件：artifact 是一个
容易被别人核对的声明，不是核对本身。

## 持久化

给了 `state_dir` 时，每次变化先追加到 `<state_dir>/<board>.jsonl` 再发布；启动时从 journal
重建任务和条目。每条追加都 flush + fsync；压缩时先 fsync 新文件和目录，再让改名生效。它覆盖
进程重启，也覆盖持有该文件的机器断电。它不是复制：假定一个状态目录只有一个活跃看板，另一台机器
上没有副本。领取令牌只存哈希。

## 它不做什么

它不是调度器：没有东西把活派给某个 worker，worker 自己看看板并领取。它不是认证：身份只用来把
诚实的 worker 分开。它也不执行任何东西：完成只是对工作的一个声明，证据是别人能核对的东西。

## 通过 MCP 使用

worker 可以通过一个小型 MCP 服务使用看板，一个进程绑定一个身份：

```bash
python -m pulsing.board mcp --identity worker1 --board team --seed 127.0.0.1:4100
```

它暴露 `board_open`、`board_claim`、`board_renew`、`board_release`、`board_finish`、
`board_note`、`board_tasks`、`board_status` 和 `board_entries`。身份由命令行绑定，worker
不能冒充别人领取或完成。`--managed` 会在种子上启动一个看板；正常情况下 worker 只解析
director 托管的那个看板。

## 试一试

```python
import pulsing as pul
from pulsing.board import Board, BoardClient, board_name

await pul.init()
await Board.spawn(board="team", state_dir="runs/board", name=board_name("team"))
one = await BoardClient.connect("worker1")
two = await BoardClient.connect("worker2")
await one.open("fix-merge", "让 merge_intervals 不依赖输入顺序")
claim = await one.claim("fix-merge")  # 第 1 次尝试
try:
    await two.claim("fix-merge")  # 被拒：租约还活着
except Exception as error:
    print("busy:", error)
await one.finish("fix-merge", claim["token"], evidence="pytest -q: 7 passed")
```
