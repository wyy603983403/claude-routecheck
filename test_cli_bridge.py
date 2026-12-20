from contextlib import suppress
import io
from queue import Queue
import socket
import threading
import unittest

from claude_domains import destinations
from cli_bridge import Bridge, HEADER, READY, DATA, CHUNK
from guard_proxy import connect_host
from launch_cli import container_command


class DomainPolicyTests(unittest.TestCase):
    def test_first_party_core_and_optional_hosts(self):
        core = destinations()
        for host in ("api.anthropic.com", "platform.claude.com", "sso.claude.com",
                     "downloads.claude.ai", "mcp-proxy.anthropic.com", "bridge.claudeusercontent.com"):
            self.assertTrue(core(host))
        for host in ("notanthropic.com", "claude.ai.example.org", "github.com", "challenges.cloudflare.com"):
            self.assertFalse(core(host))
        enabled = destinations(["github", "browser-verification"])
        self.assertTrue(enabled("api.github.com"))
        self.assertTrue(enabled("accounts.hcaptcha.com"))
        self.assertTrue(enabled("challenges.cloudflare.com"))
        self.assertFalse(enabled("other.cloudflare.com"))
        self.assertFalse(enabled("registry.npmjs.org"))
        self.assertEqual(connect_host(b"CONNECT api.github.com:443 HTTP/1.1\r\n", enabled),
                         "api.github.com")


class BridgeTests(unittest.TestCase):
    def test_oversized_frame_closes_bridge(self):
        bridge = Bridge(io.BytesIO(HEADER.pack(DATA, 1, CHUNK + 1)), io.BytesIO())
        bridge.read()
        self.assertTrue(bridge.closed.is_set())

    def test_two_tunnels_are_isolated_and_close_when_bridge_stops(self):
        host_link, guest_link = socket.socketpair()
        host_link.settimeout(8)
        guest_link.settimeout(8)
        opened = []
        arrivals = Queue()
        with host_link, guest_link, host_link.makefile("rb") as host_reader, \
                host_link.makefile("wb") as host_writer, guest_link.makefile("rb") as guest_reader, \
                guest_link.makefile("wb") as guest_writer:
            def open_local():
                relay, peer = socket.socketpair()
                peer.settimeout(3)
                opened.append(peer)
                arrivals.put(peer)
                return relay

            host = Bridge(host_reader, host_writer, open_local)
            guest = Bridge(guest_reader, guest_writer)
            readers = [threading.Thread(target=bridge.read, daemon=True) for bridge in (host, guest)]
            for thread in readers:
                thread.start()
            guest.send(READY)
            self.assertTrue(host.ready.wait(3))
            try:
                streams = []
                for marker in (b"a", b"b"):
                    server, client = socket.socketpair()
                    streams.append(client)
                    client.settimeout(3)
                    threading.Thread(target=guest.accept, args=(server,), daemon=True).start()
                    client.sendall(marker)
                    peer = arrivals.get(timeout=3)
                    self.assertEqual(peer.recv(1), marker)
                    peer.sendall(marker.upper())
                    self.assertEqual(client.recv(1), marker.upper())
                host.close()
                for peer in opened:
                    try:
                        self.assertEqual(peer.recv(1), b"")
                    except ConnectionError:
                        pass
            finally:
                guest.close()
                host.close()
                for link in (host_link, guest_link):
                    with suppress(OSError):
                        link.shutdown(socket.SHUT_RDWR)
                for thread in readers:
                    thread.join(timeout=9)
                for peer in opened + streams:
                    peer.close()
                self.assertFalse(any(thread.is_alive() for thread in readers))

    def test_docker_command_keeps_external_interfaces_unavailable(self):
        command = container_command("docker", "test-cli", "routecheck-cli:local", "/my/project", False, None)
        self.assertEqual(command[command.index("--network") + 1], "none")
        self.assertEqual(command[command.index("--cap-drop") + 1], "ALL")
        self.assertIn("type=bind,src=/my/project,dst=/work,readonly", command)
        self.assertNotIn("--privileged", command)
        self.assertNotIn("--publish", command)
