"""Optional reads from an existing local Mihomo controller."""

from contextlib import closing
import http.client
import json
import re
import socket


MAX_RESPONSE_BYTES = 4 * 1024 * 1024


class LocalController(http.client.HTTPConnection):
    def __init__(self, socket_path):
        super().__init__("localhost", timeout=3)
        self.socket_path = str(socket_path)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.socket_path)


def loopback_address(value):
    match = re.fullmatch(r"http://(127\.0\.0\.1|\[::1\]):([0-9]{1,5})/?", value)
    if not match or not 1 <= int(match[2]) <= 65535:
        raise ValueError("请输入本机 HTTP 地址，例如 http://127.0.0.1:9090")
    return match[1].strip("[]"), int(match[2])


def read_controller(open_connection, endpoint, transport, headers):
    source = f"Mihomo 本地{transport} GET {endpoint}"
    try:
        with closing(open_connection()) as connection:
            connection.request("GET", endpoint, headers=headers)
            with connection.getresponse() as response:
                if response.status != 200:
                    return source, None, f"控制接口返回 HTTP {response.status}"
                payload = response.read(MAX_RESPONSE_BYTES + 1)
        if len(payload) > MAX_RESPONSE_BYTES:
            return source, None, "控制接口响应过大"
        result = json.loads(payload)
        if not isinstance(result, dict):
            return source, None, "控制接口返回了非对象数据"
        return source, result, None
    except (http.client.HTTPException, OSError, ValueError):
        return source, None, "无法读取本地控制接口"


def tun_state(config):
    tun = config.get("tun")
    if not isinstance(tun, dict) or not isinstance(tun.get("enable"), bool):
        return {"status": "unknown", "detail": "接口未返回 TUN 开关"}
    result = {"status": "enabled" if tun["enable"] else "disabled"}
    if isinstance(tun.get("stack"), str):
        result["stack"] = tun["stack"]
    if isinstance(config.get("mode"), str):
        result["mode"] = config["mode"]
    return result


def group_selection(config, group):
    proxies = config.get("proxies")
    entry = proxies.get(group) if isinstance(proxies, dict) else None
    if not isinstance(entry, dict) or not isinstance(entry.get("all"), list):
        return {"status": "unknown", "group": group, "detail": "未找到指定代理组"}
    chain = [group]
    while isinstance(entry, dict) and isinstance(entry.get("all"), list):
        current = entry.get("now")
        if not isinstance(current, str) or not current or current not in entry["all"]:
            return {"status": "unknown", "group": group, "selection_chain": chain,
                    "detail": "该代理组未报告单一当前节点"}
        if current in chain:
            return {"status": "unknown", "group": group, "detail": "代理组选择链存在循环"}
        chain.append(current)
        entry = proxies.get(current)
        if not isinstance(entry, dict):
            return {"status": "unknown", "group": group, "selection_chain": chain,
                    "detail": "未找到所选节点的运行信息"}
    return {"status": "observed", "group": group, "selection_chain": chain}


def existing_routes(config, domains):
    connections = config.get("connections")
    if not isinstance(connections, list):
        return {"status": "unknown", "domains": domains, "detail": "接口未返回连接列表"}
    routes = set()
    matching_domain = False
    for entry in connections:
        metadata = entry.get("metadata") if isinstance(entry, dict) else None
        host = metadata.get("host") if isinstance(metadata, dict) else None
        if not isinstance(host, str):
            continue
        host = host.lower().rstrip(".")
        if not any(host == domain or host.endswith("." + domain) for domain in domains):
            continue
        matching_domain = True
        chains, rule = entry.get("chains"), entry.get("rule")
        if not isinstance(chains, list) or not chains or any(not isinstance(x, str) for x in chains):
            continue
        inbound = metadata.get("type")
        routes.add((inbound if isinstance(inbound, str) else "",
                    tuple(chains), rule if isinstance(rule, str) else ""))
    return {
        "status": "observed" if routes else "unknown" if matching_domain else "not_observed",
        "domains": domains,
        "routes": [{"inbound": inbound, "chain_as_reported": list(chain), "rule": rule}
                   for inbound, chain, rule in sorted(routes)],
    }


def collect_mihomo(socket_path, group, domains, *, http_address=None, secret=None):
    headers = {}
    if http_address:
        host, port = http_address
        # This client has no HTTP proxy support and does not follow redirects.
        def open_connection():
            return http.client.HTTPConnection(host, port, timeout=3)

        transport = " HTTP 接口"
        if secret:
            if not re.fullmatch(r"[!-~]+", secret):
                raise ValueError("Mihomo HTTP 密钥必须为不含空白的可打印 ASCII 字符")
            headers["Authorization"] = f"Bearer {secret}"
    else:
        def open_connection():
            return LocalController(socket_path)

        transport = "接口"

    checks = {}
    requests = [("mihomo_tun", "/configs", tun_state),
                ("mihomo_group", "/proxies", lambda data: group_selection(data, group))]
    if domains:
        requests.append(("mihomo_routes", "/connections",
                         lambda data: existing_routes(data, domains)))
    for check, endpoint, extract in requests:
        source, data, error = read_controller(open_connection, endpoint, transport, headers)
        values = {"status": "unknown", "detail": error} if error else extract(data)
        checks[check] = {"source": source, **values}
    return checks
