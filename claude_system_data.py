"""Preview Claude-specific system records without reading credential values."""

from base64 import b64decode, b64encode
from dataclasses import dataclass, field
import ctypes
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from guard_platform import WINDOWS_POWERSHELL


SERVICES = ("Claude Code-credentials", "Claude Safe Storage")
BUNDLE_ID = "com.anthropic.claudefordesktop"
SECURITY = "/usr/bin/security"


@dataclass(frozen=True)
class Credential:
    service: str
    keychain: str = ""
    account: str = field(default="", repr=False)


def keychain_item(service, *, keychain="", account=None):
    command = [SECURITY, "find-generic-password", "-s", service]
    if account is not None:
        command += ["-a", account]
    if keychain:
        command.append(keychain)
    result = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=8)
    if result.returncode:
        # security may report errSecItemNotFound directly, or as its shell exit status.
        if "could not be found" in result.stderr or result.returncode == 44:
            return None
        raise OSError("macOS 钥匙串未能完成检查")
    quoted = r'"(?:[^"\\]|\\.)*"'
    chain = re.search(rf'^keychain:\s*({quoted})\s*$', result.stdout, re.MULTILINE)
    owner = re.search(rf'^\s*"acct"<blob>=({quoted})\s*$', result.stdout, re.MULTILINE)
    if not chain or not owner:
        raise ValueError("钥匙串返回的项目无法安全识别，请在钥匙串访问中核对")
    return Credential(service, json.loads(chain[1]), json.loads(owner[1]))


def windows_credentials():
    executable = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/cmdkey.exe"
    result = subprocess.run([str(executable), "/list"], capture_output=True,
                            encoding="oem", errors="replace", timeout=8)
    if result.returncode:
        raise OSError("Windows 凭据管理器未能完成检查")
    targets = re.findall(r"^\s*[^:\r\n]+:\s*LegacyGeneric:target=([^\r\n]+)", result.stdout,
                         flags=re.IGNORECASE | re.MULTILINE)
    names = {name.casefold() for name in (*SERVICES, BUNDLE_ID)}
    return [Credential(target.strip()) for target in dict.fromkeys(targets)
            if target.strip().casefold() in names]


def credentials():
    if sys.platform == "win32":
        return windows_credentials()
    if sys.platform == "darwin":
        return [item for service in SERVICES if (item := keychain_item(service))]
    return []


def delete_credential(item):
    if sys.platform == "darwin":
        if (item.service not in SERVICES or not item.keychain
                or keychain_item(item.service, keychain=item.keychain, account=item.account) != item):
            raise OSError("钥匙串项目已变化，请重新检查")
        result = subprocess.run(
            [SECURITY, "delete-generic-password", "-s", item.service, "-a", item.account,
             item.keychain],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8,
        )
        if result.returncode:
            raise OSError("未能删除已选的钥匙串项目")
    elif sys.platform == "win32":
        if item not in windows_credentials():
            raise OSError("凭据管理器项目已变化，请重新检查")
        delete = ctypes.WinDLL("Advapi32.dll", use_last_error=True).CredDeleteW
        delete.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
        delete.restype = ctypes.c_int
        if not delete(item.service, 1, 0):  # CRED_TYPE_GENERIC
            raise OSError(f"未能删除已选的 Windows 凭据（错误 {ctypes.get_last_error()}）")
    else:
        raise OSError("此平台未提供系统凭据清理")


def windows_recent_paths():
    script = r'''
$ErrorActionPreference = 'Stop'
$recent = [Environment]::GetFolderPath('Recent')
$paths = @()
if ($recent -and (Test-Path -LiteralPath $recent -PathType Container)) {
    $shell = New-Object -ComObject Shell.Application
    $folder = $shell.NameSpace($recent)
    if (!$folder) { throw 'Recent folder unavailable' }
    $shortcut = New-Object -ComObject WScript.Shell
    $roots = @(
        (Join-Path $env:LOCALAPPDATA 'Claude'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Claude'),
        (Join-Path $env:ProgramFiles 'Claude')
    )
    foreach ($file in (Get-ChildItem -LiteralPath $recent -Filter '*.lnk' -File)) {
        $record = $folder.ParseName($file.Name)
        $id = if ($record) { $record.ExtendedProperty('System.AppUserModel.ID') }
        $target = $shortcut.CreateShortcut($file.FullName).TargetPath
        $claudePath = $target -and ([IO.Path]::GetFileName($target) -ieq 'Claude.exe') -and (
            $roots | Where-Object { $target.StartsWith($_ + '\', [StringComparison]::OrdinalIgnoreCase) }
        )
        if ($claudePath -or $id -in @('com.anthropic.claudefordesktop', 'com.squirrel.Claude.Claude')) {
            $paths += $file.FullName
        }
    }
}
$data = ConvertTo-Json -Compress -InputObject @($paths)
[Console]::WriteLine([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($data)))
'''
    encoded = b64encode(script.encode("utf-16-le")).decode("ascii")
    result = subprocess.run(
        [str(WINDOWS_POWERSHELL), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        capture_output=True, timeout=12,
    )
    if result.returncode:
        raise OSError("Windows 最近项目未能完成检查")
    return [Path(path) for path in json.loads(b64decode(result.stdout.strip(), validate=True))]


def recent_paths():
    if sys.platform == "win32":
        return windows_recent_paths()
    if sys.platform == "darwin":
        shared = Path.home() / "Library/Application Support/com.apple.sharedfilelist"
        roots = [shared / folder for folder in ("com.apple.LSSharedFileList.ApplicationRecentDocuments",
                                                "ApplicationRecentDocuments")]
        return [
            root / f"{BUNDLE_ID}{suffix}" for root in roots
            for suffix in (".sfl", ".sfl2", ".sfl3", ".sfl4")
        ]
    return []
