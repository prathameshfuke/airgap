"""Air-gapped Python execution. Linux namespaces by default, Docker for servers that prefer it."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from backend import settings

GUARD = Path(__file__).with_name("guard.py")
IMAGE = "airgap-sandbox:latest"
MAX_OUTPUT = 12_000
NAMESPACES = ["--net", "--mount", "--pid", "--fork", "--kill-child"]

# Inside a private mount namespace: project read-only, only the run folder writable, secrets hidden.
# setpriv then drops every capability (and root, when sudo was needed) so agent code cannot undo the mounts.
NETNS_SETUP = r"""
set -e
work=$1; root=$2; hidden=$3; ids=$4; shift 4
mount --bind "$root" "$root"; mount -o remount,bind,ro "$root"
mount --bind "$work" "$work"; mount -o remount,bind,rw "$work"
IFS=:
for p in $hidden; do
  if [ -d "$p" ]; then mount -t tmpfs tmpfs "$p"; elif [ -e "$p" ]; then mount --bind /dev/null "$p"; fi
done
unset IFS
cd "$work"
exec setpriv $ids --no-new-privs --bounding-set=-all --inh-caps=-all "$@"
"""


@dataclass
class SandboxResult:
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    isolation: str
    timed_out: bool = False
    files: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


class SandboxRunner(Protocol):
    isolation: str

    def run(self, script: Path, workdir: Path, timeout: int = settings.SANDBOX_TIMEOUT) -> SandboxResult: ...


def _snapshot(workdir: Path) -> dict[str, tuple[int, int]]:
    return {p.name: (p.stat().st_mtime_ns, p.stat().st_size) for p in workdir.iterdir()
            if p.is_file() and not p.is_symlink() and not p.name.startswith(".")}


def _execute(cmd: list[str], workdir: Path, env: dict[str, str], timeout: int, isolation: str) -> SandboxResult:
    before, t0, timed_out = _snapshot(workdir), time.perf_counter(), False
    # Output goes to files, not pipes, so a runaway print loop cannot exhaust the server's memory.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, cwd=workdir, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                start_new_session=True)
        try:
            code = proc.wait(timeout=timeout + 10)  # `timeout` in the command should have ended it by now
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(proc.pid, signal.SIGKILL)
            code = proc.wait()
        timed_out = timed_out or time.perf_counter() - t0 >= timeout

        def tail(f) -> str:
            size = f.seek(0, 2)
            f.seek(max(0, size - MAX_OUTPUT))
            return f.read().decode(errors="replace").strip()
        stdout, stderr = tail(out), tail(err)
    if timed_out:
        stderr += f"\nTimeoutError: stopped after {timeout} s"
    after = _snapshot(workdir)
    return SandboxResult(code, stdout, stderr, round((time.perf_counter() - t0) * 1000), isolation, timed_out,
                         sorted(n for n, sig in after.items() if before.get(n) != sig))


class LinuxSandboxRunner:
    def __init__(self, isolation: str, sudo: bool = False):
        self.isolation = isolation  # netns | seccomp | python
        self.sudo = sudo  # kernel forbids unprivileged namespaces, but passwordless sudo can create them

    def _env(self, workdir: Path, timeout: int) -> dict[str, str]:
        # A fresh environment: nothing from the server process (URLs, keys) reaches agent code.
        return {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(workdir), "LANG": "C.UTF-8", "MPLBACKEND": "Agg",
                "MPLCONFIGDIR": str(Path(tempfile.gettempdir()) / "workbench-mpl"), "LIMIT_CPU": str(timeout),
                "OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "2",
                "ORG": settings.WORKSPACE["organisation"], "ORG_SHORT": settings.WORKSPACE["short_name"]}

    def run(self, script: Path, workdir: Path, timeout: int = settings.SANDBOX_TIMEOUT) -> SandboxResult:
        workdir = workdir.resolve()
        python = [sys.executable, "-I", "-B", str(GUARD), self.isolation, str(script.resolve()), str(settings.UPLOADS)]
        if self.isolation == "netns":
            home = Path.home()
            hidden = ":".join(map(str, [settings.ROOT / ".env", settings.AUDIT_DB, settings.AUDIT_KEY, settings.KB_DB,
                                        home / ".ssh", home / ".lightning", home / ".aws", home / ".kaggle"]))
            ids = f"--reuid={os.getuid()} --regid={os.getgid()} --clear-groups" if self.sudo else ""
            env = [f"{k}={v}" for k, v in self._env(workdir, timeout).items()]  # sudo resets the environment
            python = [*(["sudo", "-n"] if self.sudo else []), "timeout", "-s", "KILL", str(timeout),
                      "unshare", *([] if self.sudo else ["--user", "--map-root-user"]), *NAMESPACES,
                      "sh", "-c", NETNS_SETUP, "sandbox", str(workdir), str(settings.ROOT), hidden, ids,
                      "env", "-i", *env, *python]
        else:
            python = ["timeout", "-s", "KILL", str(timeout), *python]
        return _execute(python, workdir, self._env(workdir, timeout), timeout, self.isolation)


class DockerSandboxRunner:
    """For servers with Docker. Build once: docker build -t airgap-sandbox -f backend/sandbox/Dockerfile ."""
    isolation = "docker"

    def run(self, script: Path, workdir: Path, timeout: int = settings.SANDBOX_TIMEOUT) -> SandboxResult:
        workdir = workdir.resolve()
        name = f"sandbox-{os.getpid()}-{time.monotonic_ns()}"
        cmd = ["docker", "run", "--rm", "--name", name, "--network=none", "--read-only", "--tmpfs=/tmp",
               "--cap-drop=ALL", "--security-opt=no-new-privileges", "--memory=4g", "--cpus=2", "--pids-limit=256",
               f"--user={os.getuid()}:{os.getgid()}", "-e", "MPLCONFIGDIR=/tmp", "-e", "HOME=/tmp",
               "-e", f"LIMIT_CPU={timeout}", "-e", f"ORG={settings.WORKSPACE['organisation']}",
               "-e", f"ORG_SHORT={settings.WORKSPACE['short_name']}",
               "-v", f"{workdir}:/work", "-v", f"{settings.UPLOADS}:/inputs:ro", "-w", "/work",
               IMAGE, "python", "-I", "-B", "/sandbox/guard.py", "netns", f"/work/{script.name}", "/inputs"]
        result = _execute(cmd, workdir, dict(os.environ), timeout, self.isolation)
        if result.timed_out:  # killing the client leaves the container running
            subprocess.run(["docker", "kill", name], capture_output=True, check=False)
        return result


def _works(runner: SandboxRunner) -> bool:
    if not shutil.which("unshare") or not shutil.which("setpriv"):
        return False
    work = settings.ARTIFACTS / ".probe"
    work.mkdir(exist_ok=True)
    script = work / "probe.py"
    script.write_text("import socket; open('ok.txt','w').write('x'); print([n for _, n in socket.if_nameindex()])")
    result = runner.run(script, work, timeout=20)
    shutil.rmtree(work, ignore_errors=True)
    return result.ok and "eth" not in result.stdout and "ens" not in result.stdout


@lru_cache(maxsize=1)
def get_runner() -> SandboxRunner:
    mode = settings.SANDBOX_MODE
    if mode not in {"auto", "netns", "guard", "docker"}:
        raise ValueError(f"SANDBOX_MODE={mode!r} is not one of auto, netns, guard, docker")
    if mode == "docker":
        return DockerSandboxRunner()
    if mode in {"auto", "netns"}:
        for runner in (LinuxSandboxRunner("netns"), LinuxSandboxRunner("netns", sudo=True)):
            if _works(runner):
                return runner
        if mode == "netns":
            raise RuntimeError("SANDBOX_MODE=netns but namespaces are unavailable, with or without sudo")
    probe = subprocess.run([sys.executable, "-I", str(GUARD), "probe", "-", "-"], capture_output=True, text=True, check=False)
    return LinuxSandboxRunner("seccomp" if probe.stdout.strip() == "seccomp" else "python")
