"""Running other programs so that a hanging one can always be ended, with its children."""
from __future__ import annotations

import os
import subprocess
import tempfile

import psutil

# Keep Ctrl+C in the tuner's console from reaching the program (a .cmd asks "Terminate batch job?").
DETACH = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}


def kill_tree(proc: subprocess.Popen, timeout_s: float = 10) -> None:
    """End a process this tool started, with its children.

    Ending only a .cmd launcher leaves the program it runs alive (and its pipes open).
    """
    try:
        root = psutil.Process(proc.pid)
        procs = [*root.children(recursive=True), root]
    except psutil.NoSuchProcess:
        return
    for p in procs:
        try:
            p.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(procs, timeout=timeout_s)


def run_captured(argv: list[str], *, timeout_s: float, stdin: bytes | None = None,
                 cwd=None, env: dict | None = None) -> tuple[int, str, str]:
    """Exit code, stdout and stderr. Past timeout_s the program is ended and TimeoutExpired raised.

    Files instead of pipes: a helper the program leaves behind may hold its output open,
    and waiting for the end of a pipe would then never finish.
    """
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err, tempfile.TemporaryFile() as given:
        given.write(stdin or b"")
        given.seek(0)
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=out, stderr=err,
                                stdin=subprocess.DEVNULL if stdin is None else given, **DETACH)
        try:
            code = proc.wait(timeout_s)
        finally:
            if proc.poll() is None:  # timed out, or Ctrl+C
                kill_tree(proc)
        printed = []
        for f in (out, err):
            f.seek(0)
            printed.append(f.read().decode("utf-8", "replace").strip())
        return code, printed[0], printed[1]
