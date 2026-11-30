import asyncio
import math
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from storage_node.client import NodeClient
from storage_node.protocol import Frame, Op, Status, encode, read_frame
from storage_node.server import StorageNode
from .cluster import CLUSTER_KEY, free_port


class NodeShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.node = StorageNode("shutdown", self.tmp.name, host="127.0.0.1", port=free_port(),
                                udp_port=free_port(), http_port=free_port(), cluster_key=CLUSTER_KEY,
                                heartbeat_interval=0.05, shutdown_grace_s=0.2)
        self.clients = []
        await self.node.start()

    async def asyncTearDown(self):
        for writer in self.clients:
            writer.close()
            try:
                await writer.wait_closed()
            except (ConnectionError, OSError):
                pass
        await self.node.stop()
        self.tmp.cleanup()

    async def connect(self, port):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        self.clients.append(writer)
        return reader, writer

    async def stopping(self):
        while not self.node._stopping:
            await asyncio.sleep(0)

    async def assert_closed(self, reader):
        try:
            self.assertEqual(await asyncio.wait_for(reader.read(1), 1), b"")
        except ConnectionResetError:
            pass  # Forced shutdown may reset a connection with unread bytes.

    async def test_current_request_finishes_but_next_pipelined_request_is_not_started(self):
        entered, release = asyncio.Event(), asyncio.Event()
        original = self.node.dispatch
        calls = []

        async def dispatch(frame):
            calls.append(frame.request_id)
            entered.set()
            await release.wait()
            return await original(frame)

        reader, writer = await self.connect(self.node.port)
        with patch.object(self.node, "dispatch", side_effect=dispatch):
            writer.write(encode(Frame(opcode=Op.PING, request_id=1)) +
                         encode(Frame(opcode=Op.PING, request_id=2)))
            await writer.drain()
            await asyncio.wait_for(entered.wait(), 1)
            stop = asyncio.create_task(self.node.stop())
            await self.stopping()
            release.set()
            response = await asyncio.wait_for(read_frame(reader), 1)
            self.assertEqual((response.status, response.request_id), (Status.OK, 1))
            await asyncio.wait_for(stop, 1)
        await self.assert_closed(reader)
        self.assertEqual(calls, [1])
        self.assertFalse(self.node._connections)

    async def test_stalled_bsp_and_http_handlers_are_closed_after_grace(self):
        readers = []
        for port, partial in ((self.node.port, b"BSP1"), (self.node.http_port, b"GET /health")):
            reader, writer = await self.connect(port)
            readers.append(reader)
            writer.write(partial)
            await writer.drain()
        await asyncio.wait_for(self.node.stop(), 1)
        for reader in readers:
            await self.assert_closed(reader)
        self.assertFalse(self.node._connections)
        self.assertTrue(self.node.udp_transport.is_closing())
        self.assertFalse(self.node._tasks)

    async def test_http_request_can_finish_during_grace(self):
        reader, writer = await self.connect(self.node.http_port)
        writer.write(b"GET /health HTTP/1.1\r\n")
        await writer.drain()
        stop = asyncio.create_task(self.node.stop())
        await self.stopping()
        writer.write(b"Host: localhost\r\n\r\n")
        await writer.drain()
        response = await asyncio.wait_for(reader.read(), 1)
        self.assertTrue(response.startswith(b"HTTP/1.1 200 OK\r\n"))
        self.assertIn(b'"healthy": true', response)
        await asyncio.wait_for(stop, 1)
        self.assertFalse(self.node._connections)

    async def test_shutdown_refuses_new_connections_and_can_be_called_repeatedly(self):
        await asyncio.gather(self.node.stop(), self.node.stop())
        await self.node.stop()
        for port in (self.node.port, self.node.http_port):
            with self.assertRaises(OSError):
                await asyncio.open_connection("127.0.0.1", port)

    async def test_request_exceeding_grace_is_cancelled(self):
        entered, cancelled = asyncio.Event(), asyncio.Event()

        async def dispatch(frame):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        reader, writer = await self.connect(self.node.port)
        with patch.object(self.node, "dispatch", side_effect=dispatch):
            writer.write(encode(Frame(opcode=Op.PING)))
            await writer.drain()
            await asyncio.wait_for(entered.wait(), 1)
            await asyncio.wait_for(self.node.stop(), 1)
        self.assertTrue(cancelled.is_set())
        await self.assert_closed(reader)

    async def test_zero_grace_and_cancelled_stop_caller_still_clean_up(self):
        self.node.shutdown_grace_s = 0
        reader, _ = await self.connect(self.node.port)
        stop = asyncio.create_task(self.node.stop())
        await self.stopping()
        stop.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await stop
        await asyncio.wait_for(self.node.stop(), 1)
        await self.assert_closed(reader)
        self.assertFalse(self.node._connections)

    async def test_invalid_grace_is_rejected(self):
        for value in (-1, math.inf, math.nan):
            with self.assertRaises(ValueError):
                StorageNode("invalid", self.tmp.name, shutdown_grace_s=value)


@unittest.skipIf(sys.platform == "win32", "POSIX signal handlers")
class NodeShutdownSignalTests(unittest.TestCase):
    def test_cli_stops_cleanly_on_sigterm_and_sigint(self):
        root = Path(__file__).resolve().parents[1]
        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signal=sig), tempfile.TemporaryDirectory() as tmp:
                port = free_port()
                with subprocess.Popen([sys.executable, "-m", "storage_node", "--host", "127.0.0.1",
                                       "--port", str(port), "--udp-port", str(free_port()),
                                       "--data-dir", tmp, "--shutdown-grace", "0.1"], cwd=root,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
                    try:
                        deadline = time.monotonic() + 5
                        while True:
                            try:
                                NodeClient(f"127.0.0.1:{port}", timeout=0.2).ping()
                                break
                            except Exception:
                                if process.poll() is not None or time.monotonic() >= deadline:
                                    self.fail("storage node did not start")
                                time.sleep(0.02)
                        with socket.create_connection(("127.0.0.1", port), timeout=2) as sock:
                            sock.sendall(b"BSP1")
                            process.send_signal(sig)
                            _, stderr = process.communicate(timeout=3)
                            self.assertEqual(process.returncode, 0, stderr.decode())
                            self.assertNotIn(b"Task was destroyed", stderr)
                    finally:
                        if process.poll() is None:
                            process.kill()
                            process.communicate()
