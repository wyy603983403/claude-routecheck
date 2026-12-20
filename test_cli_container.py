"""Opt-in test using a local Python image and a fake CLI."""

import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from guard_proxy import GuardRelay, supervise
from launch_cli import CLISession, local_engine


DOCKERFILE = """FROM python:3.12-slim
RUN ln -s /usr/local/bin/python3 /usr/bin/python3 && mkdir -p /work
COPY cli_bridge.py /opt/routecheck/cli_bridge.py
COPY --chmod=0755 fake-claude /usr/local/bin/claude
WORKDIR /work
"""

FAKE_CLAUDE = r"""#!/usr/local/bin/python3
import os, signal, socket, sys, time
sys.path.insert(0, "/opt/routecheck")
from cli_bridge import only_loopback_active

assert only_loopback_active()
assert os.environ["HTTPS_PROXY"] == "http://127.0.0.1:17896"
assert not os.environ.get("ROUTECHECK_MIHOMO_SECRET")
assert not os.environ.get("ANTHROPIC_API_KEY")

def stop(*_):
    try:
        assert not sock.recv(1)
    except ConnectionError:
        pass
    print("SIMULATED_CLI_RECEIVED_SIGTERM_AFTER_TUNNEL_CLOSED", flush=True)
    raise SystemExit(0)

signal.signal(signal.SIGTERM, stop)
sock = socket.create_connection(("127.0.0.1", 17896), timeout=4)
reader = sock.makefile("rb")
sock.sendall(b"CONNECT api.anthropic.com:443 HTTP/1.1\r\n\r\n")
assert b"200 Connection Established" in reader.readline()
assert reader.readline() == b"\r\n"
sock.sendall(b"PING")
assert reader.read(4) == b"PONG"
print("LOOPBACK_ONLY_AND_SIMULATED_PROXY_OK", flush=True)
sock.sendall(b"READY")
while True:
    time.sleep(0.1)
"""


class SimulatedNode:
    def __init__(self):
        self.lost = threading.Event()
        self.observed_eof = threading.Event()

    def healthy(self):
        return not self.lost.is_set()

    def connect(self, host):
        if host != "api.anthropic.com":
            raise OSError("Unexpected destination")
        pipe, peer = socket.socketpair()
        pipe.settimeout(3)
        peer.settimeout(8)

        def echo():
            with peer, peer.makefile("rb") as buf:
                if buf.read(4) == b"PING":
                    peer.sendall(b"PONG")
                    if buf.read(5) == b"READY":
                        self.lost.set()
                        try:
                            if not buf.read(1):
                                self.observed_eof.set()
                        except ConnectionError:
                            self.observed_eof.set()

        threading.Thread(target=echo, daemon=True).start()
        return pipe


@unittest.skipUnless(os.environ.get("ROUTECHECK_TEST_DOCKER") == "1", "opt-in local Docker test")
class CLIContainerTests(unittest.TestCase):
    def test_fake_cli_loses_tunnel_and_container_is_removed(self):
        docker = shutil.which("docker")
        self.assertTrue(docker and local_engine(docker))
        subprocess.run([docker, "image", "inspect", "python:3.12-slim"], check=True,
                       stdout=subprocess.DEVNULL, timeout=8)
        image = "routecheck-smoke-" + uuid.uuid4().hex[:12]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copy(Path(__file__).with_name("cli_bridge.py"), root)
            (root / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8")
            (root / "fake-claude").write_text(FAKE_CLAUDE, encoding="utf-8")
            self.addCleanup(subprocess.run, [docker, "image", "rm", image],
                            capture_output=True, timeout=12)
            subprocess.run([docker, "build", "--network", "none", "--pull=false", "-t", image, folder],
                           check=True, timeout=50, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            node = SimulatedNode()
            relay = GuardRelay(0, node)
            args = SimpleNamespace(image=image, workspace=None, write_workspace=False,
                                   state_volume=None, claude_args=[])
            session = CLISession(docker, args, relay)
            exit_codes = []

            def stop(process):
                session.request_stop(process)
                exit_codes.append(process.returncode)

            with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "", "ROUTECHECK_MIHOMO_SECRET": "test-only"}):
                try:
                    with self.assertRaisesRegex(OSError, "检查失败"):
                        supervise(relay, session.ready, session.launch, stop, interval=.1)
                finally:
                    session.close()
            self.assertEqual(exit_codes, [0])
            self.assertTrue(relay.tripped.is_set())
            self.assertTrue(node.observed_eof.wait(3))
            inspect = subprocess.run([docker, "container", "inspect", session.name], capture_output=True)
            self.assertNotEqual(inspect.returncode, 0)
