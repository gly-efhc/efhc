from unittest import TestCase
from unittest.mock import MagicMock, patch

from bridge import control_plane
from bridge.build_environment import (PUBLIC_PREFLIGHT, START, STATE_READ, WORKER,
                                      build_environment, validate)


class BuildEnvironmentTest(TestCase):
    def test_status_is_closed_and_bounded(self):
        self.assertEqual(validate(b"READY 2.5.0 25000000000 PUBLIC_READY\n"),
                         "READY 2.5.0 25000000000 PUBLIC_READY")
        for invalid in (b"READY 2.5.0 30000000000 PUBLIC_READY\n",
                        b"READY 2.5.0 25000000000 OTHER\n", b"secret"):
            with self.assertRaises(ValueError):
                validate(invalid)

    def test_only_fixed_pinned_ssh_command_and_no_private_clone(self):
        pin = "SHA256:" + "a" * 43
        with patch.object(control_plane, "verified_bootstrap_identity"), \
                patch.object(control_plane, "scan_host_key", return_value=(pin, b"public\n")), \
                patch.object(control_plane, "bootstrap_ssh_argv", return_value=["ssh", "old"]), \
                patch.object(control_plane, "bootstrap_ssh_read", return_value=b"NOT_STARTED\n") as run:
            self.assertEqual(build_environment(pin, "192.0.2.1", pin,
                                              "build-prepare-status", control_plane),
                             "BRIDGE_BUILD_PREPARE_STATUS NOT_STARTED")
            self.assertIn("NOT_STARTED", run.call_args.args[0][-1])
            with self.assertRaises(control_plane.Invalid):
                build_environment(pin, "192.0.2.1", pin, "arbitrary", control_plane)
            self.assertEqual(run.call_count, 1)
        self.assertNotIn("EFHC-Project/EFHC", PUBLIC_PREFLIGHT)
        self.assertIn("NoNewPrivileges=yes", WORKER)
        self.assertIn("MemoryMax=3G", WORKER)
        self.assertIn("CPUQuota=200%", WORKER)
        self.assertIn("nodev,nosuid", WORKER)
        self.assertIn("InaccessiblePaths=-/run/docker.sock", WORKER)
        self.assertIn("24G", WORKER)
        self.assertNotIn("authorized_keys", START)
        self.assertNotIn("mkdir", STATE_READ)
