import contextlib
from pathlib import Path
import socket
import subprocess
import sys
import threading
import unittest
from unittest.mock import Mock, patch

from guard_platform import WINDOWS_HELPER, WINDOWS_POWERSHELL, mac_rule_set_ok
from guard_proxy import GuardRelay, PinnedUpstream, listener_is_pinned, supervise


class GuardPreflightTests(unittest.TestCase):
    def test_listener_rejects_groups_direct_and_dialer_chain(self):
        listener = {"name": "dedicated", "listen": "127.0.0.1", "port": 17897,
                    "type": "http", "proxy": "sg"}
        proxy = {"name": "sg", "type": "hysteria2", "server": "example.com"}
        config = {"listeners": [listener], "proxies": [proxy]}
        self.assertTrue(listener_is_pinned(config, 17897, "dedicated", "sg"))
        self.assertFalse(listener_is_pinned({**config, "proxy-groups": [{"name": "sg"}]},
                                            17897, "dedicated", "sg"))
        self.assertFalse(listener_is_pinned({**config, "proxies": [{**proxy, "dialer-proxy": "another"}]},
                                            17897, "dedicated", "sg"))
        self.assertFalse(listener_is_pinned({**config, "proxies": [{**proxy, "type": "direct"}]},
                                            17897, "dedicated", "sg"))
        listener["proxy"] = "DIRECT"
        self.assertFalse(listener_is_pinned(config, 17897, "dedicated", "sg"))

    def test_upstream_rejects_direct_and_never_opens_remote_socket(self):
        sock = Mock()
        sock.getsockname.return_value = ("127.0.0.1", 50000)
        meta = {"sourceIP": "127.0.0.1", "sourcePort": 50000, "host": "claude.ai",
                "inboundPort": 17897, "inboundName": "dedicated"}
        upstream = PinnedUpstream(17897, "dedicated", "sg", Mock(), {}, lambda: True)
        with patch("guard_proxy.http.client.HTTPConnection") as factory:
            factory.return_value.sock = sock
            for chain in (["DIRECT"], ["sg", "fallback"], ["other"]):
                with patch("guard_proxy.read_controller", return_value=(
                    "", {"connections": [{"metadata": meta, "chains": chain}]}, None
                )):
                    with self.assertRaises(OSError):
                        upstream.connect("claude.ai")
                factory.assert_called_with("127.0.0.1", 17897, timeout=4)

    def test_connect_waits_for_mihomo_to_publish_the_pinned_route(self):
        socket_mock = Mock()
        socket_mock.getsockname.return_value = ("127.0.0.1", 50000)
        match = {"metadata": {
            "sourceIP": "127.0.0.1", "sourcePort": 50000, "host": "claude.ai",
            "inboundPort": 17897, "inboundName": "dedicated",
        }, "chains": ["sg"]}
        upstream = PinnedUpstream(17897, "dedicated", "sg", Mock(), {}, lambda: True)
        with (
            patch("guard_proxy.http.client.HTTPConnection") as factory,
            patch("guard_proxy.time.sleep"),
            patch("guard_proxy.read_controller", side_effect=[
                ("", {"connections": None}, None),
                ("", {"connections": [match]}, None),
            ]) as controller,
        ):
            factory.return_value.sock = socket_mock
            self.assertIs(upstream.connect("claude.ai"), socket_mock)
            self.assertEqual(controller.call_count, 2)

    def test_preflight_failure_does_not_launch(self):
        launch, quit_app = Mock(), Mock()
        relay = GuardRelay(0, Mock())
        with self.assertRaises(OSError):
            supervise(relay, lambda: False, launch, quit_app, interval=0)
        self.assertTrue(relay.tripped.is_set())
        launch.assert_not_called()
        quit_app.assert_not_called()

    def test_lulu_requires_deny_and_single_local_port(self):
        bundle = "/Applications/Claude.app"
        blocked = {"endpointPort": "*", "endpointAddr": "*", "action": 0}
        allow = {"path": bundle + "/*", "endpointAddr": "127.0.0.1", "endpointPort": 17896, "action": 1}
        rules = [{**blocked, "path": bundle}, {**blocked, "path": bundle + "/*"}, allow]
        archive = {"$archiver": "NSKeyedArchiver", "$objects": rules}
        self.assertTrue(mac_rule_set_ok({}, archive, 17896))
        self.assertFalse(mac_rule_set_ok({"passiveMode": True}, archive, 17896))
        self.assertFalse(mac_rule_set_ok({"allowLocalHost": True}, archive, 17896))
        rules.append({**allow, "endpointPort": "*"})
        self.assertFalse(mac_rule_set_ok({}, archive, 17896))


class SimulatedUpstream:
    def __init__(self):
        self.alive = True
        self.connections = []

    def healthy(self):
        return self.alive

    def connect(self, host):
        if host != "claude.ai":
            raise AssertionError("Unexpected destination")
        relay, peer = socket.socketpair()
        relay.settimeout(2)
        peer.settimeout(2)
        self.connections.append(peer)
        return relay


class GuardFlowTests(unittest.TestCase):
    def test_disconnect_closes_active_tunnel_before_graceful_quit_and_rejects_new(self):
        upstream = SimulatedUpstream()
        relay = GuardRelay(0, upstream)
        process = Mock(poll=Mock(return_value=None))
        port = relay.server_address[1]
        with contextlib.ExitStack() as stack:
            def launch():
                client = stack.enter_context(socket.create_connection(("127.0.0.1", port), timeout=2))
                client.sendall(b"CONNECT claude.ai:443 HTTP/1.1\r\n\r\n")
                response = stack.enter_context(client.makefile("rb"))
                self.assertIn(b"200 Connection Established", response.readline())
                self.assertEqual(response.readline(), b"\r\n")
                peer = stack.enter_context(upstream.connections[0])
                client.sendall(b"simulated request")
                peer_reader = stack.enter_context(peer.makefile("rb"))
                self.assertEqual(peer_reader.read(len(b"simulated request")), b"simulated request")
                self.client, self.peer = client, peer
                upstream.alive = False
                return process

            def quit_app(child):
                self.assertIs(child, process)
                self.assertTrue(relay.tripped.is_set())
                for sock in (self.client, self.peer):
                    try:
                        self.assertEqual(sock.recv(1), b"")
                    except ConnectionError:
                        pass  # A terminal connection error also proves the socket was closed.
                with socket.create_connection(("127.0.0.1", port), timeout=2) as new:
                    try:
                        new.sendall(b"CONNECT claude.ai:443 HTTP/1.1\r\n\r\n")
                        self.assertEqual(new.recv(1), b"")
                    except ConnectionError:
                        pass  # Windows can report an abort or reset instead of EOF.
                self.assertEqual(len(upstream.connections), 1)

            graceful = Mock(side_effect=quit_app)
            with self.assertRaisesRegex(OSError, "检查失败"):
                supervise(relay, lambda: True, launch, graceful, interval=0)
            graceful.assert_called_once_with(process)

    def test_unrelated_destination_is_not_forwarded(self):
        upstream = SimulatedUpstream()
        with GuardRelay(0, upstream) as relay:
            server = threading.Thread(target=relay.serve_forever)
            server.start()
            try:
                with socket.create_connection(relay.server_address, timeout=2) as client:
                    client.sendall(b"CONNECT unrelated.example:443 HTTP/1.1\r\n\r\n")
                    self.assertIn(b"403 Forbidden", client.recv(128))
                self.assertEqual(upstream.connections, [])
            finally:
                relay.shutdown()
                server.join(timeout=2)


@unittest.skipUnless(sys.platform == "win32", "Windows PowerShell")
class WindowsFirewallScriptTests(unittest.TestCase):
    def test_firewall_script_parses_without_running_it(self):
        script = (
            "$tokens=$null; $errors=$null; "
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{WINDOWS_HELPER.name}',"
            " [ref]$tokens, [ref]$errors); if ($errors.Count) { $errors; exit 1 }"
        )
        subprocess.run([str(WINDOWS_POWERSHELL), "-NoProfile", "-NonInteractive", "-Command", script],
                       cwd=Path(__file__).parent, capture_output=True, check=True, timeout=12)
