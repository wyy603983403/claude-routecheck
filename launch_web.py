"""Launch a dedicated browser profile through the RouteCheck relay."""

import argparse
import http.client
import json
from pathlib import Path
import subprocess
import sys

from claude_domains import destinations
from guard_config import add_upstream_args, configured_upstream, resolve_upstream_args
from guard_platform import request_quit
from guard_proxy import GuardRelay, supervise


from managed_web import available_nodes, managed_upstream, read_managed_profile
from web_platform import BROWSERS, browser_executable, data_root, exclusive_profile, write_shortcut


START_URL = "https://claude.ai/"


def browser_command(browser, profile, port, url):
    executable = str(browser_executable(browser))
    if browser == "chrome":
        return [
            executable,
            f"--user-data-dir={profile}",
            f"--proxy-server=http://127.0.0.1:{port}",
            "--proxy-bypass-list=<-loopback>",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            "--disable-quic", "--disable-extensions", "--disable-background-networking",
            "--no-first-run", "--no-default-browser-check", url,
        ]
    # Keep the launched Firefox process attached to the supervisor on Windows.
    flags = ["-wait-for-browser"] if sys.platform == "win32" else []
    return [executable, *flags, "-no-remote", "-profile", str(profile), url]


def firefox_preferences(port):
    return {
        "network.proxy.type": 1,
        "network.proxy.http": "127.0.0.1",
        "network.proxy.http_port": port,
        "network.proxy.ssl": "127.0.0.1",
        "network.proxy.ssl_port": port,
        "network.proxy.no_proxies_on": "",
        "network.proxy.allow_hijacking_localhost": True,
        "network.proxy.failover_direct": False,
        "network.trr.mode": 5,
        "network.dns.disablePrefetch": True,
        "network.prefetch-next": False,
        "network.http.http3.enable": False,
        "media.peerconnection.enabled": False,
        "browser.sessionstore.resume_from_crash": False,
        "browser.startup.page": 0,
    }


def open_browser(args, upstream):
    root = data_root() / "managed" if args.managed_profile else data_root()
    profile = root / args.browser
    with exclusive_profile(profile):
        relay = GuardRelay(0, upstream, destinations(args.allow_feature))
        port = relay.server_address[1]

        def launch():
            if args.browser == "firefox":
                prefs = firefox_preferences(port)
                (profile / "user.js").write_text(
                    "".join(f"user_pref({json.dumps(k)}, {json.dumps(v)});\n" for k, v in prefs.items()),
                    encoding="utf-8",
                )
            start = START_URL if args.open_claude else "about:blank"
            return subprocess.Popen(browser_command(args.browser, profile, port, start))

        return supervise(relay, lambda: True, launch, request_quit) or 0


def install_shortcut(browser, config, open_claude, *, managed=False):
    command = [sys.executable, str(Path(__file__).resolve())]
    if managed:
        command += ["--managed-profile", str(config.resolve())]
        label = f"RouteCheck Claude - {BROWSERS[browser]}"
    else:
        command += ["--browser", browser, "--profile", str(config.resolve())]
        label = f"{BROWSERS[browser]}（Claude 网页专用）"
    if open_claude:
        command.append("--open-claude")
    return write_shortcut(label, command, reuse=managed)


def check_or_launch(args, upstream):
    if args.check:
        if not upstream.healthy():
            raise OSError("专用入口未通过出口检查")
        print(f"专用入口通过检查。出口 {upstream.expected_country}。")
        return 0
    return open_browser(args, upstream)


def main():
    parser = argparse.ArgumentParser(description="通过独立浏览器配置档使用 Claude 网页版")
    parser.add_argument("--browser", choices=BROWSERS)
    parser.add_argument("--managed-profile", type=Path, help="setup_web.py 生成的配置")
    parser.add_argument("--open-claude", action="store_true", help="路由检查通过后打开 Claude 网页")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="使用诊断流量验证专用入口，不打开浏览器")
    mode.add_argument("--install-shortcut", action="store_true", help="生成桌面快捷方式，不启动浏览器")
    add_upstream_args(parser)
    args = parser.parse_args()
    try:
        if sys.platform not in {"darwin", "win32"}:
            raise OSError("浏览器启动器支持 macOS 和 Windows")
        if args.managed_profile:
            if any(getattr(args, key) is not None for key in (
                "browser", "profile", "node", "listener", "mihomo_config", "upstream_port",
                "mihomo_http", "mihomo_socket",
            )) or args.install_shortcut:
                parser.error("请单独使用 --managed-profile")
            profile = read_managed_profile(args.managed_profile)
            args.browser = profile["browser"]
            if args.browser not in BROWSERS or not browser_executable(args.browser).is_file():
                raise OSError("找不到配置中的浏览器")
            if args.allow_feature is None:
                args.allow_feature = ["browser-verification"]
            node = available_nodes(Path(profile["config"])).get(profile["node"])
            if node is None:
                raise ValueError("所选节点已移除或变更，请重新运行 setup_web.py")
            with managed_upstream(Path(profile["mihomo"]), node, profile["country"]) as upstream:
                return check_or_launch(args, upstream)

        if not args.browser:
            parser.error("请指定 --browser 或 --managed-profile")
        args = resolve_upstream_args(parser, args)
        if not browser_executable(args.browser).is_file():
            raise OSError("找不到所选浏览器")
        if args.install_shortcut:
            if not args.profile:
                parser.error("生成快捷方式时请用 --profile 指定本地配置")
            print(install_shortcut(args.browser, args.profile, args.open_claude))
            return 0
        return check_or_launch(args, configured_upstream(args))
    except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException,
            subprocess.SubprocessError) as error:
        print(f"RouteCheck 浏览器启动器停止：{error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
