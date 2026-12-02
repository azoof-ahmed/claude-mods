"""Tests for scripts/coord.py: init, spawn (dry and manual), lanes, questions, close-idle, config layers."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import coord  # noqa: E402

REAL_HERDR_PANES = coord.herdr_panes
REAL_NICOTINE_AGENTS = coord.nicotine_agents

CLEAN = {coord.env_key(k): '' for k in coord.DEFAULTS}
CLEAN.update({'AGENT_BUS_ROLE': '', 'COORD_LANE': '', 'CLAUDE_CONFIG_DIR': os.devnull, 'AGENT_BUS_CLI': os.devnull + '-missing',
              # the tests run inside Orca, herdr, nicotine or tmux: none of that may leak into `auto`
              'HERDR_ENV': '', 'HERDR_PANE_ID': '', 'ORCA_TERMINAL_HANDLE': '', 'TMUX': '',
              'NICOTINE_AGENT': ''})


class CoordTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / '.git').mkdir()
        self.old = os.getcwd()
        os.chdir(self.root)
        self.env = mock.patch.dict(os.environ, CLEAN)
        self.env.start()
        # no sibling agent-bus: the tests run the coordinator alone
        self.nobus = mock.patch.object(coord, 'bus_cli', lambda: None)
        self.nobus.start()
        # never read or kill the machine's real tmux sessions or orca terminals
        self.sessions = []
        self.notmux = mock.patch.object(coord, 'tmux_sessions', lambda dry=False: list(self.sessions))
        self.notmux.start()
        self.noorca = mock.patch.object(coord, 'orca_live_handles', lambda dry=False: None)
        self.noorca.start()
        self.noherdr = mock.patch.object(coord, 'herdr_panes', lambda dry=False: None)
        self.noherdr.start()
        self.nonicotine = mock.patch.object(coord, 'nicotine_agents', lambda session=None, dry=False: None)
        self.nonicotine.start()

    def tearDown(self):
        self.nonicotine.stop()
        self.noherdr.stop()
        self.noorca.stop()
        self.notmux.stop()
        self.nobus.stop()
        self.env.stop()
        os.chdir(self.old)
        self.tmp.cleanup()

    def run_cli(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            try:
                code = coord.main(list(argv))
            except SystemExit as ex:
                code = ex.code if isinstance(ex.code, int) else 2
                out.write(str(ex.code))
        return code, out.getvalue()

    def test_init_scaffolds_everything_and_saves_config(self):
        code, out = self.run_cli('init')
        self.assertEqual(code, 0)
        for p in ('.claude/coord/RULES_CORE.md', '.claude/coord/lanes/README.md', '.claude/coord/briefs/TEMPLATE.md',
                  '.claude/coord/briefs/RESUME.md', '.claude/coord/briefs/scheduler.md',
                  '.claude/coord/briefs/HANDOFF_PROTOCOL.md', '.claude/coord/reports/questions.jsonl'):
            self.assertTrue((self.root / p).exists(), p)
        rules = (self.root / '.claude/coord/RULES_CORE.md').read_text(encoding='utf-8')
        self.assertNotIn('{{', rules)
        self.assertIn("about 60% of the model's context window", rules)
        card = (self.root / '.claude/coord/lanes/README.md').read_text(encoding='utf-8')
        self.assertIn('## Where things are', card)
        cfg = json.loads((self.root / '.claude/claude-mods.json').read_text())['coordinator']
        self.assertEqual(cfg['backend'], 'manual')

    def test_project_file_beats_environment(self):
        self.run_cli('init')
        with mock.patch.dict(os.environ, {'COORD_MAX_LANES': '9'}):
            cfg = coord.Config(self.root)
            self.assertEqual(cfg['maxLanes'], 6)  # init saved 6 into the project file
        (self.root / '.claude/claude-mods.json').unlink()
        with mock.patch.dict(os.environ, {'COORD_MAX_LANES': '9'}):
            self.assertEqual(coord.Config(self.root)['maxLanes'], 9)

    def test_spawn_records_the_lane_before_the_terminal_opens_and_undoes_it(self):
        self.run_cli('init')
        seen = []

        def opening(cfg, role, *args, **kw):
            seen.append(coord.load_lanes(cfg)[role])
            return None, 'manual'
        with mock.patch.object(coord, 'open_terminal', opening):
            self.assertEqual(self.run_cli('spawn', 'w')[0], 0)
        self.assertEqual((seen[0]['state'], os.path.realpath(seen[0]['repo'])), ('live', os.path.realpath(self.root)))

        def failing(*args, **kw):
            raise SystemExit('no terminal')
        cfg = coord.Config(self.root)
        with mock.patch.object(coord, 'open_terminal', failing):
            self.assertNotEqual(self.run_cli('spawn', 'x')[0], 0)
            self.assertNotIn('x', coord.load_lanes(cfg))
            lanes = coord.load_lanes(cfg)
            lanes['w']['state'] = 'closed'
            coord.save_lanes(cfg, lanes)
            self.assertNotEqual(self.run_cli('spawn', 'w')[0], 0)
        self.assertEqual(coord.load_lanes(cfg), lanes)

    def test_spawn_manual_records_the_lane_and_prints_the_command(self):
        self.run_cli('init')
        code, out = self.run_cli('spawn', 'worker-a', '--model', 'sonnet')
        self.assertEqual(code, 0)
        self.assertIn("AGENT_BUS_ROLE", out)
        self.assertIn('claude --model sonnet --strict-mcp-config "Read .claude/coord/briefs/RESUME.md and execute it. '
                      'Your role is worker-a."', out)
        lanes = json.loads((self.root / '.claude/coord/lanes/lanes.json').read_text())
        self.assertEqual(lanes['worker-a']['state'], 'live')

    def test_retirement_is_a_share_of_the_window_unless_tokens_are_set(self):
        self.run_cli('init')
        cfg = coord.Config(self.root)
        self.assertEqual((cfg['retireTokens'], cfg['retireFraction']), (0, 0.6))
        self.assertEqual(coord.retire_at(cfg), "about 60% of the model's context window")
        cfg['retireTokens'] = 300000
        self.assertEqual(coord.retire_at(cfg), 'about 300k tokens of context')

    def test_an_old_project_file_with_the_old_default_retires_by_fraction(self):
        f = self.root / '.claude/claude-mods.json'
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({'coordinator': {'retireTokens': 250000}}))
        self.assertEqual(coord.Config(self.root)['retireTokens'], 0)
        f.write_text(json.dumps({'coordinator': {'retireTokens': 250000, 'retireFraction': 0.5}}))
        self.assertEqual(coord.Config(self.root)['retireTokens'], 250000)  # saved beside the new key: a choice
        f.write_text(json.dumps({'coordinator': {'retireTokens': 300000}}))
        self.assertEqual(coord.Config(self.root)['retireTokens'], 300000)

    def test_a_lean_worker_keeps_only_the_named_mcp_servers(self):
        self.run_cli('init')
        user = self.root / 'cfgdir'
        user.mkdir()
        (user / '.claude.json').write_text(json.dumps({
            'mcpServers': {'device': {'command': 'dev-mcp'}, 'linear': {'type': 'http', 'url': 'https://x'}},
            'projects': {str(self.root.resolve()): {'mcpServers': {'local-db': {'command': 'db-mcp'}}}},
        }))
        (self.root / '.mcp.json').write_text(json.dumps({'mcpServers': {'board': {'command': 'board-mcp'}}}))
        with mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(user)}):
            code, out = self.run_cli('spawn', 'w', '--mcp', 'device,board,local-db')
            self.assertEqual(code, 0, out)
            path = self.root.resolve() / '.claude/coord/lanes/profiles/w.mcp.json'
            self.assertIn(f'--strict-mcp-config --mcp-config={path}', out)
            self.assertEqual(sorted(json.loads(path.read_text())['mcpServers']), ['board', 'device', 'local-db'])
            self.assertEqual(coord.load_lanes(coord.Config(self.root))['w']['mcp'], 'device,board,local-db')
            code, out = self.run_cli('spawn', 'x', '--mcp', 'nope')
            self.assertNotEqual(code, 0)
            self.assertIn('nope not found', out)
            self.assertIn('device', out)  # names the servers it knows

    def test_respawn_keeps_the_lanes_mcp_servers_and_profile(self):
        self.run_cli('init')
        (self.root / 'servers.json').write_text(json.dumps({'mcpServers': {}}))
        self.assertEqual(self.run_cli('spawn', 'w', '--mcp', 'servers.json')[0], 0)
        with mock.patch.object(coord, 'close_terminal', lambda *a, **k: True):
            code, out = self.run_cli('respawn', 'w')
        self.assertEqual(code, 0, out)
        self.assertIn(f"--mcp-config={self.root.resolve() / 'servers.json'}", out)
        self.assertEqual(self.run_cli('spawn', 'f', '--profile', 'full')[0], 0)
        with mock.patch.object(coord, 'close_terminal', lambda *a, **k: True):
            _, out = self.run_cli('respawn', 'f')
        self.assertNotIn('--strict-mcp-config', out)

    def test_lean_options_become_flags_and_files(self):
        self.run_cli('init')
        f = self.root / '.claude/claude-mods.json'
        data = json.loads(f.read_text())
        data['coordinator'].update({'workerSkills': 'none', 'workerDisallowedTools': 'WebSearch,NotebookEdit',
                                    'workerSettings': '{"skillOverrides": {"herdr": "off"}}'})
        f.write_text(json.dumps(data))
        _, out = self.run_cli('spawn', 'w')
        settings = self.root.resolve() / '.claude/coord/lanes/profiles/w.settings.json'
        self.assertIn(f'claude --model opus --strict-mcp-config --disallowedTools=WebSearch,NotebookEdit '
                      f'--disable-slash-commands --settings={settings} "Read', out)
        self.assertEqual(json.loads(settings.read_text()), {'skillOverrides': {'herdr': 'off'}})

    def test_an_old_worker_command_gets_the_flags_after_claude(self):
        self.run_cli('init')
        cfg = coord.Config(self.root)
        cfg['workerCommand'] = 'claude --model {model} --permission-mode auto "{prompt}"'
        self.assertTrue(coord.worker_command(cfg, 'w', 'b.md').startswith(
            'claude --strict-mcp-config --model opus --permission-mode auto "Read b.md'))
        cfg['workerCommand'] = 'my-wrapper "{prompt}"'
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(coord.worker_command(cfg, 'w', 'b.md'), 'my-wrapper "Read b.md and execute it. Your role is w."')
        self.assertIn('not applied', err.getvalue())
        cfg['workerProfile'] = 'full'
        cfg['workerCommand'] = coord.DEFAULTS['workerCommand']
        self.assertEqual(coord.worker_command(cfg, 'w', 'b.md'), 'claude --model opus "Read b.md and execute it. Your role is w."')

    def test_spawn_respects_max_lanes_and_rejects_bad_roles(self):
        self.run_cli('init')
        code, _ = self.run_cli('spawn', 'a', '--max-lanes', '1')
        self.assertEqual(code, 0)
        code, out = self.run_cli('spawn', 'b', '--max-lanes', '1')
        self.assertNotEqual(code, 0)
        self.assertIn('max 1', out)
        code, out = self.run_cli('spawn', 'bad role;rm')
        self.assertNotEqual(code, 0)

    def test_the_coordinator_never_counts_toward_max_lanes(self):
        self.run_cli('init')
        self.assertEqual(self.run_cli('spawn', 'coordinator', '--max-lanes', '1')[0], 0)
        self.assertEqual(self.run_cli('spawn', 'a', '--max-lanes', '1')[0], 0)  # the live coordinator is not counted
        self.assertNotEqual(self.run_cli('spawn', 'b', '--max-lanes', '1')[0], 0)
        # a coordinator successor starts while every worker slot is taken
        self.assertEqual(self.run_cli('spawn', 'coord-gen2', '--coordinator', '--max-lanes', '1')[0], 0)
        lanes = json.loads((self.root / '.claude/coord/lanes/lanes.json').read_text())
        self.assertEqual(lanes['coord-gen2']['kind'], 'coordinator')
        self.assertNotIn('kind', lanes['a'])
        _, out = self.run_cli('status')
        self.assertIn('## Lanes (1 live of max 6, plus coordinator coord-gen2, coordinator)', out)

    def test_spawn_dry_run_builds_backend_commands(self):
        self.run_cli('init')
        _, out = self.run_cli('spawn', 'w', '--backend', 'tmux', '--dry-run')
        self.assertIn('tmux new-window', out)
        self.assertIn('AGENT_BUS_ROLE=w', out)
        _, out = self.run_cli('spawn', 'w', '--backend', 'orca', '--dry-run')
        self.assertIn('orca terminal create', out)
        self.assertFalse(json.loads((self.root / '.claude/coord/lanes/lanes.json').read_text()))

    def test_questions_queue_and_answer(self):
        self.run_cli('init')
        self.run_cli('ask', 'Ship it?', '--from', 'worker-a', '--options', 'yes|no')
        _, out = self.run_cli('status')
        self.assertIn('q1 from worker-a: Ship it? [yes|no]', out)
        _, out = self.run_cli('answer', 'q1', 'yes')
        self.assertIn('tell worker-a: yes', out)
        _, out = self.run_cli('questions')
        self.assertIn('no open questions', out)

    def test_close_idle_only_closes_safe_lanes(self):
        self.run_cli('init')
        self.run_cli('spawn', 'done-lane')
        self.run_cli('spawn', 'busy-lane')
        cards = self.root / '.claude/coord/lanes'
        (cards / 'done-lane.md').write_text('## State\n- finished\n\nSAFE TO CLOSE\n')
        (cards / 'busy-lane.md').write_text('## State\n- running\n\nKEEP OPEN: build running\n')
        _, out = self.run_cli('close-idle')
        self.assertIn('closed: done-lane', out)
        lanes = json.loads((cards / 'lanes.json').read_text())
        self.assertEqual(lanes['done-lane']['state'], 'closed')
        self.assertEqual(lanes['busy-lane']['state'], 'live')

    def test_lanes_show_tracker_tasks(self):
        import sqlite3
        self.run_cli('init')
        self.run_cli('spawn', 'worker-a')
        db = self.root / '.claude/tasks/tasks.db'
        db.parent.mkdir(parents=True)
        con = sqlite3.connect(db)
        con.execute('CREATE TABLE issues (id INTEGER PRIMARY KEY, title TEXT, status TEXT, assignee TEXT)')
        con.execute("INSERT INTO issues VALUES (7, 'parser', 'in_progress', 'worker-a')")
        con.commit()
        con.close()
        code, out = self.run_cli('lanes')
        self.assertEqual(code, 0)
        self.assertIn('worker-a', out)
        self.assertIn('#7 in_progress', out)

    def test_context_for_worker_and_unconfigured(self):
        _, out = self.run_cli('context')
        self.assertFalse(json.loads(out)['configured'])
        self.run_cli('init')
        with mock.patch.dict(os.environ, {'AGENT_BUS_ROLE': 'worker-a'}):
            _, out = self.run_cli('context')
        c = json.loads(out)
        self.assertTrue(c['configured'])
        self.assertFalse(c['isCoordinator'])
        self.assertEqual(c['card'], '.claude/coord/lanes/worker-a.md')

    def test_preflight_waits_below_thresholds(self):
        with mock.patch.object(coord, 'free_ram_gb', lambda: 1.0), mock.patch.object(coord, 'battery', lambda: (20, False)):
            code, out = self.run_cli('preflight', '--min-ram-gb', '4', '--min-battery', '40')
        self.assertEqual(code, 1)
        self.assertIn('free RAM 1.0 GB < 4.0 GB', out)
        self.assertIn('battery 20%', out)
        with mock.patch.object(coord, 'free_ram_gb', lambda: 16.0), mock.patch.object(coord, 'battery', lambda: (20, True)):
            code, out = self.run_cli('preflight')
        self.assertEqual(code, 0)

    # ---- usage and the graceful pause

    def test_parse_usage_screen(self):
        screen = ("   Current session\n   \u2588\u2588\u2588\u258c          7% used\n   Resets 7:30am\n"
                  "   Current week (all models)\n   \u2588\u2588\u2588       67% used\n   Resets Oct 13\n"
                  "   Current week (Other)\n                0% used\n")
        self.assertEqual(coord.parse_usage(screen), {'session': 7, 'week': 67})
        self.assertEqual(coord.parse_usage('nothing here'), {'session': None, 'week': None})

    # the live /usage screen of `claude --model haiku` on Windows, verbatim
    LIVE_USAGE = ('Current session\n'
                  '███▌ 7% used\n'
                  'Resets 7:29am (Indian/Maldives)\n'
                  'Current week (all models)\n'
                  '█████████ 67% used\n'
                  'Resets Oct 13, 8:59am (Indian/Maldives)\n')

    def test_parse_usage_live_screen(self):
        self.assertEqual(coord.parse_usage(self.LIVE_USAGE), {'session': 7, 'week': 67})
        self.assertEqual(coord.parse_usage(self.LIVE_USAGE.replace('\n', '\r\n')), {'session': 7, 'week': 67})
        # the screen before /usage has drawn: nothing yet, never a stale number
        self.assertEqual(coord.parse_usage('Current session\n'), {'session': None, 'week': None})

    def test_watch_never_reuses_a_reading_without_numbers(self):
        # the 0.2.2 live failure: a failed 03:46 probe (None) was reused as fresh at 04:02, so nothing was probed
        self.run_cli('init')
        cfg = coord.Config(self.root)
        coord.write_usage(cfg, {'session': None, 'week': None}, 'probe:orca')
        probes = []

        def probe(cfg_, dry=False):
            probes.append(1)
            return coord.parse_usage(self.LIVE_USAGE)
        with mock.patch.object(coord, 'probe_usage', probe):
            _, out = self.run_cli('usage-watch', '--once')
        self.assertEqual(len(probes), 1)
        self.assertIn('week=67% session=7%', out)
        # a probe that reads nothing keeps the good reading
        with mock.patch.object(coord, 'probe_usage', lambda c, dry=False: {'session': None, 'week': None}):
            _, out = self.run_cli('usage-watch', '--once', '--probe')
        self.assertIn('no numbers', out)
        self.assertEqual(coord.read_usage(coord.Config(self.root))['week'], 67)
        # a fresh good reading is reused, and says so
        with mock.patch.object(coord, 'probe_usage', probe):
            _, out = self.run_cli('usage-watch', '--once')
        self.assertEqual(len(probes), 1)
        self.assertIn('(reading of', out)

    def test_debug_saves_every_screen_read(self):
        self.run_cli('init')
        cfg = coord.Config(self.root)
        coord.debug_flag(cfg, ['--debug'])
        try:
            with mock.patch.object(coord, 'run', lambda argv, dry=False, **kw: coord.subprocess.CompletedProcess(
                    argv, 0, json.dumps({'result': {'terminal': {'tail': self.LIVE_USAGE.split('\n')}}}), '')):
                with redirect_stdout(io.StringIO()):
                    self.assertIn('67% used', coord.orca_screen('term_1'))
        finally:
            coord.PROBE_DEBUG['dir'] = None
        saved = sorted(p.name for p in (cfg.path('reportsDir') / 'usage-debug').iterdir())
        self.assertEqual([n.split('.', 1)[1] for n in saved], ['raw.txt', 'screen.txt'])

    def test_wait_for_usage_polls_until_the_week_line(self):
        screens = iter(['> /usage', 'Current session\n█ 7% used\n', self.LIVE_USAGE])
        with mock.patch.object(coord.time, 'sleep', lambda s: None):
            screen = coord.wait_for_usage(lambda: next(screens), timeout=60)
        self.assertEqual(coord.parse_usage(screen)['week'], 67)

    def test_subprocess_output_is_decoded_as_utf8(self):
        # 0x9d is undefined in cp1252: the crash the live run hit
        r = coord.run([sys.executable, '-c',
                       'import sys; sys.stdout.buffer.write("█ 67% used ”".encode("utf-8"))'])
        self.assertIn('67% used', r.stdout)
        r = coord.run([sys.executable, '-c', 'import sys; sys.stdout.buffer.write(b"\\x9d\\xff ok")'])
        self.assertIn('ok', r.stdout)

    def test_probe_schedule(self):
        cfg = coord.Config(self.root)
        self.assertEqual(coord.probe_interval_min(cfg, None), 60)
        self.assertEqual(coord.probe_interval_min(cfg, 50), 60)
        self.assertEqual(coord.probe_interval_min(cfg, 70), 20)
        self.assertEqual(coord.probe_interval_min(cfg, 79), 10)

    def test_record_usage_alerts_once_per_crossing(self):
        self.run_cli('init')
        _, out = self.run_cli('record-usage', '--week', '81', '--session', '10', '--alert')
        self.assertIn('WEEKLY usage 81% >= 80%', out)
        _, out = self.run_cli('record-usage', '--week', '82', '--alert')
        self.assertNotIn('WEEKLY', out)
        _, out = self.run_cli('usage')
        self.assertIn('week 82%', out)
        alerts = (self.root / '.claude/coord/reports/alerts.jsonl').read_text().splitlines()
        self.assertEqual(len(alerts), 1)

    def test_probe_refuses_backends_that_cannot_read_a_screen(self):
        self.run_cli('init')
        code, out = self.run_cli('usage', '--probe')
        self.assertNotEqual(code, 0)
        self.assertIn('cannot probe', out)

    def test_probe_tmux_dry_run(self):
        self.run_cli('init')
        _, out = self.run_cli('usage', '--probe', '--dry-run', '--backend', 'tmux')
        self.assertIn('claude --model haiku', out)

    # the real `orca terminal create --json` output: the handle is at result.terminal.handle
    ORCA_CREATE = json.dumps({'id': 'c0ffee', 'ok': True, 'result': {'terminal': {
        'handle': 'term_123', 'title': 'usage-probe', 'worktreeId': 'w::E:/repo', 'tabId': 't1'}}})

    def fake_orca(self, create_out, calls):
        def run(argv, dry=False, **kw):
            calls.append(argv)
            out = ''
            if argv[:3] == ['orca', 'terminal', 'create']:
                out = create_out
            elif argv[:3] == ['orca', 'terminal', 'list']:
                # an older tab with the probe's title is never touched; the orphan exists once create has run
                terms = [{'handle': 'term_old', 'title': 'usage-probe'}, {'handle': 'term_other', 'title': 'x'}]
                if any(c[:3] == ['orca', 'terminal', 'create'] for c in calls):
                    terms.append({'handle': 'term_orphan', 'title': 'usage-probe'})
                out = json.dumps({'ok': True, 'result': {'terminals': terms}})
            elif argv[:3] == ['orca', 'terminal', 'read']:
                out = 'Current session  12% used\nCurrent week (all models)  34% used\n'
            return coord.subprocess.CompletedProcess(argv, 0, out, '')
        return run

    def test_orca_handle_accepts_all_create_shapes(self):
        self.assertEqual(coord.orca_handle(self.ORCA_CREATE), 'term_123')
        self.assertEqual(coord.orca_handle('{"ok":true,"result":{"handle":"term_a"}}'), 'term_a')
        self.assertEqual(coord.orca_handle('{"handle":"term_b"}'), 'term_b')
        self.assertIsNone(coord.orca_handle('not json'))
        self.assertIsNone(coord.orca_handle('{"ok":true,"result":{"terminal":{}}}'))

    def test_orca_spawn_and_probe_read_the_real_create_output(self):
        self.run_cli('init')
        cfg = coord.Config(self.root)
        cfg['backend'] = 'orca'
        calls = []
        with mock.patch.object(coord, 'run', self.fake_orca(self.ORCA_CREATE, calls)), \
                mock.patch.object(coord.time, 'sleep', lambda s: None):
            self.assertEqual(coord.open_terminal(cfg, 'w1', str(self.root), 'claude'), ('term_123', 'orca'))
            coord.probe_usage(cfg)
        closes = [c for c in calls if c[:3] == ['orca', 'terminal', 'close']]
        self.assertEqual(closes, [['orca', 'terminal', 'close', '--terminal', 'term_123', '--tab']])

    def test_orca_spawn_opens_a_shell_then_types_the_worker_command(self):
        self.run_cli('init')
        cfg = coord.Config(self.root)
        cfg['backend'] = 'orca'
        calls = []
        with mock.patch.object(coord, 'run', self.fake_orca(self.ORCA_CREATE, calls)):
            self.assertEqual(coord.open_terminal(cfg, 'w1', str(self.root), 'claude --model opus'), ('term_123', 'orca'))
        create = next(c for c in calls if c[:3] == ['orca', 'terminal', 'create'])
        self.assertNotIn('--command', create)  # an interactive --command times orca out waiting for the handle
        send = next(c for c in calls if c[:3] == ['orca', 'terminal', 'send'])
        self.assertEqual(send[send.index('--terminal') + 1], 'term_123')
        self.assertIn('AGENT_BUS_ROLE=w1 claude --model opus', send[send.index('--text') + 1])
        self.assertIn('--enter', send)

    def test_orca_unreadable_create_closes_the_tab_by_title(self):
        self.run_cli('init')
        cfg = coord.Config(self.root)
        cfg['backend'] = 'orca'
        calls = []
        with mock.patch.object(coord, 'run', self.fake_orca('{"ok":true,"result":{}}', calls)):
            with self.assertRaises(SystemExit):
                coord.probe_usage(cfg)
        closes = [c for c in calls if c[:3] == ['orca', 'terminal', 'close']]
        self.assertEqual(closes, [['orca', 'terminal', 'close', '--terminal', 'term_orphan', '--tab']])

    def test_orca_probe_reads_the_json_screen_and_always_closes_its_tab(self):
        self.run_cli('init')
        cfg = coord.Config(self.root)
        cfg['backend'] = 'orca'
        screen = json.dumps({'ok': True, 'result': {'terminal': {
            'handle': 'term_123', 'source': 'screen', 'tail': self.LIVE_USAGE.split('\n')}}})
        base = self.fake_orca(self.ORCA_CREATE, [])

        def run_ok(argv, dry=False, **kw):
            calls.append(argv)
            if argv[:3] == ['orca', 'terminal', 'read']:
                return coord.subprocess.CompletedProcess(argv, 0, screen, '')
            return base(argv)
        calls = []
        with mock.patch.object(coord, 'run', run_ok), mock.patch.object(coord.time, 'sleep', lambda s: None):
            self.assertEqual(coord.probe_usage(cfg), {'session': 7, 'week': 67})
        self.assertIn(['orca', 'terminal', 'close', '--terminal', 'term_123', '--tab'], calls)

        # a failure in the middle (the cp1252 crash) still closes the tab
        def run_crash(argv, dry=False, **kw):
            calls.append(argv)
            if argv[:3] == ['orca', 'terminal', 'read']:
                raise UnicodeDecodeError('charmap', b'\x9d', 0, 1, 'undefined')
            return base(argv)
        calls = []
        with mock.patch.object(coord, 'run', run_crash), mock.patch.object(coord.time, 'sleep', lambda s: None):
            with self.assertRaises(UnicodeDecodeError):
                coord.probe_usage(cfg)
        self.assertIn(['orca', 'terminal', 'close', '--terminal', 'term_123', '--tab'], calls)

        # a crash inside create itself: the tab is found by its title and closed
        base = self.fake_orca(self.ORCA_CREATE, [])

        def run_create_crash(argv, dry=False, **kw):
            calls.append(argv)
            if argv[:3] == ['orca', 'terminal', 'create']:
                base(argv)  # orca made the tab; reading its output crashed
                raise UnicodeDecodeError('charmap', b'\x9d', 0, 1, 'undefined')
            return base(argv)
        calls = []
        with mock.patch.object(coord, 'run', run_create_crash):
            with self.assertRaises(UnicodeDecodeError):
                coord.probe_usage(cfg)
        self.assertIn(['orca', 'terminal', 'close', '--terminal', 'term_orphan', '--tab'], calls)

    def test_graceful_pause_checkpoint_remind_interrupt_and_resume(self):
        self.run_cli('init')
        for r in ('fast', 'slow', 'silent'):
            self.run_cli('spawn', r)
        t0 = 1_000_000.0
        with mock.patch.object(coord, 'clock', lambda: t0):
            _, out = self.run_cli('pause')
        self.assertIn('asked 3 lane(s)', out)
        self.assertIn('(no bus) tell fast: PAUSE', out)
        with mock.patch.dict(os.environ, {'AGENT_BUS_ROLE': 'fast'}):
            code, _ = self.run_cli('paused')
        self.assertEqual(code, 0)
        (self.root / '.claude/coord/lanes/slow.md').write_text('## State\n- parked\n\nSAFE TO CLOSE\n')
        with mock.patch.object(coord, 'clock', lambda: t0 + 11 * 60):
            _, out = self.run_cli('pause', '--tick')
        self.assertIn('REMINDER', out)
        self.assertIn('2 paused', out)
        self.assertIn('1 asked', out)
        with mock.patch.object(coord, 'clock', lambda: t0 + 21 * 60):
            _, out = self.run_cli('pause', '--tick')
        self.assertIn('complete', out)
        st = json.loads((self.root / '.claude/coord/lanes/pause.json').read_text())
        self.assertEqual(st['lanes']['silent']['state'], 'interrupted')
        self.assertTrue((self.root / '.claude/coord/reports/RESUME_LIST.md').exists())
        lanes = json.loads((self.root / '.claude/coord/lanes/lanes.json').read_text())
        self.assertEqual({lanes[r]['state'] for r in ('fast', 'slow', 'silent')}, {'paused'})
        _, out = self.run_cli('context')
        self.assertEqual(json.loads(out)['pause'], 'complete')
        _, out = self.run_cli('resume')
        self.assertIn('resume: fast, silent, slow', out)
        lanes = json.loads((self.root / '.claude/coord/lanes/lanes.json').read_text())
        self.assertEqual({lanes[r]['state'] for r in ('fast', 'slow', 'silent')}, {'live'})
        self.assertEqual(lanes['fast']['generation'], 2)
        self.assertEqual(lanes['fast']['brief'], '.claude/coord/briefs/RESUME.md')



    # ---- tmux sessions that outlive their terminal (claude-auto-retry and similar wrappers)

    def session(self, name, role, handle, pids=(), attached=False, lane=None, starts=None):
        return {'id': '$' + name, 'name': name, 'attached': attached, 'role': role, 'lane': lane, 'handle': handle,
                'pids': list(pids), 'starts': starts if starts is not None else {p: 'T' for p in pids}}

    def fake_tmux(self, calls):
        def run(argv, dry=False, **kw):
            calls.append(argv)
            if argv[0] == 'ps':  # the real process table: the kill test signals a real child
                return coord.subprocess.run(argv, capture_output=True, **coord.TEXT)
            if argv[:2] == ['tmux', 'kill-session']:
                self.sessions = [s for s in self.sessions if s['id'] != argv[-1]]
            return coord.subprocess.CompletedProcess(argv, 0, '{}', '')
        return run

    def killed(self, calls):
        return [c[-1].lstrip('$') for c in calls if c[:2] == ['tmux', 'kill-session']]

    def test_tmux_sessions_reads_role_lane_handle_and_the_process_tree(self):
        outs = {
            ('tmux', 'list-sessions'): '$1\tclaude-retry-1-2\t0\n$2\tplain\t1\n',
            ('tmux', 'show-environment', '$1'): 'AGENT_BUS_ROLE=w1\nCOORD_LANE=/p#w1\nORCA_TERMINAL_HANDLE=term_a\n-TMUX\n',
            ('tmux', 'show-environment', '$2'): 'HOME=/x\n',
            ('tmux', 'list-panes', '$1'): '100\n',
            ('tmux', 'list-panes', '$2'): '200\n',
            ('ps', 'pid=,ppid=,lstart='): ('  100     1 Sat Oct 24 22:44:23 2026\n  101   100 Sat Oct 24 22:44:24 2026\n'
                                           '  102   101 Sat Oct 24 22:44:25 2026\n  200     1 Sat Oct 24 22:00:00 2026\n'),
        }

        def run(argv, dry=False, **kw):
            key = tuple(a for a in argv if not a.startswith('-') and '#{' not in a)
            return coord.subprocess.CompletedProcess(argv, 0, outs.get(key, ''), '')
        self.notmux.stop()
        try:
            with mock.patch.object(coord, 'run', run), mock.patch.object(coord.shutil, 'which', lambda n: '/bin/' + n):
                got = coord.tmux_sessions()
        finally:
            self.notmux.start()
        self.assertEqual(got[0]['id'], '$1')
        self.assertEqual((got[0]['role'], got[0]['lane'], got[0]['handle']), ('w1', '/p#w1', 'term_a'))
        self.assertEqual(got[0]['pids'], [100, 101, 102])
        self.assertEqual(got[0]['starts'][102], 'Sat Oct 24 22:44:25 2026')
        self.assertEqual(got[1]['role'], None)
        self.assertTrue(got[1]['attached'])

    def test_worker_env_carries_the_lane_marker(self):
        self.run_cli('init')
        cfg = coord.Config(self.root)
        self.assertIn(f"COORD_LANE={coord.shlex.quote(coord.lane_key(cfg, 'w1'))} AGENT_BUS_ROLE=w1 claude",
                      coord.with_env(cfg, 'w1', 'claude'))

    def test_close_kills_the_detached_session_of_the_lane_only(self):
        self.run_cli('init')
        cfg = coord.Config(self.root)
        key = coord.lane_key(cfg, 'w1')
        self.sessions = [self.session('retry-1', 'w1', 'term_a'),                       # this lane's terminal
                         self.session('retry-0', 'w1', 'term_gone', lane=key),          # an older generation of w1
                         self.session('retry-2', 'w2', 'term_b'),                       # another lane
                         self.session('other-project', 'w1', 'term_c', lane='/elsewhere#w1'),  # same role, other project
                         self.session('mine', 'w1', 'term_x', [os.getpid()])]           # the caller's own session
        calls = []
        with mock.patch.object(coord, 'run', self.fake_tmux(calls)), redirect_stdout(io.StringIO()):
            self.assertTrue(coord.close_terminal(cfg, {'role': 'w1', 'backend': 'orca', 'handle': 'term_a'}))
        self.assertIn(['orca', 'terminal', 'close', '--terminal', 'term_a', '--tab'], calls)
        self.assertEqual(sorted(self.killed(calls)), ['retry-0', 'retry-1'])
        self.assertTrue(all(c[-1].startswith('$') for c in calls if c[:2] == ['tmux', 'kill-session']))  # by id

    def test_kill_sessions_signals_survivors_until_they_exit(self):
        import subprocess
        import threading
        # a process that ignores the hangup tmux sends, like an agent mid tool call
        proc = subprocess.Popen([sys.executable, '-c', 'import signal,time; signal.signal(signal.SIGHUP, signal.SIG_IGN); time.sleep(60)'])
        threading.Thread(target=proc.wait, daemon=True).start()  # reap it so it does not linger as a zombie
        # a pid whose start time changed is a reused pid, now some other process: it is never signalled
        other = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        threading.Thread(target=other.wait, daemon=True).start()
        calls = []
        try:
            with mock.patch.object(coord, 'run', self.fake_tmux(calls)):
                start = coord.proc_table()[proc.pid][1]
                stranger = self.session('x', 'w1', 'term_x', [other.pid], starts={other.pid: 'Mon Jan  1 00:00:00 2001'})
                names, alive = coord.kill_sessions(
                    [self.session('s', 'w1', 'term_a', [proc.pid], starts={proc.pid: start}), stranger], wait_s=0.5)
            self.assertEqual((names, alive), (['s', 'x'], []))
            self.assertIsNotNone(proc.wait(timeout=5))
            self.assertIsNone(other.poll())  # untouched
        finally:
            other.kill()

    def test_respawn_and_spawn_reap_an_earlier_generation(self):
        self.run_cli('init')
        self.run_cli('spawn', 'w1')
        self.sessions = [self.session('retry-old', 'w1', 'term_old')]
        calls = []
        with mock.patch.object(coord, 'run', self.fake_tmux(calls)):
            code, out = self.run_cli('respawn', 'w1')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.killed(calls), ['retry-old'])
        # a lane already marked closed still gets its leftover session reaped before the successor starts
        lanes = json.loads((self.root / '.claude/coord/lanes/lanes.json').read_text())
        lanes['w1']['state'] = 'closed'
        (self.root / '.claude/coord/lanes/lanes.json').write_text(json.dumps(lanes))
        self.sessions = [self.session('retry-older', 'w1', 'term_older')]
        calls = []
        with mock.patch.object(coord, 'run', self.fake_tmux(calls)):
            code, out = self.run_cli('spawn', 'w1')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.killed(calls), ['retry-older'])

    def test_spawn_refuses_while_an_earlier_generation_survives(self):
        self.run_cli('init')
        self.sessions = [self.session('stuck', 'w1', 'term_old', [123])]
        with mock.patch.object(coord, 'run', self.fake_tmux([])), \
                mock.patch.object(coord, 'kill_sessions', lambda found, dry=False: (['stuck'], [123])):
            code, out = self.run_cli('spawn', 'w1')
        self.assertNotEqual(code, 0)
        self.assertIn('still running', out)

    def test_status_reconciles_and_reap_kills_only_provable_orphans(self):
        self.run_cli('init')
        lanes = {
            'gone': {'role': 'gone', 'backend': 'orca', 'handle': 'term_gone', 'state': 'live'},
            'detached': {'role': 'detached', 'backend': 'orca', 'handle': 'term_d', 'state': 'live'},
            'ok': {'role': 'ok', 'backend': 'orca', 'handle': 'term_ok', 'state': 'live'},
            'retired': {'role': 'retired', 'backend': 'orca', 'handle': 'term_r', 'state': 'closed'},
            'next': {'role': 'next', 'backend': 'orca', 'handle': 'term_n2', 'state': 'live'},
        }
        (self.root / '.claude/coord/lanes/lanes.json').write_text(json.dumps(lanes))
        self.sessions = [self.session('s-detached', 'detached', 'term_d'),     # live lane, tab gone (Orca restart)
                         self.session('s-ok', 'ok', 'term_ok', attached=True),
                         self.session('s-retired', 'retired', 'term_r'),       # its lane is closed
                         self.session('s-old', 'next', 'term_n1'),             # superseded: successor's tab is up
                         self.session('s-new', 'next', 'term_n2', attached=True)]
        with mock.patch.object(coord, 'orca_live_handles', lambda dry=False: {'term_ok', 'term_n2'}):
            _, out = self.run_cli('status')
            self.assertIn('marked closed: gone', out)
            self.assertIn('s-retired (retired', out)
            self.assertIn('s-old (next', out)
            self.assertIn("detached: reattach with `tmux attach -t '=s-detached'`", out)
            self.assertNotIn('s-ok', out)
            self.assertNotIn('s-new', out)
            saved = json.loads((self.root / '.claude/coord/lanes/lanes.json').read_text())
            self.assertEqual(saved['gone']['state'], 'closed')
            self.assertEqual(saved['detached']['state'], 'live')  # still running somewhere: never forgotten
            calls = []
            with mock.patch.object(coord, 'run', self.fake_tmux(calls)):
                self.run_cli('reap')
            self.assertEqual(sorted(self.killed(calls)), ['s-old', 's-retired'])  # never a live, detached lane
            calls = []
            with mock.patch.object(coord, 'run', self.fake_tmux(calls)):
                self.run_cli('reap', 'detached')  # only by name
            self.assertEqual(self.killed(calls), ['s-detached'])

    def test_pause_close_idle_and_reap_never_touch_a_coordinator_lane(self):
        self.run_cli('init')
        self.run_cli('spawn', 'coord-gen2', '--coordinator')
        self.run_cli('spawn', 'w1')
        cards = self.root / '.claude/coord/lanes'
        (cards / 'coord-gen2.md').write_text('## State\n- steering\n\nSAFE TO CLOSE\n')
        self.sessions = [self.session('s-coord', 'coord-gen2', 'term_c')]
        calls = []
        t0 = 1_000_000.0
        with mock.patch.object(coord, 'run', self.fake_tmux(calls)):
            with mock.patch.object(coord, 'clock', lambda: t0):
                _, out = self.run_cli('pause')
            self.assertIn('asked 1 lane(s) to checkpoint: w1.', out)
            with mock.patch.object(coord, 'clock', lambda: t0 + 60 * 60):
                self.run_cli('pause', '--tick')
            _, out = self.run_cli('close-idle')
            self.assertIn('closed: none', out)
            with mock.patch.object(coord, 'orca_live_handles', lambda dry=False: set()):
                lanes = json.loads((cards / 'lanes.json').read_text())
                lanes['coord-gen2']['state'] = 'closed'  # even a closed coordinator lane is not reaped by a bare reap
                (cards / 'lanes.json').write_text(json.dumps(lanes))
                self.run_cli('reap')
        self.assertNotIn('s-coord', self.killed(calls))
        _, out = self.run_cli('status')
        self.assertIn('live of max', out)

    # ---- herdr and auto

    def test_auto_backend_follows_the_terminal_the_session_runs_in(self):
        d = coord.detect_backend
        self.assertEqual(d({'HERDR_ENV': '1', 'HERDR_PANE_ID': 'w1:p1', 'TMUX': '/tmp/t', 'ORCA_TERMINAL_HANDLE': 'x'}),
                         'herdr')
        self.assertEqual(d({'ORCA_TERMINAL_HANDLE': 'term_a', 'TMUX': '/tmp/t'}, orca_up=lambda: True), 'orca')
        self.assertEqual(d({'TMUX': '/tmp/t'}), 'tmux')
        self.assertEqual(d({'HERDR_ENV': '1'}), 'manual')  # no pane: nothing to open a tab beside
        self.assertEqual(d({}), 'manual')
        self.run_cli('init', '--backend', 'auto')
        cfg = coord.Config(self.root)
        self.assertEqual(cfg['backend'], 'auto')  # saved as auto, resolved per session
        with mock.patch.dict(os.environ, {'HERDR_ENV': '1', 'HERDR_PANE_ID': 'w1:p1'}):
            self.assertEqual(cfg.backend, 'herdr')
        self.assertEqual(cfg.backend, 'manual')
        code, out = self.run_cli('lanes', '--backend', 'kitty')
        self.assertNotEqual(code, 0)
        self.assertIn('auto, orca, herdr, nicotine, tmux, wt or manual', out)

    def test_auto_skips_orca_when_its_app_is_not_running(self):
        d = coord.detect_backend
        down = lambda: False  # noqa: E731
        self.assertEqual(d({'ORCA_TERMINAL_HANDLE': 'term_a', 'TMUX': '/tmp/t'}, orca_up=down), 'tmux')
        with mock.patch.object(coord.shutil, 'which', lambda n: '/opt/homebrew/bin/tmux' if n == 'tmux' else None):
            self.assertEqual(d({'ORCA_TERMINAL_HANDLE': 'term_a'}, orca_up=down), 'tmux')  # tmux runs, not inside it
        with mock.patch.object(coord.shutil, 'which', lambda n: None):
            self.assertEqual(d({'ORCA_TERMINAL_HANDLE': 'term_a'}, orca_up=down), 'manual')
        with mock.patch.object(coord, 'orca_runtime_path', lambda: self.root / 'no-such' / 'orca-runtime.json'):
            self.assertFalse(coord.orca_app_up())
        rt = self.root / 'orca-runtime.json'
        rt.write_text('{}')
        with mock.patch.object(coord, 'orca_runtime_path', lambda: rt):
            self.assertTrue(coord.orca_app_up())

    ORCA_DOWN_ERR = ('{"ok":false,"error":{"code":"runtime_unavailable","message":"Could not read Orca runtime metadata at '
                     '~/Library/Application Support/orca/orca-runtime.json. Start the Orca app first."}}')

    def fake_orca_down(self, calls):
        def run(argv, dry=False, **kw):
            calls.append(argv)
            if argv[0] == 'orca':
                return coord.subprocess.CompletedProcess(argv, 1, self.ORCA_DOWN_ERR, '')
            if argv[:2] == ['tmux', 'new-window']:
                return coord.subprocess.CompletedProcess(argv, 0, '@7\n', '')
            return coord.subprocess.CompletedProcess(argv, 0, '', '')
        return run

    def test_auto_spawn_falls_back_to_tmux_when_orca_create_is_runtime_unavailable(self):
        # the app looked up when auto resolved (stale metadata), but create says runtime_unavailable
        self.run_cli('init', '--backend', 'auto')
        cfg = coord.Config(self.root)
        calls = []
        with mock.patch.dict(os.environ, {'ORCA_TERMINAL_HANDLE': 'term_me', 'TMUX': ''}), \
                mock.patch.object(coord, 'orca_app_up', lambda: True), \
                mock.patch.object(coord.shutil, 'which', lambda n: '/usr/bin/tmux' if n == 'tmux' else None), \
                mock.patch.object(coord, 'run', self.fake_orca_down(calls)), \
                mock.patch('sys.stdout', new_callable=io.StringIO) as out:
            self.assertEqual(coord.open_terminal(cfg, 'forge', str(self.root), 'claude'), ('@7', 'tmux'))
        self.assertIn("the Orca app isn't running", out.getvalue())
        self.assertIn('using tmux instead', out.getvalue())
        self.assertIn('tmux attach -t coord', out.getvalue())
        win = next(c for c in calls if c[:2] == ['tmux', 'new-window'])
        self.assertIn('AGENT_BUS_ROLE=forge', win)
        self.assertFalse(any(c[:3] == ['orca', 'terminal', 'close'] for c in calls))

    def test_auto_spawn_says_so_when_it_skips_orca_up_front(self):
        self.run_cli('init', '--backend', 'auto')
        cfg = coord.Config(self.root)
        calls = []
        with mock.patch.dict(os.environ, {'ORCA_TERMINAL_HANDLE': 'term_me', 'TMUX': ''}), \
                mock.patch.object(coord, 'orca_app_up', lambda: False), \
                mock.patch.object(coord.shutil, 'which', lambda n: '/usr/bin/tmux' if n == 'tmux' else None), \
                mock.patch.object(coord, 'run', self.fake_orca_down(calls)), \
                mock.patch('sys.stdout', new_callable=io.StringIO) as out:
            self.assertEqual(coord.open_terminal(cfg, 'forge', str(self.root), 'claude'), ('@7', 'tmux'))
        self.assertFalse(any(c[0] == 'orca' for c in calls))
        self.assertIn('using tmux instead', out.getvalue())

    def test_explicit_orca_backend_explains_a_closed_app(self):
        self.run_cli('init')
        cfg = coord.Config(self.root)
        cfg['backend'] = 'orca'
        calls = []
        with mock.patch.object(coord, 'run', self.fake_orca_down(calls)):
            with self.assertRaises(SystemExit) as e:
                coord.open_terminal(cfg, 'forge', str(self.root), 'claude')
        msg = str(e.exception)
        self.assertIn("the Orca app isn't running", msg)
        self.assertIn('"backend" to "tmux"', msg)
        self.assertFalse(any(c[:2] == ['tmux', 'new-window'] for c in calls))

    def fake_herdr(self, calls, panes, labels=None, create_ok=True):
        """A herdr server: `panes` is its pane list (mutated by tab create/close), `labels` tab id -> label."""
        labels = labels if labels is not None else {}
        n = {'tab': 10}

        def run(argv, dry=False, **kw):
            calls.append(argv)
            out, rc = '', 0
            if argv[:3] == ['herdr', 'pane', 'list']:
                out = json.dumps({'result': {'type': 'pane_list', 'panes': panes}})
            elif argv[:3] == ['herdr', 'workspace', 'create']:
                out = json.dumps({'result': {'workspace': {'workspace_id': 'w9'}, 'tab': {'tab_id': 'w9:t1'},
                                             'root_pane': {'pane_id': 'w9:p1', 'tab_id': 'w9:t1'}}})
            elif argv[:3] == ['herdr', 'tab', 'create']:
                ws = argv[argv.index('--workspace') + 1]
                n['tab'] += 1
                tab, pane = f'{ws}:t{n["tab"]}', f'{ws}:p{n["tab"]}'
                labels[tab] = argv[argv.index('--label') + 1]
                p = {'pane_id': pane, 'tab_id': tab, 'workspace_id': ws, 'terminal_id': f'term_{n["tab"]}',
                     'cwd': argv[argv.index('--cwd') + 1]}
                panes.append(p)
                out = json.dumps({'result': {'type': 'tab_created', 'tab': {'tab_id': tab},
                                             'root_pane': p if create_ok else {}}})
            elif argv[:3] == ['herdr', 'tab', 'close']:
                panes[:] = [p for p in panes if p['tab_id'] != argv[3]]
                labels.pop(argv[3], None)
            elif argv[:3] == ['herdr', 'tab', 'get']:
                out = json.dumps({'result': {'tab': {'tab_id': argv[3], 'label': labels.get(argv[3])}}})
            elif argv[:3] == ['herdr', 'tab', 'list']:
                ws = argv[argv.index('--workspace') + 1]
                out = json.dumps({'result': {'tabs': [{'tab_id': t, 'label': l} for t, l in labels.items()
                                                      if t.startswith(ws + ':')]}})
            elif argv[:3] == ['herdr', 'pane', 'read']:
                out = 'Current session  12% used\nCurrent week (all models)  34% used\n'
            return coord.subprocess.CompletedProcess(argv, rc, out, '')
        return run

    def herdr_on(self, run):
        """Patches that put the fake herdr server in place of the real one (setUp blocks herdr_panes)."""
        return (mock.patch.multiple(coord, run=run, herdr_panes=REAL_HERDR_PANES),
                mock.patch.object(coord.shutil, 'which', lambda n: '/bin/' + n))

    def test_herdr_spawn_opens_a_tab_in_the_repo_workspace_with_the_lane_env(self):
        self.run_cli('init', '--backend', 'herdr')
        repo = str(self.root)
        panes = [{'pane_id': 'w2:p1', 'tab_id': 'w2:t1', 'workspace_id': 'w2', 'terminal_id': 'term_x',
                  'cwd': '/elsewhere'},
                 {'pane_id': 'w3:p1', 'tab_id': 'w3:t1', 'workspace_id': 'w3', 'terminal_id': 'term_y', 'cwd': repo}]
        calls = []
        p1, p2 = self.herdr_on(self.fake_herdr(calls, panes))
        with p1, p2:
            code, out = self.run_cli('spawn', 'w1')
        self.assertEqual(code, 0, out)
        create = next(c for c in calls if c[:3] == ['herdr', 'tab', 'create'])
        self.assertEqual(create[create.index('--workspace') + 1], 'w3')
        self.assertIn('AGENT_BUS_ROLE=w1', create)
        self.assertIn('COORD_LANE=' + coord.lane_key(coord.Config(self.root), 'w1'), create)
        self.assertIn('--no-focus', create)
        runc = next(c for c in calls if c[:3] == ['herdr', 'pane', 'run'])
        self.assertEqual(runc[3], 'w3:p11')
        self.assertTrue(runc[4].startswith('claude --model opus'))  # no env prefix typed: the tab env carries it
        self.assertFalse(any(c[:3] == ['herdr', 'workspace', 'create'] for c in calls))
        lane = json.loads((self.root / '.claude/coord/lanes/lanes.json').read_text())['w1']
        self.assertEqual((lane['backend'], lane['handle'], lane['tab'], lane['terminal']),
                         ('herdr', 'w3:p11', 'w3:t11', 'term_11'))

    def test_herdr_spawn_makes_a_workspace_when_none_runs_in_the_repo(self):
        self.run_cli('init', '--backend', 'herdr')
        calls = []
        p1, p2 = self.herdr_on(self.fake_herdr(calls, []))
        with p1, p2:
            code, out = self.run_cli('spawn', 'w1')
        self.assertEqual(code, 0, out)
        ws = next(c for c in calls if c[:3] == ['herdr', 'workspace', 'create'])
        self.assertEqual(ws[ws.index('--label') + 1], self.root.name)
        self.assertIn('--no-focus', ws)
        create = next(c for c in calls if c[:3] == ['herdr', 'tab', 'create'])
        self.assertEqual(create[create.index('--workspace') + 1], 'w9')

    def test_herdr_unreadable_create_closes_the_tab_by_label(self):
        self.run_cli('init', '--backend', 'herdr')
        calls, labels = [], {'w3:t1': 'w1'}  # an older tab with the same label is left alone
        panes = [{'pane_id': 'w3:p1', 'tab_id': 'w3:t1', 'workspace_id': 'w3', 'terminal_id': 't', 'cwd': str(self.root)}]
        p1, p2 = self.herdr_on(self.fake_herdr(calls, panes, labels, create_ok=False))
        with p1, p2:
            code, out = self.run_cli('spawn', 'w1')
        self.assertNotEqual(code, 0)
        self.assertEqual([c for c in calls if c[:3] == ['herdr', 'tab', 'close']], [['herdr', 'tab', 'close', 'w3:t11']])

    def test_herdr_close_finds_the_lane_by_terminal_id_and_never_a_reused_pane_id(self):
        self.run_cli('init', '--backend', 'herdr')
        cfg = coord.Config(self.root)
        # herdr restarted: the lane's terminal is now pane w5:p2 in tab w5:t2
        panes = [{'pane_id': 'w5:p2', 'tab_id': 'w5:t2', 'workspace_id': 'w5', 'terminal_id': 'term_a'}]
        calls = []
        p1, p2 = self.herdr_on(self.fake_herdr(calls, panes, {'w5:t2': 'w1'}))
        with p1, p2, redirect_stdout(io.StringIO()):
            ok = coord.close_terminal(cfg, {'role': 'w1', 'backend': 'herdr', 'handle': 'w1:p3', 'tab': 'w1:t3',
                                            'terminal': 'term_a'})
        self.assertTrue(ok)
        self.assertEqual([c for c in calls if c[:3] == ['herdr', 'tab', 'close']], [['herdr', 'tab', 'close', 'w5:t2']])
        # the lane's pane id now names another tab: nothing is closed
        panes = [{'pane_id': 'w1:p3', 'tab_id': 'w1:t3', 'workspace_id': 'w1', 'terminal_id': 'term_other'}]
        calls = []
        p1, p2 = self.herdr_on(self.fake_herdr(calls, panes, {'w1:t3': 'someone-else'}))
        with p1, p2, redirect_stdout(io.StringIO()):
            self.assertTrue(coord.close_terminal(cfg, {'role': 'w1', 'backend': 'herdr', 'handle': 'w1:p3',
                                                       'terminal': 'term_a'}))
        self.assertFalse(any(c[:3] == ['herdr', 'tab', 'close'] for c in calls))

    def test_herdr_status_reconciles_by_terminal_id(self):
        self.run_cli('init', '--backend', 'herdr')
        lanes = {'gone': {'role': 'gone', 'backend': 'herdr', 'handle': 'w1:p2', 'terminal': 'term_g', 'state': 'live'},
                 'moved': {'role': 'moved', 'backend': 'herdr', 'handle': 'w1:p3', 'terminal': 'term_m',
                           'state': 'live'}}
        (self.root / '.claude/coord/lanes/lanes.json').write_text(json.dumps(lanes))
        panes = [{'pane_id': 'w4:p1', 'tab_id': 'w4:t1', 'workspace_id': 'w4', 'terminal_id': 'term_m'}]
        p1, p2 = self.herdr_on(self.fake_herdr([], panes))
        with p1, p2:
            _, out = self.run_cli('status')
        self.assertIn('marked closed: gone', out)
        saved = json.loads((self.root / '.claude/coord/lanes/lanes.json').read_text())
        self.assertEqual((saved['gone']['state'], saved['moved']['state']), ('closed', 'live'))

    def test_herdr_probe_reads_the_screen_and_closes_its_tab(self):
        self.run_cli('init', '--backend', 'herdr')
        cfg = coord.Config(self.root)
        calls = []
        p1, p2 = self.herdr_on(self.fake_herdr(calls, []))
        with p1, p2, mock.patch.object(coord.time, 'sleep', lambda s: None):
            self.assertEqual(coord.probe_usage(cfg), {'session': 12, 'week': 34})
        self.assertIn(['herdr', 'pane', 'run', 'w9:p11', 'claude --model haiku'], calls)
        self.assertIn(['herdr', 'pane', 'read', 'w9:p11', '--source', 'visible'], calls)
        self.assertIn(['herdr', 'tab', 'close', 'w9:t11'], calls)

    def test_herdr_interrupt_sends_escape_then_closes(self):
        self.run_cli('init', '--backend', 'herdr')
        cfg = coord.Config(self.root)
        panes = [{'pane_id': 'w1:p3', 'tab_id': 'w1:t3', 'workspace_id': 'w1', 'terminal_id': 'term_a'}]
        calls = []
        p1, p2 = self.herdr_on(self.fake_herdr(calls, panes))
        with p1, p2, redirect_stdout(io.StringIO()):
            coord.interrupt(cfg, {'role': 'w1', 'backend': 'herdr', 'handle': 'w1:p3', 'terminal': 'term_a'})
        self.assertIn(['herdr', 'pane', 'send-keys', 'w1:p3', 'esc'], calls)
        self.assertIn(['herdr', 'tab', 'close', 'w1:t3'], calls)

    def test_tmux_session_inside_herdr_carries_the_pane_id_but_never_matches_by_it_alone(self):
        outs = {
            ('tmux', 'list-sessions'): '$1\tclaude-retry-1-2\t0\n',
            ('tmux', 'show-environment', '$1'): 'AGENT_BUS_ROLE=w1\nHERDR_ENV=1\nHERDR_PANE_ID=w1:p3\n',
            ('tmux', 'list-panes', '$1'): '100\n',
            ('ps', 'pid=,ppid=,lstart='): '  100     1 Sat Oct 24 22:44:23 2026\n',
        }

        def run(argv, dry=False, **kw):
            key = tuple(a for a in argv if not a.startswith('-') and '#{' not in a)
            return coord.subprocess.CompletedProcess(argv, 0, outs.get(key, ''), '')
        self.notmux.stop()
        try:
            with mock.patch.object(coord, 'run', run), mock.patch.object(coord.shutil, 'which', lambda n: '/bin/' + n):
                got = coord.tmux_sessions()
        finally:
            self.notmux.start()
        self.assertEqual((got[0]['handle'], got[0]['herdr']), ('w1:p3', True))
        self.run_cli('init')
        cfg = coord.Config(self.root)
        other = dict(got[0], role='w2')  # another lane's session that happens to carry the same (reused) pane id
        self.assertEqual(coord.lane_sessions(cfg, {'role': 'w1', 'handle': 'w1:p3'}, [other]), [])

    # ---- nicotine

    def fake_nicotine(self, calls, agents, start_ok=True):
        """A nicotine daemon: `agents` is its agent list (mutated by run/kill/rm); calls drop the `nicotine --json`."""
        n = {'id': 80}

        def run(argv, dry=False, **kw):
            self.assertEqual(argv[:2], ['nicotine', '--json'])
            a = argv[2:]
            calls.append(a)
            out, rc = '', 0
            if a[:2] == ['agent', 'ls']:
                sess = a[a.index('-s') + 1] if '-s' in a else 'nicotine'
                out = json.dumps([x for x in agents if x.get('session', 'nicotine') == sess])
            elif a[:2] == ['agent', 'run']:
                n['id'] += 1
                x = {'id': str(n['id']), 'name': a[a.index('-n') + 1], 'live': True, 'session': 'nicotine',
                     'argv': a[a.index('--') + 1:], 'cwd': kw.get('cwd')}
                agents.append(x)
                out = json.dumps(x) if start_ok else 'garbled'
            elif a[:2] == ['agent', 'kill']:
                for x in agents:
                    if x['id'] == a[2]:
                        x['live'] = False
                out = json.dumps({'agent': a[2], 'killed': True})
            elif a[:2] == ['agent', 'rm']:
                h = a[-1]
                rc = 0 if any(x['id'] == h for x in agents) else 1
                agents[:] = [x for x in agents if x['id'] != h]
                out = json.dumps({'removed': h})
            elif a[:2] == ['agent', 'read']:
                out = json.dumps({'agent': a[2], 'status': 'idle',
                                  'text': 'Current session  12% used\nCurrent week (all models)  34% used\n'})
            elif a[:2] == ['agent', 'send']:
                out = json.dumps({'agent': a[2], 'sent': True})
            return coord.subprocess.CompletedProcess(argv, rc, out, '')
        return run

    def nicotine_on(self, run):
        return (mock.patch.multiple(coord, run=run, nicotine_agents=REAL_NICOTINE_AGENTS),
                mock.patch.object(coord.shutil, 'which', lambda n: '/bin/' + n))

    def test_auto_picks_nicotine_inside_a_nicotine_agent(self):
        d = coord.detect_backend
        self.assertEqual(d({'NICOTINE_AGENT': '12', 'HERDR_ENV': '1', 'HERDR_PANE_ID': 'w1:p1', 'TMUX': '/tmp/t'}),
                         'nicotine')
        self.assertEqual(d({'NICOTINE_AGENT': ''}), 'manual')

    def test_nicotine_dry_run_shows_the_agent_run_command(self):
        self.run_cli('init')
        _, out = self.run_cli('spawn', 'w', '--backend', 'nicotine', '--dry-run')
        self.assertIn('would run: nicotine --json agent run -n w -- sh -c', out)
        self.assertIn('AGENT_BUS_ROLE=w', out)
        self.assertIn('claude --model opus', out)
        self.assertFalse(json.loads((self.root / '.claude/coord/lanes/lanes.json').read_text()))
        _, out = self.run_cli('usage', '--probe', '--dry-run', '--backend', 'nicotine')
        self.assertIn('agent run -n usage-probe', out)
        self.assertIn('claude --model haiku', out)

    def test_nicotine_spawn_runs_the_worker_command_with_the_lane_env_and_records_the_agent(self):
        self.run_cli('init', '--backend', 'nicotine')
        calls, agents = [], []
        p1, p2 = self.nicotine_on(self.fake_nicotine(calls, agents))
        with p1, p2:
            code, out = self.run_cli('spawn', 'w1', '--model', 'sonnet')
        self.assertEqual(code, 0, out)
        runc = next(c for c in calls if c[:2] == ['agent', 'run'])
        self.assertEqual(runc[:5], ['agent', 'run', '-n', 'w1', '--'])
        self.assertEqual(runc[5:7], ['sh', '-c'])
        line = runc[7]
        key = coord.lane_key(coord.Config(self.root), 'w1')
        self.assertTrue(line.startswith(f'cd {coord.shlex.quote(os.path.realpath(self.root))} || exit 1; '))
        self.assertIn(f'COORD_LANE={coord.shlex.quote(key)} AGENT_BUS_ROLE=w1 claude --model sonnet', line)
        self.assertEqual(agents[0]['cwd'], os.path.realpath(self.root))
        lane = json.loads((self.root / '.claude/coord/lanes/lanes.json').read_text())['w1']
        self.assertEqual((lane['backend'], lane['handle'], lane['name'], lane['session']),
                         ('nicotine', '81', 'w1', 'nicotine'))

    def test_nicotine_worker_drops_the_inherited_bus_and_coordinator_identity(self):
        """The daemon's env reaches every agent: the wrapper unsets AGENT_BUS_*, COORD_* and the spawner's own
        NICOTINE_AGENT/NICOTINE_BROWSER_TAB before the lane's env is set."""
        self.run_cli('init', '--backend', 'nicotine')
        cfg = coord.Config(self.root)
        spawner = {'NICOTINE_AGENT': '79', 'NICOTINE_BROWSER_TAB': "coord's tab", 'NICOTINE_SESSION': 'work'}
        line = coord.nicotine_line(cfg, 'w1', str(self.root), 'env', spawner)
        lane_env = line.index('COORD_LANE=')
        for drop in ("awk -F= '/^(AGENT_BUS|COORD)_[A-Za-z0-9_]*=/{print $1}'",
                     'if [ "${NICOTINE_AGENT-}" = 79 ]; then unset NICOTINE_AGENT',
                     'unset NICOTINE_BROWSER_TAB'):
            self.assertIn(drop, line)
            self.assertLess(line.index(drop), lane_env)
        self.assertNotIn('NICOTINE_SESSION', line)  # the daemon's session names no agent: it stays
        probe = coord.nicotine_line(cfg, None, str(self.root), 'claude --model haiku', spawner)
        self.assertIn('unset NICOTINE_AGENT', probe)
        self.assertNotIn('AGENT_BUS_ROLE=', probe)
        if os.name == 'nt' or not coord.shutil.which('sh'):
            return
        # run it: an agent started by the daemon of a coordinator with bus roles (AGENT_BUS_ROLES, as seen live)
        inherited = {k: v for k, v in os.environ.items()
                     if not k.startswith(('AGENT_BUS_', 'COORD_', 'NICOTINE_'))}
        inherited.update({'AGENT_BUS_ROLES': 'coordinator,scheduler', 'AGENT_BUS_ROLE': 'coordinator',
                          'COORD_LANE': '/elsewhere#coordinator', 'COORD_WORKER_MODEL': 'opus',
                          'NICOTINE_AGENT': '79', 'NICOTINE_BROWSER_TAB': 'w1', 'NICOTINE_SESSION': 'work'})
        out = coord.subprocess.run(['sh', '-c', line], env=inherited, capture_output=True, text=True).stdout
        got = dict(ln.split('=', 1) for ln in out.splitlines()
                   if ln.split('=', 1)[0].startswith(('AGENT_BUS_', 'COORD_', 'NICOTINE_')))
        self.assertEqual(got, {'AGENT_BUS_ROLE': 'w1', 'COORD_LANE': coord.lane_key(cfg, 'w1'),
                               'NICOTINE_BROWSER_TAB': 'w1',  # nicotine's own value for the new agent: kept
                               'NICOTINE_SESSION': 'work'})

    def test_nicotine_unreadable_start_removes_the_new_agent_by_name(self):
        self.run_cli('init', '--backend', 'nicotine')
        calls, agents = [], [{'id': '7', 'name': 'w1', 'live': True}]  # an older agent with the name stays
        p1, p2 = self.nicotine_on(self.fake_nicotine(calls, agents, start_ok=False))
        with p1, p2:
            code, out = self.run_cli('spawn', 'w1')
        self.assertNotEqual(code, 0)
        self.assertEqual([c for c in calls if c[:2] in (['agent', 'kill'], ['agent', 'rm'])],
                         [['agent', 'kill', '81'], ['agent', 'rm', '--force', '81']])
        self.assertEqual([a['id'] for a in agents], ['7'])
        self.assertFalse(json.loads((self.root / '.claude/coord/lanes/lanes.json').read_text()))

    def test_nicotine_close_kills_and_removes_only_the_agent_coord_started(self):
        self.run_cli('init', '--backend', 'nicotine')
        cfg = coord.Config(self.root)
        lane = {'role': 'w1', 'backend': 'nicotine', 'handle': '81', 'name': 'w1', 'session': 'work'}
        calls, agents = [], [{'id': '81', 'name': 'w1', 'live': True, 'session': 'work'}]
        p1, p2 = self.nicotine_on(self.fake_nicotine(calls, agents))
        with p1, p2, redirect_stdout(io.StringIO()):
            self.assertTrue(coord.close_terminal(cfg, lane))
        self.assertEqual([c for c in calls if c[:2] != ['agent', 'ls']],
                         [['agent', 'kill', '-s', 'work', '81'], ['agent', 'rm', '-s', 'work', '--force', '81']])
        self.assertEqual(agents, [])
        # the id now names someone else's agent: nothing is killed
        calls, agents = [], [{'id': '81', 'name': 'other', 'live': True, 'session': 'work'}]
        p1, p2 = self.nicotine_on(self.fake_nicotine(calls, agents))
        with p1, p2, redirect_stdout(io.StringIO()):
            self.assertTrue(coord.close_terminal(cfg, lane))
        self.assertEqual([c for c in calls if c[:2] != ['agent', 'ls']], [])
        # nicotine unreachable: nothing claimed
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(coord.close_terminal(cfg, lane))
        self.assertIn('nicotine is not reachable', out.getvalue())

    def test_nicotine_respawn_closes_the_old_agent_and_starts_a_successor(self):
        self.run_cli('init', '--backend', 'nicotine')
        (self.root / '.claude/coord/lanes/lanes.json').write_text(json.dumps({'w1': {
            'role': 'w1', 'backend': 'nicotine', 'handle': '50', 'name': 'w1', 'session': 'nicotine',
            'state': 'live', 'repo': str(self.root), 'generation': 1}}))
        calls, agents = [], [{'id': '50', 'name': 'w1', 'live': True}]
        p1, p2 = self.nicotine_on(self.fake_nicotine(calls, agents))
        with p1, p2:
            code, out = self.run_cli('respawn', 'w1')
        self.assertEqual(code, 0, out)
        self.assertIn(['agent', 'rm', '-s', 'nicotine', '--force', '50'], calls)
        self.assertEqual([a['id'] for a in agents], ['81'])
        lane = json.loads((self.root / '.claude/coord/lanes/lanes.json').read_text())['w1']
        self.assertEqual((lane['handle'], lane['generation'], lane['state']), ('81', 2, 'live'))

    def test_nicotine_status_reconciles_by_live_agents(self):
        self.run_cli('init', '--backend', 'nicotine')
        lanes = {'gone': {'role': 'gone', 'backend': 'nicotine', 'handle': '5', 'session': 'nicotine', 'state': 'live'},
                 'up': {'role': 'up', 'backend': 'nicotine', 'handle': '6', 'session': 'nicotine', 'state': 'live'},
                 'other': {'role': 'other', 'backend': 'nicotine', 'handle': '9', 'session': 's2', 'state': 'live'}}
        (self.root / '.claude/coord/lanes/lanes.json').write_text(json.dumps(lanes))
        agents = [{'id': '5', 'name': 'gone', 'live': False}, {'id': '6', 'name': 'up', 'live': True},
                  {'id': '9', 'name': 'other', 'live': True, 'session': 's2'}]
        calls = []
        p1, p2 = self.nicotine_on(self.fake_nicotine(calls, agents))
        with p1, p2:
            _, out = self.run_cli('status')
        self.assertIn('marked closed: gone', out)
        saved = json.loads((self.root / '.claude/coord/lanes/lanes.json').read_text())
        self.assertEqual([saved[r]['state'] for r in ('gone', 'up', 'other')], ['closed', 'live', 'live'])
        self.assertIn(['agent', 'ls', '-s', 's2'], calls)

    def test_nicotine_close_idle_closes_a_safe_lane(self):
        self.run_cli('init', '--backend', 'nicotine')
        (self.root / '.claude/coord/lanes/lanes.json').write_text(json.dumps({'w1': {
            'role': 'w1', 'backend': 'nicotine', 'handle': '81', 'name': 'w1', 'state': 'live'}}))
        (self.root / '.claude/coord/lanes/w1.md').write_text('## State\ndone\nSAFE TO CLOSE\n')
        calls, agents = [], [{'id': '81', 'name': 'w1', 'live': True}]
        p1, p2 = self.nicotine_on(self.fake_nicotine(calls, agents))
        with p1, p2:
            _, out = self.run_cli('close-idle')
        self.assertIn('closed: w1', out)
        self.assertIn(['agent', 'rm', '--force', '81'], calls)

    def test_nicotine_probe_reads_the_screen_and_removes_its_agent(self):
        self.run_cli('init', '--backend', 'nicotine')
        cfg = coord.Config(self.root)
        calls, agents = [], []
        p1, p2 = self.nicotine_on(self.fake_nicotine(calls, agents))
        with p1, p2, mock.patch.object(coord.time, 'sleep', lambda s: None):
            self.assertEqual(coord.probe_usage(cfg), {'session': 12, 'week': 34})
        runc = next(c for c in calls if c[:2] == ['agent', 'run'])
        self.assertEqual(runc[2:4], ['-n', 'usage-probe'])
        self.assertTrue(runc[-1].endswith('; claude --model haiku'))
        self.assertNotIn('AGENT_BUS_ROLE', runc[-1])
        self.assertIn(['agent', 'send', '-s', 'nicotine', '81', '/usage'], calls)
        self.assertIn(['agent', 'read', '-s', 'nicotine', '81', '--scrollback', str(coord.NICOTINE_SCROLLBACK)], calls)
        self.assertIn(['agent', 'rm', '-s', 'nicotine', '--force', '81'], calls)
        self.assertEqual(agents, [])

    def test_nicotine_interrupt_sends_escape_then_closes(self):
        self.run_cli('init', '--backend', 'nicotine')
        cfg = coord.Config(self.root)
        calls, agents = [], [{'id': '81', 'name': 'w1', 'live': True}]
        p1, p2 = self.nicotine_on(self.fake_nicotine(calls, agents))
        with p1, p2, redirect_stdout(io.StringIO()):
            coord.interrupt(cfg, {'role': 'w1', 'backend': 'nicotine', 'handle': '81', 'name': 'w1'})
        self.assertIn(['agent', 'send', '81', '--no-enter', '-k', 'esc'], calls)
        self.assertIn(['agent', 'rm', '--force', '81'], calls)


class BusCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {'AGENT_BUS_CLI': ''})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def touch(self, rel):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('')
        return p

    def test_finds_a_sibling_in_a_checkout(self):
        bus = self.touch('agent-bus/scripts/bus.py')
        self.assertEqual(coord.bus_cli(self.root / 'coordinator' / 'scripts')[1], str(bus))

    def test_finds_the_newest_cached_version(self):
        self.touch('agent-bus/0.1.2/scripts/bus.py')
        newest = self.touch('agent-bus/0.1.10/scripts/bus.py')
        self.assertEqual(coord.bus_cli(self.root / 'coordinator' / '0.2.3' / 'scripts')[1], str(newest))

    def test_none_without_agent_bus(self):
        self.assertIsNone(coord.bus_cli(self.root / 'coordinator' / '0.2.3' / 'scripts'))


if __name__ == '__main__':
    unittest.main()
