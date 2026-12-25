"""Runs inside the sandbox process, before agent code. Usage: python -I guard.py <isolation> <script> <input_dir>

Standalone on purpose: it must not import anything from the workbench.
"""
import ctypes
import os
import platform
import resource
import struct
import sys
import traceback

BLOCKED_MSG = "Blocked by air-gap policy: network access is disabled in this sandbox"


def limits() -> None:
    cpu = int(os.environ.get("LIMIT_CPU", "90"))
    for what, value in ((resource.RLIMIT_CPU, cpu), (resource.RLIMIT_FSIZE, 200 << 20),
                        (resource.RLIMIT_NOFILE, 512), (resource.RLIMIT_CORE, 0),
                        (resource.RLIMIT_AS, int(os.environ.get("LIMIT_MEM_MB", "4096")) << 20)):
        try:
            resource.setrlimit(what, (value, value))
        except (ValueError, OSError):
            pass  # macOS refuses RLIMIT_AS; Linux accepts all of these


def seccomp(block_all_sockets: bool) -> bool:
    """Kernel-enforced and inherited by children, so ctypes or subprocess cannot get around it.
    Denies socket() (only AF_UNIX when a network namespace already isolates IP), io_uring and ptrace."""
    nums = {"x86_64": (0xC000003E, 41, 425, 101, 311), "aarch64": (0xC00000B7, 198, 425, 117, 271)}.get(platform.machine())
    if sys.platform != "linux" or not nums:
        return False
    arch, sock, uring, ptrace, vm_write = nums
    LD, JEQ, JGE, RET = 0x20, 0x15, 0x35, 0x06
    ALLOW, DENY = 0x7FFF0000, 0x00050000 | 1  # EPERM
    # BPF jumps are relative to the next instruction; j() turns "from line, to line" into an offset.
    DENY_AT, ALLOW_AT = 11, 12

    def j(here: int, there: int) -> int:
        return there - here - 1

    prog = [
        (LD, 0, 0, 4),                                     # 0  load architecture
        (JEQ, 0, j(1, DENY_AT), arch),                     # 1  unexpected -> deny
        (LD, 0, 0, 0),                                     # 2  load syscall number
        (JGE, j(3, DENY_AT), 0, 0x40000000),               # 3  x32 ABI -> deny
        (JEQ, j(4, DENY_AT), 0, uring),                    # 4
        (JEQ, j(5, DENY_AT), 0, ptrace),                   # 5
        (JEQ, j(6, DENY_AT), 0, vm_write),                 # 6
        (JEQ, 0, j(7, ALLOW_AT), sock),                    # 7  anything but socket() -> allow
        (LD, 0, 0, 16),                                    # 8  load socket family
        (JEQ, j(9, DENY_AT), 0, 1),                        # 9  AF_UNIX -> deny
        (JGE, j(10, DENY_AT if block_all_sockets else ALLOW_AT), 0, 0),  # 10 always true
        (RET, 0, 0, DENY),                                 # 11
        (RET, 0, 0, ALLOW),                                # 12
    ]
    raw = b"".join(struct.pack("HBBI", *ins) for ins in prog)
    buf = ctypes.create_string_buffer(raw, len(raw))

    class Prog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]

    fprog = Prog(len(prog), ctypes.addressof(buf))
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [ctypes.c_int] + [ctypes.c_ulong] * 4
    if libc.prctl(38, 1, 0, 0, 0) != 0:  # PR_SET_NO_NEW_PRIVS
        return False
    return libc.prctl(22, 2, ctypes.addressof(fprog), 0, 0) == 0  # PR_SET_SECCOMP, MODE_FILTER


def python_block() -> None:
    def hook(event, args):
        if event in ("socket.connect", "socket.getaddrinfo", "socket.bind", "socket.sendto"):
            raise PermissionError(BLOCKED_MSG)
    sys.addaudithook(hook)


def main() -> None:
    isolation, script, input_dir = sys.argv[1:4]
    limits()
    kernel = seccomp(block_all_sockets=isolation != "netns")
    if isolation != "netns":
        python_block()
    if isolation == "probe":
        print("seccomp" if kernel else "python")
        return
    sys.path[:0] = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"), os.getcwd()]
    sys.argv = [script]
    with open(script, encoding="utf-8") as f:
        source = f.read()
    try:
        exec(compile(source, os.path.basename(script), "exec"),
             {"__name__": "__main__", "__file__": script, "INPUT_DIR": input_dir})
    except SystemExit:
        raise
    except BaseException as e:
        tb = e.__traceback__.tb_next if e.__traceback__ else None  # hide this file's frame
        traceback.print_exception(type(e), e, tb)
        sys.exit(1)


if __name__ == "__main__":
    main()
