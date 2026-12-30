/**
 * What a shell command would start. A heavy job counts only where a program is started: the words
 * of a commit message, a note, a search, a here-document or a message to another agent are text,
 * whatever else the script does. A job this misses (one behind a script's own name) is seen in the
 * process list as soon as it runs.
 */

/** `redirAt`: where in `text` an unquoted `<` or `>` begins a redirection, or -1. */
type Word = { text: string; inner: Simple[][]; redirAt: number }
/** `inner`: scripts in its here-document. `piped`: it reads what the command before it prints. */
type Simple = { words: Word[]; heredoc: string; inner: Simple[][]; piped: boolean }

const SHELLS = new Set('sh bash zsh dash ksh fish source .'.split(' '))
/** Programs that run the command after their own options: which options take a value, and how many words come first. */
const WRAPPERS: Record<string, { values: string; first?: number }> = {
  sudo: { values: 'ugphCDRTUrt' },
  time: { values: 'fo' },
  nice: { values: 'n' },
  nohup: { values: '' },
  env: { values: 'uCP' },
  command: { values: '' },
  builtin: { values: '' },
  exec: { values: 'a' },
  timeout: { values: 'ks', first: 1 },
  caffeinate: { values: 'tw' },
  stdbuf: { values: 'ioe' },
  xargs: { values: 'InPLEJRSsda' },
  repeat: { values: '', first: 1 },
  noglob: { values: '' },
  setsid: { values: '' },
  ionice: { values: 'cnp' },
}
/** Programs that start the one named after their options. */
const LAUNCHERS = /^(node|bun|bunx|npx|npm|pnpm|yarn|uvx?|pipx|deno|python[\d.]*|corepack|mise|dotenv|poetry|bundle)$/
const LAUNCH_WORDS = /^(run|exec|x|dlx|tool)$/
/** Options that make a build tool print something about itself instead of building. */
const QUERY = /^(--version|-version|-V|--help|-help|-license|-list|-showsdks|-showBuildSettings|-showdestinations|-find-executable|--stop|--status)$/
const ASSIGNS = /^[A-Za-z_]\w*(\[[^\]]*\])?\+?=/
const KEYWORD = /^(if|then|elif|else|while|until|do|!|\{|\})$/
/** `${…}` with nothing in it that could be read another way. */
const PARAMETER = /^\$\{[^}"'`\\(\s]*\}/
const ARITHMETIC = /^\$\(\([^()`]*\)\)/

/** Reads a script into commands. What it can't follow is read as well as it can. */
class Parser {
  i = 0
  private pending: { tag: string; tabs: boolean; expands: boolean; into: Simple }[] = []

  constructor(
    private s: string,
    private depth = 0,
  ) {}

  /** Commands up to the end, or up to the `)` that closes a substitution. */
  script(nested = false): Simple[] {
    const commands: Simple[] = []
    const fresh = (piped = false): Simple => ({ words: [], heredoc: '', inner: [], piped })
    let command = fresh()
    let word: Word | undefined
    let parens = 0
    let redirect = false

    const open = () => (word ??= { text: '', inner: [], redirAt: -1 })
    const endWord = () => {
      if (word !== undefined) {
        command.words.push(word)
        word = undefined
      }
    }
    const endCommand = (piped = false) => {
      endWord()

      if (command.words.length > 0 || command.inner.length > 0) {
        commands.push(command)
      }

      command = fresh(piped)
    }

    if (this.depth > 20) {
      this.i = this.s.length
    }

    while (this.i < this.s.length) {
      const c = this.s[this.i] ?? ''
      const wasRedirect = redirect

      redirect = false

      if (c === '\n') {
        endCommand()
        this.i += 1
        this.heredocs()
        continue
      }

      if (c === '\\') {
        if (this.s[this.i + 1] !== '\n') {
          open().text += this.s[this.i + 1] ?? ''
        }

        this.i += 2
        continue
      }

      if (c === "'" || this.s.startsWith("$'", this.i)) {
        const w = open()

        w.text += c === "'" ? this.single() : this.ansi()
        continue
      }

      if (c === '"' || this.s.startsWith('$"', this.i)) {
        const w = open()

        this.i += c === '"' ? 1 : 2
        this.double(w, '"')
        continue
      }

      if (this.expansion(open)) {
        continue
      }

      if (this.s.startsWith('<(', this.i) || this.s.startsWith('>(', this.i) || this.s.startsWith('=(', this.i)) {
        this.i += 2
        open().inner.push(this.nested())
        continue
      }

      if (this.s.startsWith('<<<', this.i)) {
        endWord()
        open().text += '<<<'
        open().redirAt = 0
        endWord()
        this.i += 3
        continue
      }

      if (this.s.startsWith('<<', this.i)) {
        const m = /^<<(-?)[ \t]*(?:'([^'\n]+)'|"([^"\n$`\\]+)"|([\w.-]+))(?=[\s;|&<>)]|$)/.exec(this.s.slice(this.i, this.i + 300))

        if (m === null) {
          this.i += 2
          continue
        }

        endWord()
        this.pending.push({ tag: m[2] ?? m[3] ?? m[4] ?? '', tabs: m[1] === '-', expands: m[4] !== undefined, into: command })
        this.i += m[0].length
        continue
      }

      if (c === '#' && word === undefined) {
        const nl = this.s.indexOf('\n', this.i)

        this.i = nl < 0 ? this.s.length : nl
        continue
      }

      // a redirection's & is not the end of a command
      if (c === '&' && (wasRedirect || this.s[this.i + 1] === '>')) {
        open().text += c
        this.i += 1
        continue
      }

      if (c === ')') {
        if (parens === 0 && nested) {
          endCommand()
          this.i += 1

          return commands
        }

        parens -= 1
      } else if (c === '(') {
        parens += 1
      }

      if (c === '|') {
        const or = this.s[this.i + 1] === '|'

        endCommand(!or)
        this.i += or || this.s[this.i + 1] === '&' ? 2 : 1
        continue
      }

      if (c === ';' || c === '&' || c === '(' || c === ')') {
        endCommand()
        this.i += 1
        continue
      }

      if (c === ' ' || c === '\t' || c === '\r') {
        endWord()
        this.i += 1
        continue
      }

      redirect = c === '>' || c === '<'

      if (redirect && open().redirAt < 0) {
        open().redirAt = open().text.length
      }

      open().text += c
      this.i += 1
    }

    endCommand()

    return commands
  }

  private nested(): Simple[] {
    this.depth += 1

    const script = this.script(true)

    this.depth -= 1

    return script
  }

  /** `$(…)`, `$((…))` and backquotes, in or out of double quotes. */
  private expansion(open: () => Word): boolean {
    const sum = ARITHMETIC.exec(this.s.slice(this.i, this.i + 300))

    if (sum !== null) {
      open().text += sum[0]
      this.i += sum[0].length

      return true
    }

    if (this.s.startsWith('${', this.i) || this.s.startsWith('$[', this.i)) {
      const m = PARAMETER.exec(this.s.slice(this.i, this.i + 300))
      const length = m?.[0].length ?? this.parameter()

      open().text += this.s.slice(this.i, this.i + length)
      this.i += length

      return true
    }

    if (this.s.startsWith('$(', this.i)) {
      this.i += 2
      open().inner.push(this.nested())

      return true
    }

    if (this.s[this.i] !== '`') {
      return false
    }

    const m = /^`((?:\\[^]|[^`\\])*)`/.exec(this.s.slice(this.i))

    if (m === null) {
      this.i = this.s.length
    } else {
      open().inner.push(new Parser((m[1] ?? '').replace(/\\([`\\$])/g, '$1'), this.depth + 1).script())
      this.i += m[0].length
    }

    return true
  }

  /** The length of a `${…}` (or `$[…]`) that holds quotes, escapes or other expansions. */
  private parameter(): number {
    const close = this.s[this.i + 1] === '{' ? '}' : ']'
    let quote = ''
    let depth = 0

    for (let at = this.i + 2; at < this.s.length; at += 1) {
      const c = this.s[at] ?? ''

      if (c === '\\') {
        at += 1
      } else if (quote === "'") {
        quote = c === "'" ? '' : quote
      } else if (c === '"') {
        quote = quote === '' ? c : ''
      } else if (c === "'" && quote === '') {
        quote = c
      } else if (this.s.startsWith('${', at)) {
        depth += 1
        at += 1
      } else if (c === close && quote === '') {
        if (depth === 0) {
          return at + 1 - this.i
        }

        depth -= 1
      } else if (c === '\n' && depth === 0 && quote === '') {
        break
      }
    }

    // never closed: only the two characters it began with
    return 2
  }

  private single(): string {
    const close = this.s.indexOf("'", this.i + 1)

    const end = close < 0 ? this.s.length : close
    const text = this.s.slice(this.i + 1, end)

    this.i = end + 1

    return text
  }

  private ansi(): string {
    const m = /^\$'((?:\\[^]|[^'\\])*)'/.exec(this.s.slice(this.i))

    this.i = m === null ? this.s.length : this.i + m[0].length

    return (m?.[1] ?? '').replace(/\\([nrt])/g, ' ').replace(/\\(.)/g, '$1')
  }

  /** Text in which only substitutions are live, up to `close` (or the end, when empty). */
  private double(word: Word, close: string) {
    while (this.i < this.s.length) {
      const c = this.s[this.i] ?? ''

      if (c === close) {
        this.i += 1

        return
      }

      if (c === '\\') {
        if (this.s[this.i + 1] !== '\n') {
          word.text += this.s[this.i + 1] ?? ''
        }

        this.i += 2
      } else if (!this.expansion(() => word)) {
        word.text += c
        this.i += 1
      }
    }
  }

  private heredocs() {
    const due = this.pending

    this.pending = []

    for (const { tag, tabs, expands, into } of due) {
      let body = ''
      let closed = false

      while (this.i < this.s.length && !closed) {
        const nl = this.s.indexOf('\n', this.i)
        const end = nl < 0 ? this.s.length : nl
        const line = this.s.slice(this.i, end)

        this.i = end + 1
        closed = (tabs ? line.replace(/^\t+/, '') : line) === tag

        if (!closed) {
          body += `${line}\n`
        }
      }

      into.heredoc += body

      if (expands) {
        const text = new Parser(body, this.depth + 1)
        const word: Word = { text: '', inner: [], redirAt: -1 }

        text.double(word, '')
        into.inner.push(...word.inner)
      }
    }
  }
}

const base = (path: string) => path.replace(/[/\\]+$/, '').replace(/^.*[/\\]/, '')
/** A program's name wherever it lives: no folder, no script or Windows extension. */
const programOf = (text: string) => base(text).replace(/\.(exe|cmd|bat|[cm]?js)$/i, '')

/** One command as it would start: its words without redirections, and where its output and input go. */
type Command = { words: string[]; to: string[]; input: string }

/** What a script has said so far: files it wrote, variables it set, functions that run their arguments. */
type Known = { pattern: RegExp; files: Map<string, string>; vars: Map<string, string>; runners: Set<string>; steps: number }

/** Replaces the variables the script itself set; others stay as they are. */
function expand(text: string, vars: Map<string, string>): string {
  return text.includes('$') ? text.replace(/\$(?:(\w+)|\{(\w+)\})/g, (all, a?: string, b?: string) => vars.get(a ?? b ?? '') ?? all) : text
}

/** Splits redirections from the words, and collects the text a command is given to read. */
function read(c: Simple, vars: Map<string, string>, printed: Map<Word, string>): Command {
  const words: string[] = []
  const to: string[] = []
  let input = c.heredoc

  for (let at = 0; at < c.words.length; at += 1) {
    const w = c.words[at] as Word

    if (w.redirAt < 0) {
      words.push(expand(w.text, vars) + (printed.get(w) ?? ''))
      continue
    }

    const before = w.text.slice(0, w.redirAt)
    const m = /^(<<<|>>|>\||>&|<&|<>|<|>)(.*)$/s.exec(w.text.slice(w.redirAt))
    const target = expand(m?.[2] || c.words[(at += 1)]?.text || '', vars)

    // `2>` names a descriptor, `test>log` ends a word
    if (before !== '' && !/^(\d+|&)$/.test(before)) {
      words.push(expand(before, vars))
    }

    if (m?.[1] === '<<<') {
      input += target
    } else if (m?.[1]?.startsWith('>') && !/^(\d+|-)$/.test(target)) {
      to.push(base(target))
    }
  }

  return { words, to, input }
}

/** The text a command prints, when the script shows it. */
function prints({ words, input }: Command, files: Map<string, string>): string {
  const name = programOf(words[0] ?? '')

  if (name === 'echo' || name === 'printf') {
    return words.slice(1).filter(w => !/^-[neE]+$/.test(w)).join(' ').replaceAll('\\n', '\n')
  }

  if (name === 'cat') {
    return words.slice(1).map(w => files.get(base(w)) ?? '').join('') || input
  }

  return name === 'tee' ? input : ''
}

/** Where the command a wrapper runs begins. */
function wrapped(words: string[], { values, first = 0 }: { values: string; first?: number }): number {
  let at = 1

  while (/^-./.test(words[at] ?? '')) {
    const t = words[at] ?? ''

    at += 1

    if (t === '--') {
      break
    }

    // the value is either the rest of this word or the next word
    const value = t.startsWith('--') ? -1 : [...t.slice(1)].findIndex(f => values.includes(f))

    if (value >= 0 && value === t.length - 2) {
      at += 1
    }
  }

  return at + first
}

/** Whether a program is only asked about itself (`xcodebuild -version`, `tsc --help`, `gradlew --stop`). */
export function isQuery(words: readonly string[]): boolean {
  const end = words.indexOf('--')

  return (
    (end < 0 ? words : words.slice(0, end)).slice(1).some(w => QUERY.test(w)) ||
    (/^playwright$/.test(programOf(words[0] ?? '')) && /^(install|install-deps|uninstall|show-report|show-trace|codegen|open)$/.test(words[1] ?? ''))
  )
}

/** Whether these words, as a command line, are a heavy job: the pattern has to match from the program on. */
function isJob(words: string[], pattern: RegExp): boolean {
  if (isQuery(words)) {
    return false
  }

  const name = programOf(words[0] ?? '')
  const m = pattern.exec([name, ...words.slice(1)].join(' '))

  // `playwright` is a job, `playwright.config.ts` is a file
  if (m !== null && m.index === 0 && m[0].length >= name.length) {
    return true
  }

  if (!LAUNCHERS.test(name)) {
    return false
  }

  // what a launcher starts: `npx tsc`, `node --flag x/.bin/vitest`, `pnpm --filter web exec jest`
  for (let at = 1; at < Math.min(words.length, 12); at += 1) {
    const w = words[at] ?? ''

    if (w.startsWith('-') || LAUNCH_WORDS.test(w)) {
      continue
    }

    if (isJob(words.slice(at), pattern)) {
      return true
    }

    // only the value of an option may stand before the program
    if (!/^--?[^=]+$/.test(words[at - 1] ?? '')) {
      return false
    }
  }

  return false
}

/** Whether running this command line, with this text on its input, starts a heavy job. */
function starts(all: string[], input: string, known: Known, depth: number): boolean {
  // a script that calls itself, or one built to be slow
  if (depth > 12 || (known.steps -= 1) < 0) {
    return false
  }

  const again = (words: string[]) => starts(words, input, known, depth + 1)
  const script = (text: string) => judge(text, known, depth + 1)
  let at = 0

  for (; at < all.length; at += 1) {
    const w = all[at] ?? ''
    const set = ASSIGNS.exec(w)

    if (w === 'function') {
      at += 1
    } else if (set !== null) {
      known.vars.set(set[0].replace(/\W.*$/s, ''), w.slice(set[0].length))
    } else if (!KEYWORD.test(w)) {
      break
    }
  }

  let words = all.slice(at)

  // `CMD="cargo test"; $CMD`
  if (/\s/.test(words[0] ?? '')) {
    words = [...(words[0] ?? '').trim().split(/\s+/), ...words.slice(1)]
  }

  const name = programOf(words[0] ?? '')
  const args = words.slice(1)

  if (name === '') {
    return false
  }

  if (name === 'for') {
    known.vars.set(args[0] ?? '', args.slice(2).join(' '))

    return false
  }

  if (/^(export|local|declare|typeset|readonly)$/.test(name)) {
    args.filter(w => ASSIGNS.test(w)).forEach(w => again([w]))

    return false
  }

  if (name === 'env' && args.some(w => /^-\w*S/.test(w))) {
    return script(args.slice(args.findIndex(w => /^-\w*S/.test(w))).join(' ').replace(/^-\w*S/, ''))
  }

  if (Object.hasOwn(WRAPPERS, name)) {
    if (name === 'command' && /^-[vV]/.test(args[0] ?? '')) {
      return false
    }

    const rest = words.slice(wrapped(words, WRAPPERS[name] ?? { values: '' }))

    // xargs adds what it reads to the command
    return name === 'xargs' && input !== '' ? again([...rest, ...input.trim().split(/\s+/)]) : again(rest)
  }

  if (SHELLS.has(name)) {
    // -n only checks the syntax
    if (/^-\w*n$/.test(args[0] ?? '')) {
      return false
    }

    const c = args.findIndex(w => /^-\w*c$/.test(w))
    const file = args.find(w => !/^[-+]/.test(w))

    if (c >= 0) {
      return script(args[c + 1] ?? '')
    }

    return file === undefined ? script(input) : script(known.files.get(base(file)) ?? '')
  }

  if (name === 'eval') {
    return script(args.join(' '))
  }

  if (name === 'trap') {
    return script(args[0] ?? '')
  }

  if (name === 'find') {
    return args.some((w, k) => /^-(exec|ok)(dir)?$/.test(w) && again(args.slice(k + 1)))
  }

  if (name === 'git') {
    const run = args.indexOf('run')
    const exec = args.findIndex(w => /^(-x|--exec)$/.test(w))

    return (args.includes('bisect') && run > 0 && again(args.slice(run + 1))) || (args.includes('rebase') && exec > 0 && script(args[exec + 1] ?? ''))
  }

  if (name === 'tmux') {
    return /^(new|neww|splitw|new-session|new-window|split-window|respawn-(pane|window)|send|send-keys)$/.test(args[0] ?? '') && args.some((w, k) => k > 0 && k < 20 && !w.startsWith('-') && script(args.slice(k).join(' ')))
  }

  // the board's client: only `prep -- <command>` runs a command on this machine
  if (name === 'piforge') {
    return args.includes('prep') && args.includes('--') && again(args.slice(args.indexOf('--') + 1))
  }

  if (name === 'nicotine') {
    const sub = args.slice(0, 2).join(' ')
    const end = args.indexOf('--')

    // nicotine's heavy lease queues it behind the job that runs: waiting there is the point
    if (sub === 'resource run' && args.slice(2, end).some(w => w.split(',').includes('heavy'))) {
      return false
    }

    return end > 0 && (/^(resource|agent) (run|new)$/.test(sub) || args[0] === 'shell-run') && again(args.slice(end + 1))
  }

  // a file written further up
  if (known.files.has(base(words[0] ?? ''))) {
    return script(known.files.get(base(words[0] ?? '')) ?? '')
  }

  // `run() { "$@"; }; run "unit tests" cargo test`
  if (known.runners.has(name) && args.some((_, k) => k < 12 && again(args.slice(k)))) {
    return true
  }

  return isJob(words, known.pattern)
}

/** Judges the commands of a script in order, those in its substitutions included. The text it prints is left in `out`. */
function judgeCommands(commands: Simple[], known: Known, depth: number, out: { text: string } = { text: '' }): boolean {
  let piped = ''

  for (const c of commands) {
    const captured = new Map<Word, string>()

    if (c.inner.some(s => judgeCommands(s, known, depth))) {
      return true
    }

    for (const w of c.words) {
      const into = { text: '' }

      if (w.inner.some(s => judgeCommands(s, known, depth, into))) {
        return true
      }

      captured.set(w, into.text.trimEnd())
    }

    const command = read(c, known.vars, captured)
    const input = command.input || (c.piped ? piped : '')

    if (starts(command.words, input, known, depth)) {
      return true
    }

    const [name, ...args] = command.words

    piped = prints({ ...command, input }, known.files)
    out.text = piped

    for (const f of [...command.to, ...(name === 'tee' ? args.map(base) : [])]) {
      known.files.set(f, `${known.files.get(f) ?? ''}${piped}\n`)
    }

    if ((name === 'cp' || name === 'mv') && args.length > 1) {
      const from = known.files.get(base(args[args.length - 2] ?? ''))

      if (from !== undefined) {
        known.files.set(base(args[args.length - 1] ?? ''), from)
      }
    }
  }

  return false
}

function judge(text: string, known: Known, depth: number): boolean {
  if (text.trim() === '') {
    return false
  }

  if (/\$[@*]/.test(text)) {
    for (const m of text.matchAll(/(?:^|[\s;&|])(?:function\s+([\w-]+)|([\w-]+)\s*\(\))/g)) {
      known.runners.add(m[1] ?? m[2] ?? '')
    }
  }

  return judgeCommands(new Parser(text).script(), known, depth)
}

/**
 * Whether running `text` in a shell would start a job `pattern` names. Only a command counts: a
 * program the script starts itself, through a wrapper, a shell it hands text to, or a file it wrote.
 */
export function startsHeavy(text: string, pattern: RegExp): boolean {
  return judge(text, { pattern, files: new Map(), vars: new Map(), runners: new Set(), steps: 50000 }, 0)
}

/** Seen in the process list these are never the job: what they start is listed by itself. */
const LIGHT_PROCESS = new Set(
  (
    'echo printf cat tee grep egrep fgrep rg ag pgrep pkill ps kill ls which head tail cut uniq wc tr sort diff stat file ' +
    'du df mkdir touch cp mv rm ln chmod jq curl sleep date find sed awk ssh scp rsync git gh tmux claude codex gemini ' +
    'opencode nicotine piforge less man open vi vim nvim nano emacs code script expect'
  ).split(' '),
)
/**
 * nicotine's and pi-forge's wrappers, wherever they were built (a worktree's target folder).
 * Only these are matched by the first word's last path part: a path cut at a space
 * (`/home/a/cat dir/node_modules/.bin/jest`) must not pass for a light program.
 */
const WRAPPER_PROCESS = new Set(['nicotine', 'piforge'])
/** Seen in the process list these only start other processes, which are listed by themselves. */
const SHELL_PROCESS = new Set('sh bash zsh dash ksh fish tcsh csh cmd powershell pwsh'.split(' '))
const INTERPRETERS = /^(python[\d.]*|node|ruby|perl|php|deno)$/
/** A process's program name, when its command line shows it for certain. */
function programName(command: string): string {
  const quoted = /^"([^"]+)"/.exec(command.trim())
  const program = quoted?.[1] ?? command.trim().split(/\s/)[0] ?? ''
  const cut = Math.max(program.lastIndexOf('/'), program.lastIndexOf('\\')) + 1
  const folder = program.slice(0, cut)
  const name = program.slice(cut).toLowerCase()

  // a path cut at a space names a folder, not a program
  if (cut > 0 && !/[/\\]s?bin[/\\]$/.test(folder) && !name.endsWith('.exe')) {
    return ''
  }

  return name.replace(/\.exe$/, '')
}

/**
 * The first word's last path part wherever it lives (a `nicotine` built in a worktree's target
 * folder too), past `NAME=value` words. Only for names that are never the job.
 */
function looseName(command: string): string {
  const t = command.trim().replace(/^([A-Za-z_]\w*=\S*\s+)+/, '')
  const program = /^"([^"]+)"/.exec(t)?.[1] ?? t.split(/\s/)[0] ?? ''

  return (program.split(/[/\\]/).pop() ?? '').toLowerCase().replace(/\.exe$/, '')
}

/** Whether a process is a program that is never the job itself, by how its command line begins. */
export function isLight(command: string): boolean {
  return LIGHT_PROCESS.has(programName(command))
}

/** Whether a process is a shell: it only starts other processes, which are listed by themselves. */
export function isShell(command: string): boolean {
  return SHELL_PROCESS.has(programName(command))
}

/** Programs that start the command after their options; seen in the process list, what they start is the job. */
const PROCESS_WRAPPERS = new Set([...Object.keys(WRAPPERS), 'chrt', 'taskset', 'doas', 'unbuffer'])
/** Compilers a build runs as processes of their own, whatever the pattern says. */
const COMPILERS = /^(rustc|clang(\+\+)?(-\d+)?|cc1(plus|obj)?|swiftc|swift-frontend|javac|kotlinc)$/
/** Build daemons that stay up between builds: a job only while they work. */
const DAEMON = /\b(GradleDaemon|KotlinCompileDaemon|GradleWorkerMain)\b/
/** TypeScript's compiler as a server for an editor or a linter, which stays open. */
const TSC_SERVER = /\btsc(\.js)? --api\b/

/** The command line with its first word removed (a quoted first word counts as one). */
function dropFirst(command: string): string {
  const t = command.trim()
  const m = /^"[^"]*"\s*|^\S+\s*/.exec(t)

  return t.slice(m?.[0].length ?? t.length)
}

/** The command line of the program a wrapper like timeout, env or nice starts. */
function unwrapProcess(command: string): string {
  let rest = command.trim()

  for (let hops = 0; hops < 10 && PROCESS_WRAPPERS.has(programName(rest)); hops += 1) {
    const { values = '', first = 0 } = WRAPPERS[programName(rest)] ?? {}

    rest = dropFirst(rest)

    while (/^(-|[A-Za-z_]\w*=)/.test(rest)) {
      const word = /^\S+/.exec(rest)?.[0] ?? ''

      rest = dropFirst(rest)

      if (word === '--') {
        break
      }

      if (/^-[^-]/.test(word) && values.includes(word[word.length - 1] ?? '')) {
        rest = dropFirst(rest)
      }
    }

    for (let k = 0; k < first; k += 1) {
      rest = dropFirst(rest)
    }
  }

  return rest
}

/** Whether a process is a tool server an agent session keeps open, by its program or the package it runs. */
export function isToolServer(command: string): boolean {
  let rest = command.trim()

  while (/^(node|bun|bunx|npx|uvx|deno|python[\d.]*|pipx)$/.test(programName(rest)) || /^(npm exec|pnpm dlx|yarn dlx|bun x)\b/.test(rest)) {
    rest = dropFirst(/^(npm|pnpm|yarn|bun) /.test(rest) ? dropFirst(rest) : rest)

    while (/^(-y|--yes|--|--\S+=\S+)(\s|$)/.test(rest)) {
      rest = dropFirst(rest)
    }
  }

  const first = (/^"([^"]*)"/.exec(rest)?.[1] ?? /^\S*/.exec(rest)?.[0] ?? '').replace(/\\/g, '/')
  const name = base(first).replace(/@[\w.^~-]*$/, '').replace(/\.(c|m)?js$|\.exe$|\.cmd$/i, '')

  return (
    /(^|[-_.])mcp([-_.]|$)/i.test(name) ||
    /node_modules\/(@[^/]+\/)?[^/]*mcp[^/]*\//i.test(first) ||
    /^@[^/]+\/[^/@]*mcp/i.test(first)
  )
}

/**
 * What a running process is: a heavy job, a build daemon (a job only while it works), or neither.
 * Only a program counts. A shell, nicotine's wrappers (`shell-run`, `resource run`) and an
 * interpreter running code given inline only start other processes, which are listed by
 * themselves: a waiting loop whose text names a build tool (`pgrep -f gradlew`) is not a job.
 */
export function judgeProcess(command: string, pattern: RegExp): 'job' | 'daemon' | 'no' {
  const rest = unwrapProcess(command)
  const name = programName(rest)
  const loose = looseName(rest)

  if (SHELL_PROCESS.has(name) || LIGHT_PROCESS.has(name) || WRAPPER_PROCESS.has(loose)) {
    return 'no'
  }

  if (INTERPRETERS.test(name) && /^(-[A-Za-z]+\s+)*(-\w*[ce]|--eval|-p|--print)(\s|$)/.test(dropFirst(rest))) {
    return 'no'
  }

  if (isToolServer(rest)) {
    return 'no'
  }

  if (COMPILERS.test(name)) {
    return 'job'
  }

  if ((DAEMON.test(rest) && /^java(w)?$/.test(name)) || TSC_SERVER.test(rest)) {
    return 'daemon'
  }

  return pattern.test(rest) && !isQuery(rest.split(/\s+/)) ? 'job' : 'no'
}
