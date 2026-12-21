import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import subprocess

import claude_local_data as cleanup
import claude_system_data as system_data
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
            patch.object(cleanup, "credentials", return_value=[system_data.Credential("Claude Safe Storage")]),
            patch.object(cleanup, "present_recent", return_value=[Path("claude.sfl3")]),
            patch.object(cleanup, "back_up") as backup,
            patch.object(cleanup, "delete_credential") as delete,
            patch("builtins.input", return_value=""),
            patch("builtins.print") as output,
        ):
            cleanup.review_claude_data()
            backup.assert_not_called()
            delete.assert_not_called()
            self.assertIn("Claude Safe Storage", str(output.call_args_list))
            self.assertIn("claude.sfl3", str(output.call_args_list))
            self.assertIn("重新登录", str(output.call_args_list))
            self.assertIn(".claude", str(output.call_args_list))

    def test_recent_and_credential_confirmations_are_independent(self):
        item = system_data.Credential("Claude Code-credentials", "/test/login.keychain-db", "private")
        recent = [Path("claude.sfl3")]
        with (
            patch.object(cleanup, "candidates", return_value=[Path(".claude")]),
            patch.object(cleanup, "credentials", return_value=[item]),
            patch.object(cleanup, "present_recent", return_value=recent),
            patch.object(cleanup, "back_up") as backup,
            patch.object(cleanup, "delete_credential") as delete,
            patch("builtins.input", side_effect=["", "RECENT", "DELETE 1"]),
            patch("builtins.print") as output,
        ):
            cleanup.review_claude_data()
            backup.assert_called_once_with(recent, prefix="claude-recent-")
            delete.assert_called_once_with(item)
            self.assertNotIn("private", str(output.call_args_list))

    def test_no_recent_move_if_record_changes_after_preview(self):
        with (
            patch.object(cleanup, "candidates", return_value=[]),
            patch.object(cleanup, "credentials", return_value=[]),
            patch.object(cleanup, "present_recent", side_effect=[[Path("claude.sfl3")], []]),
            patch.object(cleanup, "back_up") as backup,
            patch("builtins.input", return_value="RECENT"),
            patch("builtins.print"),
            self.assertRaises(OSError),
        ):
            cleanup.review_claude_data()
        backup.assert_not_called()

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


class SystemDataTests(unittest.TestCase):
    def test_keychain_preview_and_exact_delete_never_request_password(self):
        output = 'keychain: "/test/login.keychain-db"\n    "acct"<blob>="private"\n'
        lookup = subprocess.CompletedProcess([], 0, stdout=output, stderr="")
        with patch("claude_system_data.subprocess.run", side_effect=[lookup, lookup, lookup]) as run:
            item = system_data.keychain_item("Claude Safe Storage")
            with patch("claude_system_data.sys.platform", "darwin"):
                system_data.delete_credential(item)
        self.assertNotIn("private", repr(item))
        for call in run.call_args_list:
            self.assertNotIn("-g", call.args[0])
            self.assertNotIn("-w", call.args[0])
        self.assertEqual(run.call_args.args[0], [
            system_data.SECURITY, "delete-generic-password", "-s", "Claude Safe Storage",
            "-a", "private", "/test/login.keychain-db",
        ])

    def test_windows_metadata_matches_only_supported_generic_targets(self):
        output = (
            "    Cible : LegacyGeneric:target=Claude Code-credentials\n"
            "    Cible : LegacyGeneric:target=Team Claude Code-credentials\n"
            "    Cible : Domain:target=Claude Safe Storage\n"
        )
        lookup = subprocess.CompletedProcess([], 0, stdout=output, stderr="")
        with patch("claude_system_data.subprocess.run", return_value=lookup) as run:
            self.assertEqual(system_data.windows_credentials(),
                             [system_data.Credential("Claude Code-credentials")])
            self.assertEqual(run.call_args.args[0][-1], "/list")

    def test_mac_recent_paths_are_specific_to_claude(self):
        with patch("claude_system_data.sys.platform", "darwin"):
            paths = system_data.recent_paths()
        self.assertTrue(paths)
        self.assertTrue(all(path.stem == system_data.BUNDLE_ID for path in paths))
