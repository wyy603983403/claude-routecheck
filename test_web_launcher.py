from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from launch_web import browser_command, firefox_preferences, install_shortcut


class WebLauncherTests(unittest.TestCase):
    def test_chrome_uses_one_proxy_and_separate_profile(self):
        args = browser_command("chrome", Path("test profile"), 17898, "about:blank")
        self.assertIn("--user-data-dir=test profile", args)
        self.assertIn("--proxy-server=http://127.0.0.1:17898", args)
        self.assertIn("--proxy-bypass-list=<-loopback>", args)
        self.assertIn("--disable-quic", args)
        self.assertEqual(args[-1], "about:blank")

    def test_firefox_profile_disallows_direct_fallback(self):
        prefs = firefox_preferences(17898)
        self.assertEqual(prefs["network.proxy.ssl_port"], 17898)
        self.assertEqual(prefs["network.proxy.no_proxies_on"], "")
        self.assertFalse(prefs["network.proxy.failover_direct"])
        self.assertFalse(prefs["media.peerconnection.enabled"])

    def test_install_shortcut_quotes_paths_and_keeps_existing_file(self):
        with tempfile.TemporaryDirectory(prefix="route check ") as root:
            home = Path(root)
            (home / "Desktop").mkdir()
            config = home / "web config.json"
            with (
                patch("web_platform.Path.home", return_value=home),
                patch("web_platform.sys.platform", "darwin"),
            ):
                path = install_shortcut("chrome", config, True)
                original = path.read_text(encoding="utf-8")
                self.assertIn(f"'{config.resolve()}' --open-claude", original)
                with self.assertRaises(FileExistsError):
                    install_shortcut("chrome", config, False)
                self.assertEqual(path.read_text(encoding="utf-8"), original)
