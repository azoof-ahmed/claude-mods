import { expect, test } from 'claude-code/testing'
import { isLight, isShell, startsHeavy } from '../hooks/shell'

const HEAVY =
  /\b(tsc|vitest|jest|playwright|oxlint|eslint|xcodebuild|gradlew)\b|\b(bun|npm|pnpm|yarn)( (run|workspace \S+|-\S+|--\S+( [^-\s]\S*)?))* (typecheck|test|t|build|lint|check)\b|\bturbo (run )?(typecheck|test|build|lint)\b|\bcargo( (\+|-)\S+)* (build|b|test|t|check|c|clippy|run|r|bench|doc|nextest)\b/

/** Each starts a heavy job on this machine, however it is spelled. */
const RUNS = [
  'bun run test',
  'cd app && npm run build 2>&1 | tail -5',
  'FOO=1 npx tsc --noEmit',
  'echo start; ./gradlew assembleDebug',
  'echo "$(npx jest --json)"',
  'out=`yarn lint`',
  'for d in a b; do npm test; done',
  'if true; then cargo test; fi',
  'timeout 60 npx vitest run',
  "bash -c 'cd x && npm run typecheck'",
  "bash <<EOF\nnpm run build\nEOF",
  'find . -name "*.ts" -exec eslint {} +',
  'ls | xargs npx eslint',
  'nicotine agent run -n t -- cargo test',
  'cat <(npx tsc -v)',
  "cat > f <<E\ntext\nE\nnpm run build",
  "npm run \\\n build",
  'npm run build > log 2>&1 &',
  'npm "run" build',
  "n\\pm test",
  "npm run bu''ild",
  "npm run bu\\\nild",
  'npm   run	build',
  "echo \\\\\nnpm test",
  "ls # note \\\nnpm test",
  "echo $'\\'' ; npm test #'",
  "echo \"${x:-\"'\"}\" ; npm test #'",
  'echo ${x:- #} ; npm test',
  "echo \\>& npm test",
  '$(echo npm test)',
  'eval "$(echo npm test)"',
  'sh -c "$(echo npm test)"',
  'x=$(echo ")" ; npm test)',
  "echo `echo \\`npm test\\``",
  'echo $((npm test) )',
  "cat <<E\n$(npm run build)\nE",
  "cat <<E\n`npm run build`\nE",
  'echo "npm test" | sh',
  'printf "npm test" | tee /dev/stderr | bash',
  'echo "npm test" | { bash; }',
  'bash <<< "npm test"',
  "cat <<E | bash\nnpm test\nE",
  "sudo bash <<E\nnpm test\nE",
  "env bash <<E\nnpm test\nE",
  "cat > x.sh <<'E'\nnpm test\nE\nbash x.sh",
  "cat > x.sh <<'E'\nnpm test\nE\nchmod +x x.sh && ./x.sh",
  'python3 -c "print(1)" "npm test"',
  "cat <<'E'\nfoo \\\nE\nnpm test",
  "git commit -m \"$(cat <<'E'\ndon't (worry)\nE\n)\" && npm test",
  'X="npm test"; $X',
  't() { npm test; }; t',
  'function grep { npm test; }; grep',
  'echo() { "$@"; }; echo npm test',
  "trap 'npm test' EXIT",
  'command npm test',
  'builtin command npm test',
  'env -i FOO=1 npm test',
  'env -S "npm test"',
  'env -u cat npm test',
  'sudo -u git npm test',
  'sudo -nu git npm test',
  'xargs -I cat npm test cat',
  'nice -n 10 npm test',
  'timeout -k 5 60 npm test',
  'time -p npm test',
  'ls | xargs env npm test',
  'find . -okdir npm test ;',
  'find . -exec echo {} + -exec npm test {} +',
  "find . -exec sh -c 'npm test' \\;",
  'git bisect run npm test',
  'git rebase -x "npm test" main',
  "tmux new-session -d 'npm test'",
  "tmux send-keys -t x 'npm test' Enter",
  'repeat 3 npm test',
  'noglob npm test',
  'for x in "npm test"; do $x; done',
  'case x in a) npm test;; esac',
  'cargo build',
  'cargo build --release 2>&1 | tail -20',
  'bash -c "cargo test"',
  `sh -c "bash -c 'cargo test'"`,
  'ls crates | xargs cargo test -p',
  'ls | xargs -n1 cargo check -p',
  'env X=1 cargo build',
  'env -i PATH=/usr/bin cargo build',
  'X=1 cargo test',
  "cat > b.sh <<'E'\ncargo build\nE\nbash b.sh",
  "cat > b.sh <<'E'\ncargo build\nE\nchmod +x b.sh && ./b.sh",
  "nicotine resource run board -- sh -c 'cargo test'",
  'piforge prep -- cargo build',
  'piforge -C . prep -- sh -c "cargo test"',
  'piforge run -- true && cargo build',
  "piforge run -- sh -c 'echo hi'; cargo test",
  'echo "cargo test" > run.txt; sh run.txt',
  'echo "cargo test" >> notes.md; cp notes.md x.sh; ./x.sh',
  'echo "cargo test" >> notes.md; cat notes.md > x.sh; ./x.sh',
  'echo "cargo test" | tee x.sh >/dev/null; sh x.sh',
  'run() { "$@"; }; run cargo test',
  "printf 'cargo build' | xargs env",
  "printf 'cargo build' | xargs nice",
  "printf 'cargo build' | xargs timeout 600",
  "printf 'cargo build' | xargs nohup nice",
  "printf 'cargo build' | xargs xargs",
  "cat >> requirements.txt <<'E'\ncargo-build-hook @ git+https://x\nE\npip install -r requirements.txt; cargo build",
  'cargo +nightly build',
  'cargo -q test',
  'cargo clippy --all-targets',
  'cargo +stable -q b',
  'pnpm --filter web build',
  'pnpm -r test',
  'npm t',
  'yarn workspace x test',
  'R=/x/node_modules/.bin; $R/oxfmt a.json && $R/oxlint deploy',
  'T="cargo test --locked"; $T --bin x',
  'for c in test clippy; do cargo $c; done',
  'bun ./node_modules/typescript/bin/tsc --noEmit',
  'node --max-old-space-size=8192 /x/node_modules/vitest/vitest.mjs run',
  'pnpm --filter web exec vitest run',
  'bunx --bun jest',
  '(cd phone && ./gradlew --no-daemon :ui:jvmTest)',
  'CARGO_TARGET_DIR=/x cargo check --manifest-path /w/Cargo.toml 2>&1 | grep -E "^error" | head',
  'nicotine lead note state "tests run"; bun test ./a.test.ts 2>&1 | tail -50',
  "cat > job.sh <<\"E\"\ncargo test\nE\nsh -c \"$(cat job.sh)\"",
  "cat > job.sh <<\"E\"\ncargo test\nE\ncp job.sh /tmp/b.sh; nohup bash /tmp/b.sh > log 2>&1 &",
  'step() { echo "== $1"; shift; "$@"; }; step "unit tests" cargo test --locked',
  "tmux new-session -d -s t 'cd x && cargo build'",
  'python3 -m playwright test',
]

/** Text, questions and jobs for another machine: nothing heavy starts here, whatever else the script does. */
const TEXT = [
  'nicotine resource run heavy -- cargo test',
  'nicotine resource run -p high heavy -- env X=1 cargo build',
  'nicotine resource run heavy,device:X -- ./gradlew assembleDebug',
  'ps aux | grep gradlew',
  'ps -axo pid,command | grep -E "gradlew|foldapk"',
  'pgrep -fl org.gradle.appname=gradlew',
  "piforge -C /w run -- sh -c '. .toolchain/env; for o in main c75; do echo \"== OLD $o\"; OLD_RULES=$o cargo test --bin x config:: 2>&1 | grep -v \"^warning\\|Compiling\"; done; true'",
  "cat > /s/old.py <<'E'\nprint(1)\nE\npython3 /s/old.py\npiforge -C /w run -- sh -c 'cargo test'\ngit checkout -- src",
  'piforge -C /w build test',
  'piforge build test && python3 report.py',
  'nicotine resource run board -- piforge -C /w build plugin-test -- ./heavy-job-guard',
  'nicotine resource run board -- piforge -C /w run -- cargo test',
  'nicotine resource run --timeout 60 board -- piforge run -- sh -c "cargo test"',
  'piforge ci && piforge run -- cargo build --release; bun scripts/notify.ts',
  'piforge prep my-task && piforge run -- cargo test',
  'ssh board "cd x && cargo test" && python3 parse.py',
  'nicotine agent send lead "cargo test passes on the board"; python3 x.py',
  'echo "next: cargo test" >> notes.md; python3 x.py',
  "cat >> card.md <<'E'\n- cargo test passes on the board\nE\nbun x.ts",
  'git commit -m "fix: cargo test on board" && bun run deploy',
  "git commit -F - <<'E'\ncargo test passes\nE\npython3 x.py",
  "git commit -m \"$(cat <<'E'\ncargo test passes\nE\n)\" && python3 x.py",
  "nicotine agent send lead \"$(cat <<'E'\nran cargo test\nE\n)\"; bun x.ts",
  'echo "cargo test" | grep -c cargo; python3 x.py',
  'echo "cargo test" > /dev/null; python3 x.py',
  "S=/x; mkdir -p $S; cat > $S/probe.ts <<'E'\nconsole.log(1)\nE\ncat > $S/notes.md <<'E'\ncargo test\nE\nbun $S/probe.ts",
  'while pgrep -f "cargo build" >/dev/null; do sleep 5; done; python3 next.py',
  'until ! pgrep -fl "cargo (build|test)"; do sleep 10; done',
  'piforge run -- cargo test 2>&1 | tail -5 > out.log; python3 parse.py',
  'ssh -o BatchMode=yes host "cargo test" && python3 parse.py',
  'ssh host -T "cargo test"',
  'echo "cargo test" | pbcopy',
  'echo "cargo build" > run.txt; sh *.sh',
  'echo "cargo build" | sort > counts.txt; python3 x.py',
  "pgrep -fl 'Simulator|xcodebuild'",
  "cat > notes.md <<'E'\nrun cargo test -- --nocapture\nE\nls",
  "python3 - <<E\nprint(\"npm run build\")\nE",
  'git commit -m "fix: jest config; npm run test passes"',
  'gh pr create --body "checked with cargo test (board)"',
  'grep -rn "bun run test" . | head',
  'ps aux | grep -E "vitest|jest"',
  'echo "then: npm run build"',
  'ls # npm run build',
  'nicotine agent send a "please run cargo test"',
  'piforge run -- cargo test',
  'ls | xargs grep vitest',
  'ls | xargs -n 1 grep vitest',
  'sudo -n grep vitest /etc/hosts',
  "git commit -m \"$(cat <<'E'\ndon't (run) npm test\nE\n)\" && git push",
  'cd app && git -C x log --grep "npm test" | head -5',
  "sed -n '1,20p' vitest.config.ts",
  "sed -i '' 's/jest/vitest/g' a.ts",
  'N=$(pgrep -f vitest | wc -l); echo $((N + 1))',
  'until grep -q "npm test" log; do sleep 5; done',
  'find . -name "jest.config.*" -exec grep -l vitest {} +',
  'ssh -o BatchMode=yes board.example "cargo test"',
  'tmux display-message "npm test done"',
  'command -v jest',
  'nicotine agent new claude -p "then cargo test on the board"',
  'if [ -f a ]; then cat jest.config.js; fi',
  'echo "npm test" > notes.txt',
  '/usr/bin/grep vitest a',
  'echo ${x:-1} $((2 * 3)) vitest',
  'nicotine lead note state "bun run check:all runs on the PC"; nicotine bus reply 7 "cargo test is green"',
  'nicotine agent park --until time:15m --note "send it once xcodebuild pid 34685 is done"',
  'nicotine bus log 2>&1 | grep -iE "ready|playwright|bun test" | tail -30',
  'nicotine @lead "lint, tsc and jest have not run yet"; echo rc=$?',
  'perl -pi -e "s/a/b/" x.rs && git commit -qm "e2e: cargo test covers it" && nicotine bus send @lead "cargo test next"',
  'sed "s/cargo check/cargo test/" a.sh > b.sh; python3 fix.py',
  "cat > job.sh <<\"E\"\ncargo clippy\ncargo test\nE\nsh -n job.sh && echo ok",
  "cat > job.sh <<\"E\"\ncargo test\nE\nbash /s/pcforge.sh -C /w run -- bash job.sh",
  "P=/s/pcforge.sh; cat > /w/.j.sh <<\"E\"\n. .toolchain/env\ncargo test\nE\nbash $P -C /w run -- bash .j.sh; bash $P status",
  "cat > job.sh <<\"E\"\ncargo test\nE\npiforge run --detach -- sh -c \"$(cat job.sh)\"",
  "ssh pc \"wsl.exe -- bash -s\" <<\"E\"\ncargo test\nE",
  "python3 - /s/x.sh <<\"E\"\ns = open(\"x\").read()\ns += \"\"\"\ncargo test --locked || exit 1\n\"\"\"\nE",
  'X="${1:-"a b"}"; echo "${X#"cargo test"}"; python3 x.py',
  'xcodebuild -version; pod --version; xcrun simctl list',
  'npx tsc --version && cargo test --help | head',
  './gradlew --stop',
  'npx playwright install chromium',
  'cat playwright.config.ts; ./jest.setup.sh; bun vitest.config.ts',
  'while pgrep -x xcodebuild >/dev/null; do sleep 5; done; nicotine bus digest',
]

test('finds the command that would run', async () => {
  for (const c of RUNS) {
    expect([c, startsHeavy(c, HEAVY)]).toEqual([c, true])
  }
})

test('text and jobs for another machine start nothing', async () => {
  for (const c of TEXT) {
    expect([c, startsHeavy(c, HEAVY)]).toEqual([c, false])
  }
})

test('a pattern of the user counts from the program on', async () => {
  expect(startsHeavy('make -j8 all', /make -j\d+/)).toBe(true)
  expect(startsHeavy('echo make -j8', /make -j\d+/)).toBe(false)
})

/** A small seeded generator, so a failure can be replayed from the seed it prints. */
function random(seed: number) {
  let x = seed >>> 0 || 1

  const next = () => {
    x ^= x << 13
    x ^= x >>> 17
    x ^= x << 5

    return (x >>> 0) / 4294967296
  }

  return { next, pick: <T>(list: readonly T[]): T => list[Math.floor(next() * list.length)] as T }
}

const NASTY = [
  '', ' ', 'cargo test', 'CARGO TEST', 'Cargo Build', '1234567890', '*', '?', '[a-z]*', '{a,b}', '~', '$HOME', '$(x)', '`x`',
  '"', "'", '\\', '\n', '\r\n', '\t', '\u0000', '\u0007', '\u001b[31m', 'é', '日本語', '🚀', 'a'.repeat(5000), ';', '|', '&',
  '>', '<<E', '#', '!', '-', '--', '\u202e', 'cargo\ntest', 'npm run build',
]
const LIGHT_PIECES = ['ls', 'git status', 'pwd', 'echo ok', 'sleep 1', 'git -C x log -1', 'grep -c x f']
const UNKNOWN_PIECES = ['python3 x.py', 'bun x.ts', './tool', 'node a.js', 'make lint-docs']
const BUILDS = ['cargo build', 'cargo test', 'npm run build', 'npx tsc --noEmit', './gradlew assemble']
const single = (s: string) => `'${s.replaceAll("'", `'\\''`)}'`
const double = (s: string) => '"' + s.replace(/[\\"$`]/g, m => '\\' + m) + '"'

function text(r: ReturnType<typeof random>): string {
  const parts = Array.from({ length: 1 + Math.floor(r.next() * 4) }, () => r.pick(NASTY))

  return parts.join(r.pick([' ', '', '\n', 'cargo test']))
}

test('generated: quoted text is text, beside commands it cannot vouch for', async () => {
  const seed = Date.now() % 100000
  const r = random(seed)
  const started = Date.now()

  for (let n = 0; n < 400; n += 1) {
    const message = `${text(r)} cargo test`
    const said = r.pick([
      `nicotine agent send lead ${double(message)}`,
      `echo ${single(message)}`,
      `git commit -m ${double(message)}`,
      `echo ${double(message)} >> notes.md`,
      `piforge run -- sh -c ${single(message)}`,
      // a remote command that begins with a dash is read as an option, and -oProxyCommand runs here
      `ssh board ${single(`echo ${message}`)}`,
    ])
    const script = [said, r.pick(UNKNOWN_PIECES), r.pick(LIGHT_PIECES)].sort(() => r.next() - 0.5).join(r.pick(['; ', ' && ', '\n']))

    expect([`seed ${seed}`, script, startsHeavy(script, HEAVY)]).toEqual([`seed ${seed}`, script, false])
  }

  expect(10000).toBeGreaterThan(Date.now() - started)
})

test('generated: a build on a line of its own counts, whatever comes before it', async () => {
  const seed = Date.now() % 100000
  const r = random(seed)
  const started = Date.now()

  for (let n = 0; n < 400; n += 1) {
    const quote = r.pick([single, double])
    const before = [`echo ${quote(text(r))}`, r.pick([...LIGHT_PIECES, ...UNKNOWN_PIECES])].join(r.pick(['; ', '\n']))
    const script = `${before}\n${r.pick(BUILDS)}`

    expect([`seed ${seed}`, script, startsHeavy(script, HEAVY)]).toEqual([`seed ${seed}`, script, true])
  }

  expect(10000).toBeGreaterThan(Date.now() - started)
})

test('generated: any input gives an answer quickly', async () => {
  const seed = Date.now() % 100000
  const r = random(seed)
  const started = Date.now()

  for (let n = 0; n < 300; n += 1) {
    const script = Array.from({ length: 1 + Math.floor(r.next() * 12) }, () => r.pick([...NASTY, ...LIGHT_PIECES, ...UNKNOWN_PIECES, ...BUILDS])).join(r.pick(['', ' ', '\n', '|', ';', '(', ')', '{', '}']))

    expect([`seed ${seed}`, typeof startsHeavy(script, HEAVY)]).toEqual([`seed ${seed}`, 'boolean'])
  }

  expect(10000).toBeGreaterThan(Date.now() - started)
})

test('a long script is judged in time that grows with its length', async () => {
  // ten thousand commands, each writing a note and naming the one before: every file reaches the next command
  const script = (n: number) =>
    Array.from({ length: n }, (_, k) => `echo "cargo test" > n${k}.md; python3 x.py n${k - 1}.md`).join('\n') + '\ncargo test'
  const time = (n: number) => {
    const started = performance.now()

    expect(startsHeavy(script(n), HEAVY)).toBe(true)

    return performance.now() - started
  }
  const small = Math.max(time(1000), 1)
  const large = time(10000)

  // ten times the commands: linear is about ten times the time, quadratic a hundred
  expect(small * 40).toBeGreaterThan(large)
  expect(5000).toBeGreaterThan(large)

  const quiet = Array.from({ length: 10000 }, (_, k) => (k % 2 === 0 ? 'echo "cargo test" | grep c' : 'python3 x.py')).join('\n')

  expect(startsHeavy(quiet, HEAVY)).toBe(false)
  expect(startsHeavy(`${quiet}\ncargo test`, HEAVY)).toBe(true)
})

test('a process is light by its program, not by a word in its path', async () => {
  for (const c of [
    'grep -rn npm test',
    '/opt/homebrew/bin/gh pr create --body "npm test"',
    '/home/a/.local/bin/claude -p "npm test"',
    'C:\\tools\\git.exe commit -m "npm test"',
    '"C:\\Program Files\\Git\\cmd\\git.exe" commit -m "npm test"',
  ]) {
    expect([c, isLight(c)]).toEqual([c, true])
  }

  for (const c of [
    '/home/a/cat dir/node_modules/.bin/jest',
    'C:\\ps test\\node_modules\\.bin\\jest',
    'C:\\Program Files\\nodejs\\node.exe jest',
    '"C:\\Program Files\\nodejs\\node.exe" jest',
    'node /x/.bin/vitest',
  ]) {
    expect([c, isLight(c)]).toEqual([c, false])
  }
})

test('a shell is told apart from a job by its program', async () => {
  for (const c of ['/bin/zsh -c while pgrep -f "cargo build"; do sleep 5; done', 'bash -c cargo test', 'C:\\Windows\\System32\\cmd.exe /c npm test', 'pwsh -Command npm test']) {
    expect([c, isShell(c)]).toEqual([c, true])
  }

  for (const c of ['cargo test', '/home/a/sh dir/node_modules/.bin/jest', 'node /x/.bin/vitest', 'python3 -c "cargo test"']) {
    expect([c, isShell(c)]).toEqual([c, false])
  }
})
