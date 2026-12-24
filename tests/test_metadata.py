"""Check the public links, owner and setup labels used by the HA UI."""

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "rinnai_c33_capture"


class MetadataTests(unittest.TestCase):
    def test_distribution_metadata(self):
        manifest = json.loads((COMPONENT / "manifest.json").read_text())
        repository = "https://github.com/haobyte/rinnai-c33-ha"
        self.assertEqual(manifest["domain"], COMPONENT.name)
        self.assertEqual(manifest["documentation"], repository)
        self.assertEqual(manifest["issue_tracker"], repository + "/issues")
        self.assertIn("@haobyte", manifest["codeowners"])
        self.assertEqual(manifest["name"], json.loads((ROOT / "hacs.json").read_text())["name"])
        asset = f"/rinnai-c33/native-schedule-card.js?v={manifest['version']}"
        for document in ("README.md", "README.zh-CN.md", "docs/configuration.md"):
            self.assertIn(asset, (ROOT / document).read_text())

    def test_reconfigure_labels(self):
        strings = json.loads((COMPONENT / "strings.json").read_text())
        for lang in ("en", "zh-Hans"):
            with self.subTest(lang=lang):
                locale = json.loads((COMPONENT / "translations" / f"{lang}.json").read_text())
                if lang == "en":
                    self.assertEqual(strings, locale)
                config = locale["config"]
                labels = config["step"]["reconfigure"]["data"]
                self.assertEqual(set(labels), {"host", "remote_host", "port", "allow_control"})
                self.assertTrue(all(labels.values()))
                for key in ("invalid_addresses", "cannot_listen", "disable_weekly"):
                    self.assertTrue(config["error"][key])
