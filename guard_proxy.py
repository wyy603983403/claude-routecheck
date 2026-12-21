"""A loopback-only CONNECT relay with a single, verified Mihomo upstream."""

from contextlib import contextmanager
import http.client
import ipaddress
import re
import selectors
import socket
import socketserver
import ssl
import threading
import time

from mihomo import read_controller
from claude_domains import destinations


TRACE_HOST = "www.cloudflare.com"
OUTBOUND_TYPES = {"ss", "ssr", "vmess", "vless", "trojan", "hysteria", "hysteria2",
                  "tuic", "wireguard", "socks5", "http", "ssh", "mieru", "anytls", "snell"}


class PinnedUpstream:
    def __init__(self, port, listener, node, controller, headers, validate_config, expected_country="SG"):
        if node.upper() in {"DIRECT", "REJECT", "REJECT-DROP", "PASS", "GLOBAL"}:
            raise ValueError("必须指定单独的代理节点")
        self.port, self.listener, self.node = port, listener, node
        self.controller, self.headers = controller, headers
        self.validate_config = validate_config
        self.expected_country = expected_country

    def connect(self, host):
        if not self.validate_config():
            raise OSError("Mihomo 入口配置已改变")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=4)
        try:
            conn.set_tunnel(host, 443)
            conn.connect()
            port = conn.sock.getsockname()[1]
            # CONNECT can be acknowledged before Mihomo publishes the outbound connection.
            deadline = time.monotonic() + 1.5
            while True:
                _, result, error = read_controller(
                    self.controller, "/connections", "", self.headers
                )
                rows = (result or {}).get("connections", ())
                if rows is None:
                    rows = []  # An idle Mihomo reports connections: null.
                if error or not isinstance(rows, list):
                    raise OSError("无法读取 Mihomo 实时连接")
                related = [
                    row for row in rows
                    if row.get("metadata", {}).get("sourceIP") == "127.0.0.1"
                    and str(row.get("metadata", {}).get("sourcePort")) == str(port)
                ]
                if len(related) == 1 and self.matches(related[0], host, port):
                    break
                if related or time.monotonic() >= deadline:
                    raise OSError("Mihomo 未确认该连接走指定节点")
                time.sleep(0.05)
            upstream = conn.sock
            conn.sock = None
            return upstream
        finally:
            conn.close()

    def matches(self, row, host, source_port):
        metadata = row.get("metadata", {})
        return (
            metadata.get("sourceIP") == "127.0.0.1"
            and str(metadata.get("sourcePort")) == str(source_port)
            and metadata.get("host") == host
            and metadata.get("inboundName") == self.listener
            and str(metadata.get("inboundPort")) == str(self.port)
            and row.get("chains") == [self.node]
        )

    def healthy(self):
        return self.region() == self.expected_country

    def region(self):
        with self.connect(TRACE_HOST) as sock:
            with ssl.create_default_context().wrap_socket(sock, server_hostname=TRACE_HOST) as tls:
                tls.sendall(b"GET /cdn-cgi/trace HTTP/1.1\r\nHost: www.cloudflare.com\r\nConnection: close\r\n\r\n")
                with http.client.HTTPResponse(tls) as response:
                    response.begin()
                    fields = dict(line.split("=", 1) for line in response.read(8192).decode().splitlines()
                                  if "=" in line)
                    country = fields.get("loc", "")
                    if (response.status == 200 and re.fullmatch(r"[A-Z]{2}", country)
                            and ipaddress.ip_address(fields.get("ip", "")).is_global):
                        return country
                    return None


def connect_host(line, permitted=None):
    match = re.fullmatch(rb"CONNECT ([a-zA-Z0-9.-]+):443 HTTP/1\.[01]\r\n", line)
    if not match:
        return None
    host = match[1].decode("ascii").lower()
    if len(host) > 253 or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                             for part in host.split(".")):
        return None
    return host if (permitted or destinations())(host) else None


class ConnectHandler(socketserver.StreamRequestHandler):
    timeout = 4
    rbufsize = 0

    def handle(self):
        server = self.server
        with server.track(self.request) as allowed:
            if not allowed:
                return
            try:
                host = connect_host(self.rfile.readline(4097), server.permitted)
                remaining = 8192
                while host and remaining > 0:
                    header = self.rfile.readline(remaining + 1)
                    if header == b"\r\n":
                        break
                    if not header or not header.endswith(b"\r\n"):
                        return
                    remaining -= len(header)
                else:
                    self.request.sendall(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
                    return
                with server.upstream.connect(host) as upstream:
                    with server.track(upstream) as allowed:
                        if not allowed:
                            return
                        self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                        self.relay(upstream)
            except (ValueError, OSError, http.client.HTTPException):
                return

    def relay(self, upstream):
        with selectors.DefaultSelector() as streams:
            streams.register(self.request, selectors.EVENT_READ, upstream)
            streams.register(upstream, selectors.EVENT_READ, self.request)
            while not self.server.tripped.is_set():
                for key, _ in streams.select(0.5):
                    data = key.fileobj.recv(65536)
                    if not data:
                        return
                    key.data.sendall(data)


class GuardRelay(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, port, upstream, permitted=None):
        self.upstream = upstream
        self.permitted = permitted or destinations()
        self.tripped = threading.Event()
        self.lock = threading.Lock()
        self.active = set()
        super().__init__(("127.0.0.1", port), ConnectHandler)

    @contextmanager
    def track(self, sock):
        with self.lock:
            allowed = not self.tripped.is_set()
            if allowed:
                self.active.add(sock)
        try:
            yield allowed
        finally:
            with self.lock:
                self.active.discard(sock)

    def trip(self):
        with self.lock:
            self.tripped.set()
            for sock in self.active:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass


def listener_is_pinned(config, port, listener, node):
    if not isinstance(config, dict):
        return False
    inbounds = [row for row in config.get("listeners", [])
                if row.get("port") == port or row.get("name") == listener]
    if len(inbounds) != 1 or inbounds[0] != {
        "name": listener, "listen": "127.0.0.1", "port": port, "type": "http", "proxy": node,
    }:
        return False
    if any(row.get("name") == node for row in config.get("proxy-groups", [])):
        return False
    targets = [row for row in config.get("proxies", []) if row.get("name") == node]
    return (len(targets) == 1 and targets[0].get("type") in OUTBOUND_TYPES
            and bool(targets[0].get("server")) and not targets[0].get("dialer-proxy"))


def supervise(relay, preflight, launch, request_quit, interval=4):
    """Require a working route before launch, then revoke it before asking the app to quit."""
    process = None
    serving = None
    try:
        if not preflight() or not relay.upstream.healthy():
            raise OSError("防火墙或指定出口未通过启动检查")
        serving = threading.Thread(target=relay.serve_forever, daemon=True)
        serving.start()
        process = launch()
        while process.poll() is None:
            time.sleep(interval)
            if process.poll() is None and (not relay.upstream.healthy() or not preflight()):
                raise OSError("节点、控制接口或防火墙检查失败")
        return process.returncode
    finally:
        relay.trip()
        try:
            if process is not None and process.poll() is None:
                request_quit(process)
        finally:
            if serving is not None:
                relay.shutdown()
            relay.server_close()
