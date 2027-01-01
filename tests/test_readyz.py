"""Tests for the /healthz liveness and /readyz readiness endpoints."""
import socket
import threading
import time
from unittest.mock import MagicMock, patch

from django.db import OperationalError
from django.test import TestCase, override_settings

from core.models import SystemConfig
from storage.models import StorageNode


class ReadyzTests(TestCase):
    def _create_nodes(self, statuses):
        for i, status in enumerate(statuses):
            StorageNode.objects.create(
                node_id=f"node-{i}", host="127.0.0.1", port=9100 + i, status=status
            )

    def test_healthz_is_unchanged(self):
        resp = self.client.get("/healthz")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"status": "ok"})

    def test_readyz_returns_200_in_conventional_mode_without_calling_chain(self):
        cfg = SystemConfig.get()
        cfg.replication_factor = 2
        cfg.blockchain_enabled = False
        cfg.save()
        self._create_nodes([StorageNode.STATUS_UP, StorageNode.STATUS_UP, StorageNode.STATUS_DOWN])

        with patch("blockshare.urls.requests.post") as mock_post:
            resp = self.client.get("/readyz")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {
            "status": "ok",
            "checks": {
                "database": {"ok": True},
                "storage_nodes": {"ok": True, "up": 2, "required": 2},
                "blockchain": {"ok": True, "enabled": False},
            },
        })
        mock_post.assert_not_called()

    def test_readyz_returns_503_when_fewer_nodes_up_than_replication_factor(self):
        cfg = SystemConfig.get()
        cfg.replication_factor = 2
        cfg.blockchain_enabled = False
        cfg.save()
        self._create_nodes([StorageNode.STATUS_UP, StorageNode.STATUS_DOWN, StorageNode.STATUS_UNKNOWN])

        resp = self.client.get("/readyz")

        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json(), {
            "status": "error",
            "checks": {
                "database": {"ok": True},
                "storage_nodes": {"ok": False, "up": 1, "required": 2},
                "blockchain": {"ok": True, "enabled": False},
            },
        })

    def test_readyz_returns_503_when_database_fails_without_leaking_details(self):
        with patch("blockshare.urls.connection.cursor", side_effect=OperationalError("secret-db-host:5432")):
            resp = self.client.get("/readyz")

        self.assertEqual(resp.status_code, 503)
        body = resp.json()
        self.assertEqual(body, {
            "status": "error",
            "checks": {
                "database": {"ok": False},
                "storage_nodes": {"ok": False},
                "blockchain": {"ok": False, "enabled": None},
            },
        })
        self.assertNotIn("secret-db-host", resp.content.decode())

    def test_readyz_returns_200_with_block_number_when_chain_mode_healthy(self):
        cfg = SystemConfig.get()
        cfg.replication_factor = 1
        cfg.blockchain_enabled = True
        cfg.save()
        self._create_nodes([StorageNode.STATUS_UP])

        fake_resp = MagicMock()
        fake_resp.json.return_value = {"jsonrpc": "2.0", "id": 1, "result": hex(1234)}
        with patch("blockshare.urls.requests.post", return_value=fake_resp) as mock_post:
            resp = self.client.get("/readyz")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {
            "status": "ok",
            "checks": {
                "database": {"ok": True},
                "storage_nodes": {"ok": True, "up": 1, "required": 1},
                "blockchain": {"ok": True, "enabled": True, "block": 1234},
            },
        })
        mock_post.assert_called_once()
        _, kwargs = mock_post.call_args
        self.assertEqual(kwargs["timeout"], (0.4, 0.4))
        self.assertEqual(kwargs["json"]["method"], "eth_blockNumber")

    def test_readyz_returns_503_quickly_when_chain_hangs_without_leaking_url(self):
        cfg = SystemConfig.get()
        cfg.replication_factor = 1
        cfg.blockchain_enabled = True
        cfg.save()
        self._create_nodes([StorageNode.STATUS_UP])

        # Local TCP server that accepts a connection and never sends a response.
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        accepted = []
        stop = threading.Event()

        def hold_connection():
            server.settimeout(2.0)
            try:
                conn, _ = server.accept()
                accepted.append(conn)
                stop.wait(2.0)
            except OSError:
                pass

        thread = threading.Thread(target=hold_connection, daemon=True)
        thread.start()
        try:
            rpc_url = f"http://127.0.0.1:{port}/secret-api-key"
            with override_settings(BLOCKCHAIN_RPC_URL=rpc_url):
                start = time.monotonic()
                resp = self.client.get("/readyz")
                elapsed = time.monotonic() - start
        finally:
            stop.set()
            for conn in accepted:
                conn.close()
            server.close()
            thread.join(timeout=2.0)

        self.assertEqual(resp.status_code, 503)
        self.assertLess(elapsed, 1.0)
        self.assertEqual(resp.json(), {
            "status": "error",
            "checks": {
                "database": {"ok": True},
                "storage_nodes": {"ok": True, "up": 1, "required": 1},
                "blockchain": {"ok": False, "enabled": True},
            },
        })
        self.assertNotIn("secret-api-key", resp.content.decode())
        self.assertNotIn("127.0.0.1", resp.content.decode())

    def test_readyz_returns_503_on_jsonrpc_error(self):
        cfg = SystemConfig.get()
        cfg.replication_factor = 1
        cfg.blockchain_enabled = True
        cfg.save()
        self._create_nodes([StorageNode.STATUS_UP])

        fake_resp = MagicMock()
        fake_resp.json.return_value = {"jsonrpc": "2.0", "id": 1, "error": {"message": "internal node secret"}}
        with patch("blockshare.urls.requests.post", return_value=fake_resp):
            resp = self.client.get("/readyz")

        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json()["checks"]["blockchain"], {"ok": False, "enabled": True})
        self.assertNotIn("internal node secret", resp.content.decode())

    def test_readyz_rejects_post(self):
        resp = self.client.post("/readyz")
        self.assertEqual(resp.status_code, 405)
