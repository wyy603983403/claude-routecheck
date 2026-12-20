#!/usr/bin/env python3
"""Collect and compare read-only network observations."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from mihomo import collect_mihomo, loopback_address
from report_output import redact_output, summarize
from windows_proxy import windows_proxy_checks


TRACE_URL = "https://www.cloudflare.com/cdn-cgi/trace"
MIHOMO_SECRET_ENV = "ROUTECHECK_MIHOMO_SECRET"
PROXY_FLAGS = {
    "HTTPEnable", "HTTPSEnable", "SOCKSEnable", "ProxyAutoConfigEnable",
    "ProxyAutoDiscoveryEnable", "FTPEnable", "GopherEnable", "RTSPEnable",
}


def run(command, timeout):
    env = {key: value for key, value in os.environ.items() if key.upper() != MIHOMO_SECRET_ENV}
    try:
        result = subprocess.run(command, capture_output=True, text=True, env=env,
                                errors="replace", timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return None, "命令超时"
    except OSError:
        return None, "无法运行命令"
    if result.returncode:
        return None, f"命令返回 {result.returncode}"
    return result.stdout, None


def system_proxy():
    source = "macOS scutil --proxy"
    raw, error = run(["/usr/sbin/scutil", "--proxy"], timeout=4)
    if error or not raw.strip().startswith("<dictionary> {"):
        return {"status": "unknown", "source": source, "detail": error or "无法识别输出"}
    flags = re.findall(r"^\s*(\w+)\s*:\s*(\d+)\s*$", raw, re.MULTILINE)
    enabled = sorted({name for name, value in flags if name in PROXY_FLAGS and int(value)})
    return {"status": "enabled" if enabled else "disabled", "source": source,
            "enabled_flags": enabled}


def terminal_exit(family, expected_country):
    source = f"Cloudflare trace / curl -{family}"
    if sys.platform == "win32":
        system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        curl = system_root / "System32" / "curl.exe"
        if not curl.is_file():
            return {"status": "unknown", "source": source, "detail": "找不到 Windows 自带的 curl.exe"}
    else:
        curl = Path("/usr/bin/curl")
    raw, error = run([str(curl), "-q", f"-{family}", "--noproxy", "*",
                      "--silent", "--show-error", "--fail", "--max-time", "6", TRACE_URL],
                     timeout=8)
    if error:
        return {"status": "unknown", "source": source, "detail": error}
    fields = dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)
    try:
        address = ipaddress.ip_address(fields.get("ip", ""))
        if address.version != family or not address.is_global:
            raise ValueError
    except ValueError:
        return {"status": "unknown", "source": source, "detail": "没有有效公网出口地址"}
    country = fields.get("loc", "")
    country = country if re.fullmatch(r"[A-Z]{2}", country) else None
    status = "observed"
    if expected_country:
        status = ("match" if country == expected_country else "different") if country else "unknown"
    return {"status": status, "source": source, "ip": str(address), "country": country}


def country_code(value):
    code = value.upper()
    if not re.fullmatch(r"[A-Z]{2}", code):
        raise argparse.ArgumentTypeError("请输入两字母地区代码，例如 SG")
    return code


def controller_address(value):
    try:
        return loopback_address(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def ip_value(value):
    try:
        return str(ipaddress.ip_address(value))
    except ValueError as error:
        raise argparse.ArgumentTypeError("请输入有效的 IPv4 或 IPv6 地址") from error


def domain_value(value):
    domain = value.rstrip(".").lower()
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if len(domain) > 253 or not re.fullmatch(rf"{label}(?:\.{label})+", domain):
        raise argparse.ArgumentTypeError("请输入域名，例如 example.com")
    return domain


def user_observation(value):
    return {"status": "observed" if value else "not_measured", "source": "用户提供的浏览器实测",
            "value": value}


def compare_browser_routes(checks):
    browser = checks["browser_exit"]["value"]
    candidates = checks["webrtc_public_candidates"]["value"]
    source = "本轮实测值对比"
    terminal = {"status": "not_measured", "source": source}
    webrtc = {"status": "not_measured", "source": source}
    if browser:
        family = ipaddress.ip_address(browser).version
        terminal_ip = checks[f"terminal_ipv{family}"].get("ip")
        if terminal_ip:
            terminal.update(status="match" if terminal_ip == browser else "different",
                            browser_ip=browser, terminal_ip=terminal_ip)
        elif checks[f"terminal_ipv{family}"]["status"] == "unknown":
            terminal["status"] = "unknown"
        same_family = [ip for ip in candidates if ipaddress.ip_address(ip).version == family]
        if candidates:
            webrtc.update(browser_ip=browser, comparable_candidates=same_family,
                          other_address_family=[ip for ip in candidates if ip not in same_family])
            if same_family:
                webrtc["status"] = "match" if all(ip == browser for ip in same_family) else "different"
            else:
                webrtc["status"] = "unknown"
                webrtc["detail"] = "网页出口和 WebRTC 候选没有相同地址族"
    return {"browser_vs_terminal": terminal, "browser_vs_webrtc": webrtc}


def collect(args):
    checks = windows_proxy_checks() if sys.platform == "win32" else {"system_proxy": system_proxy()}
    if args.mihomo_socket or args.mihomo_http:
        checks.update(collect_mihomo(args.mihomo_socket, args.mihomo_group or "PROXY",
                                    sorted(set(args.observe_domain)),
                                    http_address=args.mihomo_http,
                                    secret=os.environ.get(MIHOMO_SECRET_ENV)))
    if args.online:
        with ThreadPoolExecutor(max_workers=2) as pool:
            probes = {family: pool.submit(terminal_exit, family, args.expect) for family in (4, 6)}
            for family, result in probes.items():
                checks[f"terminal_ipv{family}"] = result.result()
    else:
        for family in (4, 6):
            checks[f"terminal_ipv{family}"] = {"status": "not_measured",
                                             "source": f"Cloudflare trace / curl -{family}"}
    checks.update(browser_exit=user_observation(args.browser_ip),
                  webrtc_public_candidates=user_observation(sorted(set(args.webrtc_ip))),
                  dns_regions=user_observation(sorted(set(args.dns_region))))
    checks.update(compare_browser_routes(checks))
    return {"schema_version": 1, "checked_at": datetime.now(timezone.utc).isoformat(),
            "expected_country": args.expect, "checks": checks}


def comparison_value(check):
    if check is None:
        return None
    # Connection errors are useful in the report; repeated timeout wording is not a route change.
    return {key: value for key, value in check.items() if key != "detail"}


def read_report(path):
    report = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(report, dict) or report.get("schema_version") != 1
            or not isinstance(report.get("checked_at"), str)
            or not isinstance(report.get("checks"), dict)
            or any(not isinstance(row, dict) for row in report["checks"].values())):
        raise ValueError(f"{path.name} 不是受支持的 Routecheck 报告")
    return report


def compare(before, after):
    old_checks, new_checks = before["checks"], after["checks"]
    changes = {}
    for name in sorted(old_checks.keys() | new_checks.keys()):
        old, new = old_checks.get(name), new_checks.get(name)
        if comparison_value(old) != comparison_value(new):
            changes[name] = {"before": old, "after": new}
    if before.get("expected_country") != after.get("expected_country"):
        changes["expected_country"] = {"before": before.get("expected_country"),
                                       "after": after.get("expected_country")}
    return {"before": before["checked_at"], "after": after["checked_at"], "changes": changes}


def main():
    parser = argparse.ArgumentParser(description="只读记录 Windows 或 macOS 网络环境，并比较两次结果")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="生成一轮 JSON 报告")
    check.add_argument("--online", action="store_true", help="请求 Cloudflare，检测终端公网出口")
    check.add_argument("--expect", type=country_code, help="期望的出口地区，例如 SG")
    check.add_argument("--browser-ip", type=ip_value, help="录入浏览器实测出口")
    check.add_argument("--webrtc-ip", type=ip_value, action="append", default=[],
                       help="录入 WebRTC 实测公网候选，可重复")
    check.add_argument("--dns-region", type=country_code, action="append", default=[],
                       help="录入 DNS 实测解析器的地区，可重复")
    check.add_argument("--save", type=Path, help="保存报告，文件必须尚不存在")
    controller = check.add_mutually_exclusive_group()
    controller.add_argument("--mihomo-socket", type=Path, help="已有的本机 Mihomo Unix socket")
    controller.add_argument("--mihomo-http", type=controller_address,
                            help=f"已有的本机 Mihomo HTTP 接口，密钥从 {MIHOMO_SECRET_ENV} 读取")
    check.add_argument("--mihomo-group", help="读取的 Mihomo 代理组（默认 PROXY）")
    check.add_argument("--observe-domain", type=domain_value, action="append", default=[],
                       help="只观察匹配该域名或子域名的已有连接，可重复")
    diff = commands.add_parser("compare", help="比较两次 JSON 报告")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    for command in (check, diff):
        command.add_argument("--summary", action="store_true", help="在终端显示简明摘要")
        command.add_argument("--redact", action="store_true", help="隐藏 IP、节点名和观察域名")
    args = parser.parse_args()
    try:
        if args.command == "compare":
            result = compare(read_report(args.before), read_report(args.after))
        else:
            if sys.platform not in {"darwin", "win32"}:
                parser.error("check 当前支持 macOS 和 Windows")
            if args.save and args.save.exists():
                parser.error("目标文件已存在")
            if not (args.mihomo_socket or args.mihomo_http) and (args.mihomo_group or args.observe_domain):
                parser.error("--mihomo-group 和 --observe-domain 需要指定 Mihomo 本机接口")
            result = collect(args)
        if args.redact:
            result = redact_output(result)
        report = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        saved = args.command == "check" and args.save
        if saved:
            fd = os.open(args.save, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(report)
        if args.summary:
            sys.stdout.buffer.write(summarize(result).encode("utf-8"))
        elif not saved:
            sys.stdout.buffer.write(report.encode("utf-8"))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Routecheck: {error}\n")


if __name__ == "__main__":
    main()
