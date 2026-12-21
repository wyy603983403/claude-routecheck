"""Shared configuration for the Desktop and CLI launchers."""

import http.client
import json
import os
from pathlib import Path
import re

from guard_proxy import PinnedUpstream, listener_is_pinned
from mihomo import LocalController, loopback_address
from claude_domains import OPTIONAL_HOSTS


def add_upstream_args(parser):
    parser.add_argument("--profile", type=Path, help="Desktop 和 CLI 共用的本地 JSON 配置")
    parser.add_argument("--node", help="Mihomo 里的单个新加坡节点名")
    parser.add_argument("--listener", help="绑定该节点的 Mihomo HTTP 入口名")
    parser.add_argument("--mihomo-config", type=Path, help="正在运行的 Mihomo 生成配置")
    parser.add_argument("--upstream-port", type=int)
    parser.add_argument("--allow-feature", action="append", choices=sorted(OPTIONAL_HOSTS),
                        help="启用一组额外域名，可重复")
    controller = parser.add_mutually_exclusive_group()
    controller.add_argument("--mihomo-socket", type=Path)
    controller.add_argument("--mihomo-http", type=loopback_address)


def read_profile(path):
    with path.open(encoding="utf-8") as file:
        text = file.read(16385)
    if len(text) > 16384:
        raise ValueError("配置文件过大")
    try:
        profile = json.loads(text)
    except ValueError as error:
        raise ValueError("配置文件不是有效的 JSON") from error
    strings = {"node", "listener", "mihomo_config", "mihomo_socket", "mihomo_http"}
    if not isinstance(profile, dict) or set(profile) - (strings | {"upstream_port", "allow_feature"}):
        raise ValueError("配置只接受启动器共用字段，密钥请用环境变量提供")
    for key in strings & profile.keys():
        if not isinstance(profile[key], str) or not profile[key].strip():
            raise ValueError(f"配置项 {key} 必须是非空字符串")
    if "upstream_port" in profile and type(profile["upstream_port"]) is not int:
        raise ValueError("配置项 upstream_port 必须是整数")
    features = profile.get("allow_feature", [])
    if not isinstance(features, list) or any(
        not isinstance(feature, str) or feature not in OPTIONAL_HOSTS for feature in features
    ):
        raise ValueError("配置项 allow_feature 必须是已知域名组的列表")
    if "mihomo_http" in profile and "mihomo_socket" in profile:
        raise ValueError("配置中只能指定一种 Mihomo 控制接口")
    if "mihomo_http" in profile:
        profile["mihomo_http"] = loopback_address(profile["mihomo_http"])
    for key in {"mihomo_config", "mihomo_socket"} & profile.keys():
        profile[key] = path.parent / Path(profile[key]).expanduser()
    return profile


def resolve_upstream_args(parser, args):
    try:
        profile = read_profile(args.profile) if args.profile else {}
    except (OSError, ValueError, RuntimeError) as error:
        if isinstance(error, OSError):
            parser.error("无法读取本地配置")
        parser.error(str(error))
    for key in ("node", "listener", "mihomo_config", "upstream_port", "allow_feature"):
        if getattr(args, key) is None:
            setattr(args, key, profile.get(key))
    if args.upstream_port is None:
        args.upstream_port = 17897
    if args.allow_feature is None:
        args.allow_feature = []
    if not (args.mihomo_http or args.mihomo_socket):
        args.mihomo_http = profile.get("mihomo_http")
        args.mihomo_socket = profile.get("mihomo_socket")
    if not all((args.node, args.listener, args.mihomo_config, args.mihomo_http or args.mihomo_socket)):
        parser.error("请通过命令行或 --profile 指定节点、专用入口、生成配置和本机控制接口")
    return args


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
