"""Set up a dedicated Claude browser without changing the existing Mihomo client."""

import argparse
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from claude_local_data import candidates, review_claude_data
from launch_web import install_shortcut
from managed_web import available_nodes, managed_upstream, read_managed_profile
from web_platform import BROWSERS, browser_executable, data_root, exclusive_profile


VERGE_ID = "io.github.clash-verge-rev.clash-verge-rev"


def default_paths():
    home = Path.home()
    installed = shutil.which("mihomo")
    if sys.platform == "darwin":
        root = home / "Library/Application Support" / VERGE_ID
        app = Path("/Applications/Clash Verge.app/Contents/MacOS")
        return [root / "clash-verge.yaml"], [app / "verge-mihomo", installed]
    roots = [Path(value) for env in ("LOCALAPPDATA", "APPDATA", "ProgramW6432",
                                     "ProgramFiles", "ProgramFiles(x86)")
             if (value := os.environ.get(env))]
    configs = [root / VERGE_ID / "clash-verge.yaml" for root in roots]
    programs = [directory / "verge-mihomo.exe" for root in roots
                for directory in (root / "Clash Verge", root / "Programs/Clash Verge")]
    return configs, [*programs, installed]


def select_file(provided, candidates, prompt):
    if not provided:
        provided = next((Path(path) for path in candidates if path and Path(path).is_file()), None)
        if provided is None:
            name = input(prompt + " ").strip().strip('"')
            if not name:
                raise ValueError("请指定文件路径")
            provided = Path(name)
    path = provided.expanduser().resolve()
    if not path.is_file():
        raise ValueError("指定的文件不存在，请核对路径")
    return path


def choose(items, prompt):
    if not items:
        raise ValueError("没有找到可选项")
    if len(items) == 1:
        print(f"{prompt} {items[0]}")
        return items[0]
    for index, label in enumerate(items, 1):
        print(f"  {index}. {label}")
    while True:
        raw = input(prompt + "（输入编号） ").strip()
        if raw.isascii() and raw.isdecimal() and len(raw) < 8:
            index = int(raw)
            if 1 <= index <= len(items):
                return items[index]
        print("请输入列表里的编号。")


def save_setup(browser, config, core, node, country):
    root = data_root() / "managed"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    profile = root / f"{browser}.json"
    with exclusive_profile(root / browser):
        if profile.exists():
            read_managed_profile(profile)
        settings = dict(browser=browser, config=str(config), mihomo=str(core),
                        node=node, country=country)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root,
                                         prefix="setup-", delete=False) as staged:
            pending = Path(staged.name)
            json.dump(settings, staged, ensure_ascii=False, indent=2)
            staged.write("\n")
        try:
            shortcut = install_shortcut(browser, profile, True, managed=True)
            pending.replace(profile)
        finally:
            pending.unlink(missing_ok=True)
    return profile, shortcut


def main():
    parser = argparse.ArgumentParser(description="一键配置 Claude 网页专用浏览器")
    parser.add_argument("--config", type=Path, help="已有的 Mihomo 节点 YAML")
    parser.add_argument("--mihomo", type=Path, help="已有的 Mihomo 可执行文件")
    parser.add_argument("--browser", choices=BROWSERS, help="跳过浏览器选择")
    parser.add_argument("--node", help="使用 YAML 中的准确节点名，跳过节点选择")
    parser.add_argument("--review-claude-data", action="store_true", help="仅查看旧 Claude 数据并选择是否备份")
    args = parser.parse_args()
    try:
        if sys.platform not in {"darwin", "win32"}:
            raise OSError("一键配置支持 macOS 和 Windows")
        if args.review_claude_data:
            review_claude_data()
            return 0
        configs, cores = default_paths()
        config = select_file(args.config, configs, "请输入 Mihomo 节点 YAML 路径")
        core = select_file(args.mihomo, cores, "请输入 Mihomo 可执行文件路径")
        nodes = available_nodes(config)
        if not nodes:
            raise ValueError("文件里没有可单独使用的节点，请指定含有内联 proxies 的 YAML")
        installed = [name for name in BROWSERS if browser_executable(name).is_file()]
        if not installed:
            raise OSError("请先安装 Chrome 或 Firefox")
        browser = args.browser or choose(installed, "选择专用浏览器")
        if browser not in installed:
            raise OSError("找不到所选的浏览器")
        name = args.node or choose(list(nodes), "选择节点")
        if name not in nodes:
            raise ValueError("未找到可单独使用的指定节点")
        print("正在用公开诊断地址确认出口。", flush=True)
        with managed_upstream(core, nodes[name]) as upstream:
            country = upstream.region()
        if country is None:
            raise OSError("无法确认节点出口，请选择可用节点")
        profile, shortcut = save_setup(browser, config, core, name, country)
        print(f"配置完成。出口 {country}。\n桌面快捷方式 {shortcut}\n配置文件 {profile}")
        if sys.stdin.isatty() and candidates():
            review_claude_data()
        return 0
    except (OSError, ValueError, TypeError, EOFError, http.client.HTTPException,
            subprocess.SubprocessError) as error:
        print(f"RouteCheck 安装停止：{error}", file=sys.stderr)
    except KeyboardInterrupt:
        return 130
    return 1


if __name__ == "__main__":
    sys.exit(main())
