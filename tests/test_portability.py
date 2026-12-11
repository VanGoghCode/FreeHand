"""Code that runs on native Windows goes through runtime/oscompat.py for what POSIX alone has.

A fork that carries Windows support takes in upstream changes now and then; this names the new lines that use a
POSIX-only call directly, so they can be ported (or, when guarded already, added below) before Windows breaks.
"""
from __future__ import annotations

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "freehand"
# the platform layer itself, and the Windows-only pseudo console
EXEMPT = {"runtime/oscompat.py", "conpty.py"}
# signals Windows does not have; os.replace fails there while the file is open, oscompat.replace waits
POSIX_ONLY = re.compile(r"import fcntl|import termios|import pty\b|start_new_session|preexec_fn=|\"bash\", \"-lc\""
                        r"|signal\.SIG(KILL|HUP|WINCH|CHLD|USR1|USR2)\b|socket\.AF_UNIX"
                        r"|(?<![\w.])os\.(killpg|setsid|getpgid|getuid|replace)\(")
# (file, the line as it reads): each is behind a check for the platform, or harmless on Windows
GUARDED = {
    ("acp_mcp.py", "self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)"),    # hasattr(socket, "AF_UNIX")
    ("daemon.py", 'os.replace(log_path, auth.home() / "web.log.1")'),                    # best effort, OSError kept

    ("mcp.py", "path = Path(tempfile.gettempdir()) / f\"fh-mcp-{os.getuid() if hasattr(os, 'getuid') else 0}"
               "-{sig}.sock\""),
    ("mcp.py", "srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)"),               # persistent: POSIX only
    ("mcp.py", "start_new_session=True)"),
    ("style.py", "import termios"),                                                      # inside try
    ("terminals.py", "import fcntl"),                                                    # the POSIX branch
    ("terminals.py", "import termios"),
    ("terminals.py", "start_new_session=True, env=env)"),
    ("terminals.py", "os.killpg(self.process.pid, signal.SIGWINCH)"),
    ("terminals.py", "os.killpg(self.process.pid, signal.SIGHUP)"),
    ("terminals.py", "os.killpg(self.process.pid, signal.SIGKILL)"),
    ("terminal_child.py", "import fcntl"),                                               # started on POSIX only
    ("terminal_child.py", "import termios"),
}


def test_posix_only_calls_go_through_the_platform_layer():
    found = set()
    for path in sorted(SRC.rglob("*.py")):
        name = path.relative_to(SRC).as_posix()
        if name in EXEMPT:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0].strip()
            if POSIX_ONLY.search(code) and (name, code) not in GUARDED:
                found.add(f"src/freehand/{name}:{number}: {code}")
    assert not found, ("POSIX-only calls that would break native Windows; use runtime/oscompat.py (lock, kill_tree, "
                       "popen, shell_argv, replace, ...), or list a line in GUARDED if it is behind a platform "
                       "check:\n  " + "\n  ".join(sorted(found)))
