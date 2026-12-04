# Actor durability

This is a design note, not an implemented feature. It records what the runtime does
today, the smallest changes that would give an actor durable state and hibernation, and
why replication is a separate, larger step.

## What exists

- An actor instance lives inside its supervision task (`crates/pulsing-actor/src/system/runtime.rs:87`).
  Its state is a local variable; nothing outside the task can see it or save it.
- The `Actor` trait has `on_start`, `on_stop` and `metadata`
  (`crates/pulsing-actor/src/actor/traits.rs:565`). There is no snapshot or restore hook.
- The registry keeps a sender, join handle, cancellation token, counters and metadata
  (`system/handle.rs:45`). It has no last-active timestamp.
- There is no hibernation, passivation, actor state store or replication in the crate
  (`lib.rs:139`).
- The mailbox and board layers journal their own state. That is actor-level durability
  for a process restart, not a runtime feature: the next process rebuilds the actor from
  its journal. The board now fsyncs appended records and compaction.

## Goal

An actor should be able to say "this is my state", be unloaded while idle, and come back
on the next message with that state. Replication is the step after that.

## Hibernation: dormant, but the sender stays alive

The important constraint is `ActorRef::local`: it holds an `mpsc::Sender`
(`actor/reference.rs:26`). If the actor is removed from the registry, every local
reference and every route that resolves by name has to learn about revival. That is the
expensive design (registry changes, handler changes, a re-resolving `ActorRef`).

A cheaper design keeps the registry entry and the mailbox, and only drops the instance:

1. `run_supervision_loop` (`system/runtime.rs:87`) becomes a small state machine:
   `Active(instance)` or `Dormant`. The `factory` it already owns is the way back.
2. `run_actor_instance` (`system/runtime.rs:13`) records `last_active` after each
   message and adds a `sleep_until(last_active + idle_timeout)` branch to its `select!`.
3. When the idle branch fires: call `on_stop`, call a new `snapshot` hook, drop the
   instance, and stay in `Dormant`. Messages that arrive meanwhile queue in the existing
   mailbox.
4. On the next envelope in `Dormant`: `factory()`, `restore(snapshot)`, and handle the
   message. Nothing outside the task changed; the sender never died.

The hooks on `Actor` are default no-ops, so existing actors and the system actor are
unaffected:

```rust
async fn snapshot(&mut self) -> Result<Option<Vec<u8>>> { Ok(None) }
async fn restore(&mut self, state: &[u8]) -> Result<()> { Ok(()) }
```

`SpawnOptions` (`system/config.rs:686`) gains `idle_timeout: Option<Duration>`, passed
through the PyO3 spawn path (`pulsing-py/src/actor.rs:2056`) and
`ActorClass.spawn` (`python/pulsing/core/remote.py:416`). A new
`StopReason::Passivated` keeps `on_stop` from being read as a crash.

Two gaps on the Python side:

- The Python wrapper can pickle its handler already
  (`remote.py:194`, `_reconstruct_wrapped_actor_instance` at `remote.py:599`), so the
  snapshot body is mostly there.
- Constructor arguments are not kept after a normal spawn (`remote.py:482`). A durable
  actor needs either a factory-style spawn or stored constructor arguments; otherwise a
  revival cannot rebuild it.

State goes to a small store keyed by the named path (or actor id): write a temporary
file, fsync it, rename it, fsync the directory. That is the same discipline the board
journal now uses.

Cost: 1–2 days for stateless unload/revive, plus 2–3 days for snapshot/restore and the
file store.

## Replication

Primary-backup is the next step, not the same step. The parts:

1. **Identity and role.** `NamedActorInstance.metadata`
   (`cluster/member.rs:189`) already carries free-form metadata. Add `role=primary|backup`
   and `epoch`. No protocol change.
2. **Routing.** `resolve_named_with_options` (`system/resolve.rs:115`) selects only
   `role=primary` by default; a backup is addressed explicitly by the primary.
3. **Data plane.** Forward operations to the backup at the actor level
   (`ActorRef::send_oneway`, `actor/reference.rs:254`) rather than intercepting the three
   ingress points. The backup is an ordinary actor with the same snapshot/restore hooks.
4. **Promotion and fencing.** Promotion needs a coordinator (the system actor is the
   natural place) and an epoch in every write. A backup that sees an older epoch refuses
   the write. This is where the real risk lives: split brain, duplicate execution, and
   gossip convergence.

Cost: 4–6 days for a demonstrable primary-backup with manual promotion; 3–5 weeks for
automatic failover with epoch fencing and tests. Linearizability is a non-goal for the
first version.

## Order of work

1. Stateless hibernation (1–2 days): proves the dormant/revive path without touching state.
2. Snapshot/restore and the file state store (2–3 days): per-actor durable state.
3. Move the board and mailbox journals onto that store (refactor, no behaviour change).
4. Primary-backup demo (4–6 days), then fencing and failover.

## Open questions

- What happens to an in-flight request while the actor is being passivated? The mailbox
  queues it; the caller's timeout still applies.
- How large may a snapshot be, and what is the backpressure when it is large?
- Is state keyed by actor name or actor id across a full restart? A name is stable for a
  service; an id is not.
- How do leases and claim tokens interact with a hibernated actor that held them?
