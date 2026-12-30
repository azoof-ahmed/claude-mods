# heavy-job-guard

A Claude Code mod that stops Claude from starting a heavy job (typecheck, tests, lint, builds) while
another one is already running on the machine. It helps most on laptops with little memory, where two
`tsc` runs at once can freeze the machine.

Before every Bash command that matches its pattern, it lists the machine's processes. If a heavy job
is already running, it refuses the command and tells Claude what is running and for how long, so
Claude waits instead of piling on. Because it reads the process list rather than its own history, it
also sees jobs started in the background, by subagents, by other Claude sessions and in your own
terminals.

A command counts only where it starts a program on this machine:

- **Text is not a command.** A commit message, a note, a search, a message to another agent or a
  here-document written to a file may name any build tool, whatever else the script does.
- **Work for another machine is not local.** What `ssh host …`, `piforge run/build/ci …` or a script of
  your own (`bash send.sh run -- cargo test`) is given runs where they send it. `piforge prep -- <command>`
  and `nicotine resource run <name> -- <command>` run the command here, so it is judged.
- **It looks through what starts programs:** `sudo`, `env`, `timeout`, `xargs`, `find -exec`, `npx`,
  `pnpm exec`, `node x/.bin/…`, `sh -c`, `eval`, text piped into a shell, variables and functions of the
  same script, and a script that the command first writes and then runs.
- **Questions are free.** `xcodebuild -version`, `tsc --help`, `gradlew --stop` and `playwright install`
  build nothing.

What it can't see in the command (a job behind the name of a script that was there before, text an
interpreter runs) is seen as soon as it runs, and holds back the next one.

Only real programs count as a running job: a compiler (`rustc`, `clang`, `swiftc`…), a test runner, gradle
and the like, also under a wrapper such as `timeout`, `env` or `nice`. A build daemon (Gradle, Kotlin,
`tsc --api`) counts while it uses CPU. A shell, an interpreter running inline code and nicotine's wrappers
(`nicotine shell-run`, `nicotine resource run`) only start other processes, which are listed by
themselves, so they never count: a waiting loop (`while pgrep -f "cargo build"; do sleep 5; done`)
is not a job, whatever shell or prefix runs it. Tool servers an agent keeps open (MCP servers) are
never jobs.

With nicotine, `nicotine resource run heavy -- <command>` is let through: nicotine's heavy lease
queues it behind the running job, which is the wait this guard asks for. The refusal says so to a
nicotine agent, and tells everyone never to wait with a `pgrep` loop on the build tool, which matches
its own shell and never ends.

It reads the process list with `ps` on macOS and Linux, and with PowerShell's process table
(`Get-CimInstance Win32_Process`) on Windows. If neither works, it shows a toast once per check and lets
the command run.

## Install

```
/plugin install heavy-job-guard --marketplace azoof-ahmed/claude-mods
```

Answer `y` to add the marketplace, then pick a scope.

## Options

Set them in `/config`, or in settings under `pluginConfigs["heavy-job-guard"].options`.

| Option | Default | What it does |
| --- | --- | --- |
| `pattern` | tsc, vitest, jest, playwright, oxlint, eslint, xcodebuild, gradlew, `bun/npm/pnpm/yarn [run/workspace x/--filter x] typecheck/test/t/build/lint/check`, `turbo run …`, `cargo [+toolchain] [-flags] build/test/check/clippy/run/bench/doc/nextest` (and `b`, `t`, `c`, `r`) | Regex for a heavy job. In a new command it has to match from the program's name on (`cargo test`, not `my cargo test`); in a running process it may match anywhere. |
| `ignore` | `--lsp`, `--watch`, `watch`, language servers, tsserver | Regex for running processes that match `pattern` but never finish on their own. They never block. |
| `mode` | `block` | `block` refuses the command; `warn` runs it and shows a toast. |
| `subagents` | `allow` | `deny` refuses every heavy job a subagent starts, so only the main agent runs them. |

## Develop

From the repository root:

```
claude plugin validate ./heavy-job-guard
claude plugin test ./heavy-job-guard
claude --plugin-dir ./heavy-job-guard
```

## License

MIT
