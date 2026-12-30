import type { On } from 'claude-code'
import { expect, test } from 'claude-code/testing'
import { etime } from '../hooks/register'

const PS_IDLE = [
  '  101 01:02:03 /usr/sbin/sshd',
  '  202    00:05 node tsserver.js',
  '  303 02:00:00 node_modules/.bin/oxlint --lsp',
  '  404    10:00 bunx vitest --watch',
].join('\n')
const PS_BUSY = [
  PS_IDLE,
  "  4242    03:12 /bin/zsh -c source ~/.snap.sh && eval 'bun run typecheck' < /dev/null && pwd -P",
  '  4250    03:10 node node_modules/.bin/tsc --noEmit -p .',
].join('\n')

function answerPs(on: On, stdout: string) {
  on('process.run', () => ({
    value: { exitCode: 0, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
}

test('lets a heavy job run when nothing heavy is running', async ($, on) => {
  answerPs(on, PS_IDLE)
  let ran = false
  on('tool.call', { tool: 'Bash' }, () => {
    ran = true
    return { result: { stdout: 'ok', stderr: '', interrupted: false } }
  })

  await $.tool.call({ tool: 'Bash', command: 'bun run test' })

  expect(ran).toBe(true)
})

test('refuses a heavy job while another is running, naming it', async ($, on) => {
  answerPs(on, PS_BUSY)
  let ran = false
  on('tool.call', { tool: 'Bash' }, () => {
    ran = true
    return { result: { stdout: 'ok', stderr: '', interrupted: false } }
  })

  const answer = await $.tool.call({ tool: 'Bash', command: 'bunx vitest run' })

  expect(ran).toBe(false)
  expect(JSON.stringify(answer)).toContain('pid 4250 (running 03:10): node node_modules/.bin/tsc --noEmit -p .')
  expect(JSON.stringify(answer)).not.toContain('pid 4242')
})

test('never checks processes for a light command', async ($, on) => {
  let looked = false
  on('process.run', () => {
    looked = true
    return {
      value: { exitCode: 0, stdout: PS_BUSY, stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
    }
  })
  let ran = false
  on('tool.call', { tool: 'Bash' }, () => {
    ran = true
    return { result: { stdout: '', stderr: '', interrupted: false } }
  })

  await $.tool.call({ tool: 'Bash', command: 'git status' })

  expect(looked).toBe(false)
  expect(ran).toBe(true)
})

test('warn mode runs the job anyway', { options: { mode: 'warn' } }, async ($, on) => {
  answerPs(on, PS_BUSY)
  let ran = false
  on('tool.call', { tool: 'Bash' }, () => {
    ran = true
    return { result: { stdout: '', stderr: '', interrupted: false } }
  })

  await $.tool.call({ tool: 'Bash', command: 'bun run typecheck' })

  expect(ran).toBe(true)
})

test('reads the Windows process table when ps is not available', async ($, on) => {
  on('process.run', ($, e) => {
    if (e.argv[0] === 'ps') {
      return { value: { exitCode: 1, stdout: '', stderr: 'ps: unknown option', isStdoutTruncated: false, isStderrTruncated: false } }
    }
    return {
      value: {
        exitCode: 0,
        stdout: '101 3600 C:\\Windows\\explorer.exe\r\n4242 192 node node_modules/.bin/tsc --noEmit -p .\r\n',
        stderr: '',
        isStdoutTruncated: false,
        isStderrTruncated: false,
      },
    }
  })
  let ran = false
  on('tool.call', { tool: 'Bash' }, () => {
    ran = true
    return { result: { stdout: '', stderr: '', interrupted: false } }
  })

  const answer = await $.tool.call({ tool: 'Bash', command: 'npm run build' })

  expect(ran).toBe(false)
  expect(JSON.stringify(answer)).toContain('pid 4242 (running 03:12)')
})

test('a tool server an agent keeps open is not a job', async ($, on) => {
  answerPs(
    on,
    `${PS_IDLE}\n  869 06:00:00 npm exec @playwright/mcp@latest --output-dir x\n  892 06:00:00 node /x/.bin/playwright-mcp --output-dir x`,
  )
  let ran = false
  on('tool.call', { tool: 'Bash' }, () => {
    ran = true
    return { result: { stdout: '', stderr: '', interrupted: false } }
  })

  await $.tool.call({ tool: 'Bash', command: 'bun run test' })

  expect(ran).toBe(true)
})

/** Answers the process list with `listing`, and a CPU query with `cpu` (pid → percent). */
function answerProcesses(on: On, listing: string, cpu: Record<number, number> = {}) {
  on('process.run', ($, e) => {
    const stdout = e.argv.includes('pid=,pcpu=')
      ? Object.entries(cpu).map(([pid, pcpu]) => `${pid} ${pcpu}`).join('\n')
      : listing
    return { value: { exitCode: 0, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
}

type Engine = Parameters<Parameters<typeof test>[1]>[0]

/** Whether `command` runs while `line` is in the process list, and the answer it got. */
async function runsBeside($: Engine, on: On, line: string, command = 'bun run test', cpu: Record<number, number> = {}) {
  answerProcesses(on, `${PS_IDLE}\n  900 01:00 ${line}`, cpu)
  let ran = false
  on('tool.call', { tool: 'Bash' }, () => {
    ran = true
    return { result: { stdout: '', stderr: '', interrupted: false } }
  })

  const answer = await $.tool.call({ tool: 'Bash', command })

  return { ran, answer: JSON.stringify(answer) }
}

for (const line of [
  'node /x/node_modules/.bin/vitest run packages/foo-mcp',
  'npx tsc -p packages/mcp',
  'npm test -- my mcp server',
  '/x/foo-mcp/node_modules/.bin/jest',
  'C:\\git tools\\node.exe C:\\x\\jest',
  '/home/a/cat dir/node_modules/.bin/jest',
  // the gradle client JVM a `./gradlew` build runs as
  '/opt/jdk/bin/java -Xmx64m -Dorg.gradle.appname=gradlew -classpath /p/gradle/wrapper/gradle-wrapper.jar org.gradle.wrapper.GradleWrapperMain assembleRelease',
  // wrappers: the program under them is the job
  'timeout 600 cargo build --release',
  'env RUST_LOG=1 nice -n 5 cargo test',
  'nohup caffeinate -i ./gradlew assembleDebug',
  // compilers a build starts
  '/Users/a/.rustup/toolchains/stable/bin/rustc --crate-name foo --edition=2021 src/lib.rs',
  '/usr/bin/clang -c x.c -o x.o',
  'swiftc -O main.swift',
]) {
  test(`a running job counts: ${line}`, async ($, on) => {
    const { ran, answer } = await runsBeside($, on, line)

    expect(ran).toBe(false)
    expect(answer).toContain('pid 900')
  })
}

for (const line of [
  'npx -y @playwright/mcp@latest',
  'npx playwright run-mcp-server',
  'node /x/node_modules/@playwright/mcp/cli.js --headless',
  '/x/.npm/_npx/1a2b/node_modules/.bin/mcp-server-playwright --browser chrome',
  'node /x/node_modules/.bin/playwright-mcp --output-dir x',
  'grep -rn vitest .',
  `/bin/zsh -c source ~/.snap.sh && eval 'git commit -m "npm test passes"' < /dev/null && pwd -P`,
  // a shell only starts programs, which are listed by themselves: it never counts, even when
  // its script runs a job
  `/bin/zsh -c source ~/.snap.sh && eval 'npm test packages/mcp' < /dev/null && pwd -P`,
  `/bin/zsh -c source ~/.snap.sh && eval 'nicotine resource run heavy -- cargo test' < /dev/null && pwd -P`,
  `bash -c npm test; eval 'ls'`,
  'zsh ./foldapk.sh gradlew assembleRelease',
  // nicotine's shell prefix in front of Claude's shell, waiting on gradle by its name (it would
  // match itself, and so would a shell-run line)
  `/w/target/release/nicotine shell-run -- source ~/.snap.sh && eval 'while pgrep -f org.gradle.appname=gradlew >/dev/null; do sleep 15; done; ./foldapk.sh' < /dev/null && pwd -P`,
  `/opt/nicotine shell-run --then /x/prefix.sh -- source ~/.snap.sh && eval 'cargo test' < /dev/null && pwd -P`,
  'PIFORGE_LOCAL=1 nicotine resource run heavy --purpose x -- /p/phone/gradlew -p /p :ui:jvmTest',
  // waiting for a job, or handing it elsewhere
  `/bin/zsh -c source ~/.snap.sh && eval 'while pgrep -f "cargo build" >/dev/null; do sleep 5; done' < /dev/null && pwd -P`,
  `/bin/zsh -c source ~/.snap.sh && eval 'until ! pgrep -f '"'"'cargo (build|test)'"'"'; do sleep 10; done; python3 next.py' < /dev/null && pwd -P`,
  `/bin/zsh -c source ~/.snap.sh && eval 'piforge -C /w run -- sh -c "cargo test"; python3 x.py' < /dev/null && pwd -P`,
  'bash -c while pgrep -f "cargo build"; do sleep 5; done',
  '/bin/sh -c until ! pgrep -x cargo; do sleep 2; done; echo cargo test done',
  'timeout 600 bash -c while pgrep -f "cargo build"; do sleep 5; done',
  'env X=1 sh -c until ! pgrep -f "npm test"; do sleep 1; done',
  'nohup caffeinate -i zsh -c while pgrep -x cargo; do sleep 3; done',
  'python3 -c import subprocess,time; [time.sleep(5) for _ in iter(lambda: subprocess.run(["pgrep","-f","cargo build"]).returncode == 0, False)]',
  'python3 -u -c while True: check("cargo test")',
  'node -e setInterval(() => check("npm test"), 5000)',
  'piforge -C /w run -- cargo test',
  'ssh board cargo test',
  'tmux new-session -d cargo build',
  'pgrep -fl cargo build',
  'nicotine resource run heavy -- cargo test',
]) {
  test(`not a running job: ${line}`, async ($, on) => {
    const { ran } = await runsBeside($, on, line, 'cargo test')

    expect(ran).toBe(true)
  })
}

const GRADLE_DAEMON = '/opt/jdk/bin/java -Xmx2g -cp /x/gradle-launcher.jar org.gradle.launcher.daemon.bootstrap.GradleDaemon 8.7'

test('a build daemon waiting between builds is not a job', async ($, on) => {
  expect((await runsBeside($, on, GRADLE_DAEMON, 'cargo test', { 900: 0.1 })).ran).toBe(true)
})

test('a working build daemon counts', async ($, on) => {
  const { ran, answer } = await runsBeside($, on, GRADLE_DAEMON, 'cargo test', { 900: 85 })

  expect(ran).toBe(false)
  expect(answer).toContain('GradleDaemon')
})

test('a build daemon whose CPU use cannot be read counts', async ($, on) => {
  expect((await runsBeside($, on, GRADLE_DAEMON.replace('GradleDaemon', 'KotlinCompileDaemon'), 'cargo test')).ran).toBe(false)
})

for (const command of ['cargo +nightly build', 'cargo -q test', 'cargo clippy --all', 'pnpm --filter web build', 'npm t', 'yarn workspace x test']) {
  test(`the default pattern knows: ${command}`, async ($, on) => {
    expect((await runsBeside($, on, 'node /x/node_modules/.bin/tsc --noEmit', command)).ran).toBe(false)
  })
}

test('generated: waiting loops never count, whatever they wait for or are wrapped in', async ($, on) => {
  const seed = Date.now() % 100000
  let x = seed || 1
  const next = () => {
    x = (x * 1103515245 + 12345) % 2147483648
    return x / 2147483648
  }
  const pick = <T>(list: readonly T[]): T => list[Math.floor(next() * list.length)] as T
  const wrappers = ['', 'timeout 600 ', 'env X=1 ', 'nohup nice -n 5 ', 'caffeinate -i ', 'sudo -n ']
  const shells = ['/bin/sh -c', '/bin/bash -c', '/bin/zsh -c', 'bash -lc', 'dash -c', 'C:\\Windows\\System32\\cmd.exe /c', 'pwsh -Command']
  const words = ['cargo build', 'cargo test', 'npm test', 'tsc', 'jest', 'gradlew', '日本', '*', '?', '|', '&&', ';', '\\012', 'a'.repeat(300)]
  const lines: string[] = []

  for (let n = 0; n < 200; n += 1) {
    const waits = Array.from({ length: 1 + Math.floor(next() * 5) }, () => pick(words)).join(' ')
    const loop = pick([`while pgrep -f "${waits}"; do sleep 5; done`, `until ! pgrep -fl "${waits}" >/dev/null; do sleep 1; done; echo "${waits}"`])

    lines.push(`  ${1000 + n} 01:00 ${pick(wrappers)}${pick(shells)} ${loop}`)
  }

  answerPs(on, `${PS_IDLE}\n${lines.join('\n')}`)
  let ran = false
  on('tool.call', { tool: 'Bash' }, () => {
    ran = true
    return { result: { stdout: '', stderr: '', interrupted: false } }
  })

  const answer = await $.tool.call({ tool: 'Bash', command: 'cargo test' })

  expect([`seed ${seed}`, ran ? '' : JSON.stringify(answer)]).toEqual([`seed ${seed}`, ''])
})

test('formats elapsed seconds like ps', async () => {
  expect(etime(5)).toBe('00:05')
  expect(etime(3725)).toBe('01:02:05')
  expect(etime(90061)).toBe('1-01:01:01')
})
