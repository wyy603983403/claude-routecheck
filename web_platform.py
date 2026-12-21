"""Native paths and desktop shortcuts for the dedicated web launcher."""

from base64 import b64decode, b64encode
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

from guard_platform import WINDOWS_POWERSHELL


MAC_BROWSERS = {
    "chrome": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "firefox": "/Applications/Firefox.app/Contents/MacOS/firefox",
}
WINDOWS_BROWSERS = {
    "chrome": "Google/Chrome/Application/chrome.exe",
    "firefox": "Mozilla Firefox/firefox.exe",
}
BROWSERS = {"chrome": "Chrome", "firefox": "Firefox"}


def browser_executable(browser):
    if sys.platform == "darwin":
        return Path(MAC_BROWSERS[browser])
    relative = WINDOWS_BROWSERS[browser]
    for key in ("LOCALAPPDATA", "ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        if root := os.environ.get(key):
            path = Path(root) / relative
            if path.is_file():
                return path
    return Path(os.environ.get("ProgramFiles", "C:/Program Files")) / relative


def data_root():
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "RouteCheck"
    return Path.home() / "Library/Application Support/RouteCheck"


@contextmanager
def exclusive_profile(profile):
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (profile / ".routecheck.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise OSError("此专用浏览器配置档已在使用") from error
        yield


def windows_shortcut(name, command, reuse, *, desktop=None):
    script = r'''
$ErrorActionPreference = 'Stop'
$spec = [Console]::In.ReadToEnd() | ConvertFrom-Json
$desktop = if ($spec.desktop) { $spec.desktop } else { [Environment]::GetFolderPath('DesktopDirectory') }
if (!(Test-Path -LiteralPath $desktop -PathType Container)) { throw 'Desktop not found' }
$path = Join-Path $desktop $spec.name
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($path)
if (Test-Path -LiteralPath $path) {
    if (!$spec.reuse -or $link.TargetPath -ne $spec.target -or $link.Arguments -cne $spec.args) {
        throw 'Shortcut already exists'
    }
} else {
    $link.TargetPath = $spec.target
    $link.Arguments = $spec.args
    $link.WorkingDirectory = $spec.cwd
    $link.Save()
}
[Console]::WriteLine([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($path)))
'''
    spec = dict(name=name, target=command[0], args=subprocess.list2cmdline(command[1:]),
                cwd=str(Path(command[1]).parent), reuse=reuse,
                desktop=str(desktop) if desktop is not None else None)
    encoded = b64encode(script.encode("utf-16-le")).decode("ascii")
    result = subprocess.run(
        [str(WINDOWS_POWERSHELL), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        input=json.dumps(spec).encode("ascii"), capture_output=True, timeout=15,
    )
    if result.returncode:
        error = result.stderr.decode("utf-8", errors="replace").strip()
        raise OSError(f"无法生成 Windows 桌面快捷方式。{error or '请检查桌面是否已有同名文件'}")
    path = Path(b64decode(result.stdout.strip(), validate=True).decode("utf-8"))
    if path.suffix.lower() != ".lnk" or not path.is_file():
        raise OSError("Windows 未返回有效的快捷方式")
    return path


def write_shortcut(name, command, *, reuse=False):
    if sys.platform == "win32":
        return windows_shortcut(name + ".lnk", command, reuse)
    shortcut = Path.home() / "Desktop" / (name + ".command")
    contents = "#!/bin/sh\nexec " + shlex.join(command) + "\n"
    try:
        with shortcut.open("x", encoding="utf-8") as output:
            output.write(contents)
    except FileExistsError:
        if not reuse or shortcut.is_symlink() or shortcut.read_text(encoding="utf-8") != contents:
            raise
    shortcut.chmod(0o700)
    return shortcut
