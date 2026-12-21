import argparse
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import tempfile
import unittest

from guard_config import add_upstream_args, resolve_upstream_args


class SharedProfileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "config.local.json"
        self.profile = {
            "node": "test-sg", "listener": "test-dedicated", "mihomo_config": "runtime.yaml",
            "mihomo_socket": "control.sock", "upstream_port": 19000, "allow_feature": ["github"],
        }
        self.parser = argparse.ArgumentParser()
        add_upstream_args(self.parser)

    def resolve(self, argv):
        return resolve_upstream_args(self.parser, self.parser.parse_args(argv))

    def save(self):
        self.path.write_text(json.dumps(self.profile), encoding="utf-8")

    def test_profile_paths_are_relative_to_profile(self):
        self.save()
        args = self.resolve(["--profile", str(self.path)])
        self.assertEqual(args.mihomo_config, self.path.parent / "runtime.yaml")
        self.assertEqual(args.mihomo_socket, self.path.parent / "control.sock")
        self.assertEqual(args.allow_feature, ["github"])

    def test_command_line_can_replace_controller_and_domain_features(self):
        self.save()
        args = self.resolve(["--profile", str(self.path), "--node", "override-sg",
                             "--mihomo-http", "http://127.0.0.1:9090", "--allow-feature", "plugins"])
        self.assertEqual(args.node, "override-sg")
        self.assertIsNone(args.mihomo_socket)
        self.assertEqual(args.mihomo_http, ("127.0.0.1", 9090))
        self.assertEqual(args.allow_feature, ["plugins"])

    def test_original_flags_still_work(self):
        args = self.resolve(["--node", "test-sg", "--listener", "test-dedicated",
                             "--mihomo-config", "runtime.yaml", "--mihomo-socket", "control.sock"])
        self.assertEqual(args.upstream_port, 17897)
        self.assertEqual(args.allow_feature, [])

    def test_rejects_secrets_invalid_features_and_nonlocal_controller(self):
        original = self.profile.copy()
        bad_profiles = [
            {**original, "secret": "must-not-be-printed"},
            {**original, "allow_feature": [27]},
            {k: v for k, v in {**original, "mihomo_http": "http://example.com:9090"}.items()
             if k != "mihomo_socket"},
        ]
        for profile in bad_profiles:
            self.profile = profile
            self.save()
            error = io.StringIO()
            with redirect_stderr(error), self.assertRaises(SystemExit):
                self.resolve(["--profile", str(self.path)])
            self.assertNotIn("must-not-be-printed", error.getvalue())
