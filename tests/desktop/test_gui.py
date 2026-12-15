"""The page's server: job output and prompts, and who may talk to it. Run: python -m unittest tests.desktop.test_gui"""
import http.client
import io
import json
import sys
import tempfile
import threading
import time
import types
import unittest
import unittest.mock
from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from pathlib import Path

from tests import TOOLS
import gui  # noqa: E402

PROMPT = "print('1) a'); print('2) b'); x = input('Pick [1]: '); print('got', x or '1')"


def wait(cond, secs=5):
    end = time.time() + secs
    while time.time() < end and not cond():
        time.sleep(0.02)
    return cond()


class JobTests(unittest.TestCase):
    def test_prompt_is_the_tail_and_the_answer_reaches_the_tool(self):
        job = gui.Job("t", [sys.executable, "-c", PROMPT])
        self.assertTrue(wait(lambda: job.tail == "Pick [1]: "))
        self.assertEqual(job.lines, ["1) a", "2) b"])
        job.send("2")
        self.assertTrue(wait(lambda: job.code == 0))
        self.assertEqual(job.lines[-2:], ["Pick [1]: 2", "got 2"])

    def test_the_tool_sees_a_terminal(self):  # the write tools refuse a stdin that is not one
        job = gui.Job("t", [sys.executable, "-c", "import sys; print('tty', sys.stdin.isatty(), sys.stdout.isatty())"])
        self.assertTrue(wait(lambda: job.code == 0))
        self.assertEqual(job.lines, ["tty True True"])

    def test_carriage_return_redraws_the_tail(self):
        job = gui.Job("t", [sys.executable, "-c", "print('10 s\\r9 s\\r8 s', end='')"])
        self.assertTrue(wait(lambda: job.code == 0))
        self.assertEqual((job.lines, job.tail), ([], "8 s"))

    def test_info_line_reaches_the_hook(self):
        seen = []
        job = gui.Job("t", [sys.executable, "-c", "print('X28INFO {\"hwcode\": 2450}')"], on_line=seen.append)
        self.assertTrue(wait(lambda: job.code == 0))
        self.assertEqual(seen, ['X28INFO {"hwcode": 2450}'])

    def test_stop_interrupts(self):
        job = gui.Job("t", [sys.executable, "-c",
                            "import signal, time; signal.signal(signal.SIGINT, signal.default_int_handler); print('ready'); time.sleep(30)"])
        try:
            self.assertTrue(wait(lambda: 'ready' in job.lines))
            job.stop()
            self.assertTrue(wait(lambda: job.code is not None))
        finally:
            job.stop(force=True)


class FakeFl:
    FROZEN = False
    VENV_PY = Path(sys.executable)
    RECOVERY = Path("/r")
    __file__ = "/x/x28_flasher.py"


class CommandTests(unittest.TestCase):
    def test_incomplete_backup_requires_an_explicit_checkbox(self):
        for value in (None, False, 'true', True):
            with self.subTest(value=value):
                argv = gui.build_command(FakeFl, 'backup', {'out': 'backup', 'allow_incomplete': value}, 'loader')
                self.assertEqual('--allow-incomplete' in argv, value is True)

    def test_build_needs_a_finished_backup_and_a_release(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "bk/images").mkdir(parents=True)
            (d / "key.pub").write_text("ssh-ed25519 AAAA")
            (d / "km").mkdir()
            params = {"backup": str(d / "bk"), "tag": "v1"}
            with self.assertRaisesRegex(ValueError, "ARCHIVE.sha256"):  # not finished
                gui.build_command(FakeFl, "build", params, "DA")
            (d / "bk/ARCHIVE.sha256").write_text("x  a.tar")
            with self.assertRaisesRegex(ValueError, "rootfs_b"):
                gui.build_command(FakeFl, "build", params, "DA")
            (d / "bk/images/mtd10-rootfs_b.bin").write_bytes(b"")
            with self.assertRaisesRegex(ValueError, "release"):
                gui.build_command(FakeFl, "build", {**params, "tag": ""}, "DA")
            self.assertIn("build", gui.build_command(FakeFl, "build", params, "DA"))

    def test_backup_needs_a_folder_and_maps_verify(self):
        with self.assertRaises(ValueError):
            gui.build_command(FakeFl, "backup", {}, "DA")
        cmd = gui.build_command(FakeFl, "backup", {"out": "O", "twice": False}, "DA")
        self.assertEqual(cmd[1:], [str(Path('/r/usb_backup.py')), "--out", "O", "--loader", "DA", "--no-verify"])

    def test_only_known_actions_run(self):
        for bad in ("flash;rm", "restore", None):
            with self.assertRaises(ValueError):
                gui.build_command(FakeFl, bad, {"accept": True}, "DA")
        self.assertEqual(gui.build_command(FakeFl, "test", {}, "DA")[-2:], ["run", "test"])

    def test_writes_need_the_risk_accepted(self):
        for action in gui.WRITE_ACTIONS:
            for params in ({}, {"accept": False}, {"accept": "yes"}):
                with self.assertRaises(ValueError):
                    gui.build_command(FakeFl, action, params, "DA")
        for action in ("access", "rescue"):
            self.assertEqual(gui.build_command(FakeFl, action, {"accept": True}, "DA")[-2:], ["run", action])

    def test_read_form_builds_the_tool_command_and_checks_the_name_and_backup(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "bk/images").mkdir(parents=True)
            (d / "bk/ARCHIVE.sha256").write_text("x  a.tar")
            (d / "bk/images/mtd10-rootfs_b.bin").write_bytes(b"")
            cmd = gui.build_command(FakeFl, "read", {"partition": "misc", "save": str(d / "out"), "compare": True, "backup": str(d / "bk")}, "DA")
            self.assertIn("misc", cmd)
            self.assertEqual(cmd[cmd.index("--backup") + 1], str(d / "bk"))
            self.assertEqual(cmd[cmd.index("--save-to") + 1], str(d / "out"))
            plain = gui.build_command(FakeFl, "read", {"partition": "lk_b", "save": str(d)}, "DA")
            self.assertIn("--no-compare", plain)
            self.assertNotIn("--backup", plain)
            for bad in ("../x", "a b", "", "x" * 41):
                with self.assertRaises(ValueError):
                    gui.build_command(FakeFl, "read", {"partition": bad or "!"}, "DA")
            with self.assertRaisesRegex(ValueError, "ARCHIVE"):
                gui.build_command(FakeFl, "read", {"partition": "misc", "compare": True, "backup": str(d)}, "DA")

    def test_flash_checks_slot_image_backup_copy_and_rehearsal(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "img").mkdir()
            (d / "img/rootfs-a-experimental.bin").write_bytes(b"")
            (d / "bk/images").mkdir(parents=True)
            (d / "bk/ARCHIVE.sha256").write_text("x  a.tar")
            (d / "bk/images/mtd10-rootfs_b.bin").write_bytes(b"")
            (d / "copy.tar").write_bytes(b"")
            ok = {"slot": "a", "mode": "identical", "candidate": str(d / "img"), "backup": str(d / "bk"), "accept": True}
            self.assertEqual(gui.build_command(FakeFl, "flash", ok, "DA")[-2:], ["run", "flash"])
            self.assertEqual(gui.build_command(FakeFl, "flash", {**ok, "mode": "write", "prior": ""}, "DA")[-2:], ["run", "flash"])  # a rehearsal is optional
            for bad, regex in (({"slot": "c"}, "slot A or slot B"), ({"mode": "x"}, "rehearsal"), ({"candidate": str(d)}, "built/downloaded image"),
                               ({"backup": str(d)}, "ARCHIVE"), ({"copy": str(d / "nope")}, "second copy"), ({"accept": False}, "accept"),
                               ({"mode": "write", "prior": "/not/a/verified/run"}, "older than 24 hours")):
                with self.assertRaisesRegex(ValueError, regex):
                    gui.build_command(FakeFl, "flash", {**ok, **bad}, "DA")

    def test_backup_rootfs_needs_no_built_image_and_keeps_source_and_target_separate(self):
        with tempfile.TemporaryDirectory() as folder:
            backup = Path(folder)
            (backup / 'images').mkdir()
            (backup / 'ARCHIVE.sha256').write_text('hash  archive.tar')
            (backup / 'images/mtd-rootfs_b.bin').write_bytes(b'backup')
            params = {'slot': 'a', 'backup_rootfs': 'b', 'backup': str(backup), 'mode': 'write', 'accept': True}
            self.assertEqual(gui.build_command(FakeFl, 'flash', params, 'DA')[-2:], ['run', 'flash'])
            for bad in ({'backup_rootfs': 'c'}, {'backup_rootfs': 'a'}, {'candidate': str(backup)}, {'base': str(backup)}, {'accept': False}):
                with self.assertRaises(ValueError):
                    gui.build_command(FakeFl, 'flash', {**params, **bad}, 'DA')

    def test_frozen_runs_itself(self):
        fl = types.SimpleNamespace(FROZEN=True, RECOVERY=Path("/r"))
        self.assertEqual(gui.build_command(fl, "test", {}, "DA"), [sys.executable, "run", "test"])
        self.assertEqual(gui.build_command(fl, "identify", {}, "DA")[1], "--run-script")


class SetupTests(unittest.TestCase):
    def test_nothing_to_install_when_frozen(self):
        with self.assertRaises(ValueError):
            gui.build_command(types.SimpleNamespace(FROZEN=True, RECOVERY=Path("/r")), "setup", {}, "DA")

    def test_setup_runs_the_install_script_with_a_new_enough_python(self):
        with unittest.mock.patch.object(gui, "find_python", return_value="/p/python3.14"):
            self.assertEqual(gui.build_command(FakeFl, "setup", {}, "DA"), ["/p/python3.14", str(Path('/r/setup_mtkclient.py'))])
        with unittest.mock.patch.object(gui, "find_python", return_value=None), self.assertRaises(ValueError):
            gui.build_command(FakeFl, "setup", {}, "DA")

    def test_usbdk_only_matters_on_windows(self):
        with unittest.mock.patch.object(gui.sys, "platform", "darwin"):
            self.assertTrue(gui.have_usbdk())

    def test_libusb_needs_homebrew(self):
        with unittest.mock.patch.object(gui, "find_brew", return_value=None), self.assertRaises(ValueError):
            gui.build_command(FakeFl, "libusb", {}, "DA")
        with unittest.mock.patch.object(gui, "find_brew", return_value="/b/brew"):
            self.assertEqual(gui.build_command(FakeFl, "libusb", {}, "DA"), ["/b/brew", "install", "libusb"])

    def test_chooser_only_for_files_and_folders(self):
        with unittest.mock.patch.object(gui.sys, "platform", "darwin"), unittest.mock.patch.object(gui.subprocess, "run") as run:
            with self.assertRaises(RuntimeError):
                gui.pick_path("../../x", "p")
            run.return_value = types.SimpleNamespace(returncode=0, stdout="/a/b\n")
            self.assertEqual(gui.pick_path("file", 'say "hi"'), "/a/b")
            self.assertNotIn('"hi"', run.call_args[0][0][-1])


class BackupStateTests(unittest.TestCase):
    def test_backup_state_selects_an_unfinished_folder_but_never_a_sealed_one(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            app = gui.App(types.SimpleNamespace(FROZEN=True, default_backup_dir=lambda: out / 'new'))
            (out / 'SHA256SUMS.partial').touch()
            with unittest.mock.patch.object(app, 'config', return_value={'backup': str(out)}), \
                 unittest.mock.patch.object(app, 'loader_path', return_value='loader'), \
                 unittest.mock.patch.object(app, 'build_inputs', return_value={}):
                self.assertEqual(app.state()['backup_out'], str(out))
                self.assertTrue(app.state()['backup_resume'])
                (out / 'ARCHIVE.sha256').touch()
                self.assertEqual(app.state()['backup_out'], str(out / 'new'))
                self.assertFalse(app.state()['backup_resume'])


class RunningTests(unittest.TestCase):
    def test_file_only_startup_keeps_login_token_out_of_stdout(self):
        mock = unittest.mock
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(gui.os.environ, {"X28_STARTUP_FILE_ONLY": "1"}), \
             mock.patch.object(gui, 'RUN_FILE', Path(folder) / 'running.json'), mock.patch.object(gui.signal, 'signal'), \
             mock.patch.object(gui, 'running_server') as running, mock.patch.object(gui, 'ThreadingHTTPServer') as server, \
             redirect_stdout(io.StringIO()) as output:
            running.return_value = None
            server.return_value.server_address = ('127.0.0.1', 12345)
            startup = []
            server.return_value.serve_forever.side_effect = lambda: startup.append(json.loads(gui.RUN_FILE.read_text()))
            gui.serve(FakeFl, open_browser=False)
            running.return_value = startup[0]
            gui.serve(FakeFl, open_browser=False)
            self.assertTrue(startup[0]['token'])
            self.assertNotIn(startup[0]['token'], output.getvalue())

    def test_a_second_launch_finds_the_server_only_while_it_is_alive(self):
        run = Path(tempfile.mkdtemp()) / "running.json"
        with unittest.mock.patch.object(gui, "RUN_FILE", run):
            self.assertIsNone(gui.running_server())  # no file
            run.write_text(json.dumps({"pid": 99999999, "port": 1, "token": "t"}))
            self.assertIsNone(gui.running_server())  # stale pid
            app = gui.App(FakeFl)
            app.token = 't'
            server = ThreadingHTTPServer(("127.0.0.1", 0), gui.make_handler(app))
            app.port = server.server_address[1]
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            run.write_text(json.dumps({"pid": __import__("os").getpid(), "port": server.server_address[1], "token": "t"}))
            with unittest.mock.patch.object(gui.os, 'kill', side_effect=AssertionError('must not signal another process')):
                self.assertEqual(gui.running_server()["token"], "t")
            run.write_text(json.dumps({"pid": 1, "port": app.port, "token": "wrong"}))
            self.assertIsNone(gui.running_server())


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.app = gui.App(FakeFl)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), gui.make_handler(self.app))
        self.app.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)

    def call(self, method, path, headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.app.port)
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse()
        return r.status, r.read(), r

    def test_page_needs_the_token_then_the_cookie(self):
        self.assertEqual(self.call("GET", "/")[0], 403)
        self.assertEqual(self.call("GET", "/?t=wrong")[0], 403)
        status, _, r = self.call("GET", f"/?t={self.app.token}")
        self.assertEqual(status, 302)
        cookie = r.getheader("Set-Cookie").split(";")[0]
        self.assertEqual(self.call("GET", "/", {"Cookie": cookie})[0], 200)

    def test_frontend_assets_require_login_and_have_browser_content_types(self):
        cookie = {"Cookie": f"x28={self.app.token}"}
        _, index, _ = self.call("GET", "/", cookie)
        self.assertIn(b'<script type="module" src="/app.mjs">', index)
        self.assertIn(b'href="/styles.css"', index)
        for path, content_type in (("/app.mjs", "text/javascript"), ("/flash-view.mjs", "text/javascript"),
                                   ("/release-view.mjs", "text/javascript"), ("/html.mjs", "text/javascript"),
                                   ("/styles.css", "text/css")):
            with self.subTest(path=path):
                self.assertEqual(self.call("GET", path)[0], 403)
                status, body, response = self.call("GET", path, cookie)
                self.assertEqual(status, 200)
                self.assertTrue(body)
                self.assertEqual(response.getheader("Content-Type"), content_type + "; charset=utf-8")
        self.assertEqual(self.call("GET", "/device_info.py", cookie)[0], 404)

    def test_other_hosts_and_origins_are_refused(self):
        cookie = {"Cookie": f"x28={self.app.token}"}
        self.assertEqual(self.call("GET", "/", {**cookie, "Host": "evil.example"})[0], 403)  # DNS rebinding
        post = {**cookie, "Content-Type": "application/json"}
        self.assertEqual(self.call("POST", "/api/job", post, b'{"action":"test"}')[0], 403)  # no Origin
        self.assertEqual(self.call("POST", "/api/job", {**post, "Origin": "http://evil.example"}, b'{"action":"test"}')[0], 403)

    def test_release_network_failure_returns_json_instead_of_dropping_the_connection(self):
        origin = f"http://127.0.0.1:{self.app.port}"
        with unittest.mock.patch('images.releases', side_effect=RuntimeError('Could not download: certificate verify failed')):
            status, body, _ = self.call('POST', '/api/releases',
                                       {'Cookie': f'x28={self.app.token}', 'Origin': origin}, b'{}')
        self.assertEqual(status, 409)
        self.assertIn('certificate verify failed', json.loads(body)['error'])

    def test_unknown_action_is_rejected_with_a_reason(self):
        origin = f"http://127.0.0.1:{self.app.port}"
        status, body, _ = self.call("POST", "/api/job", {"Cookie": f"x28={self.app.token}", "Origin": origin}, b'{"action":"nope"}')
        self.assertEqual(status, 409)
        self.assertIn("unknown action", json.loads(body)["error"])




class RehearsalMatchTests(unittest.TestCase):
    def test_a_rehearsal_made_with_other_tool_sources_is_not_offered(self):
        import wizard
        with tempfile.TemporaryDirectory() as d:
            probe = Path(d)
            for name, tools in (("slot-rootfs_a-identical-new", "T2"), ("slot-rootfs_a-identical-old", "T1")):
                (probe / name).mkdir()
                (probe / name / "receipt.json").write_text(json.dumps({"status": "VERIFIED", "created": time.time(), "identity": {"tools": tools}}))
            self.assertEqual([r.name for r in wizard.verified_identicals(probe, tools="T2")], ["slot-rootfs_a-identical-new"])
            self.assertEqual(len(wizard.verified_identicals(probe)), 2)  # without a tools digest every verified one counts


class LiveSessionTests(unittest.TestCase):
    def link(self):
        link = object.__new__(gui.SessionLink)
        link.active, link.connected, link._marker, link.lines, link.tail = None, False, None, [], ""
        link.cond, link.on_line, link._prefix = threading.Condition(), None, ""
        return link

    def test_session_commands_from_a_tools_argv(self):
        self.assertEqual(gui.session_command(["/app/x28-flasher", "--run-script", "/r/usb_backup.py", "--out", "O"], {"A": "1"}, "i1"),
                         {"kind": "script", "script": "/r/usb_backup.py", "argv": ["--out", "O"], "env": {"A": "1"}, "id": "i1"})
        self.assertEqual(gui.session_command(["/venv/python", "/r/device_info.py", "--loader", "DA"], {}, "i2")["argv"], ["--loader", "DA"])
        self.assertEqual(gui.session_command(["/app/x28-flasher", "run", "flash"], {}, "i3"), {"kind": "action", "action": "flash", "env": {}, "id": "i3"})

    def test_marker_lines_are_stripped_and_end_the_active_command(self):
        link = self.link()
        job = gui.RunJob("backup", link)
        link.active = job
        text = f"hello\n{gui.MARK}X28SESSION connected\nmore\n{gui.MARK}X28DONE {job.id} 3\n"
        for ch in text:  # one character at a time: a marker may arrive in pieces
            link.feed(ch)
        self.assertTrue(link.connected)
        self.assertIn("hello", job.lines)
        self.assertIn("more", job.lines)
        self.assertFalse(any("X28" in line for line in job.lines))
        self.assertEqual(job.code, 3)
        self.assertIsNone(link.active)

    def test_a_paused_backup_marks_the_link_unusable_before_finishing(self):
        link = self.link()
        job = gui.RunJob('backup', link)
        link.active, link.connected = job, True
        link.feed(f'{gui.MARK}X28SESSION disconnected\n{gui.MARK}X28DONE {job.id} 3\n')
        self.assertTrue(link.closing)
        self.assertFalse(link.connected)
        self.assertEqual(job.code, 3)

    def test_output_in_the_same_chunk_as_its_end_marker_is_not_lost(self):
        link = self.link()
        job = gui.RunJob("read", link)
        link.active = job
        link.feed(f"MATCH\n\n{gui.MARK}X28DONE {job.id} 0\n")
        self.assertIn("MATCH", job.lines)
        self.assertEqual(job.code, 0)

    def test_a_marker_for_another_command_does_not_end_this_one(self):
        link = self.link()
        job = gui.RunJob("read", link)
        link.active = job
        link.feed(f"{gui.MARK}X28DONE someone-else 0\n")
        self.assertIsNone(job.code)

    def test_a_done_line_that_carries_a_message_ends_the_job_instead_of_killing_the_reader(self):
        # v0.5.3: a Flash job that stopped with an error text ended with "X28DONE <id> guard identity mismatch: boot_a". The reader
        # thread died on that line, so the page showed "Working… nothing to answer." forever and Stop, Disconnect and Quit were refused.
        link = self.link()
        job = gui.RunJob("flash", link)
        link.active = job
        link.feed(f"{gui.MARK}X28DONE {job.id} guard identity mismatch: boot_a\n")
        self.assertEqual(job.code, 1)
        self.assertIsNone(link.active)
        later = gui.RunJob("read", link)  # the link still ends the next command
        link.active = later
        link.feed(f"{gui.MARK}X28DONE {later.id} 0\n")
        self.assertEqual(later.code, 0)
        job = gui.RunJob("flash", link)  # no code at all: over as a failure, never a crash
        link.active = job
        link.feed(f"{gui.MARK}X28DONE {job.id}\n")
        self.assertEqual(job.code, 1)
        job = gui.RunJob("flash", link)
        link.active = job
        link.feed(f"{gui.MARK}X28DONE\n")  # not even an id: ignored, this command was not the one that ended
        self.assertIsNone(job.code)

    def test_a_line_hook_error_does_not_drop_output_or_completion_in_the_same_chunk(self):
        def bad_status(line):
            if line == 'bad status':
                raise TypeError('bad status')

        link = self.link()
        job = gui.RunJob('read', link, bad_status)
        link.active = job
        with unittest.mock.patch.object(gui.traceback, 'print_exc') as log:
            link.feed(f'bad status\nfinal output\n{gui.MARK}X28DONE {job.id} 0\n')
        log.assert_called_once_with()
        self.assertEqual(job.lines, ['bad status', 'final output'])
        self.assertEqual(job.code, 0)


FAKE_HOST = r'''
import queue, sys, types
sys.path.insert(0, sys.argv[2])
from session_host import listen, run_command, say
sys.modules['wizard'] = types.SimpleNamespace(run_action=lambda fl, action: 'guard identity mismatch: boot_a')
commands = queue.Queue()
listen(sys.argv[1], commands)
print("waiting for the modem", flush=True)
say("X28SESSION connected")
while True:
    cmd = commands.get()
    if cmd["kind"] == "quit":
        sys.exit(0)
    print("running " + cmd["action"], flush=True)
    code = run_command(None, cmd) if cmd["action"] == "flash" else 0
    say(f"X28DONE {cmd['id']} {code}")
'''


class LiveSessionProcessTests(unittest.TestCase):
    """The page's plumbing against a stand-in session host: pty, socket, markers, one connection for several commands."""

    def test_two_commands_share_one_session_and_it_closes_on_disconnect(self):
        with tempfile.TemporaryDirectory() as d:
            host = Path(d) / "host.py"
            host.write_text(FAKE_HOST)
            sock = str(Path(d) / "s.sock")
            app = types.SimpleNamespace(session=None)
            link = gui.SessionLink([sys.executable, str(host), sock, str(TOOLS / "x28-flasher")],
                                   {"X28_SESSION_KEY": "ab" * 32}, sock, app)
            self.addCleanup(link.disconnect, True)
            app.session = link
            jobs = []
            for action in ("flash", "read"):
                job = gui.RunJob(action, link)
                link.active = job
                self.assertTrue(link.submit({"kind": "action", "action": action, "id": job.id}))
                with job.cond:
                    job.cond.wait_for(lambda: job.code is not None, timeout=10)
                jobs.append(job)
            self.assertEqual([j.code for j in jobs], [1, 0])
            self.assertIn("running flash", jobs[0].lines)
            self.assertIn("running read", jobs[1].lines)
            self.assertTrue(link.connected)
            link.disconnect()
            self.assertIsNotNone(link.code)


if __name__ == "__main__":
    unittest.main()
