# SPDX-License-Identifier: AGPL-3.0-or-later

import re
import unittest
from pathlib import Path

import live_smoke

import app


class VersionBoundaryTests(unittest.TestCase):
    def test_web_release_is_distinct_from_bundled_cli(self):
        self.assertEqual(app.APP_VERSION, "5.2.15")
        args = live_smoke.parse_args([])
        self.assertEqual(args.expected_version, "5.2.15")
        self.assertEqual(args.expected_cli_version, "5.2.12")

    def test_smoke_accepts_separate_explicit_version_expectations(self):
        args = live_smoke.parse_args(
            ["--expected-version", "5.2.13", "--expected-cli-version", "5.2.10"]
        )
        self.assertEqual(args.expected_version, "5.2.13")
        self.assertEqual(args.expected_cli_version, "5.2.10")

    def test_default_image_runs_the_released_rust_cli(self):
        dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text()
        source = re.search(
            r"^ADD https://github\.com/cristiancmoises/zupt\.git#([a-f0-9]{40}) /src/$",
            dockerfile,
            re.MULTILINE,
        )
        if source is None:
            self.fail("Missing immutable Rust source commit")
        # The v5.2.12 release tag points to this commit.
        self.assertEqual(source[1], "b126974e9cd22b267d26eb4ec4aa98b77a038667")
        stages = dockerfile.split("\nFROM ")
        self.assertTrue(stages[-1].startswith("web-runtime AS release\n"))
        release = stages[-1]
        self.assertIn(f'LABEL io.zupt.core.revision="{source[1]}"', release)
        self.assertIn("COPY --from=rust-cli /out/bin/zupt /usr/local/bin/zupt", release)
        self.assertIn("grep -Fx 'zupt 5.2.12 (Rust)' /tmp/version", dockerfile)
