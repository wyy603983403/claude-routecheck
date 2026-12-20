"""Opt-in guarded launcher for Claude Desktop on macOS and Windows."""

import argparse
import http.client
import os
from pathlib import Path
import re
import subprocess
import sys

from guard_platform import MAC_EXECUTABLE, app_already_open, mac_firewall_ready, request_quit, windows_firewall_ready
from guard_proxy import GuardRelay, PinnedUpstream, listener_is_pinned, supervise
from mihomo import LocalController, loopback_address


def parse_args():
    parser = argparse.ArgumentParser(description="通过固定的新加坡代理启动 Claude Desktop")
    parser.add_argument("--app", type=Path, help="Windows 独立安装版 Claude.exe 的完整路径")
    parser.add_argument("--node", required=True, help="Mihomo 里的单个新加坡节点名")
    parser.add_argument("--listener", required=True, help="绑定该节点的 Mihomo HTTP 入口名")
    parser.add_argument("--mihomo-config", required=True, type=Path, help="正在运行的 Mihomo 生成配置")
    parser.add_argument("--upstream-port", type=int, default=17897)
    parser.add_argument("--relay-port", type=int, default=17896)
    controller = parser.add_mutually_exclusive_group(required=True)
    controller.add_argument("--mihomo-socket", type=Path)
    controller.add_argument("--mihomo-http", type=loopback_address)
    parser.add_argument("--check", action="store_true", help="仅验证防火墙和出口")
    args = parser.parse_args()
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
    try:
        import yaml
    except ImportError:
        print("启动器需要 PyYAML 来读取现有的 Mihomo 配置。", file=sys.stderr)
        return 1

    def validate_config():
        try:
            with args.mihomo_config.open(encoding="utf-8") as config:
                contents = config.read(4 * 1024 * 1024 + 1)
            if len(contents) > 4 * 1024 * 1024:
                return False
            return listener_is_pinned(yaml.safe_load(contents), args.upstream_port, args.listener, args.node)
        except (OSError, yaml.YAMLError, AttributeError, TypeError, ValueError):
            return False

    secret = os.environ.get("ROUTECHECK_MIHOMO_SECRET", "")
    if secret and not re.fullmatch(r"[!-~]+", secret):
        print("控制接口密钥必须是无空白的可打印 ASCII 字符。", file=sys.stderr)
        return 1
    headers = {"Authorization": "Bearer " + secret} if secret else {}

    def controller():
        if args.mihomo_http:
            host, port = args.mihomo_http
            return http.client.HTTPConnection(host, port, timeout=3)
        return LocalController(args.mihomo_socket)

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
        upstream = PinnedUpstream(args.upstream_port, args.listener, args.node, controller, headers, validate_config)
        if args.check:
            if not preflight():
                raise OSError("应用路径或防火墙规则未通过检查")
            if not upstream.healthy():
                raise OSError("指定入口未通过新加坡出口检查")
            print("防火墙和新加坡专用入口通过检查。")
        else:
            supervise(GuardRelay(args.relay_port, upstream), preflight, launch, request_quit)
    except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException,
            subprocess.SubprocessError) as error:
        print(f"Claude RouteCheck 启动器停止：{error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
