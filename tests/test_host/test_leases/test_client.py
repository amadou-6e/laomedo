"""Read-only lease health is a prerequisite, never a lease registration."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from laomedo.host.leases.client import LeaseClient


class LeaseReadinessTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name)
        self.info = {
            "pid": os.getpid() + 1,
            "instance": "synthetic-service",
            "port": 19899,
        }
        self.write_health()

    def write_health(self, *, wall="100.0", monotonic="200.0"):
        (self.state / "service.json").write_text(
            json.dumps(self.info), encoding="utf-8"
        )
        (self.state / "service.alive").write_text(wall, encoding="utf-8")
        (self.state / "service.alive.monotonic").write_text(monotonic, encoding="utf-8")

    def check_health(self):
        with (
            patch("laomedo.host.leases.client.time.time", return_value=100.0),
            patch("laomedo.host.leases.client.time.monotonic", return_value=200.0),
        ):
            return LeaseClient.service_info(self.state)

    def test_readiness_retains_record_and_bytes_without_creating_a_lease(self):
        before = {path.name: path.read_bytes() for path in self.state.iterdir()}
        self.assertEqual(self.check_health(), self.info)
        self.assertEqual(
            {path.name: path.read_bytes() for path in self.state.iterdir()}, before
        )
        self.assertFalse((self.state / "leases").exists())
        self.assertFalse((self.state / "pending-leases").exists())

    def test_missing_stale_future_or_nonfinite_health_cannot_establish_readiness(self):
        for wall, monotonic in (
            ("96.0", "200.0"),
            ("100.0", "196.0"),
            ("100.0", "202.0"),
            ("nan", "200.0"),
            ("100.0", "nan"),
            ("inf", "200.0"),
            ("100.0", "-inf"),
        ):
            with self.subTest(wall=wall, monotonic=monotonic):
                self.write_health(wall=wall, monotonic=monotonic)
                with self.assertRaisesRegex(
                    RuntimeError, "^lease_service_unavailable$"
                ):
                    self.check_health()
        self.write_health()
        for name in ("service.json", "service.alive", "service.alive.monotonic"):
            with self.subTest(missing=name):
                (self.state / name).unlink()
                with self.assertRaisesRegex(
                    RuntimeError, "^lease_service_unavailable$"
                ):
                    self.check_health()
                self.write_health()

    def test_same_process_service_cannot_replace_independent_supervision(self):
        self.info["pid"] = os.getpid()
        self.write_health()
        with self.assertRaisesRegex(RuntimeError, "^lease_service_unavailable$"):
            self.check_health()

    def test_incomplete_or_malformed_service_record_is_not_readiness(self):
        valid = self.info.copy()
        for field, value in (
            ("pid", None),
            ("pid", True),
            ("pid", 0),
            ("port", None),
            ("port", False),
            ("port", 0),
            ("port", 65536),
            ("instance", None),
            ("instance", ""),
        ):
            with self.subTest(field=field, value=value):
                self.info = {**valid, field: value}
                self.write_health()
                with self.assertRaisesRegex(
                    RuntimeError, "^lease_service_unavailable$"
                ):
                    self.check_health()
