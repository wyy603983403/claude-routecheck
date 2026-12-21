import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import claude_local_data as cleanup
from managed_web import available_nodes, private_config
from setup_web import save_setup
from web_platform import exclusive_profile, windows_shortcut


class SetupTests(unittest.TestCase):
    def test_lists_single_nodes_without_printing_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profile.yaml"
            path.write_text(
                "proxies:\n"
                "  - {name: Node, type: hysteria2, server: example.com, password: invisible}\n"
                "  - {name: Chain, type: hysteria2, server: example.com, dialer-proxy: Node}\n"
                "  - {name: DIRECT, type: direct}\n",
                encoding="utf-8",
            )
            nodes = available_nodes(path)
            self.assertEqual(list(nodes), ["Node"])
            isolated = private_config(nodes["Node"], 19800, 19801, "test-secret")
            self.assertEqual(isolated["rules"], ["MATCH,REJECT"])
            self.assertEqual(isolated["listeners"][0]["proxy"], "Node")
            self.assertEqual(isolated["listeners"][0]["listen"], "127.0.0.1")
            self.assertFalse(isolated["tun"]["enable"])
            self.assertEqual(path.read_text(encoding="utf-8").count("password: invisible"), 1)

    def test_rerun_updates_node_and_preserves_managed_shortcut(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "Desktop").mkdir()
            source = home / "nodes.yaml"
            core = home / "mihomo"
            with (
                patch("web_platform.Path.home", return_value=home),
                patch("web_platform.sys.platform", "darwin"),
            ):
                config, shortcut = save_setup("chrome", source, core, "A", "SG")
                saved_text = shortcut.read_text(encoding="utf-8")
                self.assertEqual(save_setup("chrome", source, core, "B", "JP"), (config, shortcut))
                self.assertEqual(shortcut.read_text(encoding="utf-8"), saved_text)
                self.assertEqual(json.loads(config.read_text(encoding="utf-8"))["node"], "B")

    def test_profile_lock_excludes_second_launcher(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "dedicated"
            with exclusive_profile(path):
                with self.assertRaises(OSError), exclusive_profile(path):
                    self.fail("profile lock was re-entered")

    @unittest.skipUnless(sys.platform == "win32", "Windows shortcut integration")
    def test_native_windows_shortcut_in_unicode_directory(self):
        with tempfile.TemporaryDirectory(prefix="RouteCheck 测试 ") as directory:
            desktop = Path(directory)
            command = [sys.executable, str(desktop / "launch_web.py"), "--check"]
            path = windows_shortcut("RouteCheck.lnk", command, False, desktop=desktop)
            self.assertEqual(path, desktop / "RouteCheck.lnk")
            self.assertGreater(path.stat().st_size, 0)
            self.assertEqual(
                windows_shortcut("RouteCheck.lnk", command, True, desktop=desktop), path
            )
            with self.assertRaises(OSError):
                windows_shortcut("RouteCheck.lnk", [*command, "changed"], True, desktop=desktop)


class CleanupTests(unittest.TestCase):
    def test_skip_is_default_and_displays_warning(self):
        with (
            patch.object(cleanup, "candidates", return_value=[Path(".claude")]),
            patch.object(cleanup, "back_up") as backup,
            patch("builtins.input", return_value=""),
            patch("builtins.print") as output,
        ):
            cleanup.review_claude_data()
            backup.assert_not_called()
            self.assertIn("重新登录", str(output.call_args_list))
            self.assertIn(".claude", str(output.call_args_list))

    def test_confirmed_move_keeps_data_and_restore_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old = root / ".claude"
            old.mkdir()
            (old / "history").write_text("local contents", encoding="utf-8")
            with patch.object(cleanup, "data_root", return_value=root / "RouteCheck"):
                backup = cleanup.back_up([old])
            self.assertFalse(old.exists())
            self.assertEqual(
                (backup / "1-.claude/history").read_text(encoding="utf-8"), "local contents"
            )
            manifest = json.loads((backup / "restore.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest, [{"original": str(old), "backup": "1-.claude"}])
