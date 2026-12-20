import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from mihomo import collect_mihomo, loopback_address
from report_output import redact_output, summarize
from routecheck import compare
from windows_proxy import (
    CurrentUserProxy,
    DefaultWinHttpProxy,
    read_settings,
    summarize_default,
    summarize_user,
)


class WindowsProxyTests(unittest.TestCase):
    def test_current_user_reports_flags_and_frees_native_strings(self):
        config = CurrentUserProxy(auto_detect=1, pac_url=100, proxy=200, bypass=300)
        free = Mock()
        result = read_settings(Mock(return_value=1), config, "current user", free,
                               ("pac_url", "proxy", "bypass"), summarize_user)
        self.assertEqual(result, {"source": "current user", "status": "configured",
                                  "manual_proxy": True, "pac": True, "auto_detect": True})
        self.assertEqual([call.args for call in free.call_args_list], [(100,), (200,), (300,)])

    def test_winhttp_reports_default_configuration_only(self):
        self.assertEqual(summarize_default(DefaultWinHttpProxy(access_type=1))["mode"],
                         "no_default_proxy")
        self.assertEqual(summarize_default(DefaultWinHttpProxy(access_type=3, proxy=123))["mode"],
                         "named_proxy")
        self.assertEqual(summarize_default(DefaultWinHttpProxy(access_type=3))["status"], "unknown")


class ControllerTests(unittest.TestCase):
    def test_http_accepts_only_explicit_loopback(self):
        self.assertEqual(loopback_address("http://127.0.0.1:9090"), ("127.0.0.1", 9090))
        self.assertEqual(loopback_address("http://[::1]:9090/"), ("::1", 9090))
        for address in ("http://192.0.2.1:9090", "https://127.0.0.1:9090",
                        "http://127.0.0.1:0", "http://127.0.0.1:99999",
                        "http://user:password@127.0.0.1:9090", "http://127.0.0.1:9090/configs"):
            with self.subTest(address=address), self.assertRaises(ValueError):
                loopback_address(address)

    def test_controller_reads_fixed_endpoints_and_filters_output(self):
        responses = {
            "/configs": {"tun": {"enable": True}, "secret": "never-in-report"},
            "/proxies": {"proxies": {"PROXY": {"all": ["Test"], "now": "Test"},
                                    "Test": {"type": "Direct"}}},
            "/connections": {"connections": [
                {"metadata": {"host": "sub.example.com", "type": "Tun", "sourceIP": "private"},
                 "chains": ["Test", "PROXY"], "rule": "DomainSuffix"},
                {"metadata": {"host": "notexample.com"}, "chains": ["irrelevant"], "rule": "Match"},
            ]},
        }
        with patch("mihomo.http.client.HTTPConnection") as open_connection:
            connection = open_connection.return_value

            def reply():
                endpoint = connection.request.call_args.args[1]
                response = Mock(status=200)
                response.read.return_value = json.dumps(responses[endpoint]).encode()
                manager = Mock()
                manager.__enter__ = Mock(return_value=response)
                manager.__exit__ = Mock(return_value=False)
                return manager

            connection.getresponse.side_effect = reply
            result = collect_mihomo(None, "PROXY", ["example.com"],
                                    http_address=("127.0.0.1", 9090), secret="test-secret")
            self.assertEqual([call.args for call in connection.request.call_args_list],
                             [("GET", endpoint) for endpoint in responses])
            for call in connection.request.call_args_list:
                self.assertEqual(call.kwargs["headers"], {"Authorization": "Bearer test-secret"})
            self.assertEqual(result["mihomo_group"]["selection_chain"], ["PROXY", "Test"])
            self.assertEqual(len(result["mihomo_routes"]["routes"]), 1)
            for private_value in ("test-secret", "never-in-report", "private", "irrelevant"):
                self.assertNotIn(private_value, json.dumps(result))

    def test_redirect_is_reported_without_navigating(self):
        with patch("mihomo.http.client.HTTPConnection") as open_connection:
            connection = open_connection.return_value
            manager = Mock()
            manager.__enter__ = Mock(return_value=Mock(status=302))
            manager.__exit__ = Mock(return_value=False)
            connection.getresponse.return_value = manager
            checks = collect_mihomo(None, "PROXY", [], http_address=("127.0.0.1", 9090))
            self.assertEqual(checks["mihomo_tun"]["status"], "unknown")
            self.assertEqual(connection.request.call_count, 2)


class ReportOutputTests(unittest.TestCase):
    def setUp(self):
        self.ip = "198.51.100.40"
        self.report = {
            "schema_version": 1, "checked_at": "2026-01-01T00:00:00+00:00",
            "expected_country": "SG",
            "checks": {
                "terminal_ipv4": {"status": "match", "ip": self.ip, "country": "SG"},
                "terminal_ipv6": {"status": "unknown", "detail": "命令超时"},
                "browser_exit": {"status": "observed", "value": self.ip},
                "webrtc_public_candidates": {"status": "observed", "value": [self.ip, "2001:db8::3"]},
                "browser_vs_webrtc": {"status": "match", "browser_ip": self.ip,
                                       "comparable_candidates": [self.ip], "other_address_family": ["2001:db8::3"]},
                "dns_regions": {"status": "observed", "value": ["SG"]},
                "mihomo_group": {"status": "observed", "group": "private-group",
                                  "selection_chain": ["private-group", "private-node"]},
                "mihomo_routes": {"status": "observed", "domains": ["internal.example"],
                                   "routes": [{"chain_as_reported": ["private-node"], "rule": "DomainSuffix"}]},
            },
        }

    def test_redaction_keeps_decisions_and_removes_identifiers(self):
        redacted = redact_output(self.report)
        public = json.dumps(redacted)
        for value in (self.ip, "2001:db8::3", "private-group", "private-node", "internal.example"):
            self.assertNotIn(value, public)
        self.assertEqual(redacted["schema_version"], 1)
        self.assertEqual(redacted["checks"]["dns_regions"]["value"], ["SG"])
        self.assertEqual(redacted["checks"]["browser_vs_webrtc"]["status"], "match")
        self.assertEqual(redacted["checks"]["mihomo_routes"]["routes"][0]["rule"], "DomainSuffix")
        self.assertEqual(self.report["checks"]["terminal_ipv4"]["ip"], self.ip)

    def test_comparison_redacts_both_sides_after_detecting_changes(self):
        after = json.loads(json.dumps(self.report))
        new_ip = "198.51.100.41"
        after["checks"]["browser_exit"]["value"] = new_ip
        diff = compare(self.report, after)
        public = redact_output(diff)
        self.assertIn("browser_exit", public["changes"])
        self.assertNotIn(self.ip, json.dumps(public))
        self.assertNotIn(new_ip, json.dumps(public))
        self.assertIn("记录值有变化", summarize(public))

    def test_summary_reports_unknown_and_not_measured_separately(self):
        self.report["checks"]["webrtc_public_candidates"] = {"status": "not_measured", "value": []}
        summary = summarize(redact_output(self.report))
        self.assertIn("终端 IPv6 出口  未知", summary)
        self.assertIn("WebRTC 公网候选  未检测", summary)
        self.assertIn("DNS 解析器地区  SG", summary)
        self.assertNotIn("private-node", summary)

    def test_compare_cli_defaults_to_json_and_can_print_redacted_summary(self):
        script = Path(__file__).with_name("routecheck.py")
        with tempfile.TemporaryDirectory() as directory:
            before = Path(directory) / "before.json"
            after = Path(directory) / "after.json"
            before.write_text(json.dumps(self.report), encoding="utf-8")
            self.report["checks"]["browser_exit"]["value"] = "198.51.100.41"
            after.write_text(json.dumps(self.report), encoding="utf-8")
            args = [sys.executable, "-B", str(script), "compare", str(before), str(after)]
            raw = subprocess.check_output(args, encoding="utf-8", timeout=10)
            self.assertEqual(json.loads(raw)["changes"]["browser_exit"]["before"]["value"], self.ip)
            public = subprocess.check_output(args + ["--summary", "--redact"], encoding="utf-8", timeout=10)
            self.assertIn("浏览器出口", public)
            self.assertNotIn(self.ip, public)


@unittest.skipUnless(sys.platform in {"win32", "darwin"}, "native collection platform")
class CliSmokeTests(unittest.TestCase):
    def test_local_check_uses_native_platform(self):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        script = Path(__file__).with_name("routecheck.py")
        result = subprocess.run([sys.executable, "-B", str(script), "check"], env=env,
                                check=True, capture_output=True, encoding="utf-8", timeout=10)
        checks = json.loads(result.stdout)["checks"]
        if sys.platform == "win32":
            self.assertIn("windows_user_proxy", checks)
            self.assertIn(checks["windows_winhttp_default"]["status"],
                          {"configured", "not_configured"})
        else:
            self.assertIn(checks["system_proxy"]["status"], {"enabled", "disabled"})
        self.assertEqual(checks["terminal_ipv4"]["status"], "not_measured")

    def test_summary_with_save_writes_redacted_json_and_prints_text(self):
        script = Path(__file__).with_name("routecheck.py")
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "report.json"
            args = [sys.executable, "-B", str(script), "check", "--browser-ip", "198.51.100.40",
                    "--summary", "--redact", "--save", str(target)]
            result = subprocess.run(args, check=True, capture_output=True, encoding="utf-8", timeout=10)
            self.assertIn("RouteCheck 巡检", result.stdout)
            raw = target.read_text(encoding="utf-8")
            self.assertNotIn("198.51.100.40", raw)
            self.assertEqual(json.loads(raw)["schema_version"], 1)


if __name__ == "__main__":
    unittest.main()
