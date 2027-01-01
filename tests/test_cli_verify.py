"""Unit tests for cli.blockshare_cli leaf hashing and manifest chunk size selection."""
import argparse
import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from cli import blockshare_cli as cli
from coordination.merkle import merkle_root
from storage.controller import read_chunks


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _Call:
    def __init__(self, value):
        self._value = value

    def call(self):
        return self._value


class _FakeFileRegistryFunctions:
    def __init__(self, *, latest_version: int, manifest_hash: bytes, expected_root: str):
        self._latest_version = latest_version
        self._manifest_hash = manifest_hash
        self._expected_root = bytes.fromhex(expected_root)
        self.verify_calls = []

    def getFile(self, fid):
        return _Call(("0x0", "sample.bin", self._latest_version, 0, False))

    def getVersion(self, fid, version):
        return _Call((self._expected_root, self._manifest_hash, 0, 0, 0, "0x0"))

    def verifyRoot(self, fid, version, root):
        self.verify_calls.append((fid, version, root))
        return _Call(root == self._expected_root)


class _FakeNodeRegistryFunctions:
    def __init__(self, nodes):
        self._nodes = nodes

    def getNodes(self):
        return _Call(self._nodes)


class _FakeContract:
    def __init__(self, functions):
        self.functions = functions


class ChunkLeavesTests(unittest.TestCase):
    def assert_matches_read_chunks(self, data: bytes, chunk_size: int):
        expected = [_sha256(chunk) for chunk in read_chunks(io.BytesIO(data), chunk_size)]
        self.assertEqual(cli.chunk_leaves(data, chunk_size), expected)

    def test_empty_file_produces_single_empty_leaf(self):
        self.assertEqual(cli.chunk_leaves(b"", 1024), [_sha256(b"")])
        self.assert_matches_read_chunks(b"", 1024)

    def test_exact_multiple_of_chunk_size_has_no_trailing_empty_leaf(self):
        data = b"abcd" * 16
        self.assertEqual(len(cli.chunk_leaves(data, 16)), 4)
        self.assert_matches_read_chunks(data, 16)

    def test_non_multiple_and_smaller_than_chunk_size(self):
        self.assert_matches_read_chunks(b"hello world", 4)
        self.assert_matches_read_chunks(b"tiny", 1024)

    def test_non_positive_chunk_size_raises(self):
        for size in (0, -1):
            with self.subTest(size=size):
                with self.assertRaises(ValueError):
                    cli.chunk_leaves(b"abc", size)


class CmdVerifyTests(unittest.TestCase):
    def test_reads_chunk_size_from_manifest_without_flag(self):
        chunk_size = 256 * 1024
        data = bytes(range(256)) * 2050  # 524,800 bytes -> 3 chunks at 256 KB
        expected_root = merkle_root(cli.chunk_leaves(data, chunk_size))
        manifest = json.dumps({"chunk_size": chunk_size}).encode()
        manifest_hash = hashlib.sha256(manifest).digest()

        registry = _FakeFileRegistryFunctions(
            latest_version=1, manifest_hash=manifest_hash, expected_root=expected_root
        )
        nodes = _FakeNodeRegistryFunctions([
            ("node-a", "127.0.0.1:9101", True, 0),
            ("node-b", "127.0.0.1:9102", False, 0),
        ])
        contracts = {
            "FileRegistry": _FakeContract(registry),
            "NodeRegistry": _FakeContract(nodes),
        }

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.bin"
            path.write_bytes(data)
            args = argparse.Namespace(rpc=None, path=str(path), file_id="0x" + "11" * 32, version=None, chunk_size=None)
            buf = io.StringIO()
            with patch.object(cli, "load_config", return_value={}), \
                 patch.object(cli, "connect", return_value=(None, contracts)), \
                 patch.object(cli, "_fetch_blob", return_value=manifest) as fetch_blob, \
                 redirect_stdout(buf):
                cli.cmd_verify(args)

        fetch_blob.assert_called_once_with(["127.0.0.1:9101"], manifest_hash.hex())
        out = buf.getvalue()
        self.assertIn(f"{chunk_size} bytes", out)
        self.assertIn("manifest", out)
        self.assertIn("VALID", out)

    def test_chunk_size_override_skips_manifest_fetch(self):
        chunk_size_kb = 128
        data = b"x" * (200 * 1024)
        expected_root = merkle_root(cli.chunk_leaves(data, chunk_size_kb * 1024))

        registry = _FakeFileRegistryFunctions(
            latest_version=2, manifest_hash=b"\x00" * 32, expected_root=expected_root
        )
        contracts = {
            "FileRegistry": _FakeContract(registry),
            "NodeRegistry": _FakeContract(_FakeNodeRegistryFunctions([])),
        }

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.bin"
            path.write_bytes(data)
            args = argparse.Namespace(
                rpc=None, path=str(path), file_id="0x" + "22" * 32, version=None, chunk_size=chunk_size_kb
            )
            buf = io.StringIO()
            with patch.object(cli, "load_config", return_value={}), \
                 patch.object(cli, "connect", return_value=(None, contracts)), \
                 patch.object(cli, "_fetch_blob") as fetch_blob, \
                 redirect_stdout(buf):
                cli.cmd_verify(args)

        fetch_blob.assert_not_called()
        out = buf.getvalue()
        self.assertIn(f"{chunk_size_kb * 1024} bytes", out)
        self.assertIn("--chunk-size", out)
        self.assertIn("VALID", out)

    def test_invalid_manifest_chunk_size_exits(self):
        manifest = json.dumps({"chunk_size": 0}).encode()
        manifest_hash = hashlib.sha256(manifest).digest()
        registry = _FakeFileRegistryFunctions(
            latest_version=1, manifest_hash=manifest_hash, expected_root="00" * 32
        )
        contracts = {
            "FileRegistry": _FakeContract(registry),
            "NodeRegistry": _FakeContract(_FakeNodeRegistryFunctions([("node-a", "127.0.0.1:9101", True, 0)])),
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.bin"
            path.write_bytes(b"hello")
            args = argparse.Namespace(rpc=None, path=str(path), file_id="0x" + "33" * 32, version=None, chunk_size=None)
            with patch.object(cli, "load_config", return_value={}), \
                 patch.object(cli, "connect", return_value=(None, contracts)), \
                 patch.object(cli, "_fetch_blob", return_value=manifest):
                with self.assertRaises(SystemExit):
                    cli.cmd_verify(args)
