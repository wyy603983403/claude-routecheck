"""Review old local Claude data and move explicitly confirmed items to a backup."""

import json
import os
from pathlib import Path
import stat
import sys
import tempfile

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


def back_up(paths):
    root = data_root() / "backups"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="claude-data-", dir=root))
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


def review_claude_data():
    paths = candidates()
    if not paths:
        print("未发现可清理的 Claude 本地数据。")
        return
    print("发现以下 Claude 本地数据，可能包含设置、对话或登录状态：")
    for path in paths:
        print(f"  {path}")
    print(
        "\n警告：移动后 Claude 可能要求重新登录，本地设置将重置，"
        "未同步的本地对话和 CLI 历史可能暂时不可用。"
    )
    print("请先退出 Claude Desktop 和 Claude Code。备份可能含隐私数据，请勿分享。")
    print("此操作仅移动上述路径。应用、系统凭据和云端账户数据由原服务管理。")
    if input("输入 BACKUP 确认移动到可恢复的备份目录，直接回车跳过：").strip() == "BACKUP":
        print(f"本地数据已移到备份目录 {back_up(paths)}")
    else:
        print("已保留现有数据。")
