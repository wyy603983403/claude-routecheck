"""Carry proxy TCP streams over Docker stdin/stdout without container networking."""

from itertools import count
import os
from pathlib import Path
import signal
import socket
import socketserver
import struct
import sys
import threading


HEADER = struct.Struct("!BII")
READY, OPEN, DATA, CLOSE = range(4)
CHUNK = 16384
MAX_TUNNELS = 32
PID_FILE = "/tmp/routecheck-cli.pid"


def close_socket(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    sock.close()


class Bridge:
    def __init__(self, reader, writer, open_local=None):
        self.reader, self.writer = reader, writer
        self.open_local = open_local
        self.lock = threading.Lock()
        self.write_lock = threading.Lock()
        self.sockets = {}
        self.ids = count(1)
        self.ready = threading.Event()
        self.closed = threading.Event()

    def send(self, kind, channel=0, data=b""):
        with self.write_lock:
            self.writer.write(HEADER.pack(kind, channel, len(data)) + data)
            self.writer.flush()

    def remove(self, channel):
        with self.lock:
            sock = self.sockets.pop(channel, None)
        if sock is not None:
            close_socket(sock)
        return sock is not None

    def close(self):
        with self.lock:
            self.closed.set()
            sockets = list(self.sockets.values())
            self.sockets.clear()
        for sock in sockets:
            close_socket(sock)

    def register(self, channel, sock):
        sock.settimeout(4)
        with self.lock:
            if self.closed.is_set() or channel in self.sockets or len(self.sockets) >= MAX_TUNNELS:
                return False
            self.sockets[channel] = sock
            return True

    def pump(self, channel, sock):
        try:
            while not self.closed.is_set():
                try:
                    data = sock.recv(CHUNK)
                except socket.timeout:
                    continue
                if not data:
                    break
                self.send(DATA, channel, data)
        except OSError:
            pass
        finally:
            if self.remove(channel):
                try:
                    self.send(CLOSE, channel)
                except OSError:
                    self.close()

    def accept(self, sock):
        channel = next(self.ids)
        if not self.register(channel, sock):
            return
        try:
            self.send(OPEN, channel)
            self.pump(channel, sock)
        except OSError:
            self.close()

    def receive(self, kind, channel, data):
        if kind == READY and channel == 0 and not data and self.open_local:
            self.ready.set()
            return
        if not channel:
            raise ValueError("Bridge frame without channel")
        if kind == OPEN and not data and self.open_local and self.ready.is_set():
            try:
                sock = self.open_local()
            except OSError:
                self.send(CLOSE, channel)
                return
            if not self.register(channel, sock):
                close_socket(sock)
                self.send(CLOSE, channel)
                return
            threading.Thread(target=self.pump, args=(channel, sock), daemon=True).start()
        elif kind == DATA and data:
            with self.lock:
                sock = self.sockets.get(channel)
            if sock is not None:
                try:
                    sock.sendall(data)
                except OSError:
                    if self.remove(channel):
                        self.send(CLOSE, channel)
        elif kind == CLOSE and not data:
            self.remove(channel)
        else:
            raise ValueError("Unknown bridge frame")

    def read(self):
        try:
            while not self.closed.is_set():
                header = self.reader.read(HEADER.size)
                if len(header) != HEADER.size:
                    return
                kind, channel, length = HEADER.unpack(header)
                if length > CHUNK:
                    return
                data = self.reader.read(length)
                if len(data) != length:
                    return
                self.receive(kind, channel, data)
        except (OSError, ValueError):
            return
        finally:
            self.close()
            self.ready.set()


class LoopbackHandler(socketserver.BaseRequestHandler):
    def handle(self):
        self.server.bridge.accept(self.request)


def only_loopback_active():
    if not sys.platform.startswith("linux"):
        return False
    # Some Linux kernels create inactive tunnel interfaces in a fresh namespace.
    try:
        active = {name for _, name in socket.if_nameindex()
                  if int((Path("/sys/class/net") / name / "flags").read_text(), 16) & 1}
    except (OSError, ValueError):
        return False
    return active == {"lo"}


def container_bridge(port, reader, writer):
    if not only_loopback_active():
        raise SystemExit("CLI bridge requires a Linux network namespace with only loopback")
    bridge = Bridge(reader, writer)
    with socketserver.ThreadingTCPServer(("127.0.0.1", port), LoopbackHandler) as server:
        server.daemon_threads = True
        server.bridge = bridge
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            bridge.send(READY)
            bridge.read()
        finally:
            bridge.close()
            server.shutdown()


def main():
    action = sys.argv[1]
    if action == "bridge":
        container_bridge(int(sys.argv[2]), sys.stdin.buffer, sys.stdout.buffer)
    elif action == "cli":
        with open(PID_FILE, "x", encoding="ascii") as file:
            file.write(str(os.getpid()))
        args = sys.argv[2:]
        os.execv("/usr/local/bin/claude", ["claude", *args])
    elif action == "stop":
        with open(PID_FILE, encoding="ascii") as file:
            pid = int(file.read(24))
        if pid > 1:
            os.kill(pid, signal.SIGTERM)


if __name__ == "__main__":
    main()
