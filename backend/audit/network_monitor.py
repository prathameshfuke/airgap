"""Sovereignty evidence: an egress guard on this process, a live socket monitor, and a real egress test."""
from __future__ import annotations

import ipaddress
import json
import shutil
import socket
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import psutil

from backend import settings
from backend.audit import logger
from backend.router.registry import registry
from backend.sandbox.runner import get_runner

INFERENCE = urlparse(settings.BASE_URL)
INFERENCE_PORT = INFERENCE.port or (443 if INFERENCE.scheme == "https" else 80)
_external_seen: dict[str, dict] = {}
_blocked: list[dict] = []
_last_test: dict | None = None
_ips: set[str] = set()
_in_guard = threading.local()


def is_internal(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_unspecified


def _inference_ips(refresh: bool = False) -> set[str]:
    if refresh or not _ips:
        try:
            _ips.update(str(i[4][0]) for i in socket.getaddrinfo(INFERENCE.hostname, INFERENCE_PORT, type=socket.SOCK_STREAM))
        except OSError:
            pass
    return _ips


def inference_is_local() -> bool:
    host = INFERENCE.hostname or ""
    ips = {host} if is_internal(host) else _inference_ips()
    return bool(ips) and all(is_internal(ip) for ip in ips)


# -- guard on the workbench process itself ---------------------------------------------------

def _hook(event: str, args: tuple) -> None:
    if event not in ("socket.connect", "socket.getaddrinfo") or getattr(_in_guard, "on", False):
        return
    _in_guard.on = True
    try:
        if event == "socket.getaddrinfo":
            host = args[0].decode() if isinstance(args[0], bytes) else args[0]
            allowed = not host or is_internal(host) or host == INFERENCE.hostname
        else:
            address = args[1]
            if not isinstance(address, tuple):  # Unix socket
                return
            host = str(address[0])
            allowed = is_internal(host) or host == INFERENCE.hostname or host in _inference_ips() or host in _inference_ips(True)
        if not allowed:
            _blocked.append({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "host": str(host)})
            del _blocked[:-50]
            raise PermissionError(f"Blocked by workbench egress guard: {host}")
    finally:
        _in_guard.on = False


def install_guard() -> None:
    """Only the configured inference host and internal addresses are reachable from this process.
    Audit hooks cannot be removed once added."""
    sys.addaudithook(_hook)


# -- socket monitor --------------------------------------------------------------------------

def sockets() -> list[dict]:
    me = psutil.Process()
    out = []
    for proc in [me, *me.children(recursive=True)]:
        try:
            conns = getattr(proc, "net_connections", None) or proc.connections
            for c in conns(kind="inet"):
                if c.status == psutil.CONN_LISTEN or not c.raddr:
                    if c.status == psutil.CONN_LISTEN:
                        out.append({"pid": proc.pid, "local": f"{c.laddr.ip}:{c.laddr.port}", "remote": None, "role": "listening"})
                    continue
                if c.laddr.port == settings.PORT:
                    role = "browser"
                elif is_internal(c.raddr.ip):
                    role = "internal"
                elif c.raddr.ip in _inference_ips():
                    role = "remote inference"
                else:
                    role = "EXTERNAL"
                out.append({"pid": proc.pid, "local": f"{c.laddr.ip}:{c.laddr.port}",
                            "remote": f"{c.raddr.ip}:{c.raddr.port}", "role": role})
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return out


def _sample_forever() -> None:
    while True:
        for s in sockets():
            if s["role"] in ("EXTERNAL", "remote inference") and s["remote"] not in _external_seen:
                _external_seen[s["remote"]] = {**s, "first_seen": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                logger.record("external_socket", s)
        time.sleep(1)


def start_monitor() -> None:
    threading.Thread(target=_sample_forever, daemon=True, name="socket-monitor").start()


# -- egress test -----------------------------------------------------------------------------

PROBE = '''
import json, socket, time, urllib.request
def attempt(name, fn):
    t = time.time()
    try:
        fn(); outcome = {"blocked": False, "error": "CONNECTED"}
    except Exception as e:
        e = getattr(e, "reason", None) if isinstance(getattr(e, "reason", None), Exception) else e
        outcome = {"blocked": True, "error": f"{type(e).__name__}: {e}"}
    return {"target": name, "ms": round((time.time() - t) * 1000), **outcome}
def tcp(host, port):
    socket.create_connection((host, port), timeout=5).close()
def udp():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(5); s.sendto(b"x", ("8.8.8.8", 53))
def interfaces():
    try: return [n.split(":")[0].strip() for n in open("/proc/net/dev").readlines()[2:]]
    except OSError: return []
print(json.dumps({"interfaces": interfaces(), "attempts": [
    attempt("TCP 1.1.1.1:443", lambda: tcp("1.1.1.1", 443)),
    attempt("HTTPS https://example.com", lambda: urllib.request.urlopen("https://example.com", timeout=5)),
    attempt("UDP 8.8.8.8:53 (DNS)", udp)]}))
'''


def test_egress() -> dict:
    """Try to get out, for real, from inside the sandbox and from the workbench process."""
    global _last_test
    runner = get_runner()
    work = Path(tempfile.mkdtemp(prefix=".egress-", dir=settings.ARTIFACTS))
    try:
        script = work / "egress_probe.py"
        script.write_text(PROBE)
        result = runner.run(script, work, timeout=40)
        try:
            probe = json.loads(result.stdout.splitlines()[-1])
        except (ValueError, IndexError):
            probe = {"interfaces": [], "attempts": [], "error": result.stderr[-500:] or "probe produced no output"}
    finally:
        shutil.rmtree(work, ignore_errors=True)
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=5).close()
        server = {"target": "TCP 1.1.1.1:443", "blocked": False, "error": "CONNECTED"}
    except OSError as e:
        server = {"target": "TCP 1.1.1.1:443", "blocked": True, "error": f"{type(e).__name__}: {e}"}
    attempts = probe["attempts"]
    _last_test = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "isolation": runner.isolation,
                  "passed": bool(attempts) and all(a["blocked"] for a in attempts) and server["blocked"],
                  "sandbox": probe, "server": server}
    _last_test["audit_hash"] = logger.record("egress_test", _last_test)
    return _last_test


def status() -> dict:
    live = sockets()
    local = inference_is_local()
    unexpected = [s for s in _external_seen.values() if s["role"] == "EXTERNAL"]
    if unexpected or (_last_test and not _last_test["passed"]):
        state = "breach"
    elif not local:
        state = "remote_inference"  # honest: with a tunnel to a cloud GPU, prompts do leave this machine
    else:
        state = "verified" if _last_test else "untested"
    return {"state": state, "inference_host": INFERENCE.hostname, "inference_local": local,
            "external_bytes": 0 if local else registry.bytes_sent,
            "external_seen": list(_external_seen.values()), "blocked_by_guard": _blocked[-10:],
            "sockets": live, "last_test": _last_test}
