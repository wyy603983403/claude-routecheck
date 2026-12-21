"""Run a private Mihomo instance with the selected node and a reject-only fallback."""

from collections import Counter
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import tempfile
import time

from guard_proxy import OUTBOUND_TYPES, PinnedUpstream, listener_is_pinned
from mihomo import read_controller


LISTENER = "routecheck-web"
MAX_CONFIG = 4 * 1024 * 1024
BLOCKED_NAMES = {"DIRECT", "REJECT", "REJECT-DROP", "PASS", "GLOBAL", "COMPATIBLE"}


def available_nodes(source):
    try:
        import yaml
    except ImportError as error:
        raise ValueError("请先安装 PyYAML") from error
    with source.open(encoding="utf-8-sig") as file:
        raw = file.read(MAX_CONFIG + 1)
    if len(raw) > MAX_CONFIG:
        raise ValueError("Mihomo 配置文件过大")
    try:
        config = yaml.safe_load(raw)
    except yaml.YAMLError as error:
        raise ValueError("无法解析 Mihomo YAML") from error
    if not isinstance(config, dict) or not isinstance(config.get("proxies"), list):
        raise ValueError("配置缺少内联 proxies，请选择包含真实节点的 YAML")
    rows = [item for item in config["proxies"] if isinstance(item, dict)
            and isinstance(item.get("name"), str)]
    raw_groups = config.get("proxy-groups") or []
    if not isinstance(raw_groups, list):
        raise ValueError("Mihomo proxy-groups 必须是列表")
    groups = {item.get("name") for item in raw_groups
              if isinstance(item, dict) and isinstance(item.get("name"), str)}
    counts = Counter(item["name"] for item in rows)
    return {
        name: node for node in rows
        if (name := node["name"]).strip() and name.isprintable()
        and name.upper() not in BLOCKED_NAMES and name not in groups and counts[name] == 1
        and isinstance(node.get("type"), str) and node["type"] in OUTBOUND_TYPES
        and isinstance(node.get("server"), str) and node["server"]
        and not node.get("dialer-proxy")
    }


def read_managed_profile(path):
    with path.open(encoding="utf-8") as file:
        raw = file.read(32769)
    if len(raw) > 32768:
        raise ValueError("一键配置文件过大")
    profile = json.loads(raw)
    keys = {"browser", "config", "mihomo", "node", "country"}
    if (not isinstance(profile, dict) or set(profile) != keys or
            not all(isinstance(value, str) and value for value in profile.values()) or
            not re.fullmatch(r"[A-Z]{2}", profile["country"])):
        raise ValueError("一键配置无效，请重新运行 setup_web.py")
    return profile


def private_config(node, port, controller_port, secret):
    return {
        "mode": "rule",
        "allow-lan": False,
        "ipv6": False,
        "log-level": "silent",
        "external-controller": f"127.0.0.1:{controller_port}",
        "secret": secret,
        "tun": {"enable": False},
        "dns": {"enable": False},
        "proxies": [node],
        "listeners": [{
            "name": LISTENER, "type": "http", "listen": "127.0.0.1",
            "port": port, "proxy": node["name"],
        }],
        "rules": ["MATCH,REJECT"],
    }


@contextmanager
def managed_upstream(executable, node, country="SG"):
    # Separate port reservations ensure two distinct loopback addresses.
    with socket.socket() as controller, socket.socket() as listener:
        controller.bind(("127.0.0.1", 0))
        listener.bind(("127.0.0.1", 0))
        controller_port, port = controller.getsockname()[1], listener.getsockname()[1]

    with tempfile.TemporaryDirectory(prefix="routecheck-web-") as directory:
        config_path = Path(directory) / "core.json"
        secret = secrets.token_urlsafe(32)
        config = private_config(node, port, controller_port, secret)
        if not listener_is_pinned(config, port, LISTENER, node["name"]):
            raise ValueError("所选节点不能单独绑定")
        with os.fdopen(os.open(config_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                       "w", encoding="utf-8") as file:
            json.dump(config, file)
        process = subprocess.Popen(
            [str(executable), "-d", directory, "-f", str(config_path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

        def controller_connection():
            return http.client.HTTPConnection("127.0.0.1", controller_port, timeout=1)

        headers = {"Authorization": "Bearer " + secret}
        try:
            deadline = time.monotonic() + 6
            while process.poll() is None and time.monotonic() < deadline:
                _, data, error = read_controller(controller_connection, "/proxies", "", headers)
                if not error and node["name"] in data.get("proxies", {}):
                    break
                time.sleep(0.1)
            else:
                raise OSError("独立 Mihomo 未就绪。请确认所选内核可运行且支持这个节点")
            yield PinnedUpstream(port, LISTENER, node["name"], controller_connection, headers,
                                 lambda: process.poll() is None, expected_country=country)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
