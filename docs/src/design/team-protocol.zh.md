# 团队协议

三种预设，一套不变量。directed、emergent、hybrid 的区别只在于“谁开任务、谁领任务”；
下面的规则三种都一样，由看板执行——不管模型记不记得。

## 不变量

1. **一个任务只有一个主人。** `claim` 返回令牌和租约。租约还活着时第二个 claim 会被拒绝；
   只有令牌能 `renew`、`release`、`finish`。
2. **租约过期是重试，不是丢任务。** 任务回到待领列表，attempt 加一，旧令牌不能再动它。
3. **完成必须有可核对的东西。** `finish(outcome="completed")` 要求非空 evidence 或至少一个
   artifact；`PATCH` 笔记同理。没有依据的“完成”会被看板拒绝。
4. **工件有类型、有上限。** `patch`、`commit`、`file`、`test`、`review`、`url`、`note`；
   `test` 带命令和退出码，`file`/`patch` 带 sha256。
5. **journal 就是记录。** 每次任务变化和每条 entry 都先追加并 fsync 再发布；重启后从
   journal 重建任务、认领和令牌。半写的尾部丢弃，中间的损坏报错。
6. **开任务是幂等的。** 同名同说明再开一次是空操作；同名不同说明是错误。续跑的 run 可以
   安全地重复 open。
7. **看板不是认证。** 身份只用来把诚实的 worker 分开；它不证明调用者是谁，也不执行任何东西。

## 三种预设

| 预设 | 谁开任务 | 谁领任务 |
|---|---|---|
| **Directed** | director，按固定清单开 | 信里指定的 worker |
| **Emergent** | worker 自己开 | 开任务或发现它的 worker |
| **Hybrid** | director 开骨架，worker 开叶子 | 任何人，凭 claim |

协议相同，因为单位是**任务**，不是消息。信只告诉 worker“有活”；看板说“谁拥有它、什么算完成”。

## runner 在上面加什么

看板是底座。团队 runner 再加四件事：

- **验收**：命令跑在结果上，退出码是裁决，不是 reviewer 的意见。
- **预算**：墙钟和信件数在每次发送前检查，每次等待都截到剩余预算。
- **门禁**：writer 开始前有规划门，每个角色有 Board 完成门，`clean` 前有验收门。
- **续跑**：每个阶段变化写 checkpoint，信件有确定性幂等键；被杀的 run 从同一目录继续。

## 试一试三种预设

有一个无模型的 demo，在同一块看板上跑三种预设；每个 worker 是协程，不是模型：

```bash
python examples/agent/board_team/demo.py --mode directed
python examples/agent/board_team/demo.py --mode emergent
python examples/agent/board_team/demo.py --mode hybrid
```

每种模式都断言：所有任务最终 completed、没有 claimed 残留、hybrid 的 `milestone` 骨架保持 open。

## 它不承诺什么

不承诺工作是对的、审查意见是对的，也不承诺副作用恰好一次。它承诺的是：认领互斥、
完成有证据、记录能扛重启。看板的边界见[团队看板](team-board.md)，投递的边界见
[Agent 邮箱](agent-mailboxes.md)。
