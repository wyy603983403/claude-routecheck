"""Shared configuration for the Desktop and CLI launchers."""

import http.client
import os
from pathlib import Path
import re

from guard_proxy import PinnedUpstream, listener_is_pinned
from mihomo import LocalController, loopback_address
from claude_domains import OPTIONAL_HOSTS


def add_upstream_args(parser):
    parser.add_argument("--node", required=True, help="Mihomo 里的单个新加坡节点名")
    parser.add_argument("--listener", required=True, help="绑定该节点的 Mihomo HTTP 入口名")
    parser.add_argument("--mihomo-config", required=True, type=Path, help="正在运行的 Mihomo 生成配置")
    parser.add_argument("--upstream-port", type=int, default=17897)
    parser.add_argument("--allow-feature", action="append", default=[], choices=sorted(OPTIONAL_HOSTS),
                        help="启用一组额外域名，可重复")
    controller = parser.add_mutually_exclusive_group(required=True)
    controller.add_argument("--mihomo-socket", type=Path)
    controller.add_argument("--mihomo-http", type=loopback_address)


def configured_upstream(args):
    if not 1024 <= args.upstream_port <= 65535 or (
        args.mihomo_http and args.mihomo_http[1] == args.upstream_port
    ):
        raise ValueError("专用入口端口无效或与控制接口重复")
    try:
        import yaml
    except ImportError as error:
        raise ValueError("启动器需要 PyYAML 来读取现有的 Mihomo 配置") from error
    secret = os.environ.get("ROUTECHECK_MIHOMO_SECRET", "")
    if secret and not re.fullmatch(r"[!-~]+", secret):
        raise ValueError("控制接口密钥必须是无空白的可打印 ASCII 字符")
    headers = {"Authorization": "Bearer " + secret} if secret else {}

    def validate_config():
        try:
            with args.mihomo_config.open(encoding="utf-8") as config:
                contents = config.read(4 * 1024 * 1024 + 1)
            if len(contents) > 4 * 1024 * 1024:
                return False
            return listener_is_pinned(yaml.safe_load(contents), args.upstream_port, args.listener, args.node)
        except (OSError, yaml.YAMLError, AttributeError, TypeError, ValueError):
            return False

    def controller():
        if args.mihomo_http:
            host, port = args.mihomo_http
            return http.client.HTTPConnection(host, port, timeout=3)
        return LocalController(args.mihomo_socket)

    return PinnedUpstream(args.upstream_port, args.listener, args.node, controller, headers, validate_config)
