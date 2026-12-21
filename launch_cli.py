"""Run Claude Code in a Linux container with only a pinned host proxy."""

import argparse
import http.client
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import threading
import uuid

from claude_domains import destinations
from cli_bridge import Bridge
from guard_config import add_upstream_args, configured_upstream, resolve_upstream_args
from guard_proxy import GuardRelay, supervise


PROXY_PORT = 17896
BRIDGE_SCRIPT = "/opt/routecheck/cli_bridge.py"


def local_engine(docker):
    # DOCKER_CONTEXT takes precedence over DOCKER_HOST.
    endpoint = os.environ.get("DOCKER_HOST") if not os.environ.get("DOCKER_CONTEXT") else None
    if not endpoint:
        endpoint = subprocess.check_output(
            [docker, "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
            text=True, timeout=5,
        ).strip()
    return endpoint.startswith(("unix://", "npipe://")) and subprocess.check_output(
        [docker, "info", "--format", "{{.OSType}}"], text=True, timeout=8,
    ).strip() == "linux"


def container_command(docker, name, image, workspace, writable, state_volume):
    command = [
        docker, "run", "--rm", "-i", "--init", "--name", name, "--pull", "never",
        "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--ipc", "private", "--pids-limit", "256", "--read-only",
        "--tmpfs", "/tmp:rw,nosuid,nodev,mode=1777", "--user", "1000:1000",
    ]
    if workspace:
        mount = f"type=bind,src={workspace},dst=/work"
        command.extend(("--mount", mount if writable else mount + ",readonly"))
    if state_volume:
        command.extend(("--mount", f"type=volume,src={state_volume},dst=/home/node"))
    else:
        command.extend(("--tmpfs", "/home/node:rw,nosuid,nodev,uid=1000,gid=1000,mode=0700"))
    return [*command, "--entrypoint", "/usr/bin/python3", image, BRIDGE_SCRIPT, "bridge", str(PROXY_PORT)]


class CLISession:
    def __init__(self, docker, args, relay):
        self.docker, self.args, self.relay = docker, args, relay
        self.name = "routecheck-cli-" + uuid.uuid4().hex
        self.container = None
        self.bridge = None
        self.reader = None

    def ready(self):
        return self.bridge is None or (
            not self.bridge.closed.is_set() and self.container.poll() is None
        )

    def launch(self):
        args = self.args
        command = container_command(self.docker, self.name, args.image, args.workspace,
                                    args.write_workspace, args.state_volume)
        self.container = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.bridge = Bridge(self.container.stdout, self.container.stdin,
                             lambda: socket.create_connection(self.relay.server_address, timeout=3))
        self.reader = threading.Thread(target=self.bridge.read, daemon=True)
        self.reader.start()
        if not self.bridge.ready.wait(25) or not self.ready():
            raise OSError("容器代理未通过隔离检查或未启动")
        if not self.relay.upstream.healthy():
            raise OSError("容器准备期间新加坡出口失效")

        command = [self.docker, "exec", "-i", "--workdir", "/work"]
        if sys.stdin.isatty() and sys.stdout.isatty():
            command.append("-t")
        proxy = f"http://127.0.0.1:{PROXY_PORT}"
        settings = {"HTTP_PROXY": proxy, "HTTPS_PROXY": proxy, "NO_PROXY": "",
                    "http_proxy": proxy, "https_proxy": proxy, "no_proxy": "",
                    "ALL_PROXY": "", "all_proxy": "", "DISABLE_AUTOUPDATER": "1",
                    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
        for key, value in settings.items():
            command.extend(("--env", f"{key}={value}"))
        if os.environ.get("ANTHROPIC_API_KEY"):
            command.extend(("--env", "ANTHROPIC_API_KEY"))
        return subprocess.Popen([*command, self.name, "/usr/bin/python3",
                                 BRIDGE_SCRIPT, "cli", *args.claude_args])

    def request_stop(self, process):
        try:
            subprocess.run([self.docker, "exec", self.name, "/usr/bin/python3", BRIDGE_SCRIPT, "stop"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=6, check=False)
            process.wait(timeout=8)
        except (OSError, subprocess.SubprocessError):
            pass  # The proxy has already been cut. Container cleanup ends any remaining processes.

    def close(self):
        if self.bridge:
            self.bridge.close()
        if self.container is None:
            return
        try:
            result = subprocess.run([self.docker, "stop", "--time", "5", self.name],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    timeout=12, check=False)
            if result.returncode and self.container.poll() is None:
                print("未能确认容器已停止；本机中继已关闭。", file=sys.stderr)
        except (OSError, subprocess.SubprocessError):
            print("未能确认容器已停止；本机中继已关闭。", file=sys.stderr)
        if self.container.poll() is None:
            try:
                self.container.terminate()
                self.container.wait(timeout=5)
            except (OSError, subprocess.SubprocessError):
                print("Docker 客户端尚未退出；本机中继已关闭。", file=sys.stderr)
        if self.reader:
            self.reader.join(timeout=2)
        self.container.stdin.close()
        self.container.stdout.close()


def main():
    parser = argparse.ArgumentParser(description="在无外网的 Docker 容器中启动 Claude Code")
    add_upstream_args(parser)
    parser.add_argument("--image", default="routecheck-cli:local")
    parser.add_argument("--workspace", type=Path, help="显式挂载一个项目文件夹，默认只读")
    parser.add_argument("--write-workspace", action="store_true")
    parser.add_argument("--state-volume", help="可选的专用 Docker 卷，保留容器里的会话和配置")
    parser.add_argument("--check", action="store_true", help="仅验证本机 Docker 和代理，不启动容器")
    parser.add_argument("claude_args", nargs=argparse.REMAINDER, help="用 -- 分隔 Claude Code 参数")
    args = resolve_upstream_args(parser, parser.parse_args())
    if args.claude_args[:1] == ["--"]:
        args.claude_args = args.claude_args[1:]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:@-]*", args.image):
        parser.error("无效的镜像名")
    if args.state_volume and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]+", args.state_volume):
        parser.error("状态卷必须是专用 Docker 卷的名称")
    if args.workspace:
        args.workspace = args.workspace.resolve()
        if not args.workspace.is_dir() or any(ch in str(args.workspace) for ch in ',\r\n'):
            parser.error("请选择路径中不含逗号或换行的项目文件夹")
    elif args.write_workspace:
        parser.error("--write-workspace 需要 --workspace")

    docker = shutil.which("docker")
    session = None
    try:
        if not docker or not local_engine(docker):
            raise OSError("需要使用本机 Docker 的 Linux 容器模式")
        upstream = configured_upstream(args)
        if args.check:
            if not upstream.healthy():
                raise OSError("指定入口未通过新加坡出口检查")
            print("Docker 和新加坡专用入口通过检查。")
            return 0
        relay = GuardRelay(0, upstream, destinations(args.allow_feature))
        session = CLISession(docker, args, relay)
        return supervise(relay, session.ready, session.launch, session.request_stop) or 0
    except (OSError, ValueError, TypeError, AttributeError, http.client.HTTPException,
            subprocess.SubprocessError) as error:
        print(f"Claude Code CLI 启动器停止：{error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    finally:
        if session:
            session.close()


if __name__ == "__main__":
    sys.exit(main())
