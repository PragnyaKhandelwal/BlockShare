"""PATCH /api/system/ validates the whole request before applying any of it (issue #30)."""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TransactionTestCase
from rest_framework.test import APIClient

from coordination.eth import ChainUnavailable
from core.models import SystemConfig

URL = "/api/system/"
DEFAULTS = {"blockchain_enabled": False, "chunk_size": 1024 * 1024, "replication_factor": 2, "auto_repair": True}


class SystemSettingsApiTests(TransactionTestCase):
    """Needs no storage cluster or chain: chain access is mocked where a request would reach it."""

    def setUp(self):
        SystemConfig.objects.update_or_create(pk=1, defaults=DEFAULTS)
        User = get_user_model()
        self.admin = User.objects.create_user("admin", password="pw-admin-123", is_staff=True)
        self.alice = User.objects.create_user("alice", password="pw-alice-123")
        self.api = APIClient()
        self.api.force_authenticate(self.admin)

    def send(self, data):
        return self.api.patch(URL, data, format="json")

    def assertUnchanged(self):
        config = SystemConfig.get()
        for field, value in DEFAULTS.items():
            self.assertEqual(getattr(config, field), value, field)
        self.assertIsNone(config.mode_changed_at)

    def test_non_numeric_chunk_size_is_400_not_503(self):
        r = self.send({"chunk_size": "abc"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("chunk_size", r.json())
        self.assertUnchanged()

    def test_out_of_range_values_are_rejected_not_clamped(self):
        cases = [
            ("chunk_size", 65535), ("chunk_size", 16 * 1024 * 1024 + 1), ("chunk_size", 0),
            ("replication_factor", 0), ("replication_factor", 6), ("replication_factor", 99),
            ("auto_repair", "maybe"),
        ]
        for field, value in cases:
            with self.subTest(field=field, value=value):
                r = self.send({field: value})
                self.assertEqual(r.status_code, 400)
                self.assertEqual(list(r.json()), [field])
                self.assertUnchanged()

    def test_every_invalid_field_is_reported(self):
        r = self.send({"chunk_size": "abc", "replication_factor": 99, "auto_repair": "maybe"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(set(r.json()), {"chunk_size", "replication_factor", "auto_repair"})
        self.assertUnchanged()

    @patch("coordination.blockchain.ensure_chain_ready", return_value={})
    def test_bad_chunk_size_does_not_switch_blockchain_mode(self, chain_ready):
        r = self.send({"blockchain_enabled": True, "chunk_size": "abc", "replication_factor": 3})
        self.assertEqual(r.status_code, 400)
        self.assertIn("chunk_size", r.json())
        chain_ready.assert_not_called()
        self.assertUnchanged()
        self.assertEqual(SystemConfig.get().mode, SystemConfig.MODE_CONVENTIONAL)

    def test_valid_update_is_applied(self):
        r = self.send({"chunk_size": 64 * 1024, "replication_factor": 5, "auto_repair": False})
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual((data["chunk_size"], data["replication_factor"], data["auto_repair"]), (64 * 1024, 5, False))
        config = SystemConfig.get()
        self.assertEqual((config.chunk_size, config.replication_factor, config.auto_repair), (64 * 1024, 5, False))
        self.assertFalse(config.blockchain_enabled)

        r = self.send({"chunk_size": "16777216", "replication_factor": "1", "auto_repair": "true"})
        self.assertEqual(r.status_code, 200)
        config = SystemConfig.get()
        self.assertEqual((config.chunk_size, config.replication_factor, config.auto_repair), (16 * 1024 * 1024, 1, True))

    def test_partial_update_leaves_other_fields_alone(self):
        r = self.send({"replication_factor": 3})
        self.assertEqual(r.status_code, 200)
        config = SystemConfig.get()
        self.assertEqual((config.chunk_size, config.replication_factor, config.auto_repair), (1024 * 1024, 3, True))

    @patch("coordination.blockchain.ensure_chain_ready", return_value={})
    def test_valid_update_with_blockchain_mode(self, chain_ready):
        r = self.send({"blockchain_enabled": "true", "chunk_size": 128 * 1024})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["mode"], SystemConfig.MODE_BLOCKCHAIN)
        chain_ready.assert_called_once()
        config = SystemConfig.get()
        self.assertTrue(config.blockchain_enabled)
        self.assertEqual(config.chunk_size, 128 * 1024)

    @patch("coordination.blockchain.ensure_chain_ready", side_effect=ChainUnavailable("RPC unreachable"))
    def test_unreachable_chain_is_still_503_and_changes_nothing(self, chain_ready):
        r = self.send({"blockchain_enabled": True, "chunk_size": 128 * 1024})
        self.assertEqual(r.status_code, 503)
        self.assertIn("RPC unreachable", r.json()["detail"])
        self.assertUnchanged()

    def test_non_admin_gets_403(self):
        self.api.force_authenticate(self.alice)
        for data in ({"chunk_size": 128 * 1024}, {"chunk_size": "abc"}):
            with self.subTest(data=data):
                r = self.send(data)
                self.assertEqual(r.status_code, 403)
                self.assertUnchanged()

    def test_get_still_works_for_any_user(self):
        self.api.force_authenticate(self.alice)
        r = self.api.get(URL)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["chunk_size"], 1024 * 1024)
