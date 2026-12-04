# Actor 持久化

这是一份设计说明，不是已实现的功能。它记录运行时今天的边界、给 actor 加上持久状态与休眠需要
的最小改动，以及为什么复制要单独作为下一步。

## 现状

- actor 实例活在它的监督任务里（`crates/pulsing-actor/src/system/runtime.rs:87`）。状态是任务
  的局部变量，任务外看不见，也存不下来。
- `Actor` trait 只有 `on_start`、`on_stop`、`metadata`
  （`crates/pulsing-actor/src/actor/traits.rs:565`），没有快照/恢复钩子。
- 注册表保存 sender、join handle、取消令牌、计数和元数据（`system/handle.rs:45`），没有
  最后活跃时间。
- crate 里没有休眠、钝化、actor 状态存储或复制（`lib.rs:139`）。
- 信箱和看板各自 journal 自己的状态。那是进程重启级别的持久化，不是运行时能力：下一个进程从
  journal 重建 actor。看板现在对追加记录和压缩都做了 fsync。

## 目标

actor 能说“这是我的状态”，空闲时被卸载，下一条消息到来时带着状态回来。复制是再下一步。

## 休眠：卸载实例，但 sender 还活着

关键约束是 `ActorRef::local` 持有 `mpsc::Sender`（`actor/reference.rs:26`）。如果从注册表里
摘掉 actor，所有本地引用和按名字解析的路由都要学会“唤醒”，那是昂贵的方案（改注册表、改
handler、让 ActorRef 可重解析）。

便宜的做法是保留注册表项和信箱，只把实例丢掉：

1. `run_supervision_loop`（`system/runtime.rs:87`）变成小状态机：`Active(实例)` 或
   `Dormant`。它手里已有的 `factory` 就是回来的路。
2. `run_actor_instance`（`system/runtime.rs:13`）在每条消息后记录 `last_active`，并在
   `select!` 里加一个 `sleep_until(last_active + idle_timeout)` 分支。
3. 空闲分支触发时：调 `on_stop`，调新的 `snapshot` 钩子，drop 实例，停在 `Dormant`。这期间
   到达的消息留在原信箱里排队。
4. `Dormant` 收到下一条 envelope 时：`factory()`、`restore(snapshot)`，再处理消息。任务外面
   什么都没变，sender 从未失效。

`Actor` 上的钩子默认是空实现，现有 actor 和系统 actor 不受影响：

```rust
async fn snapshot(&mut self) -> Result<Option<Vec<u8>>> { Ok(None) }
async fn restore(&mut self, state: &[u8]) -> Result<()> { Ok(()) }
```

`SpawnOptions`（`system/config.rs:686`）增加 `idle_timeout: Option<Duration>`，透传到 PyO3
的 spawn 路径（`pulsing-py/src/actor.rs:2056`）和 `ActorClass.spawn`
（`python/pulsing/core/remote.py:416`）。新增 `StopReason::Passivated`，避免把钝化读成崩溃。

Python 侧有两个缺口：

- 包装器已经能 pickle handler（`remote.py:194`、`remote.py:599` 的
  `_reconstruct_wrapped_actor_instance`），快照主体基本现成。
- 普通 spawn 之后构造参数没有保留（`remote.py:482`）。持久 actor 要么用 factory 方式 spawn，
  要么把构造参数存下来，否则唤醒时重建不出来。

状态写到一个小存储里，键用命名路径（或 actor id）：写临时文件、fsync、rename、fsync 目录——
和看板 journal 现在的做法一致。

工期：无状态卸载/唤醒 1–2 天；带快照/恢复与文件存储再加 2–3 天。

## 复制

主备是下一步，不是同一步。几块：

1. **身份与角色**。`NamedActorInstance.metadata`（`cluster/member.rs:189`）本来就是自由
   元数据。加 `role=primary|backup` 和 `epoch`，不用改协议。
2. **路由**。`resolve_named_with_options`（`system/resolve.rs:115`）默认只选
   `role=primary`；backup 由 primary 显式寻址。
3. **数据面**。在 actor 层把操作转发给 backup（`ActorRef::send_oneway`，
   `actor/reference.rs:254`），不去拦三个入口。backup 就是一个带同样的快照/恢复钩子的普通
   actor。
4. **提升与 fencing**。提升需要一个协调者（系统 actor 是自然的位置），每次写都带 epoch；看到
   旧 epoch 的 backup 拒绝写入。风险和真正的工作量都在这里：脑裂、重复执行、gossip 收敛。

工期：可演示的主备（手动提升）4–6 天；带 epoch fencing 和自动 failover 3–5 周。第一版不承诺
线性一致。

## 顺序

1. 无状态休眠（1–2 天）：先证明“卸载/唤醒”这条路。
2. 快照/恢复与文件状态存储（2–3 天）：每 actor 持久状态。
3. 把看板和信箱的 journal 迁到该存储（重构，行为不变）。
4. 主备演示（4–6 天），再做 fencing 与 failover。

## 未决问题

- 正在处理中的请求遇到钝化怎么办？信箱会排队，调用方的超时仍然有效。
- 快照能有多大？太大时如何反压？
- 整机重启后状态按 actor 名字还是 actor id 索引？名字对服务稳定，id 不稳定。
- 休眠的 actor 手里的租约和领取令牌怎么处理？
