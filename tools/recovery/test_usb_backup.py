"""usb_backup: resume, double-read check, and a result the guarded tools can load (#284)."""
import hashlib
import json
import tarfile
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import common
import usb_backup

SMALL = 'dev:    size   erasesize  name\nmtd0: 00000040 00040000 "alpha"\nmtd1: 00000020 00040000 "beta"\n'


def fake_read(calls, flaky=None):
    def read(p, path):
        calls.append(p["name"])
        data = (p["name"].encode() * 64)[:p["size"]]
        if flaky and flaky == p["name"] and calls.count(p["name"]) == 2:
            data = b"x" * p["size"]  # second read disagrees
        Path(path).write_bytes(data)
        return True
    return read


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.out = Path(tempfile.mkdtemp())
        self.parts = common.parse_mtd(SMALL)

    def test_backup_is_loadable_by_the_guarded_tools_and_verified_by_two_reads(self):
        calls = []
        sums = usb_backup.write_backup(self.out, self.parts, fake_read(calls), say=lambda *_: None)
        self.assertEqual(calls, ["alpha", "alpha", "beta", "beta"])
        archive = usb_backup.seal(self.out, sums, SMALL)
        table = common.backup_table(self.out)
        self.assertEqual([p["name"] for p in table], ["alpha", "beta"])
        for p in table:
            self.assertEqual(common.sha256_file(p["image"]), p["sha256"])
        want = (self.out / "ARCHIVE.sha256").read_text().split()[0]
        self.assertEqual(want, hashlib.sha256(archive.read_bytes()).hexdigest())
        self.assertFalse((self.out / usb_backup.PARTIAL).exists())
        link = types.SimpleNamespace(connect=Mock())
        with patch.dict(usb_backup.sys.modules, read_by_name=link), \
             patch.object(usb_backup.sys, 'argv', ['usb_backup.py', '--out', str(self.out), '--loader', 'DA.bin']):
            with self.assertRaisesRegex(SystemExit, 'sealed backup'):
                usb_backup.main()
        link.connect.assert_not_called()
        self.assertEqual(want, hashlib.sha256(archive.read_bytes()).hexdigest())

    def test_disagreeing_reads_keep_nothing_for_that_partition(self):
        with self.assertRaisesRegex(RuntimeError, "disagree"):
            usb_backup.write_backup(self.out, self.parts, fake_read([], flaky="beta"), say=lambda *_: None)
        self.assertEqual((self.out / usb_backup.PARTIAL).read_text().count("\n"), 1)  # alpha is kept, beta is not

    def test_rerun_resumes_and_skips_finished_partitions(self):
        with self.assertRaises(RuntimeError):
            usb_backup.write_backup(self.out, self.parts, fake_read([], flaky="beta"), say=lambda *_: None)
        calls = []
        usb_backup.write_backup(self.out, self.parts, fake_read(calls), say=lambda *_: None)
        self.assertEqual(calls, ["beta", "beta"])

    def test_best_effort_partition_is_padded_noted_and_the_run_resumes_after_a_restart(self):
        parts = common.parse_mtd('dev:    size   erasesize  name\nmtd0: 00000040 00040000 "alpha"\nmtd1: 00000040 00040000 "expdb"\nmtd2: 00000040 00040000 "gamma"\n')

        def read(p, path):
            if p["name"] == "expdb":
                Path(path).write_bytes(b"e" * 0x10)  # only the first 16 of 64 bytes come back
                return False
            Path(path).write_bytes(p["name"].encode() * 64)
            Path(path).write_bytes(Path(path).read_bytes()[:p["size"]])
            return True
        with self.assertRaises(usb_backup.NeedsRestart):  # the agent is stuck after the fault: stop, keep what is done
            usb_backup.write_backup(self.out, parts, read, say=lambda *_: None)
        self.assertEqual((self.out / "images" / common.image_name(parts[1])).read_bytes(), b"e" * 0x10 + b"\xff" * 0x30)
        sums = usb_backup.write_backup(self.out, parts, read, say=lambda *_: None)  # after a power cycle: expdb is kept, gamma is read
        self.assertEqual(len(sums), 3)
        usb_backup.seal(self.out, sums, SMALL)
        self.assertIn("expdb: bytes 0x10..0x40 not read", (self.out / "BACKUP-NOTES.txt").read_text())
        with self.assertRaisesRegex(RuntimeError, "short"):  # alpha is not best-effort
            usb_backup.read_whole(lambda p, path: False, parts[0], self.out / "x.bin", usb_backup.BEST_EFFORT)

    def test_short_read_fails(self):
        def short(p, path):
            Path(path).write_bytes(b"x")
            return True
        with self.assertRaisesRegex(RuntimeError, "short"):
            usb_backup.write_backup(self.out, self.parts, short, say=lambda *_: None)

    def test_chunked_read_joins_pieces_and_names_the_failing_one(self):
        part = {"name": "big", "offset": 100, "size": 10}
        data = bytes(range(10))

        def readflash(addr, n, name):
            Path(name).write_bytes(data[addr - 100:addr - 100 + n])
            return True
        out = self.out / "big.bin"
        self.assertTrue(usb_backup.read_chunked(readflash, part, out, chunk=4, say=lambda *a, **k: None))
        self.assertEqual(out.read_bytes(), data)
        said = []

        def failing(addr, n, name):
            Path(name).write_bytes(data[:2])  # short piece
            return True
        self.assertFalse(usb_backup.read_chunked(failing, part, out, chunk=4, say=lambda m, **k: said.append(m)))
        self.assertIn("piece at +0x0", said[0])

    def test_user_data_best_effort_last_partition_seals_without_restart(self):
        mtd = (
            'dev:    size   erasesize  name\n'
            'mtd0: 00000040 00040000 "alpha"\n'
            'mtd1: 00000040 00040000 "user_data"\n'
        )
        parts = common.parse_mtd(mtd)

        def read(p, path):
            if p["name"] == "user_data":
                Path(path).write_bytes(b"u" * 0x30)  # trailing tail unreadable
                return False
            Path(path).write_bytes((p["name"].encode() * 64)[:p["size"]])
            return True

        with self.assertRaisesRegex(RuntimeError, '--allow-incomplete'):
            usb_backup.write_backup(self.out, parts, read, say=lambda *_: None)
        self.assertFalse((self.out / 'SHA256SUMS').exists())
        self.assertFalse((self.out / usb_backup.DEGRADED).exists())
        sums = usb_backup.write_backup(self.out, parts, read, say=lambda *_: None, allow_incomplete=True)
        self.assertEqual(len(sums), 2)
        self.assertEqual(
            (self.out / "images" / common.image_name(parts[1])).read_bytes(),
            b"u" * 0x30 + b"\xff" * 0x10,
        )
        # If sealing was interrupted, a resume must not reuse padded data without the same opt-in.
        calls = []
        with self.assertRaisesRegex(RuntimeError, 'already has unread ranges'):
            usb_backup.write_backup(self.out, parts, fake_read(calls), say=lambda *_: None)
        self.assertEqual(usb_backup.write_backup(self.out, parts, fake_read(calls), say=lambda *_: None, allow_incomplete=True), sums)
        self.assertEqual(calls, [])

        archive = usb_backup.seal(self.out, sums, mtd)
        table = common.backup_table(self.out)
        self.assertEqual([p["name"] for p in table], ["alpha", "user_data"])
        self.assertEqual(common.sha256_file(table[1]["image"]), table[1]["sha256"])
        with tarfile.open(archive) as tar:
            notes = tar.extractfile(usb_backup.NOTES).read().decode()
            ranges = json.load(tar.extractfile(usb_backup.DEGRADED))
        self.assertIn("user_data: bytes 0x30..0x40 not read", notes)
        self.assertIn("not verified as erased", notes)
        self.assertEqual(ranges, {'user_data': {'read': 0x30, 'size': 0x40}})

    def test_last_optional_fault_seals_and_releases_the_held_agent(self):
        layout = self.out / 'layout.txt'
        layout.write_text('dev:    size   erasesize  name\nmtd0: 00000040 00040000 "user_data"\n')
        out = self.out / 'backup'
        mtk = Mock()
        link = types.SimpleNamespace(LIVE=mtk, connect=Mock(return_value=mtk), release=Mock(), problems=Mock())

        def short_read(readflash, part, path, **kw):
            path.write_bytes(b'u' * 0x20)
            return False

        with patch.dict(usb_backup.sys.modules, read_by_name=link), patch.object(usb_backup, 'LAYOUT', layout), \
             patch.object(usb_backup.os, 'chdir'), patch.object(usb_backup, 'read_chunked', side_effect=short_read), \
             patch.object(usb_backup.sys, 'argv', ['usb_backup.py', '--out', str(out), '--loader', 'DA.bin', '--allow-incomplete']):
            usb_backup.main()
        link.release.assert_called_once_with()
        self.assertTrue((out / 'ARCHIVE.sha256').is_file())

    def test_best_effort_zero_bytes_read_raises(self):
        parts = common.parse_mtd('dev:    size   erasesize  name\nmtd0: 00000040 00040000 "user_data"\n')

        def read_zero(p, path):
            Path(path).write_bytes(b"")
            return False

        with self.assertRaisesRegex(RuntimeError, "short"):
            usb_backup.write_backup(self.out, parts, read_zero, say=lambda *_: None, allow_incomplete=True)
        self.assertFalse((self.out / usb_backup.DEGRADED).exists())

    def test_incomplete_mode_cannot_pad_critical_or_unknown_partitions(self):
        def read_short(p, path):
            Path(path).write_bytes(b"n" * 0x10)
            return False

        for name in ('preloader', 'boot_a', 'rootfs_a', 'nvram', 'productinfo', 'mystery'):
            with self.subTest(name=name), self.assertRaisesRegex(RuntimeError, 'short'):
                parts = common.parse_mtd(f'dev:    size   erasesize  name\nmtd0: 00000040 00040000 "{name}"\n')
                usb_backup.write_backup(self.out, parts, read_short, say=lambda *_: None, allow_incomplete=True)
        self.assertFalse((self.out / usb_backup.PARTIAL).exists())

    def test_a_short_second_read_does_not_seal_a_full_first_read(self):
        parts = common.parse_mtd('dev:    size   erasesize  name\nmtd0: 00000040 00040000 "user_data"\n')

        def read(p, path):
            path.write_bytes(b'u' * (0x20 if path.suffix == '.verify' else 0x40))
            return path.suffix != '.verify'

        with self.assertRaisesRegex(RuntimeError, 'short'):
            usb_backup.write_backup(self.out, parts, read, say=lambda *_: None, allow_incomplete=True)
        self.assertFalse((self.out / usb_backup.PARTIAL).exists())
        self.assertFalse((self.out / usb_backup.DEGRADED).exists())
        self.assertEqual(list(self.out.glob('*.verify')), [])

    def test_degraded_last_partition_note_mentions_all_degraded_partitions(self):
        mtd = (
            'dev:    size   erasesize  name\n'
            'mtd0: 00000040 00040000 "user_data"\n'
            'mtd1: 00000040 00040000 "nvram"\n'
            'mtd2: 00000040 00040000 "expdb"\n'
        )
        parts = common.parse_mtd(mtd)

        def read(p, path):
            if p["name"] == "expdb":
                Path(path).write_bytes(b"e" * 0x10)
                return False
            if p["name"] == "user_data":
                Path(path).write_bytes(b"u" * 0x20)
                return False
            Path(path).write_bytes((p["name"].encode() * 64)[:p["size"]])
            return True

        with self.assertRaises(usb_backup.NeedsRestart):
            usb_backup.write_backup(self.out, parts, read, say=lambda *_: None, allow_incomplete=True)
        sums = usb_backup.write_backup(self.out, parts, read, say=lambda *_: None, allow_incomplete=True)
        usb_backup.seal(self.out, sums, mtd)
        notes = (self.out / "BACKUP-NOTES.txt").read_text()
        self.assertIn("expdb: bytes 0x10..0x40 not read", notes)
        self.assertIn("user_data: bytes 0x20..0x40 not read", notes)

    def test_bundled_layout_is_the_pinned_x28_layout(self):
        import restore_entry
        parts = common.parse_mtd(usb_backup.LAYOUT.read_text())
        layout = [{k: p[k] for k in ("index", "name", "size", "erase_size", "offset")} for p in parts]
        self.assertEqual(hashlib.sha256(json.dumps(layout, sort_keys=True).encode()).hexdigest(), restore_entry.LAYOUT_HASH)


if __name__ == "__main__":
    unittest.main()
