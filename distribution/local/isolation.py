"""Private execution backend. The trusted caller must verify and authorize first.

Linux, Debian-style shared libraries, bubblewrap with fd binds, libseccomp 2.
Never expose this internal function as an unchecked command or file launcher.
Only the caller's disposable, single-database staging directory is mounted.
"""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile


_BWRAP = "/usr/bin/bwrap"
_LIMIT = 1 << 20

# This constant runs in the isolated interpreter, before opening the product.
# No shell, product text or user values are interpolated into it. The syscall
# allowlist intentionally omits networking, exec, process creation and mounts.
_BOOTSTRAP = """
import ctypes as c, errno, json, os, resource, runpy, sys
os.umask(0o077)
for key, value in (
    (resource.RLIMIT_AS, 192 << 20), (resource.RLIMIT_CPU, 4),
    (resource.RLIMIT_NOFILE, 32), (resource.RLIMIT_FSIZE, 32 << 20),
    (resource.RLIMIT_CORE, 0),
):
    resource.setrlimit(key, (value, value))

lib = c.CDLL("libseccomp.so.2")
lib.seccomp_init.restype = c.c_void_p
lib.seccomp_init.argtypes = [c.c_uint32]
lib.seccomp_syscall_resolve_name.argtypes = [c.c_char_p]
lib.seccomp_rule_add.argtypes = [c.c_void_p, c.c_uint32, c.c_int, c.c_uint]
lib.seccomp_load.argtypes = [c.c_void_p]
lib.seccomp_release.argtypes = [c.c_void_p]
ctx = lib.seccomp_init(0x00050000 | errno.EPERM)
if not ctx:
    raise RuntimeError("filter initialization failed")
calls = (
    "read write close lseek openat newfstatat fstat statx getdents64 readlinkat "
    "pread64 pwrite64 fcntl ftruncate fsync fdatasync unlinkat mkdirat faccessat "
    "mmap munmap mprotect mremap brk madvise rt_sigaction rt_sigreturn rt_sigprocmask "
    "getcwd getpid gettid getuid geteuid getgid getegid futex clock_gettime "
    "clock_nanosleep getrandom exit_group exit"
)
if os.uname().machine == "x86_64":
    calls += " stat lstat access readlink mkdir unlink"
for name in calls.split():
    nr = lib.seccomp_syscall_resolve_name(name.encode("ascii"))
    if nr < 0 or lib.seccomp_rule_add(ctx, 0x7fff0000, nr, 0):
        raise RuntimeError("unsupported filter")
if lib.seccomp_load(ctx):
    raise RuntimeError("cannot enforce filter")
lib.seccomp_release(ctx)
sys.argv[1:] = json.loads(sys.stdin.buffer.readline(8193))
runpy.run_path("/product.py", run_name="__main__")
"""


def _runtime():
    arch = os.uname().machine
    loader = {"x86_64": "/lib64/ld-linux-x86-64.so.2",
              "aarch64": "/lib/ld-linux-aarch64.so.1"}.get(arch)
    if not loader:
        raise ValueError("unsupported local runtime")
    stdlib = Path(os.__file__).parent
    lib = f"/lib/{arch}-linux-gnu/"
    std = f"/runtime/lib/python{sys.version_info.major}.{sys.version_info.minor}"
    args = ["--ro-bind", loader, loader,
            "--ro-bind", str(Path(sys.executable).resolve(strict=True)), "/runtime/bin/python3",
            "--ro-bind", str(stdlib), std]
    for extra in ("site-packages", "dist-packages"):
        if (stdlib / extra).is_dir():
            args += ["--tmpfs", f"{std}/{extra}", "--remount-ro", f"{std}/{extra}"]
    # Mount individual dependencies rather than all of the host's /usr or /lib.
    for name in ("libc.so.6", "libm.so.6", "libpthread.so.0", "libdl.so.2",
                 "libutil.so.1", "libseccomp.so.2", "libsqlite3.so.0",
                 "libffi.so.8", "libz.so.1", "libexpat.so.1", "libbz2.so.1.0"):
        if Path(lib + name).is_file():
            args += ["--ro-bind", lib + name, lib + name]
    return args


def _private(entry, mode):
    return (entry.st_uid == os.geteuid() and stat.S_IMODE(entry.st_mode) == mode)


def _stage(fd, name):
    if not _private(os.fstat(fd), 0o700):
        raise ValueError("private stage required")
    for child in os.listdir(fd):
        info = os.stat(child, dir_fd=fd, follow_symlinks=False)
        if (child != name or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or not _private(info, 0o600)):
            raise ValueError("unexpected stage entry")


def run(script: bytes, args: list[str], payload: bytes, db_dir: Path, write: bool) -> str:
    """Run approved bytes once. On any failure discard the entire staging DB."""
    if (sys.platform != "linux" or not hasattr(os, "memfd_create")
            or type(write) is not bool or type(script) is not bytes
            or not 0 < len(script) <= 256 << 10 or type(payload) is not bytes
            or len(payload) > _LIMIT or args.count("--db") != 1):
        raise ValueError("unsupported sandbox request")
    i = args.index("--db") + 1
    if i >= len(args):
        raise ValueError("missing staged database")
    db = Path(args[i])
    if not db.is_absolute() or db.parent != db_dir or db.name in ("", ".."):
        raise ValueError("invalid staged database")
    argv = args.copy()
    argv[i] = "/state/" + db.name
    # No watch names or private paths in the operating system process list.
    header = json.dumps(argv, ensure_ascii=True).encode("ascii") + b"\n"
    if len(header) > 8192:
        raise ValueError("operation too large")
    try:
        if db_dir.resolve(strict=True) != db_dir:
            raise ValueError("stage must not use links")
        fd = os.open(db_dir, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
        try:
            _stage(fd, db.name)
            with os.fdopen(os.memfd_create("approved-source"), "wb") as source, \
                    tempfile.TemporaryFile() as output:
                source.write(script)
                source.seek(0)
                cmd = [_BWRAP, "--unshare-user", "--unshare-pid", "--unshare-ipc",
                       "--unshare-uts", "--disable-userns", "--new-session",
                       "--die-with-parent", "--cap-drop", "ALL", "--clearenv",
                       *_runtime(), "--ro-bind-data", str(source.fileno()), "/product.py",
                       "--bind-fd" if write else "--ro-bind-fd", str(fd), "/state",
                       "--remount-ro", "/", "--chdir", "/", "--",
                       "/runtime/bin/python3", "-I", "-B", "-S", "-X", "utf8",
                       "-c", _BOOTSTRAP]
                subprocess.run(cmd, input=header + payload, stdout=output, stderr=subprocess.DEVNULL,
                               env={}, cwd="/", pass_fds=(fd, source.fileno()),
                               timeout=10, check=True)
                _stage(fd, db.name)
                output.seek(0)
                data = output.read(_LIMIT + 1)
                if len(data) > _LIMIT:
                    raise ValueError("report too large")
                return data.decode("utf-8")
        finally:
            os.close(fd)
    except (OSError, subprocess.SubprocessError, UnicodeError, RuntimeError):
        raise ValueError("isolated operation failed") from None
