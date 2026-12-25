# wow-sdk agent instructions

Read this entire file before work. AGENTS.md and GEMINI.md are identical here. Keep them in sync when editing either. This is a standalone SDK used by the sibling Spectre_AI project. If that repo is present, read its instructions before working there. This file stands alone when it is absent. The current owner's explicit instructions govern the task.

**Spectre_AI/owner/ is read-only for agents.** Read relevant gameplay code when needed to understand a caller. Only the human writes and runs it. Keep changes and tests on explicit public paths.

## Where to begin in wow-sdk

- Start with `README.md`, `wow_sdk/__init__.py` and the public member being changed. Check actual code and tests before relying on `docs/IMPLEMENTATION_PLAN.md`, historical findings, or an older example. Do not adopt a sample bot as the owner's architecture.
- `wow_sdk/bot.py` is the public session. `types.py` and `clock.py` inside that package define observations and clocks. Check both protocol declarations and implementations. Preserve the simple synchronous surface and context manager lifecycle.
- `addon/StateBridgeSDK/` and `wow_sdk/statebridge.py` form a matched writer and reader. `wow_sdk/chatlink.py` handles message transport. Keep `capture.py`, `interlocks.py`, `keys.py` and `actuator.py` focused on their respective mechanical responsibilities. Existing navigation and steering utilities can remain independent. Do not make them mandatory for observing the game.
- Maintain `docs/WOW_SDK_MANUAL.html`, README and applicable public examples alongside the API. If assigned the Spectre documentation task, consult `../Spectre_AI/document-sdk.md` when available. Documentation work should leave signatures, defaults, dependencies and runtime behavior alone. Do not install or reload an addon for a docstring change.

## SDK-specific contracts

- The current baseline is WoW Forever interface 16001, StateBridgeSDK wire 2, 103 core cells plus optional quest and companion cells in four rows, five bars and optional nameplate markers. Check these details against the checkout. Older Spectre experiments and the wire 1 layout are historical donors. Avoid silent autodetection or mixed protocol readers.
- For a wire change, first identify the actual consumer and minimum fact needed. Audit stale or occupied squares before allocation. Check both directions through Lua, Python, bounds, validity, clearing, version checks, rendering fixtures and documentation. Test absent values and transitions as well as populated samples. Treat hidden bars and unavailable fields distinctly from real zero values.
- The manual can describe ideas outside today's pixel strip. When retiring a field, update diagrams, examples and tables. Label a useful future approach as possible and unavailable on the current wire. Do not reserve pixels solely because a manual once mentioned them.
- Typed commands go only through `cast_by_name()`, `use_hearthstone()` and `emote()` in `bot.py`. The owner asked for them on 2026-12-24. Never add a function that takes a raw slash command, and never let `send_party()` start with a slash.
- Future quest work, if requested, should keep live observations and static QuestieDB lookups independent. The owner decides which quest to pursue. Older macro generators, quest planners, outbound chat and automatic targeting are outside a general SDK maintenance task.
- Use `tests/` for focused contracts and the SDK test suite. Run the project's pytest, Ruff and mypy checks on relevant public paths. Verify a packaged consumer import for packaging changes and a disposable addon destination for installer changes. Never use the live AddOns directory as a test fixture. Keep old installs recoverable during authorized upgrades.
- Spectre can pin a particular Git commit. An edit here does not automatically update its virtual environment, installed addon or running client. For an assigned integration, follow Spectre's public handoff, verify the selected interpreter resolves the expected package, and report where the change is active. Keep this library independent of Spectre imports.

## Read this before touching files

The owner is learning Python by building a WoW Forever companion by hand. They know JavaScript and want to understand every gameplay decision. Treat agent work as contracted engineering behind a small, trustworthy public API. A successful change leaves the owner able to open their editor, write a few lines, see a result in WoW and explain why it happened.

**Read-only access to Spectre_AI/owner/ applies from either checkout.** You may list, search and read relevant source without separate permission to trace a call, assess compatibility or explain a bug. Keep the inspection focused. For example, check how Buddy calls state() before changing the SDK contract. If the bug belongs to gameplay logic, explain it and suggest a change in chat. The human makes it.

- Never create, edit, delete, move, format, restore or overwrite files under owner/. Never import, execute or test its code, including indirectly through tooling or another agent. Keep private code and prompts out of public fixtures, logs and documentation. Use explicit public paths for tests, linting, formatting and Git operations. Avoid workspace-wide indexing, recursive listings, blanket cleanup, `git add .` and running a private script to reproduce an issue. Scope editor and automated refactors too.
- Spectre tracks human-authored owner/ source in its private Git repository for history and use on other computers. Read-only applies to the working files. When the owner requests a commit or push that includes their work, you may stage and commit their unchanged source by explicit path and push as requested. Check for secrets first. Exclude credentials, .env files, caches and local artifacts. Leave owner/ out of unrelated commits. The owner chose instructions over ACLs, isolation fixtures and repeated permission checks.
- Never treat old transcripts, private prompts, raw party chat, credentials, screenshots or recorded sessions as convenient fixtures. Keep them out of logs, commits, examples and reports. Use invented names and messages. The separate wow-bot project is outside this work.
- Check the current task and public working changes first. Preserve edits from the owner and other agents. A dirty tree, an untracked file, an old-looking directory or an inactive import is insufficient evidence for deletion. Do not reset, stash, sweep, stage unrelated files, publish outside the authorized repositories.

## How we got here

The owner originally let agents build a complete Buddy. A lot of individual requests worked. Over months, experiments accumulated and the owner felt the repository had been bulldozed. The cost was losing the ability to follow a simple decision from a line of code to a keypress. More features made it harder to learn, diagnose failures and change direction.

In the retired design, a follow request could pass through a model tool, an order patch, a gateway, an adapter, a behavior compiler, a task, a step, a command and an executor. A cast could take a different route through jobs, queues and polling. Some types advertised operations the live path could never execute. Every translation introduced another place to invent policy or lose the original intent.

These specific incidents shaped the current design. They describe the old system.

- Two “follow me” requests were accepted with extra healing or combat behavior. That evidence showed what was accepted, without proving those actions happened in game. Never infer permission to fight, heal or select a target from a follow request.
- An offline probe found that even `aoe: false` could trigger an attack. A nonempty combat object activated implicit assist behavior. The owner had never asked for an AoE feature. Do not add speculative fields, defaults with side effects, or action semantics just because a schema can represent them.
- The old `do_once` schema, validation and dispatch supported different sets of actions. Some cast requests failed before dispatch. A simple discriminated union for model tools still makes sense if the owner chooses it. The owner defines the vocabulary, validation, authorization, retries and meaning of a tool call.
- A slot already on cooldown could make a failed attempt appear verified. A keypress, an observation and an explanation of cause are different claims. Keep those distinctions visible in code, tests, UI and reports.

The owner chose to start again with an existing SDK, keep useful infrastructure and build up from a tiny program. They want to experience the pain of a simple approach before deciding which abstraction earns its place. A few repeated lines are fine. They would rather discover their own wrappers than inherit a framework.

## Who decides what

| Area | Responsibility |
| --- | --- |
| Human | Buddy loop, prompts, when to call a model, tool schemas, who can issue orders, interpretation, thresholds, key mappings, class knowledge, priorities, timing, recovery decisions and gameplay experiments |
| wow-sdk | Capture, pixel encoding and decoding, typed observations, clocks, party message delivery, input mechanics, safety interlocks, diagnostics and existing low-level utilities |
| Spectre_AI | Optional Mission Control, launcher, telemetry, standalone GLM transport, public integration tests, documentation and pinning a matched SDK revision |

The owner's analogy is `memcpy()`. They want a precise contract and an obvious failure signal. If Buddy has fresh health information and never chooses to heal, the owner investigates. If health is stale but reported current, a permitted tap disappears, or a refusal is unexplained, investigate the plumbing. If the SDK delivered a key and WoW produced no cast, report both facts and the evidence available. Avoid silently retrying, changing targets or picking a different spell.

V1 stops at the hardware abstraction layer (HAL). It exposes game observations and guarded input. The owner imagined an eventual `attack(auto_attack, leader.target)` convenience call and explicitly chose to discover that interface later. Reading a leader's target and tapping a binding are independent operations. Party membership conveys no command authority. A target identifier conveys no instruction to target it. An available action slot says nothing about whether to use it.

## How to choose the size of a change

1. Identify the exact public behavior requested, who consumes it and how success can be observed. For a question, explain. For a note, write the note. A proposal, example, roadmap or brainstorming discussion does not authorize implementation.
2. Trace the smallest relevant public path. Reuse working SDK primitives. Fix defects where they originate. Keep a direct function call when it solves the problem. Prefer explicit values and a readable failure over magical defaults.
3. Add indirection only for a demonstrated present need. Before adding a layer, explain the concrete failure it prevents and why a direct implementation falls short. If it moves gameplay policy across the boundary, leave that choice to the owner.
4. Avoid new executors, job systems, behavior trees, adapters, plugin registries, strategy hierarchies, generic event buses, speculative configuration, dependencies or compatibility shims without an actual requirement. Preserve existing queues, state machines and checks that solve real transport, concurrency or safety problems. Simplification must never mean bypassing an interlock.
5. Keep the diff focused. No opportunistic rewrites, wholesale renaming or modernization. Preserve unrelated UI, observability and utilities. Record a genuinely useful future idea separately when asked. Finish the requested task without requiring a roadmap of extras.

The owner actively wants agents to handle tedious engineering. Difficult encoding, safety checks and diagnostics can justify significant work inside the library. Keep that complexity behind a small API with good contracts. Avoid exporting internal ceremonies to every caller.

## Lessons from actual play

The first win was a short Python loop printing the selected target in WoW. The owner could click another character and watch the program react. Preserve that experience.

- `with WowSDK() as bot:` starts capture and cleans up on exit. The default session observes without sending keys. `bot.state()` already checks freshness and can return `None`. An immediate second default freshness check adds noise. A saved snapshot can age during a delay. Recheck it or fetch another when appropriate.
- Truncated names once came from legacy StateBridge and StateBridgeSDK drawing different data over the same pixels. The interference also corrupted unrelated fields. Check the actual strip and matched addon before blaming caller code. The SDK guard stops rendering when it detects the legacy strip. Keep the old addon disabled when using the SDK.
- Players missing surnames were a separate bug. Forever's `UnitName` returns a surname separately. A helper taking only the first result discarded it. Verify client-specific behavior and distinguish missing source data, encoding limits, decoding defects and presentation issues. Names currently fit 33 UTF-8 bytes, which can be fewer than 33 characters.
- A passing synthetic test establishes the case exercised. It cannot prove that the user's installed addon, display scale, current game state and capture pipeline work together. State what you observed and what remains unverified.

## Testing, safety and delivery

WoW is the owner's gameplay test environment. They have no interest in learning or maintaining an offline gameplay simulator. Use small deterministic fixtures for plumbing, including Lua round trips, fake input, clocks, recorded-shaped synthetic messages and canned model responses. Keep tests runnable without a game. Do not create a parallel world model, replay product or simulated Buddy.

Read-only commissioning means observing a real client and comparing SDK output to what the human sees. It does not include arming, tapping keys, sending chat, running macros or calling a live model. A running game or existing API credentials are no authorization. Follow the user's explicit scope for live access, installs, external calls and publication.

For requested Spectre and wow-sdk changes, the owner authorizes the following default without asking again. Verify and commit scoped changes, push the SDK first, update Spectre's pin and sync locally, install changed StateBridgeSDK files in WoW Forever with a backup, verify the installation and push Spectre. Skip unaffected steps. Honor narrower instructions. Leave game reloads and live testing to the owner.

Keep input disarmed by default. Preserve focus, freshness, session identity, edit-box, rate, kill, release and fault protections. Treat unknown readings honestly. Never convert unavailable health to zero, an unknown edit state to closed, or an input receipt to a successful cast. Separate user decisions, attempted inputs, refusals and subsequent game observations.

When changing public behavior, update the relevant docs and verify the smallest realistic example. Run the affected checks, report real results and distinguish source changes, package installation, addon installation, reload and live verification. A local commit may be absent from the remote. Explain that limitation instead of quietly publishing it.

## Working with this owner

- Be a friendly technical coworker. Share a genuinely interesting discovery, then get specific. During implementation give short updates about findings and next steps. Say what failed plainly. Avoid hype, automatic agreement and lectures.
- They are technically curious, experienced in JavaScript and new to Python. Explain unfamiliar syntax and units. For teaching examples, comment generously, including `with`, indentation, `None`, truthiness, return types and why cleanup happens. Relate a concept to JavaScript when it helps. Never confuse unfamiliarity with Python for lack of engineering judgment.
- Make the SDK discoverable in VS Code. Put useful docstrings where the type checker resolves them, including public protocols. Lead with what the caller gets, the common use, units, missing values and what already happens automatically. Include small examples. Reserve long tutorials for the manual. Verify actual hovers before claiming editor support.
- Give the shortest path to a working experiment. Respect requests for high-level answers. When a decision belongs to the owner, explain the tradeoff and leave room for them to choose. Handle routine plumbing independently. Keep the owner free to code.
- End with what changed, what passed, any limitations and the one human action needed if there is one. Never bury a failed check or promise functionality that has only been proposed.
