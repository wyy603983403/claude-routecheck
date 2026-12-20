"""Firewall preflight and graceful quit for the desktop launchers."""

from pathlib import Path
import plistlib
import subprocess
import sys


MAC_BUNDLE = Path("/Applications/Claude.app")
MAC_EXECUTABLE = MAC_BUNDLE / "Contents/MacOS/Claude"
MAC_SIGNING_ID = "com.anthropic.claudefordesktop"
LULU = Path("/Library/Objective-See/LuLu")
WINDOWS_HELPER = Path(__file__).with_name("windows_guard_firewall.ps1")
WINDOWS_POWERSHELL = Path(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe")


def mac_rule_set_ok(preferences, archive, port):
    if any(preferences.get(key) for key in (
        "disabled", "passiveMode", "allowMode", "blockMode", "useAllowList",
        "allowLocalHost", "allowDNS",
    )) or archive.get("$archiver") != "NSKeyedArchiver":
        return False
    objects = archive["$objects"]

    def resolve(value):
        return objects[value.data] if isinstance(value, plistlib.UID) else value

    allowed, blocked = set(), set()
    bundle = MAC_BUNDLE.as_posix()
    for rule in objects:
        if not isinstance(rule, dict) or "endpointPort" not in rule:
            continue
        path = resolve(rule.get("path"))
        key = resolve(rule.get("key"))
        if not (
            isinstance(path, str) and (path == bundle or path.startswith(bundle + "/"))
            or isinstance(key, str) and key.startswith(MAC_SIGNING_ID)
        ):
            continue
        if resolve(rule.get("isDisabled")) not in (None, "$null", False):
            continue
        addr = resolve(rule.get("endpointAddr"))
        remote_port = str(resolve(rule.get("endpointPort")))
        literal = not resolve(rule.get("isEndpointAddrRegex"))
        permanent = all(resolve(rule.get(k)) in (None, "$null") for k in ("expiration", "pid"))
        action = resolve(rule.get("action"))
        if action == 1:
            if (addr, remote_port, literal) != ("127.0.0.1", str(port), True):
                return False
            if permanent:
                allowed.add(path)
        if action == 0 and (addr, remote_port, literal, permanent) == ("*", "*", True, True):
            blocked.add(path)
    return bundle + "/*" in allowed and {bundle, bundle + "/*"}.issubset(blocked)


def mac_firewall_ready(port):
    try:
        status = subprocess.check_output(["/usr/bin/systemextensionsctl", "list"], text=True,
                                         stderr=subprocess.DEVNULL, timeout=5)
        if not any("com.objective-see.lulu.extension" in line and "[activated enabled]" in line
                   for line in status.splitlines()):
            return False
        if any(entry.is_dir() for entry in LULU.iterdir()):
            return False  # The active rules file cannot be established for custom profiles.
        return mac_rule_set_ok(
            plistlib.loads((LULU / "preferences.plist").read_bytes()),
            plistlib.loads((LULU / "rules.plist").read_bytes()),
            port,
        )
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, IndexError):
        return False


def windows_firewall_ready(app, port):
    try:
        command = [str(WINDOWS_POWERSHELL), "-NoProfile", "-NonInteractive", "-File",
                   str(WINDOWS_HELPER), "-App", str(app), "-RelayPort", str(port)]
        return subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=12, check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def app_already_open(app):
    if sys.platform == "darwin":
        command = ["/usr/bin/pgrep", "-f", "^/Applications/Claude[.]app/Contents/MacOS/Claude([[:space:]]|$)"]
        result = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                timeout=5, check=False)
        return result.returncode != 1
    command = [str(WINDOWS_POWERSHELL), "-NoProfile", "-NonInteractive", "-Command",
               "if (Get-Process -Name Claude -ErrorAction SilentlyContinue) { exit 10 }; exit 0"]
    return subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          timeout=8, check=False).returncode != 0


def request_quit(process):
    """Request an ordinary application quit for the child PID only."""
    if sys.platform == "darwin":
        script = (
            "ObjC.import('AppKit'); function run(argv) { "
            "const app = $.NSRunningApplication.runningApplicationWithProcessIdentifier(Number(argv[0])); "
            "if (!app.terminate) throw Error('无法请求正常退出'); }"
        )
        args = ["/usr/bin/osascript", "-l", "JavaScript", "-e", script, str(process.pid)]
    else:
        # pid is from the subprocess handle, never a shell argument from the user.
        script = (
            f"$p = Get-Process -Id {int(process.pid)} -ErrorAction Stop; "
            "if (-not $p.CloseMainWindow()) { exit 1 }"
        )
        args = [str(WINDOWS_POWERSHELL), "-NoProfile", "-NonInteractive", "-Command", script]
    try:
        subprocess.run(args, timeout=8, check=True, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        process.wait(timeout=10)
    except (OSError, subprocess.SubprocessError):
        print("代理连接已封闭。Claude 尚未退出，请保存工作后正常关闭。", file=sys.stderr)
