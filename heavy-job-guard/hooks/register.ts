import type { EngineInterface, Register } from 'claude-code'
import { judgeProcess, startsHeavy } from './shell'

type Job = { pid: number; elapsed: string; command: string }

const SHOWN_JOBS = 3
/**
 * A tool server an agent session keeps open, whatever it is named after: never a job. Only the
 * program counts, so a job on a folder named like one is still a job.
 */
const MCP_SERVER =
  /^"?(?:\S*[/\\])?(?:(?:node|bun|bunx|npx|uvx|deno|npm exec|pnpm dlx|yarn dlx|bun x)(?:\.exe)?"?(?: (?:-y|--yes|--|--\S+=\S+))* "?)?(?:\S*[@/\\-]mcp(?:@[\w.^~-]+)?|(?:\S*[/\\])?playwright(?:@[\w.^~-]+)? (?:run-)?mcp(?:-server)?)(?:\.[cm]?js|\.exe|\.cmd)?"?(?=\s|$)/
const SHOWN_CHARS = 120

/** Claude's Bash tool wraps each command as `zsh -c source … && eval '<command>' …`. */
const WRAPPED = /^(\S*sh -l?c (?:-l )?source .*?\beval )'((?:[^']|'\\''|'"'"')*)'(.*)$/

/** The command Claude's shell was given, and the rest of that shell's line. */
function unwrap(command: string): { script: string; around: string } | undefined {
  const m = WRAPPED.exec(command)

  if (m === null) {
    return undefined
  }

  // ps on macOS prints a newline as \012 and a tab as \011
  const script = (m[2] ?? '').replace(/'\\''|'"'"'/g, `'`).replaceAll('\\012', '\n').replaceAll('\\011', '\t')

  return { script, around: `${m[1]} ${m[3]}` }
}

function clip(text: string): string {
  return text.length > SHOWN_CHARS ? `${text.slice(0, SHOWN_CHARS - 1)}…` : text
}

/** Seconds as `ps` prints an elapsed time: `mm:ss`, `hh:mm:ss` or `d-hh:mm:ss`. */
export function etime(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  const two = (n: number) => String(n).padStart(2, '0')
  const days = Math.floor(s / 86400)
  const hours = Math.floor((s % 86400) / 3600)
  const clock = `${two(Math.floor((s % 3600) / 60))}:${two(s % 60)}`

  if (days > 0) {
    return `${days}-${two(hours)}:${clock}`
  }

  return hours > 0 ? `${two(hours)}:${clock}` : clock
}

/**
 * The machine's processes as `pid etime command` lines: `ps` on macOS and Linux, and
 * Windows' process table through PowerShell where `ps` is missing or is not the BSD/procps one.
 */
async function processList($: EngineInterface): Promise<string | undefined> {
  const ps = await $.process.run(['ps', '-axo', 'pid=,etime=,command=']).catch(() => undefined)

  if (ps !== undefined && ps.exitCode === 0) {
    return ps.stdout
  }

  const script =
    'Get-CimInstance Win32_Process | Where-Object { $_.CommandLine } | ForEach-Object { ' +
    "'{0} {1} {2}' -f $_.ProcessId, [int]((Get-Date) - $_.CreationDate).TotalSeconds, $_.CommandLine }"
  const win = await $.process
    .run(['powershell', '-NoProfile', '-NonInteractive', '-Command', script], { timeoutMs: 20000 })
    .catch(() => undefined)

  if (win === undefined || win.exitCode !== 0) {
    $.ui.toast(`${$.plugin.name}: cannot list processes on this machine, so heavy jobs are not checked`)

    return undefined
  }

  return win.stdout
    .split(/\r?\n/)
    .map(line => line.replace(/^(\d+) (\d+) /, (_, pid: string, secs: string) => `${pid} ${etime(Number(secs))} `))
    .join('\n')
}

/** A build daemon above this share of a CPU is working, not waiting for the next build. */
const BUSY_CPU = 5

/** Which of these processes use more than `BUSY_CPU`; one that can't be read counts as busy. */
async function busy($: EngineInterface, pids: number[]): Promise<Set<number>> {
  const ps = await $.process.run(['ps', '-o', 'pid=,pcpu=', '-p', pids.join(',')]).catch(() => undefined)
  const cpu = new Map<number, number>()

  for (const line of ps?.exitCode === 0 ? ps.stdout.split('\n') : []) {
    const m = /^\s*(\d+)\s+([\d.]+)\s*$/.exec(line)

    if (m !== null) {
      cpu.set(Number(m[1]), Number(m[2]))
    }
  }

  return new Set(pids.filter(pid => (cpu.get(pid) ?? Infinity) > BUSY_CPU))
}

/**
 * The heavy jobs running on the machine, parents first. Only a program counts (a compiler, a test
 * runner, gradle, a build daemon while it works), never a shell, a wrapper or a waiting loop that
 * only mentions one. Claude's own shell counts when its script would start a job.
 */
export async function runningJobs(
  $: EngineInterface,
  pattern: RegExp,
  ignore: RegExp,
): Promise<Job[]> {
  const listing = await processList($)

  if (listing === undefined) {
    return []
  }

  const jobs: Job[] = []
  const daemons: Job[] = []

  for (const line of listing.split('\n')) {
    const match = /^\s*(\d+)\s+(\S+)\s+(.*)$/.exec(line)
    const command = match?.[3] ?? ''

    if (match === null || MCP_SERVER.test(command) || ignore.test(command)) {
      continue
    }

    // Claude's shell only starts the programs of its script, and they are listed by themselves:
    // the shell never counts, so a loop that waits on a build by its name isn't one
    const shell = unwrap(command)
    const kind = shell === undefined ? judgeProcess(command, pattern) : 'no'
    const job = { pid: Number(match[1]), elapsed: match[2] ?? '', command: shell?.script ?? command }

    if (kind === 'job') {
      jobs.push(job)
    } else if (kind === 'daemon') {
      daemons.push(job)
    }
  }

  const working = daemons.length === 0 ? new Set<number>() : await busy($, daemons.map(d => d.pid))

  return [...jobs, ...daemons.filter(d => working.has(d.pid))].sort((a, b) => a.pid - b.pid)
}

export function describeJobs(jobs: readonly Job[]): string {
  const shown = jobs
    .slice(0, SHOWN_JOBS)
    .map(job => `  pid ${job.pid} (running ${job.elapsed}): ${clip(job.command)}`)
  const more = jobs.length > SHOWN_JOBS ? [`  …and ${jobs.length - SHOWN_JOBS} more`] : []

  return [...shown, ...more].join('\n')
}

export const register: Register = (on, options) => {
  const pattern = new RegExp(String(options.pattern))
  const ignore = new RegExp(String(options.ignore))

  on('tool.call', { tool: 'Bash' }, async ($, e, next) => {
    if (!startsHeavy(e.command, pattern)) {
      return next(e)
    }

    if (options.subagents === 'deny' && e.agentId !== undefined) {
      return {
        deny:
          `${$.plugin.name}: subagents don't run heavy jobs here (typecheck, tests, builds). ` +
          'Finish your edits and report back; the main agent runs this one.',
      }
    }

    const jobs = await runningJobs($, pattern, ignore)

    if (jobs.length === 0) {
      return next(e)
    }

    if (options.mode === 'warn') {
      $.ui.toast(`${$.plugin.name}: starting a heavy job while ${jobs.length} already run`)

      return next(e)
    }

    return {
      deny: [
        `${$.plugin.name}: a heavy job is already running on this machine, and two at once ` +
          'compete for its memory and CPU:',
        describeJobs(jobs),
        process.env.NICOTINE_AGENT
          ? 'Run it as `nicotine resource run heavy -- <command>`: it waits its turn and runs when ' +
            'the job ends. Never wait with a loop on `pgrep` or `ps | grep` for the build tool: the ' +
            'loop matches its own shell and never ends.'
          : 'Wait for it to finish (watch the pid with Monitor, or come back to this later), then run ' +
            'the command again. Never wait with a loop on `pgrep -f` for the build tool: the loop ' +
            'matches its own shell and never ends.',
        'Do not reword the command to get past this check.',
      ].join('\n'),
    }
  }).catch(($, e, next) => next(e))
}
