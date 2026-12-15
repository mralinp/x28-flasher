"""The live session: one process holds the download-agent connection and runs the tools inside it, so only the first action needs a power cycle.

`x28_flasher.py session --sock PATH --loader DA`: it opens the socket, waits for the modem (the same preloader handshake the tools do), holds the
connection (read_by_name.hold) and then runs the commands the page sends, one at a time, in this process: the guarded tools themselves, unchanged,
whose connect() now returns the held connection and whose close() leaves it open. Their output goes to this process's terminal (the page relays it)
and each command ends with a marker line. A stop (Ctrl-C) ends the session: a transfer cut in the middle leaves the agent in an unknown state.
"""
import json
import os
import queue
import runpy
import signal
import socket
import sys
import threading
import time
import traceback
from pathlib import Path

MARK = "X28-SESSION-MARK:"  # printable: Windows terminals discard the old control-character marker


def say(text):
    print(f"\n{MARK}{text}", flush=True)


def run_command(fl, cmd):
    """Run one command in this process; returns its exit code. KeyboardInterrupt (a stop) propagates."""
    env, cwd, argv, path = dict(os.environ), os.getcwd(), sys.argv[:], sys.path[:]
    os.environ.update({k: str(v) for k, v in (cmd.get("env") or {}).items()})
    try:
        if cmd["kind"] == "action":
            code = __import__("wizard").run_action(fl, cmd["action"])
            return int(code) if isinstance(code, int) else int(code is not None)
        script = str(Path(cmd["script"]).resolve())
        sys.argv = [script, *cmd.get("argv", [])]
        sys.path.insert(0, str(Path(script).parent))
        loaded = sys.modules.get(Path(script).stem)
        if loaded is not None and hasattr(loaded, "main"):
            # A tool this process has already imported (read_by_name: the session's own connect() lives there) runs as that module. Run as
            # __main__ it would be a second copy with its own idea of the connection, and would connect all over again.
            loaded.main()
        else:
            runpy.run_path(script, run_name="__main__")
        return 0
    except SystemExit as done:
        if done.code is None:
            return 0
        if isinstance(done.code, int):
            return int(done.code)
        print(done.code, flush=True)
        return 1
    except KeyboardInterrupt:
        raise
    except BaseException:
        traceback.print_exc()
        return 1
    finally:
        os.environ.clear()
        os.environ.update(env)
        os.chdir(cwd)
        sys.argv, sys.path[:] = argv, path


def pipe_address(path):
    import hashlib
    return r'\\.\pipe\x28-' + hashlib.sha256(str(path).encode()).hexdigest()


def send_command(path, command, key=""):
    data = (json.dumps(command) + '\n').encode()
    if os.name == 'nt':
        from multiprocessing.connection import Client
        with Client(pipe_address(path), family='AF_PIPE', authkey=bytes.fromhex(key)) as conn:
            conn.send_bytes(data)
    else:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.connect(path)
            conn.sendall(data)


def listen(path, commands):
    """Local JSON commands: authenticated named pipe on Windows, private Unix socket elsewhere."""
    if os.name == 'nt':
        from multiprocessing import AuthenticationError
        from multiprocessing.connection import Listener
        srv = Listener(pipe_address(path), family='AF_PIPE', authkey=bytes.fromhex(os.environ['X28_SESSION_KEY']))

        def accept_pipe():
            while True:
                try:
                    with srv.accept() as conn:
                        commands.put(json.loads(conn.recv_bytes(1024 * 1024)))
                except (AuthenticationError, OSError, EOFError, ValueError):
                    continue
        threading.Thread(target=accept_pipe, daemon=True).start()
        return
    Path(path).unlink(missing_ok=True)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(path))
    os.chmod(path, 0o600)
    srv.listen(4)

    def accept():
        while True:
            conn, _ = srv.accept()
            with conn, conn.makefile("r") as stream:
                for line in stream:
                    if line.strip():
                        commands.put(json.loads(line))
    threading.Thread(target=accept, daemon=True).start()


def main(fl, sock, loader):
    import read_by_name  # the recovery tools are on sys.path (x28_flasher puts them there)
    from common import probe_dir
    commands = queue.Queue()
    listen(sock, commands)
    signal.signal(signal.SIGTERM, lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    parent = os.getppid()

    def orphaned():  # the app that started this session is gone: let go of the modem
        while True:
            time.sleep(2)
            if os.getppid() != parent:
                os._exit(1)
    threading.Thread(target=orphaned, daemon=True).start()
    out = probe_dir()
    os.chdir(out)  # mtkclient drops its hwparam/state files in the working directory
    code = 0
    try:  # a stop ends the session (KeyboardInterrupt); the page sees the process exit
        read_by_name.hold(read_by_name.connect(out, Path(loader) if loader else None))
        say("X28SESSION connected")
        while read_by_name.LIVE is not None:
            cmd = commands.get()
            if cmd["kind"] == "quit":
                break
            code = run_command(fl, cmd)
            if read_by_name.LIVE is None:
                say("X28SESSION disconnected")  # A tool released a failed connection; don't reuse it for the next job.
            say(f"X28DONE {cmd['id']} {code}")
    except KeyboardInterrupt:
        print("\nstopped: the connection to the modem is closed. Power-cycle the modem to connect again.", flush=True)
        code = 130
    finally:
        read_by_name.release()
        Path(sock).unlink(missing_ok=True)
    return code
