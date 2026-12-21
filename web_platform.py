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
# WScript's shortcut writer can lose characters outside the Windows ANSI code page.
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;

[ComImport, Guid("00021401-0000-0000-C000-000000000046")]
class ShellLink { }

[ComImport, Guid("000214F9-0000-0000-C000-000000000046")]
[InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IShellLinkW {
    void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder path,
                 int length, IntPtr findData, uint flags);
    void GetIDList(out IntPtr list);
    void SetIDList(IntPtr list);
    void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder text, int length);
    void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string text);
    void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder path, int length);
    void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string path);
    void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder text, int length);
    void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string text);
    void GetHotkey(out ushort key);
    void SetHotkey(ushort key);
    void GetShowCmd(out int command);
    void SetShowCmd(int command);
    void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder path,
                         int length, out int index);
    void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string path, int index);
    void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path, uint reserved);
    void Resolve(IntPtr window, uint flags);
    void SetPath([MarshalAs(UnmanagedType.LPWStr)] string path);
}

public static class RouteCheckShortcut {
    public static void Write(string path, string target, string args, string cwd, bool reuse) {
        var link = (IShellLinkW)new ShellLink();
        try {
            var file = (IPersistFile)link;
            if (File.Exists(path)) {
                if (!reuse) throw new IOException("Shortcut already exists");
                file.Load(path, 0);
                var storedTarget = new StringBuilder(32768);
                var storedArgs = new StringBuilder(32768);
                link.GetPath(storedTarget, storedTarget.Capacity, IntPtr.Zero, 0);
                link.GetArguments(storedArgs, storedArgs.Capacity);
                if (!String.Equals(storedTarget.ToString(), target, StringComparison.OrdinalIgnoreCase)
                    || !String.Equals(storedArgs.ToString(), args, StringComparison.Ordinal)) {
                    throw new IOException("Shortcut already exists with a different target");
                }
                return;
            }
            link.SetPath(target);
            link.SetArguments(args);
            link.SetWorkingDirectory(cwd);
            file.Save(path, true);
        } finally {
            Marshal.FinalReleaseComObject(link);
        }
    }
}
'@
[RouteCheckShortcut]::Write($path, $spec.target, $spec.args, $spec.cwd, $spec.reuse)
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
