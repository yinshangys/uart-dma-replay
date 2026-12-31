"""Check release attribution and pinned inputs offline, including after ZIP extraction."""
from hashlib import sha256
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
KERNEL = ROOT / "vendor/FreeRTOS-Kernel"
NOTICES = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf8")


class ReleaseInputs(unittest.TestCase):
    def test_vendored_kernel_matches_manifest(self):
        entries = (KERNEL / "SHA256SUMS").read_text(encoding="ascii").splitlines()
        expected = set()
        for line in entries:
            digest, filename = line.split("  ", 1)
            path = (KERNEL / filename).resolve()
            self.assertTrue(path.is_relative_to(KERNEL))
            self.assertNotIn(path, expected)
            self.assertEqual(sha256(path.read_bytes()).hexdigest(), digest, filename)
            expected.add(path)
        files = {p.resolve() for p in KERNEL.rglob("*")
                 if p.is_file() and p.name not in {"UPSTREAM.md", "SHA256SUMS"}}
        self.assertEqual(files, expected)

    def test_firmware_sources_have_versioned_notices(self):
        manifest = ROOT / "firmware/integration/headers.json"
        deps = json.loads(manifest.read_bytes())
        for component in ("f1rtos", "f1hal", "f1cmsis", "cmsis"):
            entry = deps[component]
            with self.subTest(component=component):
                self.assertIn(f"{entry['repository']}/tree/{entry['commit']}", NOTICES)
        self.assertIn((KERNEL / "LICENSE.md").read_text(encoding="ascii").strip(), NOTICES)
        self.assertIn("Copyright (C) 2021 Amazon.com, Inc. or its affiliates.", NOTICES)
        self.assertIn("Copyright 2016 STMicroelectronics.", NOTICES)
        self.assertIn("Copyright (c) Zig contributors", NOTICES)
        self.assertIn("END OF TERMS AND CONDITIONS", NOTICES)

    def test_compiler_checks_do_not_mix_test_doubles_with_sdk_headers(self):
        from firmware.integration import check_headers
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        with TemporaryDirectory() as folder:
            cache = Path(folder) / "cache"
            out = Path(folder) / "checked"
            spec = {"f1hal": {"repository": "example/sdk", "commit": "0" * 40,
                              "include": "Inc/", "sha256": {"uart.h": sha256(b"ok").hexdigest()}}}
            header = cache / "f1hal/uart.h"
            header.parent.mkdir(parents=True)
            header.write_bytes(b"ok")
            extra = header.with_name("shadow.h")
            extra.write_bytes(b"unexpected")
            with patch.object(check_headers, "PINNED", spec), patch.object(check_headers, "urlopen") as fetch:
                check_headers.prepare(cache, out, fetch=False)
                self.assertEqual((out / "f1hal/uart.h").read_bytes(), b"ok")
                self.assertFalse((out / "f1hal/shadow.h").exists())
                header.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    check_headers.prepare(cache, out, fetch=True)
                header.unlink()
                with self.assertRaises(FileNotFoundError):
                    check_headers.prepare(cache, out, fetch=False)
                fetch.assert_not_called()
