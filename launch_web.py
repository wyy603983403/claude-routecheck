"""Launch a dedicated browser profile through the RouteCheck relay on macOS."""

import argparse
from contextlib import contextmanager
import http.client
import json
from pathlib import Path
import shlex
import subprocess
import sys

from claude_domains import destinations
from guard_config import add_upstream_args, configured_upstream, resolve_upstream_args
from guard_platform import request_quit
from guard_proxy import GuardRelay, supervise


BROWSERS = {
    "chrome": Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    "firefox": Path("/Applications/Firefox.app/Contents/MacOS/firefox"),
}
START_URL = "https://claude.ai/"


def browser_command(browser, profile, port, url):
    executable = str(BROWSERS[browser])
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
    return [executable, "-no-remote", "-profile", str(profile), url]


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


@contextmanager
def exclusive_profile(profile):
    import fcntl

    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (profile / ".routecheck.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise OSError("此专用浏览器配置档已在使用") from error
        yield


def open_browser(args, upstream):
    profile = Path.home() / "Library/Application Support/RouteCheck" / args.browser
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


def install_shortcut(browser, config, open_claude):
    name = "Chrome" if browser == "chrome" else "Firefox"
    shortcut = Path.home() / "Desktop" / f"{name}（Claude 网页专用）.command"
    command = [sys.executable, str(Path(__file__).resolve()), "--browser", browser,
               "--profile", str(config.resolve())]
    if open_claude:
        command.append("--open-claude")
    with shortcut.open("x", encoding="utf-8") as output:
        output.write("#!/bin/sh\nexec " + shlex.join(command) + "\n")
    shortcut.chmod(0o700)
    return shortcut


def main():
    parser = argparse.ArgumentParser(description="在 macOS 上通过独立浏览器配置档使用 Claude 网页版")
    parser.add_argument("--browser", required=True, choices=BROWSERS)
    parser.add_argument("--open-claude", action="store_true", help="路由检查通过后打开 Claude 网页")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="使用诊断流量验证专用入口，不打开浏览器")
    mode.add_argument("--install-shortcut", action="store_true", help="生成桌面快捷方式，不启动浏览器")
    add_upstream_args(parser)
    args = resolve_upstream_args(parser, parser.parse_args())
    try:
        if sys.platform != "darwin" or not BROWSERS[args.browser].is_file():
            raise OSError("请在 macOS 安装所选浏览器至 /Applications")
        if args.install_shortcut:
            if not args.profile:
                parser.error("生成快捷方式时请用 --profile 指定本地配置")
            print(install_shortcut(args.browser, args.profile, args.open_claude))
            return 0
        upstream = configured_upstream(args)
        if args.check:
            if not upstream.healthy():
                raise OSError("专用入口未通过新加坡出口检查")
            print("新加坡专用入口通过检查。")
            return 0
        return open_browser(args, upstream)
    except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException,
            subprocess.SubprocessError) as error:
        print(f"RouteCheck 浏览器启动器停止：{error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
