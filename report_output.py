"""Readable and shareable output for RouteCheck reports."""

CHECK_LABELS = {
    "system_proxy": "系统代理",
    "windows_user_proxy": "Windows 当前用户代理",
    "windows_winhttp_default": "WinHTTP 默认代理",
    "mihomo_tun": "Mihomo TUN",
    "mihomo_group": "Mihomo 节点选择",
    "mihomo_routes": "Mihomo 实时分流",
    "terminal_ipv4": "终端 IPv4 出口",
    "terminal_ipv6": "终端 IPv6 出口",
    "browser_exit": "浏览器出口",
    "webrtc_public_candidates": "WebRTC 公网候选",
    "dns_regions": "DNS 解析器地区",
    "browser_vs_terminal": "浏览器与终端出口",
    "browser_vs_webrtc": "浏览器与 WebRTC 地址",
    "expected_country": "期望出口地区",
}

STATUS_LABELS = {
    "configured": "已配置",
    "not_configured": "未配置",
    "enabled": "开启",
    "disabled": "关闭",
    "match": "一致",
    "different": "不一致",
    "observed": "已观察",
    "not_observed": "未观察到",
    "not_measured": "未检测",
    "unknown": "未知",
}

IDENTIFIER_FIELDS = {
    "ip", "browser_ip", "terminal_ip", "group", "domains",
    "selection_chain", "chain_as_reported", "comparable_candidates",
    "other_address_family",
}
HIDDEN = "[已隐藏]"
BROWSER_ADDRESS_CHECKS = {"browser_exit", "webrtc_public_candidates"}


def hide_identifiers(value):
    if isinstance(value, list):
        return [hide_identifiers(item) for item in value]
    return HIDDEN if isinstance(value, str) else value


def redact_output(output, check_name=None):
    """Keep the v1 report structure while masking identifying values."""
    if isinstance(output, list):
        return [redact_output(item, check_name) for item in output]
    if not isinstance(output, dict):
        return output
    result = {}
    for name, value in output.items():
        if name in IDENTIFIER_FIELDS or (name == "value" and check_name in BROWSER_ADDRESS_CHECKS):
            result[name] = hide_identifiers(value)
        else:
            result[name] = redact_output(value, name if name in BROWSER_ADDRESS_CHECKS else check_name)
    return result


def describe_check(row):
    if row is None:
        return "无记录"
    if not isinstance(row, dict):
        return str(row)
    parts = [STATUS_LABELS.get(row.get("status"), "未知")]
    if row.get("country"):
        parts.append(row["country"])
    if row.get("selection_chain"):
        parts.append(" → ".join(row["selection_chain"]))
    if row.get("routes"):
        parts.append(f'{len(row["routes"])} 条路由')
    if row.get("detail"):
        parts.append(row["detail"])
    return " · ".join(parts)


def summarize(output):
    if "checks" in output:
        lines = [f'RouteCheck 巡检  {output["checked_at"]}']
        if output.get("expected_country"):
            lines.append(f'期望出口地区  {output["expected_country"]}')
        for name, row in output["checks"].items():
            label = CHECK_LABELS.get(name, name)
            if name == "dns_regions" and row.get("value"):
                lines.append(f'{label}  {", ".join(row["value"])}')
            else:
                lines.append(f"{label}  {describe_check(row)}")
    else:
        lines = [f'RouteCheck 对比  {output["before"]} → {output["after"]}']
        if not output["changes"]:
            lines.append("已记录的检查项无变化")
        for name, change in output["changes"].items():
            before = describe_check(change["before"])
            after = describe_check(change["after"])
            detail = f"{before} → {after}" if before != after else f"{after} · 记录值有变化"
            lines.append(f"{CHECK_LABELS.get(name, name)}  {detail}")
    return "\n".join(lines) + "\n"
