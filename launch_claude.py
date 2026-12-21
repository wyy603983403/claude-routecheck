"""Opt-in guarded launcher for Claude Desktop on macOS and Windows."""

import argparse
import http.client
import os
from pathlib import Path
import subprocess
import sys

from guard_platform import MAC_EXECUTABLE, app_already_open, mac_firewall_ready, request_quit, windows_firewall_ready
from guard_config import add_upstream_args, configured_upstream, resolve_upstream_args
from guard_proxy import GuardRelay, supervise
from claude_domains import destinations


def parse_args():
    parser = argparse.ArgumentParser(description="通过固定的新加坡代理启动 Claude Desktop")
    parser.add_argument("--app", type=Path, help="Windows 独立安装版 Claude.exe 的完整路径")
    add_upstream_args(parser)
    parser.add_argument("--relay-port", type=int, default=17896)
    parser.add_argument("--check", action="store_true", help="仅验证防火墙和出口")
    args = resolve_upstream_args(parser, parser.parse_args())
    if not all(1024 <= p <= 65535 for p in (args.upstream_port, args.relay_port)):
        parser.error("请使用有效的本机高位端口")
    if args.relay_port == args.upstream_port or (
        args.mihomo_http and args.mihomo_http[1] in (args.upstream_port, args.relay_port)
    ):
        parser.error("中继、专用入口和控制接口必须使用不同端口")
    if sys.platform == "darwin" and args.app is None:
        args.app = MAC_EXECUTABLE
    elif sys.platform == "win32" and args.app and args.mihomo_http:
        args.app = args.app.resolve()
        if args.app.name.lower() != "claude.exe":
            parser.error("--app 必须指向 Claude.exe")
    else:
        parser.error("macOS 使用标准安装位置；Windows 需要提供 Claude.exe 路径和本机 HTTP 控制接口")
    return args


def main():
    args = parse_args()
    def preflight():
        if not args.app.is_file():
            return False
        if sys.platform == "darwin":
            return mac_firewall_ready(args.relay_port)
        return windows_firewall_ready(args.app, args.relay_port)

    def launch():
        if app_already_open(args.app):
            raise OSError("请先正常退出已有的 Claude Desktop")
        env = {k: v for k, v in os.environ.items()
               if k.upper() not in {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
                                    "ROUTECHECK_MIHOMO_SECRET", "ELECTRON_RUN_AS_NODE"}}
        proxy = f"http://127.0.0.1:{args.relay_port}"
        env.update(HTTP_PROXY=proxy, HTTPS_PROXY=proxy, NO_PROXY="")
        return subprocess.Popen([str(args.app), f"--proxy-server={proxy}"], env=env)

    try:
        upstream = configured_upstream(args)
        if args.check:
            if not preflight():
                raise OSError("应用路径或防火墙规则未通过检查")
            if not upstream.healthy():
                raise OSError("指定入口未通过新加坡出口检查")
            print("防火墙和新加坡专用入口通过检查。")
        else:
            supervise(GuardRelay(args.relay_port, upstream, destinations(args.allow_feature)),
                      preflight, launch, request_quit)
    except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException,
            subprocess.SubprocessError) as error:
        print(f"Claude RouteCheck 启动器停止：{error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
