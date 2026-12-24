"""Keep license scope intact when only the HA component is distributed."""

import hashlib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "rinnai_c33_capture"


class LicenseTests(unittest.TestCase):
    def test_component_includes_terms_and_notices(self):
        for filename in ("LICENSE", "LICENSE.upstream", "NOTICE.md"):
            with self.subTest(file=filename):
                self.assertEqual(
                    (ROOT / filename).read_bytes(), (COMPONENT / filename).read_bytes()
                )

    def test_upstream_mit_notice_matches_original(self):
        self.assertEqual(
            hashlib.sha256((ROOT / "LICENSE.upstream").read_bytes()).hexdigest(),
            "f2b3b9b0b85fb19bdc8e7c298ab269533cf42088c5014f61e6b44065585e2931",
        )

    def test_terms_match_mitnc_template_except_for_attribution(self):
        terms = (ROOT / "LICENSE").read_bytes()
        self.assertIn(b"SPDX-License-Identifier: LicenseRef-MITNC-1.0", terms)
        owner = b"Copyright (c) 2026 Rinnai C33 HA contributors"
        self.assertEqual(terms.count(owner), 1)
        template = terms.replace(owner, b"Copyright (c) 2026 The Shop")
        self.assertEqual(
            hashlib.sha256(template).hexdigest(),
            "2090f6c6012b88de074e5c60de0a0fcd54bccae4b6250be747ebe0e90c9dfb71",
        )
