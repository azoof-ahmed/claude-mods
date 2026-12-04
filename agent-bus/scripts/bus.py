"""agent-bus: a message bus between agent sessions (Claude Code, Codex, plain shells), built on orca-bus.

    python bus.py init [--roles coordinator,worker-a]   create the bus dir and register roles (file mode)
    python bus.py send <to> "<text>" [--prio urgent|normal|fyi] [--re ID] [--cc a,b] [--topic T] [--body-file F]
    python bus.py digest --as <role>                     unread mail, one line each
    python bus.py read <id>                              full text + body
    python bus.py watch --as <role> --once [--for S]     for a background command: exits after the first new non-fyi
                                                         message (one wake-up per mail, no expiry notices); --for bounds it
    python bus.py watch --as <role> [--for S]            for a Monitor: one line per new non-fyi message; --for ends it after S seconds
    python bus.py watch-live --as <role>                 exit 0 when a live watch (heartbeat) exists for the role
    python bus.py whoami                                 the role this session resolves to
    python bus.py hook --event PostToolUse|Stop          serve new mail as JSON {"text": ...} (used by the mod)
    python bus.py deliver                                the typing daemon (orca and herdr backends)
    python bus.py chat [--detach|--status|--stop]        the localhost web chat (prints its URL)
    python bus.py tui [--open] [--as ROLE] [--theme T]   the terminal client (Textual); --open: in a new terminal
    python bus.py snapshot [--since CURSOR] [--as user]  JSON for the /bus pane (messages, roles, health, cursor)
    python bus.py broadcast "<text>" [--to all|coordinators] [--prio urgent|normal|fyi] [--from NAME]
                                                         one message to every agent-bus session on this machine
    python bus.py broadcast --pause "<reason>" | --resume ["<note>"] [--no-piforge]
                                                         a global pause/resume (kept in pause.json; may freeze piforge)
    python bus.py global status|log [--n N]              the global pause state, or the last N global messages
    every other orca-bus verb passes through: register, who, status, react, thread, sub, pin, edit, delete, ...

Configuration (first match wins): flags > <project>/.claude/claude-mods.json "agent-bus" > the user's per-workspace
map (~/.claude/claude-mods.json "workspaces", see project.py) > environment (the plugin's options arrive as
environment variables) > defaults.
    --dir / AGENT_BUS_DIR            bus directory (default .claude/bus under the project root)
                                     (an environment value outside the project, or AGENT_BUS_TASKS_DB's, is ignored; a
                                     git worktree without its own section uses its main checkout's bus; a worker uses
                                     its coordinator's project, which COORD_LANE names)
    AGENT_BUS_ROLE                   this session's role, unless COORD_LANE names another project's lane (also
                                     ORCA_BUS_NAME, or the registry entry for the
                                     terminal handle: ORCA_TERMINAL_HANDLE, or HERDR_PANE_ID inside herdr)
    AGENT_BUS_ORCA_BUS_PATH          a checkout of orca-bus to import from (else the installed package)
    AGENT_BUS_BACKEND                orca | herdr | auto | none: who may type urgent mail into a terminal (default
                                     none; auto: herdr inside a herdr pane, orca inside an Orca terminal, else none)
    AGENT_BUS_NUDGE_AFTER            seconds of unread mail before the daemon types one nudge (default 300)
    AGENT_BUS_CHAT_PORT / AGENT_BUS_CHAT_BIND   web chat port (8790) and bind address (127.0.0.1)
    AGENT_BUS_TASKS_DB               optional task-tracker db shown in the chat's lane list
    AGENT_BUS_TASK_PREFIX            the tracker's id prefix, linked as task chips in the chat (default TASK)
    AGENT_BUS_GLOBAL                 on | off: read and send the machine-wide global channel (default on)
    AGENT_BUS_GLOBAL_DIR             the global channel's directory (default ~/.claude/agent-bus-global)
    AGENT_BUS_GLOBAL_MAX_CHARS       longest global message (default 1000)
    AGENT_BUS_GLOBAL_RATE            broadcasts per sender: count/seconds, or off (default 5/60)
    AGENT_BUS_PAUSE_PIFORGE          auto | on | off: a global pause also runs `piforge pause --reason` (auto: when
                                     piforge is on PATH)
    AGENT_BUS_PIFORGE_BIN            the piforge client to run for that (default piforge)
    AGENT_BUS_PIFORGE_SYNC           auto | on | off: a frozen piforge queue raises a global pause, and its thaw resumes
                                     it (`piforge queue --json`, checked by watches and session hooks; auto: piforge on PATH)
    AGENT_BUS_PIFORGE_SYNC_INTERVAL  seconds between those checks, shared by every session on this machine (default 60)
"""
import json
import os
import re
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import global_bus  # noqa: E402
import project  # noqa: E402

HERE = Path(__file__).resolve().parent
WATCH_BEAT_S = 30       # the watch writes its heartbeat this often
WATCH_STALE_S = 90      # a heartbeat older than this is a dead watch
DEFAULTS = {
    'dir': '.claude/bus',
    'orcaBusPath': '',
    'backend': 'none',
    'nudgeAfter': 300,
    'chatPort': 8790,
    'chatBind': '127.0.0.1',
    'tasksDb': '',
    'roles': 'coordinator',
    'global': 'on',
    'globalDir': '',
    'globalMaxChars': 1000,
    'globalRate': '5/60',
    'pausePiforge': 'auto',
    'piforgeBin': 'piforge',
    'piforgeSync': 'auto',
    'piforgeSyncInterval': 60,
}
ENV = {
    'dir': 'AGENT_BUS_DIR', 'orcaBusPath': 'AGENT_BUS_ORCA_BUS_PATH', 'backend': 'AGENT_BUS_BACKEND',
    'nudgeAfter': 'AGENT_BUS_NUDGE_AFTER', 'chatPort': 'AGENT_BUS_CHAT_PORT', 'chatBind': 'AGENT_BUS_CHAT_BIND',
    'tasksDb': 'AGENT_BUS_TASKS_DB', 'roles': 'AGENT_BUS_ROLES',
    'global': 'AGENT_BUS_GLOBAL', 'globalDir': 'AGENT_BUS_GLOBAL_DIR', 'globalMaxChars': 'AGENT_BUS_GLOBAL_MAX_CHARS',
    'globalRate': 'AGENT_BUS_GLOBAL_RATE', 'pausePiforge': 'AGENT_BUS_PAUSE_PIFORGE',
    'piforgeBin': 'AGENT_BUS_PIFORGE_BIN', 'piforgeSync': 'AGENT_BUS_PIFORGE_SYNC',
    'piforgeSyncInterval': 'AGENT_BUS_PIFORGE_SYNC_INTERVAL',
}


BACKENDS = ('none', 'orca', 'herdr', 'auto')


def detect_backend(env=None):
    """`auto`: herdr inside a herdr pane, orca inside an Orca terminal, else none (nothing is typed)."""
    env = os.environ if env is None else env
    if env.get('HERDR_ENV') == '1' and env.get('HERDR_PANE_ID'):
        return 'herdr'
    if env.get('ORCA_TERMINAL_HANDLE'):
        return 'orca'
    return 'none'


def term_handle(env=None):
    """This terminal's handle: the herdr pane id inside herdr, else the Orca terminal handle (or None)."""
    env = os.environ if env is None else env
    if env.get('HERDR_ENV') == '1' and env.get('HERDR_PANE_ID'):
        return env['HERDR_PANE_ID']
    return env.get('ORCA_TERMINAL_HANDLE') or None


def find_project(start=None, init=False):
    return project.resolve('agent-bus', Path(DEFAULTS['dir']), start, init=init)


# The project file's "agent-bus" keys are the documented option names (README, plugin.json). `busDir` is the bus
# directory; `dir` is still read for older files. The session-side options are read by the plugin, not by this CLI.
PROJECT_KEYS = {'busDir': 'dir', 'dir': 'dir', 'roles': 'roles', 'orcaBusPath': 'orcaBusPath', 'backend': 'backend',
                'nudgeAfter': 'nudgeAfter', 'chatPort': 'chatPort', 'chatBind': 'chatBind', 'tasksDb': 'tasksDb'}
PLUGIN_ONLY_KEYS = ('role', 'python', 'monitor', 'taskPrefix', 'band', 'theme')


def project_keys(section, path):
    """The project file's "agent-bus" section as config keys; a warning names every key that has no effect here."""
    out = {}
    for k, v in section.items():
        if k in PROJECT_KEYS:
            out[PROJECT_KEYS[k]] = v
        elif k in PLUGIN_ONLY_KEYS:
            print(f'agent-bus: {path}: "{k}" is a plugin option (set it in /config); the project file does not '
                  f'set it', file=sys.stderr)
        else:
            print(f'agent-bus: {path}: unknown key "{k}" ignored; known keys: '
                  f'{", ".join(k for k in PROJECT_KEYS if k != "dir")}', file=sys.stderr)
    if 'busDir' in section:
        out['dir'] = section['busDir']  # the documented name wins over the old one
    return out


def load_config(flags=None, root=None, init=False, start=None):
    proj = project.Project(root) if root else find_project(start, init)
    root = proj.root
    cfg = dict(DEFAULTS)
    from_env = set()
    old = project.old_options('agent-bus', ('busDir', 'tasksDb'))
    old = {'dir' if k == 'busDir' else k: v for k, v in old.items()}
    for k, var in ENV.items():
        if os.environ.get(var) or old.get(k):
            cfg[k] = os.environ.get(var) or old[k]
            from_env.add(k)
    mine = proj.user_section('agent-bus')
    if mine:  # the user's per-workspace options beat this session's (the plugin's options arrive as env)
        section = project_keys(mine, project.user_folder() / project.FILE.name)
        cfg.update(section)
        from_env -= set(section)
    p = proj.file
    if p.exists():  # the project's own file beats everything but flags
        try:
            section = project_keys(json.loads(p.read_text(encoding='utf-8')).get('agent-bus') or {}, p)
            cfg.update(section)
            from_env -= set(section)
        except (ValueError, OSError, AttributeError) as ex:
            print(f'agent-bus: ignoring {p}: {ex}', file=sys.stderr)
    for k, v in (flags or {}).items():
        if v not in (None, ''):
            cfg[k] = v
            from_env.discard(k)
    # an environment path outside the project (another project's, inherited) is ignored
    if 'dir' in from_env and not proj.check_env('agent-bus', 'agent-bus', 'busDir', ENV['dir'], cfg['dir'],
                                                DEFAULTS['dir'], '--dir'):
        cfg['dir'] = DEFAULTS['dir']
    if 'tasksDb' in from_env and not proj.check_env('agent-bus', 'agent-bus', 'tasksDb', ENV['tasksDb'],
                                                    cfg['tasksDb'], ''):
        cfg['tasksDb'] = ''
    d = Path(cfg['dir'])
    cfg['dir'] = str(d if d.is_absolute() else root / d)
    cfg['nudgeAfter'] = float(cfg['nudgeAfter'])
    cfg['chatPort'] = int(cfg['chatPort'])
    if cfg['backend'] not in BACKENDS:
        raise SystemExit(f"agent-bus: backend must be orca, herdr, auto or none, not {cfg['backend']!r}")
    cfg['backendSetting'] = cfg['backend']
    cfg['backend'] = detect_backend() if cfg['backend'] == 'auto' else cfg['backend']
    cfg['global'] = str(cfg['global']).lower() not in ('off', 'false', '0', 'no')
    cfg['globalDir'] = str(Path(os.path.expanduser(cfg['globalDir'] or global_bus.default_dir())))
    cfg['globalMaxChars'] = int(cfg['globalMaxChars'])
    cfg['piforgeSyncInterval'] = float(cfg['piforgeSyncInterval'])
    cfg['project'] = root.name
    cfg['root'] = str(root)
    cfg['proj'] = proj
    return cfg


def open_global(cfg):
    return global_bus.GlobalBus(cfg['globalDir'], cfg['globalMaxChars'], cfg['globalRate'])


def session_key(cfg, role, session=None):
    """Whose global cursor this is: the Claude session id when the mod passes it, else project + role."""
    session = session or os.environ.get('CLAUDE_SESSION_ID') or os.environ.get('CLAUDE_CODE_SESSION_ID')
    return f'session:{session}' if session else f"{cfg['root']}|{role or '-'}"


def piforge_sync(cfg, g):
    """The piforge -> global link (see global_bus.sync_piforge); a no-op unless due and wanted."""
    if global_bus.piforge_wanted(cfg['piforgeSync'], cfg['piforgeBin']):
        return global_bus.sync_piforge(g, cfg['piforgeBin'], cfg['piforgeSyncInterval'])
    return None


def global_hook_text(cfg, role, session=None):
    """New global messages for this session, rendered for the hook (None when nothing new or the channel is off)."""
    if not cfg['global']:
        return None
    g = open_global(cfg)
    piforge_sync(cfg, g)
    msgs, first = g.take_new(session_key(cfg, role, session), cfg['project'], role)
    return global_bus.served_text(msgs, g.pause_state(), first)


def join_text(*parts):
    parts = [p for p in parts if p]
    return '\n\n'.join(parts) if parts else None


def env_role():
    return project.env_role() or os.environ.get('ORCA_BUS_NAME') or None


def broadcast_verb(argv, cfg, role):
    if not cfg['global']:
        print('agent-bus: the global channel is off (AGENT_BUS_GLOBAL=off)', file=sys.stderr)
        return 2
    words = []
    if '--' in argv:  # what follows is text
        i = argv.index('--')
        argv, words = argv[:i], argv[i + 1:]
    g = open_global(cfg)
    if argv[:1] == ['--status'] or argv[:1] == ['status']:
        return global_verb(['status'], cfg)
    frm = take(argv, '--from') or role or 'user'
    to = take(argv, '--to') or 'all'
    prio = take(argv, '--prio') or 'urgent'
    if prio not in ('urgent', 'normal', 'fyi'):
        print('agent-bus: --prio must be urgent, normal or fyi', file=sys.stderr)
        return 2
    no_piforge = '--no-piforge' in argv
    argv = [a for a in argv if a != '--no-piforge']
    kind = 'msg'
    for flag, k in (('--pause', 'pause'), ('--resume', 'resume')):
        if flag in argv:
            kind = k
            argv.remove(flag)
    text = ' '.join(argv + words)
    if kind == 'pause' and not text.strip():
        print('agent-bus: a pause needs a reason: broadcast --pause "<reason>"', file=sys.stderr)
        return 2
    if kind != 'msg':
        prio = 'urgent'
    try:
        m = g.broadcast(text, cfg['project'], frm, kind=kind, to=to, prio=prio)
    except global_bus.GlobalError as ex:
        print(f'agent-bus: {ex}', file=sys.stderr)
        return 2
    print(f"broadcast {m['id']} {kind} -> {to} [{prio}] ({g.log})")
    if kind != 'msg' and not no_piforge and global_bus.piforge_wanted(cfg['pausePiforge'], cfg['piforgeBin']):
        print(global_bus.run_piforge(kind, m['text'], cfg['piforgeBin']))
    return 0


def global_verb(argv, cfg):
    g = open_global(cfg)
    sub = argv[0] if argv else 'status'
    if sub == 'status':
        st = g.pause_state()
        print(global_bus.pause_line(st) or f'global bus: not paused ({g.root})')
        return 0
    if sub == 'log':
        n = int(take(argv, '--n') or 20)
        for m in g.messages()[-n:]:
            print(time.strftime('%m-%d %H:%M', time.localtime(float(m.get('ts', 0)))), global_bus.line(m))
        return 0
    print('agent-bus: global status | global log [--n N]', file=sys.stderr)
    return 2


def global_watch_thread(cfg, role, out_lock):
    """Inside `bus watch`: print one line per new global message for this role, so an idle agent wakes."""
    g = open_global(cfg)
    pos = g.size()

    def loop():
        nonlocal pos
        while True:
            time.sleep(2)
            piforge_sync(cfg, g)
            if g.size() < pos:
                pos = 0
            msgs, pos = g.read_from(pos)
            for m in msgs:
                if g.for_me(m, cfg['project'], role) and g.wakes(m):
                    with out_lock:
                        print(global_bus.line(m), flush=True)

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    return t


VENDOR = HERE.parent / 'vendor'


def import_orca_bus(cfg):
    """orca-bus from orcaBusPath when set, else the copy vendored with this plugin (MIT, see vendor/orca_bus/LICENSE)."""
    sys.path.insert(0, cfg.get('orcaBusPath') or str(VENDOR))
    try:
        import orca_bus  # noqa: F401
        from orca_bus import cli  # noqa: F401
    except ImportError:
        raise SystemExit(f"agent-bus: cannot import orca_bus from {sys.path[0]}; check the orcaBusPath option")
    if cfg.get('backend') == 'herdr':
        use_herdr()
    return orca_bus


def use_herdr():
    """Put the herdr adapter in place of orca-bus's Orca wrapper: its callers import `Orca` lazily from that module,
    so the deliver daemon, `send --now`, `who` and the chat's liveness all reach herdr panes."""
    import orca_bus.orca as orca_mod
    from herdr_term import Herdr
    orca_mod.Orca = Herdr


def chat_url(cfg):
    host = cfg['chatBind'] if cfg['chatBind'] != '::1' else '[::1]'
    return f"http://{host}:{cfg['chatPort']}/"


def port_open(cfg):
    import socket
    try:
        with socket.create_connection((cfg['chatBind'], cfg['chatPort']), timeout=0.5):
            return True
    except OSError:
        return False


def detach(argv, log_path):
    """Start argv as a background process that outlives this one; returns its pid."""
    import subprocess
    kw = {'stdin': subprocess.DEVNULL, 'stdout': open(log_path, 'a'), 'stderr': subprocess.STDOUT}
    if os.name == 'nt':
        kw['creationflags'] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw['start_new_session'] = True
    return subprocess.Popen(argv, **kw).pid


def chat_verb(argv, cfg, root):
    """chat [--port N] [--bind ADDR] [--detach|--stop|--status]: the localhost web chat."""
    port, bind = take(argv, '--port'), take(argv, '--bind')
    if port:
        cfg['chatPort'] = int(port)
    if bind:
        cfg['chatBind'] = bind
    pidf = Path(root) / 'chat.pid'
    url = chat_url(cfg)
    if '--status' in argv:
        print(f'chat: {"up" if port_open(cfg) else "down"} at {url}')
        return 0
    if '--stop' in argv:
        try:
            pid = int(json.loads(pidf.read_text())['pid'])
        except (OSError, ValueError, KeyError):
            print('chat: not started by agent-bus (no chat.pid)')
            return 1
        if os.name == 'nt':
            import subprocess
            subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True)
        else:
            import signal
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        pidf.unlink(missing_ok=True)
        print(f'chat: stopped (pid {pid})')
        return 0
    if port_open(cfg):
        print(f'chat: already up at {url}')
        return 0
    if '--detach' in argv:
        pid = detach([sys.executable, str(Path(__file__).resolve()), '--dir', root, 'chat',
                      '--port', str(cfg['chatPort']), '--bind', cfg['chatBind']], Path(root) / 'chat.log')
        pidf.write_text(json.dumps({'pid': pid, 'url': url}))
        for _ in range(20):
            if port_open(cfg):
                break
            time.sleep(0.25)
        print(f'chat: {url} (pid {pid}; stop with `{reply_cmd()} chat --stop`)')
        return 0
    from orca_bus.web import serve as serve_chat
    print(f'chat: {url}', flush=True)
    serve_chat(root, cfg['chatPort'], cfg['tasksDb'] or None, cfg['chatBind'])
    return 0


# Child output is UTF-8 (orca); the Windows locale codepage (cp1252) cannot decode it.
TEXT = {'text': True, 'encoding': 'utf-8', 'errors': 'replace'}


def orca_handle(stdout):
    """The handle in `orca terminal create --json` output: result.terminal.handle, result.handle or handle."""
    try:
        res = json.loads(stdout or '{}')
    except ValueError:
        return None
    if not isinstance(res, dict):
        return None
    result = res.get('result') if isinstance(res.get('result'), dict) else {}
    term = result.get('terminal') if isinstance(result.get('terminal'), dict) else {}
    return term.get('handle') or result.get('handle') or res.get('handle') or None


def orca_titled(title):
    """Handles of the orca terminals titled `title`."""
    import subprocess
    r = subprocess.run(['orca', 'terminal', 'list', '--json'], capture_output=True, **TEXT)
    try:
        terms = (json.loads(r.stdout or '{}').get('result') or {}).get('terminals') or []
    except (ValueError, AttributeError):
        terms = []
    return {t['handle'] for t in terms if isinstance(t, dict) and t.get('title') == title and t.get('handle')}


def orca_close_by_title(title, before=frozenset()):
    """Close the terminals titled `title` that were not in `before`: a create whose handle could not be read."""
    import subprocess
    for h in sorted(orca_titled(title) - set(before)):
        subprocess.run(['orca', 'terminal', 'close', '--terminal', h, '--tab'], capture_output=True)


def tui_verb(argv, cfg, root):
    """tui [--open] [--as ROLE] [--theme T]: the terminal client; --open starts it in a new terminal."""
    tui_dir = HERE.parent / 'tui'
    launcher = tui_dir / 'bus-tui'
    role = take(argv, '--as')
    theme = take(argv, '--theme')
    if '--open' not in argv:
        sys.path.insert(0, str(tui_dir))
        try:
            from bus_tui.app import main as tui_main
        except ImportError as ex:
            print(f'agent-bus tui: {ex} (pip install textual)', file=sys.stderr)
            return 2
        return tui_main(root, role or os.environ.get('AGENT_BUS_ROLE'), theme)
    cmd = [sys.executable, str(launcher), '--dir', root] + (['--as', role] if role else []) + (['--theme', theme] if theme else [])
    env_dir = f'AGENT_BUS_DIR={root}'
    import shutil
    import subprocess
    if cfg['backend'] == 'orca' and shutil.which('orca'):
        before = orca_titled('bus-tui')
        r = subprocess.run(['orca', 'terminal', 'create', '--title', 'bus-tui', '--json'], capture_output=True, **TEXT)
        handle = orca_handle(r.stdout)
        if handle:
            line = ' '.join(f'"{c}"' for c in cmd)
            subprocess.run(['orca', 'terminal', 'send', '--terminal', handle, '--text', line, '--enter'],
                           capture_output=True)
            print(f'tui: opened in Orca terminal {handle}')
            return 0
        if r.returncode == 0:
            orca_close_by_title('bus-tui', before)  # the tab may exist: never leave an orphan
    if cfg['backend'] == 'herdr' and shutil.which('herdr'):
        ws = os.environ.get('HERDR_WORKSPACE_ID')
        r = subprocess.run(['herdr', 'tab', 'create', '--label', 'bus-tui', '--cwd', cfg['root'], '--env', env_dir]
                           + (['--workspace', ws] if ws else []), capture_output=True, **TEXT)
        try:
            pane = ((json.loads(r.stdout or '{}').get('result') or {}).get('root_pane') or {}).get('pane_id')
        except (ValueError, AttributeError):
            pane = None
        if pane:
            line = ' '.join(f'"{c}"' for c in cmd)
            subprocess.run(['herdr', 'pane', 'run', pane, line], capture_output=True)
            print(f'tui: opened in herdr pane {pane}')
            return 0
    if os.environ.get('TMUX') and shutil.which('tmux'):
        subprocess.run(['tmux', 'new-window', '-n', 'bus-tui', '-e', env_dir] + cmd)
        print('tui: opened in a new tmux window')
        return 0
    if os.name == 'nt' and shutil.which('wt'):
        subprocess.Popen(['wt', '-w', '0', 'nt', '--title', 'bus-tui'] + cmd, env={**os.environ, 'AGENT_BUS_DIR': root})
        print('tui: opened in a new Windows Terminal tab')
        return 0
    print('tui: run this in a terminal: ' + ' '.join(f'"{c}"' if ' ' in c else c for c in cmd)
          + f'   (with {env_dir})')
    return 0


def reply_cmd():
    """The command other sessions run to reach this CLI: the configured python resolved to its full path (else this
    interpreter; never a bare `python`, which many systems lack) and this script's own, versioned, path."""
    import shutil
    # the hooks always export AGENT_BUS_PYTHON (default `python`): resolve it, and fall back when it is not there
    want = os.environ.get('AGENT_BUS_PYTHON')
    py = (shutil.which(want) if want else None) or sys.executable or 'python3'
    if ' ' in py:
        py = f'"{py}"'
    return f'{py} "{Path(__file__).resolve().as_posix()}"'


def _cache_version(path):
    """(1, 2, 3) for .../agent-bus/1.2.3/scripts/bus.py, or None outside a versioned plugin cache."""
    parts = Path(path).parts
    if len(parts) >= 3 and parts[-2] == 'scripts':
        v = parts[-3].split('.')
        if all(x.isdigit() for x in v):
            return tuple(int(x) for x in v)
    return None


def reply_cmd_stale(cur, want):
    """True when the bus config's reply_cmd should be replaced by `want`: its python or script is missing, or it
    names an older version of this plugin. A newer version's command is left alone (no flapping between sessions)."""
    import shlex
    import shutil
    if not cur:
        return True
    if cur == want:
        return False
    try:
        argv = shlex.split(cur)
    except ValueError:
        return True
    if len(argv) != 2:
        return False  # a hand-written command (orca-bus, a wrapper): not ours to touch
    py, script = argv
    if not (shutil.which(py) or Path(py).is_file()) or not Path(script).is_file():
        return True
    old, new = _cache_version(script), _cache_version(shlex.split(want)[-1])
    return bool(old and new and old < new)


def refresh_reply_cmd(root):
    """Rewrite the bus config's reply_cmd when it is stale (see reply_cmd_stale); returns True if it did."""
    p = Path(root) / 'config.json'
    try:
        conf = json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    want = reply_cmd()
    if not isinstance(conf, dict) or not reply_cmd_stale(conf.get('reply_cmd'), want):
        return False
    conf['reply_cmd'] = want
    tmp = p.with_name(f'config.{os.getpid()}.tmp')  # many sessions' hooks may refresh at once after an upgrade
    try:
        tmp.write_text(json.dumps(conf, indent=1), encoding='utf-8')
        os.replace(tmp, p)
    except OSError:
        tmp.unlink(missing_ok=True)
        return False
    return True


# ---- the deliver daemon: started by the hook when the backend is orca or herdr
#
# One daemon per bus dir. It is alive while the pid in deliver.pid is a running deliver process; the heartbeat only
# tells a hung daemon (no tick for DELIVER_HUNG_S) from a slow one, since one tick can wait 60 s on each orca call.

DELIVER_HUNG_S = 600


def pid_is_deliver(pid):
    """True when `pid` is a running deliver daemon (not a dead pid, nor a reuse of it by another program)."""
    import subprocess
    try:
        os.kill(pid, 0)
    except PermissionError:
        pass
    except OSError:
        return False
    if os.name == 'nt':
        return True
    r = subprocess.run(['ps', '-p', str(pid), '-o', 'command='], capture_output=True, **TEXT)
    return ' deliver' in r.stdout


def deliver_pid(root):
    try:
        pid = int(json.loads((Path(root) / 'deliver.pid').read_text(encoding='utf-8'))['pid'])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return pid if pid_is_deliver(pid) else None


def deliver_state(root, now=None):
    """'running', 'hung' (its pid lives but it has not ticked for DELIVER_HUNG_S) or None."""
    pid = deliver_pid(root)
    if not pid:
        return None
    try:
        age = (now or time.time()) - (Path(root) / 'deliver.heartbeat').stat().st_mtime
    except OSError:
        return 'running'  # started, first tick not written yet
    return 'hung' if age > DELIVER_HUNG_S else 'running'


@contextmanager
def start_lock(root):
    """Yields True to the one caller holding the bus dir's deliver start lock, False to the others (no waiting)."""
    path = Path(root) / 'deliver.lock'
    f = open(path, 'a+')
    try:
        try:
            import fcntl
        except ImportError:  # Windows
            import msvcrt
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                yield False
                return
            yield True
            return
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    finally:
        f.close()  # closing releases the lock


def ensure_deliver(root, cfg, now=None, start=None):
    """Start the deliver daemon for this bus dir unless one is running; a hung one is stopped and replaced.
    Sessions that hook at the same moment are serialised by the start lock, and the new pid is written to
    deliver.pid before the lock is released. Returns the pid it started, else None."""
    import shutil
    if cfg['backend'] not in ('orca', 'herdr') or Path(root, 'deliver.STOP').exists():
        return None
    if start is None and not shutil.which(cfg['backend']):
        return None
    try:  # the cheap path every hook takes while a daemon ticks: no process lookup, no lock
        if (now or time.time()) - (Path(root) / 'deliver.heartbeat').stat().st_mtime < DELIVER_STALE_S:
            return None
    except OSError:
        pass
    with start_lock(root) as mine:
        if not mine:
            return None
        state = deliver_state(root, now)
        if state == 'running':
            return None
        if state == 'hung':
            import signal
            try:
                os.kill(deliver_pid(root), signal.SIGTERM)
            except (OSError, TypeError):
                pass
        argv = [sys.executable, str(Path(__file__).resolve()), '--dir', str(root), 'deliver']
        pid = (start or detach)(argv, Path(root) / 'deliver.out')
        (Path(root) / 'deliver.pid').write_text(json.dumps({'pid': pid, 'started': now or time.time()}))
        return pid


def resolve_role(bus, explicit=None):
    for v in (explicit, project.env_role(), os.environ.get('ORCA_BUS_NAME')):
        if v:
            return v
    return bus.name_for_handle(term_handle())


# ---- the watch heartbeat: proves a Monitor is armed for a role

def heartbeat_path(root, role):
    return Path(root) / 'inbox' / f'{role}.watch.json'


def watch_live(root, role, now=None):
    try:
        hb = json.loads(heartbeat_path(root, role).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    return (now or time.time()) - float(hb.get('beat', 0)) < WATCH_STALE_S


def start_heartbeat(root, role):
    path = heartbeat_path(root, role)
    path.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    stop = threading.Event()

    def beat():
        while not stop.is_set():
            tmp = path.with_suffix('.tmp')
            tmp.write_text(json.dumps({'pid': os.getpid(), 'started': started, 'beat': time.time()}), encoding='utf-8')
            os.replace(tmp, path)
            stop.wait(WATCH_BEAT_S)

    beat_once = threading.Thread(target=beat, daemon=True)
    beat_once.start()

    def clear():
        stop.set()
        try:
            hb = json.loads(path.read_text(encoding='utf-8'))
            if hb.get('pid') == os.getpid():
                path.unlink()
        except (OSError, ValueError):
            pass
    return clear


# ---- does this role need a watch? Only while something that can send it mail is live.

LIVE_LANE_STATES = ('live', 'retiring')


def coord_lanes(root):
    """The coordinator plugin's lanes.json for this project, or None when the project has none. Its cardsDir resolves
    like coord.py's: <project>/.claude/claude-mods.json "coordinator" > COORD_CARDS_DIR > .claude/coord/lanes."""
    root = Path(root)
    cards = os.environ.get('COORD_CARDS_DIR') or '.claude/coord/lanes'
    if not project.Project(root).holds(cards):
        cards = '.claude/coord/lanes'
    try:
        section = json.loads((root / '.claude' / 'claude-mods.json').read_text(encoding='utf-8')).get('coordinator')
        if isinstance(section, dict) and section.get('cardsDir'):
            cards = section['cardsDir']
    except (OSError, ValueError, AttributeError):
        pass
    d = Path(cards)
    try:
        lanes = json.loads(((d if d.is_absolute() else root / d) / 'lanes.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return lanes if isinstance(lanes, dict) else None


def other_watches_live(bus_root, role, now=None):
    """Whether any other role has a live watch: a session that is up and can send mail."""
    try:
        names = [p.name[:-len('.watch.json')] for p in (Path(bus_root) / 'inbox').glob('*.watch.json')]
    except OSError:
        return False
    return any(n != role and watch_live(bus_root, n, now) for n in names)


def needs_watch(cfg, bus_root, role, now=None):
    """Whether `role` should keep a watch armed. True while another role has a live watch, or while the project's
    coordinator lanes show a live lane that can mail this role (any other live lane, or this role's own lane when it
    is a worker, whose coordinator is then up). With every lane retired and no other watch, nothing can send mail, so
    an idle coordinator is not asked to re-arm forever. A project without coordinator lanes keeps asking (unknown)."""
    if other_watches_live(bus_root, role, now):
        return True
    lanes = coord_lanes(cfg['root'])
    if lanes is None:
        return True
    for r, lane in lanes.items():
        if not isinstance(lane, dict) or lane.get('state') not in LIVE_LANE_STATES:
            continue
        if r != role:
            return True
        if r != 'coordinator' and lane.get('kind') != 'coordinator':
            return True  # a live worker lane: its coordinator can mail it
    return False


# ---- the hook: serve new mail between steps

def serve(bus, role, event, line_v2):
    inbox = Path(bus.root) / 'inbox' / f'{role}.jsonl'
    pos_file = Path(bus.root) / 'inbox' / f'{role}.hookpos'
    try:
        size = inbox.stat().st_size
    except OSError:
        return None
    try:
        last = int(pos_file.read_text().strip() or 0)
    except (OSError, ValueError):
        last = -1
    if size == last and event != 'Stop':
        return None
    un = bus.unread(role, ('urgent', 'normal'))
    pos_file.write_text(str(size))
    if not un:
        return None
    cmd = reply_cmd()
    lines = [line_v2(m, cmd) for m in un[:15]]
    more = f'\n(+{len(un) - 15} more: {cmd} digest --as {role})' if len(un) > 15 else ''
    bus.mark_seen(role, [m['id'] for m in un[:15]])
    return (f'Bus mail for {role} ({len(un)} new; reply: {cmd} send <role> --re <id> "..."):\n'
            + '\n'.join(lines) + more)


# ---- snapshot: the in-Claude-Code chat's one read

SNAPSHOT_LIMIT = 150    # newest messages a snapshot carries
DELIVER_STALE_S = 60    # the deliver daemon writes deliver.heartbeat every few seconds


def bus_cursor(root):
    """A cheap fingerprint of every file the index tails: equal cursors mean nothing changed."""
    root = Path(root)
    parts = []
    for p in (root / 'log.jsonl', root / 'chat.jsonl', root / 'registry.json'):
        try:
            st = p.stat()
            parts.append(f'{st.st_size}:{int(st.st_mtime)}')
        except OSError:
            parts.append('-')
    seen = 0
    try:
        with os.scandir(root / 'inbox') as it:
            for e in it:
                if e.name.endswith('.seen'):
                    seen += e.stat().st_size
    except OSError:
        pass
    parts.append(str(seen))
    return '.'.join(parts)


def bus_health(root, me, now=None):
    """The deliver daemon's heartbeat, the user's live watch and the age of the last log write, in seconds."""
    now = now or time.time()
    root = Path(root)

    def age(p):
        try:
            return round(now - p.stat().st_mtime, 1)
        except OSError:
            return None
    d = age(root / 'deliver.heartbeat')
    return {'deliver': d is not None and d < DELIVER_STALE_S, 'deliver_age': d,
            'watch': watch_live(root, me, now), 'last_write_age': age(root / 'log.jsonl')}


def snapshot(bus, me='user', since=None, limit=SNAPSHOT_LIMIT, ensure=True):
    """What the in-Claude-Code chat draws, built from orca-bus's own web index (the web chat's data model)."""
    from orca_bus import chat
    from orca_bus.web import Index
    root = bus.root
    if ensure and me == 'user' and me not in bus.registry():
        # as the web chat's App.ensure_user: the human is a registered inbox role
        bus.register(me, None, 'shell', note='the human, via the in-Claude-Code chat', mode='inbox')
    cur = bus_cursor(root)
    out = {'bus': True, 'me': me, 'cursor': cur, 'health': bus_health(root, me)}
    if since and since == cur:
        out['unchanged'] = True
        return out
    idx = Index(bus)
    views, _ = idx.recent(limit=limit)
    views.sort(key=lambda v: v['time'])
    views = views[-limit:]
    reg = idx.reg
    names = set(reg)
    with idx.lock:
        seen = idx.seen.get(me, set())
        groups = idx.groups
        msgs = []
        for v in views:
            g = groups[v['id']]
            rc = g['rc']
            mine = rc.get(me)
            unread = bool(mine and mine['rid'] not in seen and g['prio'] != 'fyi'
                          and mine['st'] not in ('acked', 'failed'))
            parent = groups.get(v['re']) if v['re'] else None
            msgs.append({
                'id': v['id'], 'from': v['from'], 'time': v['time'], 'text': v['text'], 'body': v['body'],
                'prio': v['prio'], 'topic': v['topic'], 'chan': v['chan'], 'thread': v['thread'],
                'reply_to': v['re'],
                'to': [n for n, r in rc.items() if r['why'] == 'to' and not n.startswith('#')],
                'cc': [n for n, r in rc.items() if r['why'] == 'cc'],
                'reactions': v['rx'], 'pinned': v['pin'], 'edited': v['edited'], 'deleted': v['deleted'],
                'receipts': [{'to': r['to'], 'r': r['r'], 'tick': chat.TICKS.get(r['r'], '?'), 'why': r['why']}
                             for r in v['rc']],
                'rid': mine['rid'] if mine else None,
                'unread': unread,
                'mention': bool(mine and mine['why'] in ('mention', 'all')) or me in chat.mentions(v['text'], names),
                'reply_to_me': bool(parent and parent['from'] == me and v['from'] != me),
            })
        roles = [{'name': n, 'kind': e.get('kind'), 'mode': e.get('mode'), 'unread': idx.unread(n),
                  'watch': watch_live(root, n)} for n, e in sorted(reg.items())]
    chans = sorted({m['chan'] for m in msgs if m['chan']})
    out.update(messages=msgs, roles=roles, channels=['all'] + [c for c in chans if c != 'all'],
               unread=sum(1 for m in msgs if m['unread']),
               mentions=sum(1 for m in msgs if m['unread'] and (m['mention'] or m['reply_to_me'])))
    return out


def snapshot_verb(argv, root):
    """snapshot [--since CURSOR] [--as ROLE] [--limit N] [--body ID]: JSON for the in-Claude-Code chat."""
    from orca_bus.store import Bus
    me = take(argv, '--as') or 'user'
    since = take(argv, '--since')
    limit = int(take(argv, '--limit') or SNAPSHOT_LIMIT)
    body_id = take(argv, '--body')
    if not Path(root).is_dir():
        print(json.dumps({'bus': False, 'dir': str(root)}))
        return 0
    bus = Bus(root)
    if body_id:
        from orca_bus.web import Index
        print(json.dumps({'id': body_id, 'body': Index(bus).body(body_id)}, ensure_ascii=False))
        return 0
    print(json.dumps(snapshot(bus, me, since, limit), ensure_ascii=False))
    return 0


def patch_deliverer(deliver, root):
    """Swap in agent-bus's delivery daemon: orca-bus's (vendored or from orcaBusPath) with two changes."""
    base = deliver.Deliverer
    if getattr(base, 'agent_bus', False):
        return

    class Deliverer(base):
        agent_bus = True

        def nudge_deaf(self, reg=None):
            # a role whose Monitor watch is alive reads its mail: never spend one of its turns on a nudge
            reg = reg if reg is not None else self.bus.registry()
            base.nudge_deaf(self, {n: e for n, e in reg.items() if not watch_live(root, n)})

        def tick(self):
            # orca-bus's tick returns before nudge_deaf when nothing is queued, and file-mode mail is filed at
            # once, so an idle worker's unread mail never got its nudge
            n = base.tick(self)
            from orca_bus.store import OPEN_STATES
            if not any(m['state'] in OPEN_STATES for m in self.bus.messages().values()):
                try:
                    self.nudge_deaf()
                except Exception as ex:
                    self.log(f'NUDGE ERROR {ex}')
            return n
    deliver.Deliverer = Deliverer


def take(argv, flag):
    """Pop `--flag value` from argv; return the value or None."""
    if flag in argv:
        i = argv.index(flag)
        if i + 1 < len(argv):
            v = argv[i + 1]
            del argv[i:i + 2]
            return v
    return None


# What this CLI's own verbs take: flags alone, and flags with a value. Anything else that looks like a flag is an
# error. The other verbs are orca-bus's, whose parser checks them before it does anything.
FLAGS = {
    'init': ('--roles=',), 'snapshot': ('--since=', '--as=', '--limit=', '--body='), 'global': ('--n=',),
    'broadcast': ('--status', '--pause', '--resume', '--no-piforge', '--to=', '--prio=', '--from='),
    'hook': ('--event=', '--as=', '--session='), 'whoami': ('--as=',), 'watch-live': ('--as=',),
    'watch': ('--as=', '--for=', '--fyi', '--poll=', '--once'), 'chat': ('--port=', '--bind=', '--detach', '--stop', '--status'),
    'tui': ('--open', '--as=', '--theme='),
}
FLAG_RE = re.compile(r'-[A-Za-z]|--[A-Za-z][\w-]*(=.*)?', re.S)


def flag_error(verb, args, short=True):
    """Why these arguments are refused, or None. short=False: a single-dash word is text."""
    known = FLAGS.get(verb)
    i = 0
    while known is not None and i < len(args):
        a = args[i]
        if a + '=' in known:
            if i + 1 >= len(args):
                return f'{a} needs a value'
            i += 1
        elif FLAG_RE.fullmatch(a) and a not in known and (short or a.startswith('--')):
            return f'unknown flag {a}'
        i += 1
    return None


# Verbs with free text, how many words come before it, and their flags that take a value.
FREE_TEXT = {'broadcast': (0, ('--to', '--prio', '--from')),
             'send': (1, ('--from', '--re', '--cc', '--prio', '--topic', '--body-file', '--dir')),
             'edit': (1, ('--as',))}


def text_at(verb, argv):
    """Where a verb's free text begins (or a `--`); the end for a verb without one."""
    if verb not in FREE_TEXT:
        return len(argv)
    (before, values), i = FREE_TEXT[verb], 1
    while i < len(argv) and argv[i] != '--':
        if argv[i] in values:
            i += 2
            continue
        if not FLAG_RE.fullmatch(argv[i]):
            if before == 0:
                return i
            before -= 1
        i += 1
    return min(i, len(argv))


def verb_help(verb):
    """Help for one verb: the lines of the usage text, or orca-bus's own."""
    out, on = [], False
    for ln in __doc__.splitlines():
        if ln.startswith('    python bus.py '):
            on = ln.split()[2] == verb
        elif not ln.startswith('     '):
            on = False
        if on:
            out.append(ln)
    if out:
        return '\n'.join(out)
    return __doc__


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ['--dir'] and len(argv) < 2:
        print('agent-bus: --dir needs a value', file=sys.stderr)
        return 2
    flags = {'dir': take(argv, '--dir')}
    if not argv or argv[0] in ('-h', '--help'):
        print(__doc__)
        return 0
    verb = argv[0]
    end = text_at(verb, argv)
    if '-h' in argv[:end] or '--help' in argv[:end]:  # before anything is read or written
        print(verb_help(verb))
        return 0
    if verb in ('send', 'edit') and '--' not in argv and ('-h' in argv[end:] or '--help' in argv[end:]):
        # orca-bus's parser would take it for its own help and drop the message
        print('agent-bus: nothing was sent: quote the text as one argument, or put -- before it', file=sys.stderr)
        return 2
    refused = None
    bad = f'unknown flag {verb}' if FLAG_RE.fullmatch(verb) else flag_error(verb, argv[1:end])
    if verb == 'broadcast' and not bad:  # it reaches everyone: a mistyped flag among the words is not sent as text
        stop = argv.index('--') if '--' in argv else len(argv)
        bad = flag_error(verb, argv[end:stop], short=False)
        if bad:
            bad = f'nothing was sent: {bad} after the text; quote the text as one argument, or put -- before it'
    if bad:
        print(f'agent-bus: {bad} (--help lists the flags)', file=sys.stderr)
        return 2
    try:
        cfg = load_config(flags, init=verb == 'init')
    except project.Refused as ex:
        if verb not in ('hook', 'broadcast', 'global'):
            print(ex, file=sys.stderr)
            return 2
        # no project bus here, but the machine-wide channel does not depend on it
        refused = str(ex)
        cfg = load_config({**flags, 'dir': os.devnull})
        if verb != 'hook':
            print(refused, file=sys.stderr)
    if verb == 'snapshot':
        import_orca_bus(cfg)
        for stream in (sys.stdout,):
            try:
                stream.reconfigure(encoding='utf-8', errors='replace')
            except (AttributeError, ValueError):
                pass
        return snapshot_verb(argv[1:], cfg['dir'])
    if verb == 'global':
        return global_verb(argv[1:], cfg)
    if verb == 'broadcast' and not Path(cfg['dir']).is_dir():
        return broadcast_verb(argv[1:], cfg, env_role())
    if verb == 'hook' and not Path(cfg['dir']).is_dir():
        # No bus in this project: stay out of the way, except for the machine-wide global channel.
        take(argv, '--event')
        role = take(argv, '--as') or env_role()
        out = {'bus': False, 'dir': None if refused else cfg['dir'], 'role': role,
               'text': global_hook_text(cfg, role, take(argv, '--session'))}
        if refused:
            out['refused'] = refused
        if cfg['global']:
            out['globalLog'] = str(Path(cfg['globalDir'], 'global.jsonl').as_posix())
        print(json.dumps(out))
        return 0
    import_orca_bus(cfg)
    from orca_bus.store import Bus, BusError
    from orca_bus.cli import line_v2, main as orca_main
    root = cfg['dir']

    if verb == 'init':
        roles = take(argv, '--roles') or cfg['roles']
        try:
            cfg['proj'].refuse_outside('agent-bus', [root])
        except project.Refused as ex:
            print(ex, file=sys.stderr)
            return 2
        print(f'agent-bus init writes: {root} (config.json, registry.json, inbox/, log.jsonl)', flush=True)
        bus = Bus(root)
        p = Path(root) / 'config.json'
        conf = bus.config()
        conf['reply_cmd'] = reply_cmd()  # init always writes this CLI's own command
        conf.setdefault('notify', ['coordinator'])
        p.write_text(json.dumps(conf, indent=1), encoding='utf-8')
        names = [r.strip() for r in str(roles).split(',') if r.strip()]
        for n in names:
            if n not in bus.registry():
                bus.register(n, kind='claude', mode='file')
        print(f'agent-bus: {root} ready; roles: {", ".join(sorted(bus.registry()))}')
        return 0

    if not Path(root).is_dir():  # only init creates a bus; any other verb would make an empty one here
        print(f'agent-bus: no bus at {root}. `/bus init` (bus.py init) creates one; if this project\'s bus lives '
              f'elsewhere, set "busDir" in the "agent-bus" section of .claude/claude-mods.json.', file=sys.stderr)
        return 2
    bus = Bus(root)
    if verb == 'whoami':
        role = resolve_role(bus, take(argv, '--as'))
        print(role or '')
        return 0 if role else 1

    if verb == 'watch-live':
        role = resolve_role(bus, take(argv, '--as'))
        live = bool(role) and watch_live(root, role)
        print('live' if live else 'none')
        return 0 if live else 1

    if verb == 'broadcast':
        return broadcast_verb(argv[1:], cfg, resolve_role(bus))

    if verb == 'hook':
        event = take(argv, '--event') or 'PostToolUse'
        role = resolve_role(bus, take(argv, '--as'))
        session = take(argv, '--session')
        out = {'bus': True, 'dir': str(Path(root).resolve().as_posix()), 'role': role, 'text': None,
               'watch': False, 'registered': False, 'cli': reply_cmd()}
        if event in ('SessionStart', 'Stop'):
            refresh_reply_cmd(root)  # a stale command in config.json reaches every nudge, watch and reply line
        if cfg['backend'] in ('orca', 'herdr'):
            out['deliver'] = bool(ensure_deliver(root, cfg)) or deliver_state(root) == 'running'
        if role:
            entry = bus.registry().get(role) or {}
            out['registered'] = bool(entry)
            out['watch'] = watch_live(root, role)
            if entry.get('mode', 'file') == 'file':
                out['text'] = serve(bus, role, event, line_v2)
            out['needWatch'] = bool(out['text']) or needs_watch(cfg, root, role)
        out['text'] = join_text(global_hook_text(cfg, role, session), out['text'])
        if cfg['global']:
            out['globalLog'] = str(Path(cfg['globalDir'], 'global.jsonl').as_posix())
        print(json.dumps(out))
        return 0

    if verb == 'watch':
        role = resolve_role(bus, take(argv, '--as'))
        if not role:
            print('agent-bus: who are you? pass --as <role> or set AGENT_BUS_ROLE', file=sys.stderr)
            return 2
        # --for SECONDS: end the watch on its own, so it never outlives a Monitor. This replaces wrapping it in
        # `timeout`, which macOS and Windows do not ship (the wrapped command died with "command not found").
        limit = take(argv, '--for')
        clear = start_heartbeat(root, role)
        if limit:
            def expire():
                clear()
                sys.stdout.flush()
                os._exit(0)
            timer = threading.Timer(float(limit), expire)
            timer.daemon = True
            timer.start()
        if cfg['global']:
            global_watch_thread(cfg, role, threading.Lock())
        try:
            return orca_main(['watch', '--as', role] + argv[1:], root=root, default_reply_cmd=reply_cmd())
        except KeyboardInterrupt:
            return 0
        finally:
            clear()

    if verb == 'deliver':
        if cfg['backend'] not in ('orca', 'herdr'):
            print('agent-bus: the deliver daemon types into Orca or herdr terminals; backend is "none", so mail is '
                  'served by the hook and the watch alone. Set the backend option to orca, herdr or auto to run it.',
                  file=sys.stderr)
            return 2
        other = deliver_pid(root)
        if other and other != os.getpid() and '--once' not in argv:
            print(f'agent-bus: a deliver daemon (pid {other}) already runs for {root}', file=sys.stderr)
            return 1
        from orca_bus import deliver
        patch_deliverer(deliver, root)
        if '--nudge-after' not in argv:
            argv += ['--nudge-after', str(cfg['nudgeAfter'])]
        return orca_main(argv, root=root, default_reply_cmd=reply_cmd())

    if verb == 'chat':
        return chat_verb(argv[1:], cfg, root)

    if verb == 'tui':
        return tui_verb(argv[1:], cfg, root)

    if verb == 'register' and '--handle' not in argv and detect_backend() == 'herdr':
        argv += ['--handle', term_handle()]  # orca-bus only knows ORCA_TERMINAL_HANDLE
    if verb in ('send', 'digest', 'read', 'ack', 'react', 'sub', 'unsub', 'pin', 'unpin', 'delete', 'edit',
                'inbox') and '--as' not in argv and '--from' not in argv:
        role = resolve_role(bus)
        if role:
            os.environ['ORCA_BUS_NAME'] = os.environ.get('ORCA_BUS_NAME') or role
    try:
        return orca_main(argv, root=root, default_reply_cmd=reply_cmd())
    except BusError as ex:
        print(f'agent-bus: {ex}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
