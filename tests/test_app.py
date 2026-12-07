# SPDX-License-Identifier: AGPL-3.0-or-later

import io
import os
import re
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from werkzeug.test import EnvironBuilder

import app as zupt_web


class CountingInput(io.BytesIO):
    """Count bytes actually consumed through either WSGI stream interface."""

    def __init__(self, value):
        super().__init__(value)
        self.bytes_read = 0

    def read(self, size: int | None = -1):
        value = super().read(size)
        self.bytes_read += len(value)
        return value

    def readinto(self, buffer):
        count = super().readinto(buffer)
        self.bytes_read += count
        return count


class ZuptWebTestCase(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.previous_workdir = zupt_web.WORKDIR
        self.previous_version_cache = zupt_web._VERSION_CACHE
        self.previous_version_ok = zupt_web._VERSION_OK
        zupt_web.WORKDIR = Path(self.tempdir.name)
        zupt_web._rate.clear()
        zupt_web._VERSION_CACHE = "zupt 5.2.10 (format v1.6, VaptVupt 2.65.13)"
        zupt_web._VERSION_OK = True
        zupt_web.app.config.update(TESTING=True)
        self.client = zupt_web.app.test_client()

    def tearDown(self):
        zupt_web.WORKDIR = self.previous_workdir
        zupt_web._VERSION_CACHE = self.previous_version_cache
        zupt_web._VERSION_OK = self.previous_version_ok
        self.tempdir.cleanup()

    def csrf(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        cookie = self.client.get_cookie("csrf_token")
        if cookie is None:
            self.fail("CSRF cookie is missing")
        return cookie.value

    def post_counted_form(
        self,
        token,
        size,
        *,
        content_type="application/x-www-form-urlencoded",
        length_kind="known",
        terminated=False,
    ):
        prefix = f"csrf_token={token}&padding=".encode("ascii")
        self.assertGreaterEqual(size, len(prefix))
        stream = CountingInput(prefix + b"x" * (size - len(prefix)))
        builder = EnvironBuilder(
            path="/",
            method="POST",
            input_stream=stream,
            content_type=content_type,
        )
        try:
            environ = builder.get_environ()
            if length_kind == "absent":
                environ.pop("CONTENT_LENGTH", None)
            elif length_kind == "empty":
                environ["CONTENT_LENGTH"] = ""
            if terminated:
                environ["wsgi.input_terminated"] = True
            else:
                environ.pop("wsgi.input_terminated", None)
            # A Request preserves absent framing; rebuilding an environ can
            # infer Content-Length from this deliberately seekable test stream.
            response = self.client.open(zupt_web.app.request_class(environ))
        finally:
            builder.close()
        return response, stream

    def test_urlencoded_form_budget_preserves_boundaries_and_configuration(self):
        token = self.csrf()
        budget = 256
        original = {
            key: zupt_web.app.config[key]
            for key in ("MAX_FORM_MEMORY_SIZE", "MAX_CONTENT_LENGTH")
        }
        cases = (
            (
                "at_form_limit",
                budget,
                original["MAX_CONTENT_LENGTH"],
                budget,
                False,
                405,
            ),
            (
                "over_form_limit",
                budget,
                original["MAX_CONTENT_LENGTH"],
                budget + 1,
                False,
                413,
            ),
            (
                "charset_parameter",
                budget,
                original["MAX_CONTENT_LENGTH"],
                budget + 1,
                True,
                413,
            ),
            ("smaller_global", budget, 128, 129, False, 413),
            ("zero_global", budget, 0, budget, False, 413),
            ("unlimited_global", budget, None, budget + 1, False, 413),
            ("unlimited_form", None, 128, 129, False, 413),
            ("unlimited_form_and_global", None, None, budget + 1, False, 405),
            ("zero_form", 0, original["MAX_CONTENT_LENGTH"], budget, False, 413),
        )
        for name, form_limit, upload_limit, size, charset, expected in cases:
            limits = {
                "MAX_FORM_MEMORY_SIZE": form_limit,
                "MAX_CONTENT_LENGTH": upload_limit,
            }
            mime = "application/x-www-form-urlencoded"
            if charset:
                mime += "; charset=UTF-8"
            with (
                self.subTest(case=name),
                mock.patch.dict(zupt_web.app.config, limits),
                mock.patch.object(zupt_web, "run_zupt") as runner,
            ):
                response, stream = self.post_counted_form(
                    token, size, content_type=mime
                )
                response.close()
                # POST / is intentionally unsupported. A 405 proves CSRF/form
                # processing accepted the body without invoking a work route.
                self.assertEqual(response.status_code, expected)
                self.assertEqual(stream.bytes_read, 0 if expected == 413 else size)
                runner.assert_not_called()
                self.assertEqual(list(zupt_web.WORKDIR.iterdir()), [])
                self.assertEqual(
                    {key: zupt_web.app.config[key] for key in limits}, limits
                )
            self.assertEqual(
                {key: zupt_web.app.config[key] for key in original}, original
            )

    def test_urlencoded_unknown_length_is_bounded_or_fails_closed(self):
        token = self.csrf()
        budget = 256
        original = {
            key: zupt_web.app.config[key]
            for key in ("MAX_FORM_MEMORY_SIZE", "MAX_CONTENT_LENGTH")
        }
        limits = {**original, "MAX_FORM_MEMORY_SIZE": budget}
        for length_kind in ("absent", "empty"):
            for terminated, size, expected in (
                (True, budget - 1, 405),
                (True, budget, 413),
                (True, budget + 1, 413),
                (False, budget + 1, 403),
            ):
                with (
                    self.subTest(length=length_kind, terminated=terminated, size=size),
                    mock.patch.dict(zupt_web.app.config, limits),
                    mock.patch.object(zupt_web, "run_zupt") as runner,
                ):
                    response, stream = self.post_counted_form(
                        token, size, length_kind=length_kind, terminated=terminated
                    )
                    response.close()
                    self.assertEqual(response.status_code, expected)
                    self.assertLessEqual(stream.bytes_read, budget if terminated else 0)
                    if expected == 405:
                        self.assertEqual(stream.bytes_read, size)
                    runner.assert_not_called()
                    self.assertEqual(list(zupt_web.WORKDIR.iterdir()), [])
                    self.assertEqual(
                        {key: zupt_web.app.config[key] for key in limits}, limits
                    )
                self.assertEqual(
                    {key: zupt_web.app.config[key] for key in original}, original
                )

    def test_multipart_file_and_nonfile_field_keep_distinct_budgets(self):
        token = self.csrf()
        budget = 500_000
        original = {
            key: zupt_web.app.config[key]
            for key in ("MAX_FORM_MEMORY_SIZE", "MAX_CONTENT_LENGTH")
        }
        self.assertEqual(original["MAX_FORM_MEMORY_SIZE"], budget)
        self.assertEqual(original["MAX_CONTENT_LENGTH"], 512 * 1024 * 1024)

        def fake_run(args, timeout=600, input_data=None, cwd=None):
            Path(args[-3]).write_bytes(b"archive")
            return 0, "ok", ""

        with mock.patch.object(zupt_web, "run_zupt", side_effect=fake_run) as runner:
            response = self.client.post(
                "/compress",
                data={
                    "csrf_token": token,
                    "password": "fixture-password",
                    "level": "9",
                    "codec": "vv",
                    "file": (io.BytesIO(b"x" * (budget + 1)), "payload.txt"),
                },
                content_type="multipart/form-data",
            )
            try:
                self.assertEqual(response.status_code, 200)
                runner.assert_called_once()
            finally:
                response.close()
        self.assertEqual(list(zupt_web.WORKDIR.iterdir()), [])

        with mock.patch.object(zupt_web, "run_zupt") as runner:
            response = self.client.post(
                "/compress",
                data={
                    "csrf_token": token,
                    "padding": "x" * (budget + 1),
                    "file": (io.BytesIO(b"payload"), "payload.txt"),
                },
                content_type="multipart/form-data",
            )
            response.close()
            self.assertEqual(response.status_code, 413)
            runner.assert_not_called()
        self.assertEqual(list(zupt_web.WORKDIR.iterdir()), [])
        self.assertEqual({key: zupt_web.app.config[key] for key in original}, original)

    def test_health_and_security_headers(self):
        response = self.client.get("/healthz")
        self.assertEqual(
            response.get_json(),
            {
                "ok": True,
                "service": "zupt-web",
                "version": "5.2.14",
            },
        )
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        csp = response.headers["Content-Security-Policy"]
        self.assertIn("default-src 'none'", csp)
        self.assertNotIn("fonts.googleapis.com", csp)

    def test_version_is_readiness_not_false_success(self):
        zupt_web._VERSION_CACHE = None
        zupt_web._VERSION_OK = False
        with mock.patch.object(zupt_web, "run_zupt", return_value=(-1, "", "missing")):
            response = self.client.get("/version")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.get_json(),
            {
                "ok": False,
                "version": "zupt (offline)",
            },
        )

    def test_index_uses_only_current_supported_modes(self):
        response = self.client.get("/")
        body = response.get_data(as_text=True)
        self.assertIn("ZUPT CLI", body)
        self.assertIn(zupt_web.APP_VERSION, body)
        self.assertIn("VaptVupt 2.65.13", body)  # codec name is intentional
        self.assertNotIn('action="/keygen-sdk"', body)
        self.assertNotIn('name="pq_sdk_key"', body)
        self.assertNotIn("fonts.googleapis.com", body)
        self.assertEqual(self.client.get("/keygen-sdk").status_code, 404)

    def test_rust_ui_describes_generated_keys_and_legacy_restore(self):
        zupt_web._VERSION_CACHE = "zupt 5.2.11 (Rust)"
        home = self.client.get("/").get_data(as_text=True)
        self.assertIn("ML-KEM-1024", home)
        self.assertIn("ML-KEM-768 archive?", home)
        self.assertIn("HKDF-SHA512", home)
        self.assertIn("Argon2id", home)
        self.assertNotIn("require the retired SDK reader", home)
        self.assertEqual(zupt_web.compatibility_hint("Argon2id"), "Argon2id")
        token = self.csrf()
        with mock.patch.object(zupt_web, "run_zupt", return_value=(0, "", "")):
            for route in ("/keygen", "/keygen-pqonly"):
                result = self.client.post(route, data={"csrf_token": token})
                self.assertIn("ML-KEM-1024 v2", result.get_data(as_text=True))

    def test_csrf_is_required(self):
        response = self.client.post("/compress", data={})
        self.assertEqual(response.status_code, 403)

    def test_non_ascii_csrf_is_rejected_before_cli(self):
        token = self.csrf()
        for cookie, submitted, expected in (
            (token, token, 200),
            (token, "é", 403),
            ("é", "é", 403),
            ("é", token, 403),
        ):
            with (
                self.subTest(
                    cookie_ascii=cookie.isascii(), form_ascii=submitted.isascii()
                ),
                mock.patch.dict(zupt_web.app.config, PROPAGATE_EXCEPTIONS=False),
                mock.patch.object(zupt_web, "run_zupt") as runner,
            ):
                self.client.set_cookie("csrf_token", cookie)
                response = self.client.post("/compress", data={"csrf_token": submitted})
                response.close()
                self.assertEqual(response.status_code, expected)
                runner.assert_not_called()
                self.assertEqual(list(zupt_web.WORKDIR.iterdir()), [])

    def test_secure_csrf_cookie_can_be_required_behind_proxy(self):
        previous = zupt_web.COOKIE_SECURE
        zupt_web.COOKIE_SECURE = True
        try:
            response = self.client.get("/")
        finally:
            zupt_web.COOKIE_SECURE = previous
        cookie = response.headers.get("Set-Cookie", "")
        self.assertIn("Secure", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)

    def test_environment_prefers_zupt_and_falls_back(self):
        with mock.patch.dict(
            os.environ,
            {
                "ZUPT_BIN": "/canonical/zupt",
                "VAPTVUPT_BIN": "/compat/vaptvupt",
            },
            clear=True,
        ):
            self.assertEqual(zupt_web.env("BIN"), "/canonical/zupt")
        with mock.patch.dict(
            os.environ,
            {
                "VAPTVUPT_BIN": "/compat/vaptvupt",
            },
            clear=True,
        ):
            self.assertEqual(zupt_web.env("BIN"), "/compat/vaptvupt")

    def test_workdir_rejects_symlinks_and_shared_permissions(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            target = root / "target"
            target.mkdir(mode=0o700)
            link = root / "link"
            link.symlink_to(target, target_is_directory=True)
            with (
                mock.patch.dict(os.environ, {"ZUPT_WORKDIR": str(link)}),
                self.assertRaisesRegex(RuntimeError, "not a symlink"),
            ):
                zupt_web.private_workdir()

            shared = root / "shared"
            shared.mkdir(mode=0o700)
            shared.chmod(0o750)
            with (
                mock.patch.dict(os.environ, {"ZUPT_WORKDIR": str(shared)}),
                self.assertRaisesRegex(RuntimeError, "group or other"),
            ):
                zupt_web.private_workdir()

    def test_password_validation_is_byte_accurate(self):
        self.assertIsNone(zupt_web._password_error("  -leading and spaced  "))
        self.assertIn("line-break", zupt_web._password_error("bad\nvalue") or "")
        self.assertIn("255-byte", zupt_web._password_error("é" * 128) or "")

    def test_compress_sends_password_over_fd_not_argv(self):
        token = self.csrf()
        calls = []
        secret = "  -exact password  "

        def fake_run(args, timeout=600, input_data=None, cwd=None):
            calls.append((list(args), timeout, input_data, cwd))
            Path(args[-3]).write_bytes(b"archive")
            return 0, "ok", ""

        with mock.patch.object(zupt_web, "run_zupt", side_effect=fake_run):
            response = self.client.post(
                "/compress",
                data={
                    "csrf_token": token,
                    "password": secret,
                    "level": "9",
                    "codec": "vv",
                    "file": (io.BytesIO(b"payload"), "-payload.txt"),
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 200)
        args, _, input_data, cwd = calls[0]
        self.assertIn("--pass-fd", args)
        self.assertEqual(args[args.index("--pass-fd") + 1], "0")
        self.assertIn("--vv", args)
        self.assertIn("9", args)
        self.assertNotIn(secret, args)
        self.assertEqual(input_data, secret + "\n")
        self.assertEqual(Path(cwd).name, "in")
        self.assertEqual(args[-2:], ["--", "-payload.txt"])
        response.close()
        self.assertEqual(list(zupt_web.WORKDIR.iterdir()), [])

    def test_compress_rejects_solid_plus_dedup(self):
        token = self.csrf()
        with mock.patch.object(zupt_web, "run_zupt") as runner:
            response = self.client.post(
                "/compress",
                data={
                    "csrf_token": token,
                    "solid": "on",
                    "dedup": "on",
                    "file": (io.BytesIO(b"payload"), "payload.txt"),
                },
                content_type="multipart/form-data",
            )
        self.assertIn("cannot be combined", response.get_data(as_text=True))
        runner.assert_not_called()

    def test_compress_rejects_multiple_credentials(self):
        token = self.csrf()
        with mock.patch.object(zupt_web, "run_zupt") as runner:
            response = self.client.post(
                "/compress",
                data={
                    "csrf_token": token,
                    "password": "secret",
                    "pq_key": (io.BytesIO(b"key"), "public.key"),
                    "file": (io.BytesIO(b"payload"), "payload.txt"),
                },
                content_type="multipart/form-data",
            )
        self.assertIn("Choose ONE", response.get_data(as_text=True))
        runner.assert_not_called()

    def test_verify_accepts_hybrid_private_key(self):
        token = self.csrf()
        calls = []

        def fake_run(args, timeout=600, input_data=None):
            calls.append((list(args), input_data))
            return 0, "Archive OK", ""

        with mock.patch.object(zupt_web, "run_zupt", side_effect=fake_run):
            response = self.client.post(
                "/test-archive",
                data={
                    "csrf_token": token,
                    "archive": (io.BytesIO(b"archive"), "backup.zupt"),
                    "pq_key": (io.BytesIO(b"key"), "private.key"),
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 200)
        args, input_data = calls[0]
        self.assertEqual(args[0], "test")
        self.assertIn("--pq", args)
        self.assertIsNone(input_data)
        self.assertIn("Archive OK", response.get_data(as_text=True))

    def test_extract_packages_multiple_regular_files(self):
        token = self.csrf()

        def fake_run(args, timeout=600, input_data=None):
            outdir = Path(args[args.index("-o") + 1])
            (outdir / "one.txt").write_text("one", encoding="utf-8")
            nested = outdir / "nested"
            nested.mkdir()
            (nested / "two.txt").write_text("two", encoding="utf-8")
            return 0, "", ""

        with mock.patch.object(zupt_web, "run_zupt", side_effect=fake_run):
            response = self.client.post(
                "/extract",
                data={
                    "csrf_token": token,
                    "archive": (io.BytesIO(b"archive"), "backup.zupt"),
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 200)
        with tarfile.open(fileobj=io.BytesIO(response.data), mode="r:gz") as archive:
            self.assertEqual(sorted(archive.getnames()), ["nested/two.txt", "one.txt"])
        response.close()
        self.assertEqual(list(zupt_web.WORKDIR.iterdir()), [])

    def test_keygen_download_names_are_zupt(self):
        token = self.csrf()

        def fake_run(args, timeout=600, input_data=None):
            Path(args[args.index("-o") + 1]).write_bytes(b"key")
            return 0, "", ""

        with mock.patch.object(zupt_web, "run_zupt", side_effect=fake_run):
            response = self.client.post("/keygen", data={"csrf_token": token})

        body = response.get_data(as_text=True)
        self.assertIn("zupt_private.key", body)
        self.assertIn("zupt_public.key", body)
        match = re.search(r"/download-key/([a-f0-9]+)/private", body)
        if match is None:
            self.fail("Private key download link is missing")
        self.assertEqual(len(match.group(1)), 32)
        self.assertEqual(
            self.client.get("/download-key/not-a-capability/private").status_code, 404
        )
        download = self.client.get(match.group(0))
        self.assertIn(
            "filename=zupt_private.key", download.headers["Content-Disposition"]
        )
        self.assertIn("no-store", download.headers["Cache-Control"])
        download.close()

        job_dir = zupt_web.WORKDIR / match.group(1)
        expired = time.time() - zupt_web.MAX_KEY_AGE - 1
        os.utime(job_dir, (expired, expired))
        self.assertEqual(self.client.get(match.group(0)).status_code, 404)
        self.assertFalse(job_dir.exists())

    def test_safe_filename_rejects_directory_components(self):
        self.assertEqual(zupt_web.safe_filename("."), "file")
        self.assertEqual(zupt_web.safe_filename(".."), "file")

    def test_sdk_compatibility_error_has_migration_hint(self):
        message = zupt_web.compatibility_hint(
            "Error: this build has no libvuptsdk support for Argon2id"
        )
        self.assertIn("v5.2.1", message)
        self.assertIn("MIGRATION.md", message)


if __name__ == "__main__":
    unittest.main()
