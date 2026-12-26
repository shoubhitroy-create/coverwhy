"""Anchor operations to real directories. Never resolve report symlinks."""

import os
import re
import stat
import unicodedata
from contextlib import ExitStack, contextmanager
from pathlib import Path, PureWindowsPath

# Ignore these even when explicitly selected below the workspace root.
PRIVATE = {
    ".git",
    ".hg",
    ".svn",
    ".ssh",
    ".aws",
    ".azure",
    ".gnupg",
    ".kube",
    ".docker",
    ".config",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".env",
    ".secrets",
}
SECRET = re.compile(
    r"secret|credential|password|passwd|access[-_]?token|admins?dk|kubeconfig|private[-_]?key|service[-_]?account|"
    r"(?:^|[._-])(?:id_rsa|id_ed25519|token|auth|oauth|api[-_]?key|authinfo|"
    r"keystore|keyring|cookies?|vault|sessions?|accesskey|keyfile)(?:[._-]|$)",
    re.I,
)
IGNORED = {
    "node_modules",
    "vendor",
    "bower_components",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".cache",
    ".tox",
    ".nox",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".gradle",
    ".idea",
    ".vscode",
    ".next",
    ".yarn",
    ".pnpm-store",
    ".nuget",
    ".m2",
    "site-packages",
}


def printable(text):
    return not any(
        unicodedata.category(c) in ("Cc", "Cs", "Cf", "Zl", "Zp") for c in text
    )


def allowed(name):
    return (
        bool(name)
        and name not in (".", "..")
        and printable(name)
        and name.lower() not in PRIVATE
        and not name.lower().startswith(".env")
        and "##[" not in name
        and not SECRET.search(name)
        and not name.endswith((" ", "."))
        and not any(c in name for c in '/\\:<>|"*?')
        and not re.fullmatch(
            r"(?:nul|aux|prn|con|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³]) *(?:\..*)?",
            name,
            re.I,
        )
    )


def relative(text):
    if os.name == "nt":
        text = text.replace("\\", "/")
    parts = text.split("/")
    if len(parts) > 64 or not all(map(allowed, parts)):
        raise ValueError("unsafe relative path")
    return parts


def validate_root(path):
    raw = str(path)
    if (
        not raw
        or not printable(raw)
        or any(c in raw for c in ("<", ">", "##[", "::"))
        or raw.startswith(("//", "\\\\"))
        or (os.name != "nt" and ("\\" in raw or PureWindowsPath(raw).drive))
    ):
        raise ValueError("use a local directory")
    p = Path(path)
    if os.name == "nt" and (p.drive and not p.is_absolute() or ":" in raw[2:]):
        raise ValueError("ambiguous drive or stream")
    return p.absolute()


def linked(st):
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400


def _windows_lock(path, directory, *, new=False):
    # Hold each ancestor without FILE_SHARE_DELETE for the whole operation.
    import ctypes
    import msvcrt
    from ctypes import wintypes

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    create = api.CreateFileW
    create.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create.restype = wintypes.HANDLE
    flags = 0x00200000 | (
        0x02000000 if directory else 0
    )  # open reparse point, backup semantics
    # CREATE_NEW with OPEN_REPARSE_POINT checks the final entry itself.
    # A CRT exclusive open can follow a dangling link on Windows.
    access = 0x40000000 if new else (0x80 if directory else 0x80000000)
    handle = create(str(path), access, 1, None, 1 if new else 3, flags, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        mode = os.O_WRONLY if new else os.O_RDONLY
        return msvcrt.open_osfhandle(handle, mode | os.O_BINARY)
    except BaseException:
        api.CloseHandle(wintypes.HANDLE(handle))
        raise


def _same(a, b):
    if linked(b) or not os.path.samestat(a, b):
        raise OSError("entry changed")


class Directory:
    def __init__(self, path, fd):
        self.path = path
        self.fd = fd

    @property
    def anchor(self):
        return self.path if os.name == "nt" else self.fd

    def stat(self, name):
        if os.name == "nt":
            return os.lstat(self.path / name)
        return os.stat(name, dir_fd=self.fd, follow_symlinks=False)

    @contextmanager
    def child(self, name, before):
        if linked(before) or not stat.S_ISDIR(before.st_mode):
            raise OSError("not a real directory")
        path = self.path / name
        if os.name == "nt":
            fd = _windows_lock(path, True)
        else:
            fd = os.open(
                name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=self.fd
            )
        try:
            _same(before, os.fstat(fd))
            _same(before, self.stat(name))
            yield Directory(path, fd)
        finally:
            os.close(fd)

    def read(self, name, before, limit):
        check_regular(before, limit)
        if os.name == "nt":
            fd = _windows_lock(self.path / name, False)
        else:
            fd = os.open(
                name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.fd
            )
        with os.fdopen(fd, "rb", buffering=0) as stream:
            opened = os.fstat(fd)
            if os.name == "nt":
                # CPython's Windows lstat and fstat timestamps can differ for
                # the same fresh file. Compare like with like under the
                # no-write/no-delete handle, checking identity across APIs.
                _same(before, opened)
                check_regular(opened, limit)
                if opened.st_size != before.st_size:
                    raise OSError("file size changed")
                _stable(before, self.stat(name))
            else:
                _stable(before, opened)
            chunks = bytearray()
            while len(chunks) <= before.st_size:
                block = stream.read(min(65536, before.st_size + 1 - len(chunks)))
                if not block:
                    break
                chunks.extend(block)
            _stable(opened, os.fstat(fd))
            _stable(before, self.stat(name))
            if len(chunks) != before.st_size:
                raise OSError("short or growing file")
            return bytes(chunks)

    def create(self, name, data):
        if not allowed(name):
            raise ValueError("unsafe output name")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if os.name == "nt":
            fd = _windows_lock(self.path / name, False, new=True)
        else:
            fd = os.open(name, flags | os.O_NOFOLLOW, 0o600, dir_fd=self.fd)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)


def check_regular(st, limit):
    if linked(st) or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise OSError("not a single regular file")
    if st.st_size > limit:
        raise ValueError("file too large")


def _stable(before, now):
    _same(before, now)
    if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
        now.st_size,
        now.st_mtime_ns,
        now.st_ctime_ns,
    ):
        raise OSError("file changed")
    check_regular(now, before.st_size)


@contextmanager
def directory(root, forbidden=None):
    p = validate_root(root)
    anchor = Path(p.anchor)
    if os.name == "nt":
        if str(anchor).startswith("\\\\"):
            raise ValueError("network paths are unavailable")
        fd = _windows_lock(anchor, True)
    else:
        fd = os.open(anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    with ExitStack() as stack:
        stack.callback(os.close, fd)

        def guard(folder):
            if forbidden is not None and os.path.samestat(
                os.fstat(folder.fd), forbidden
            ):
                raise ValueError("destination traverses the input directory")

        current = Directory(anchor, fd)
        guard(current)
        for name in p.parts[1:]:
            if (
                name.lower() in PRIVATE
                or name.lower().startswith(".env")
                or SECRET.search(name)
            ):
                raise ValueError("private folder")
            if os.name == "nt" and name != ".." and not allowed(name):
                raise ValueError("unsafe folder")
            current = stack.enter_context(current.child(name, current.stat(name)))
            guard(current)
        yield current
