"""Review old local Claude data and move explicitly confirmed items to a backup."""

import json
import os
import re
from pathlib import Path
import stat
import sys
import subprocess
import tempfile

from claude_system_data import credentials, delete_credential, recent_paths
from web_platform import data_root


def candidates():
    home = Path.home()
    paths = [home / ".claude", home / ".claude.json"]
    if sys.platform == "darwin":
        library = home / "Library"
        paths += [
            library / "Application Support/Claude",
            library / "Caches/com.anthropic.claudefordesktop",
            library / "Preferences/com.anthropic.claudefordesktop.plist",
            library / "Saved Application State/com.anthropic.claudefordesktop.savedState",
        ]
    elif roaming := os.environ.get("APPDATA"):
        paths.append(Path(roaming) / "Claude")
    return [path for path in paths if is_local_item(path)]


def is_local_item(path):
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return False
    return (
        (stat.S_ISREG(metadata.st_mode) or stat.S_ISDIR(metadata.st_mode))
        and not getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        and not path.is_mount()
    )


def back_up(paths, *, prefix="claude-data-"):
    root = data_root() / "backups"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix=prefix, dir=root))
    moves = [(source, backup / f"{index}-{source.name}") for index, source in enumerate(paths, 1)]
    manifest = backup / "restore.json"
    manifest.write_text(
        json.dumps([dict(original=str(source), backup=target.name) for source, target in moves],
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    completed = []
    try:
        for source, target in moves:
            if not is_local_item(source):
                raise OSError(f"文件状态已变化：{source}")
            source.rename(target)
            completed.append((source, target))
    except OSError:
        for source, target in reversed(completed):
            if not os.path.lexists(source):
                target.rename(source)
        raise OSError(f"移动未完成，恢复清单位于 {manifest}")
    return backup


def preview(title, collect, label=str):
    try:
        items = collect()
    except (OSError, ValueError, subprocess.SubprocessError):
        print(f"{title}未能核对，请在系统界面检查。")
        return []
    if items:
        print(title)
        for number, item in enumerate(items, 1):
            print(f"  {number}. {label(item)}")
    else:
        print(f"{title}未发现可确认的项目。")
    return items


def present_recent():
    return [path for path in recent_paths() if path.is_file() and is_local_item(path)]


def review_claude_data():
    local = preview("Claude 本地数据", candidates)
    saved_credentials = preview(
        "Claude 系统凭据（仅服务名称）", credentials,
        lambda item: item.service + (f"（{Path(item.keychain).name}）" if item.keychain else ""),
    )
    recent = preview("Claude 最近文档记录", present_recent)
    if not (local or saved_credentials or recent):
        return
    print("\n警告：移动本地数据可能重置设置、隐藏未同步的本地对话，并要求重新登录。")
    print("请先退出 Claude Desktop 和 Claude Code。备份可能含隐私数据，请勿分享。")

    if local and input("本地数据输入 BACKUP 备份，回车跳过：").strip() == "BACKUP":
        print(f"本地数据已移到备份目录 {back_up(local)}")
    if recent and input("最近文档记录输入 RECENT 备份，回车跳过：").strip() == "RECENT":
        if not set(recent).issubset(present_recent()):
            raise OSError("最近文档记录已变化，请重新预览")
        print(f"最近文档记录已移到备份目录 {back_up(recent, prefix='claude-recent-')}")

    if saved_credentials:
        print("警告：凭据删除后无法从备份恢复，可能需要重新登录。")
        choice = input("输入 DELETE 加项目编号（如 DELETE 1）单独删除一项，回车跳过：").strip()
        match = re.fullmatch(r"DELETE ([1-9][0-9]{0,3})", choice)
        if match and (index := int(match[1])) <= len(saved_credentials):
            item = saved_credentials[index - 1]
            delete_credential(item)
            print(f"已删除用户确认的系统凭据 {item.service}")
        elif choice:
            print("未删除系统凭据。请重新预览后输入有效的项目编号。")
