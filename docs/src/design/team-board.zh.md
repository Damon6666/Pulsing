# 团队看板

看板是一个 Pulsing actor，持有**一个团队的任务**和**这些任务发生过什么**的记录。它是信箱层的另一半：
信箱运信件，看板运工作。

## 任务与租约

- `open(task, brief)` 把任务放到看板上。同样的任务、同样的说明再开一次是空操作；说明不同则报错。
- `claim(task, by, ttl_seconds)` 领取任务并返回一个令牌。只有这个令牌能 `renew`、`release`、`finish`。
- 租约到期，任务回到待领列表，尝试次数加一；下一个 worker 领到的是第 2 次尝试，旧令牌不能再动它。
- `finish(task, token, outcome, evidence)` 记下结果和证据。`failed` 是一个正常结果，不是报错。

## 记录

领取、续租、交回、过期、完成都会成为条目。团队还可以在旁边写有类型的笔记：`FACT`、`FAIL`、
`PATCH`、`NOTICE`。`PATCH` 没有证据（一条命令和它的结果）会被拒绝；条目正文最多 300 字节，
更长的内容放 `detail`。

## 持久化

给了 `state_dir` 时，每次变化先追加到 `<state_dir>/<board>.jsonl` 再发布；启动时从 journal
重建任务和条目。领取令牌只存哈希。它覆盖进程重启，不覆盖断电；并假定一个状态目录只有一个活跃看板。

## 它不做什么

它不是调度器：没有东西把活派给某个 worker，worker 自己看看板并领取。它不是认证：身份只用来把
诚实的 worker 分开。它也不执行任何东西：完成只是对工作的一个声明，证据是别人能核对的东西。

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
