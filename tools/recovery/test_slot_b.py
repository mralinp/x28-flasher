#!/usr/bin/env python3
import json
import struct
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import common
import usb_backup

import slot_b as b
import slot_b_entry as e
import slot_session as s
import stock_access
from stock_access import LAYOUT, PEB, crc, ec_header, splice, vid_header

LEB = PEB - 8192
PINS = {'rootfs_a': 'a' * 64, 'rootfs_b': 'b' * 64, 'rootfs_b_head': 'c' * 64, 'misc': 'd' * 64, 'boot_para': 'e' * 64}


def block(lnum, first=b'\x31\x18\x10\x06'):
    raw = bytearray(ec_header(1, 4096, 8192, 5).ljust(PEB, b'\xff'))
    raw[4096:4160] = vid_header(lnum, 10 + lnum)
    raw[8192:8196] = first
    return bytes(raw)


def tail(*blocks):
    return b''.join(blocks).ljust(b.TAIL_SIZE, b'\xff')


class TailTests(unittest.TestCase):
    def test_a_ubifs_volume_from_leb_0_is_accepted(self):
        old = tail(block(0), block(1))
        b.validate_tail(old, tail(block(0), block(1, b'\0' * 4)))

    def test_refused_when_empty_same_or_not_starting_at_leb_0(self):
        old = tail(block(0))
        for bad in (old, tail(block(1)), tail(block(0, b'hsqs')), b'\xff' * 10):
            with self.assertRaises(ValueError):
                b.validate_tail(old, bad)

    def test_a_block_of_another_volume_is_refused(self):
        other = bytearray(block(0))
        other[4096 + 11] = 0  # vol_id 1 -> 0 (the signed rootfs) ...
        other[4156:4160] = struct.pack('>I', crc(bytes(other[4096:4156])))
        with self.assertRaises(ValueError):
            b.validate_tail(tail(block(0)), tail(bytes(other)))

    def test_unmapped_lebs_are_allowed_but_not_a_leb_twice(self):
        old = tail(block(0), block(1), block(2))
        b.validate_tail(old, tail(block(0), block(3, b'\0' * 4), block(7, b'\0' * 4)))
        with self.assertRaisesRegex(ValueError, 'maps one LEB twice'):
            b.validate_tail(old, tail(block(0), block(2, b'\0' * 4), block(2, b'\0' * 4)))

    def test_splice_keeps_both_table_copies_and_only_uses_old_overlay_blocks(self):
        layout = bytearray(block(0))
        struct.pack_into('>I', layout, 4096 + 8, LAYOUT)
        struct.pack_into('>I', layout, 4156, crc(layout[4096:4156]))
        layout = bytes(layout)
        old = tail(block(0), layout, layout, block(1), block(2))
        ubifs = b.UBIFS_MAGIC.ljust(2 * LEB, b'\xff') + b'data'
        candidate, changed = splice(old, ubifs, LEB)
        self.assertEqual(changed, [0, 3, 4])
        b.validate_tail(old, candidate)
        changed_table = layout[:-1] + b'\x00'
        for bad in (tail(block(0), b'\xff' * PEB, b'\xff' * PEB, block(1), block(2)),
                    tail(block(0), changed_table, layout, block(1), block(2)),
                    tail(block(0), layout, layout, block(1), block(2), block(3))):
            with self.assertRaisesRegex(ValueError, 'outside the original rootfs_data'):
                b.validate_tail(old, bad)

    def test_malformed_ubi_geometry_is_rejected(self):
        bad = bytearray(block(0))
        struct.pack_into('>I', bad, 16, PEB)  # VID offset points outside its physical block.
        struct.pack_into('>I', bad, 60, crc(bad[:60]))
        with self.assertRaisesRegex(ValueError, 'invalid UBI header offsets'):
            b.validate_tail(tail(block(0)), tail(bytes(bad)))

    def test_spec_writes_the_tail_and_guards_the_rest(self):
        spec = b.rootfs_b_tail_spec('f' * 64, '1' * 64, PINS['rootfs_a'], PINS)
        self.assertEqual((spec.addr, spec.size), (0x21c00000, 0x2000000))
        names = {g[0] for g in spec.guards}
        self.assertTrue({'rootfs_a', 'misc', 'rootfs_b', 'rootfs_sig_b', 'boot_b', 'lk_b', 'boot_para'} <= names)
        head = next(g for g in spec.guards if g[0] == 'rootfs_b')
        self.assertEqual((head[1], head[2]), (0x1fc00000, s.ROOTFS_B_HEAD))  # head only, never overlapping the target
        self.assertLessEqual(head[1] + head[2], spec.addr)
        self.assertEqual(spec.guards, spec.restore_guards)

    def test_boot_a_is_guarded_over_its_image_extent_only(self):
        spec = b.rootfs_b_tail_spec('f' * 64, '1' * 64, PINS['rootfs_a'], PINS)
        boot_a = next(g for g in spec.guards if g[0] == 'boot_a')
        self.assertEqual(boot_a, ('boot_a', 0x11500000, b.BOOT_A_HEAD, b.BOOT_A_HEAD_SHA))
        self.assertGreaterEqual(b.BOOT_A_HEAD, 0x8b5000)  # the whole stock boot image
        self.assertLess(b.BOOT_A_HEAD, 0x1600000)  # clear of the page the DA cannot read on the first owner unit
        boot_b = next(g for g in spec.guards if g[0] == 'boot_b')
        self.assertEqual(boot_b[2:], (0x2000000, s.BOOT_SHA))  # boot_b (the live slot's kernel) stays whole
        self.assertEqual({g[0] for g in spec.guards}, {g[0] for g in s.common_guards(PINS)} | {'rootfs_a', 'misc'})

    def test_same_candidate_hash_is_refused(self):
        with self.assertRaises(ValueError):
            b.rootfs_b_tail_spec('1' * 64, '1' * 64, 'a' * 64, PINS)


class ChipTests(unittest.TestCase):
    def test_snapshot_and_live_checks_work_without_a_run_directory_hwparam(self):
        config = SimpleNamespace(hwcode=0x992, meid=b'\xab' * 16)
        other = SimpleNamespace(hwcode=0x992, meid=b'\xcd' * 16)
        with tempfile.TemporaryDirectory() as folder:
            backup = Path(folder)
            usb_backup.save_snapshot_chip(backup, config)
            record = e.load_saved_chip(backup)
            e.check_chip(config, record)
            (backup / 'SNAPSHOT.json').write_text(json.dumps({'partitions': list(common.SLOT_B_SNAPSHOT)}))
            with tarfile.open(usb_backup.seal(backup, [], 'fixture layout')) as archive:
                self.assertEqual(json.load(archive.extractfile(common.CHIP_IDENTITY)), record)
            with self.assertRaisesRegex(ValueError, 'another unit'):
                usb_backup.save_snapshot_chip(backup, other)
            self.assertEqual(e.load_saved_chip(backup), record)
            with self.assertRaisesRegex(ValueError, 'not the unit'):
                e.check_chip(other, record)
            with self.assertRaisesRegex(ValueError, 'no valid hardware code and MEID'):
                e.check_chip(SimpleNamespace(hwcode=0x992, meid=bytes(16)), record)

    def test_legacy_identity_is_supported_but_missing_identity_stops(self):
        with tempfile.TemporaryDirectory() as folder:
            backup = Path(folder)
            with self.assertRaisesRegex(ValueError, 'take a fresh slot B snapshot'):
                e.load_saved_chip(backup)
            (backup / 'hwparam.json').write_text(json.dumps({'hwcode': '0x992', 'meid': 'AB' * 16}))
            e.check_chip(SimpleNamespace(hwcode=0x992, meid=b'\xab' * 16), e.load_saved_chip(backup))
            (backup / usb_backup.PARTIAL).touch()
            with self.assertRaisesRegex(ValueError, 'no recorded chip identity'):
                usb_backup.save_snapshot_chip(backup, SimpleNamespace(hwcode=0x992, meid=b'\xab' * 16))


class BuildOutputTests(unittest.TestCase):
    def test_empty_mounted_output_reaches_image_read(self):
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / 'missing.bin'
            with patch.object(stock_access.sys, 'argv', ['stock_access.py', '--output', folder, '--image', str(missing), '--public-key', 'missing']):
                with self.assertRaises(FileNotFoundError) as err:
                    stock_access.main()
            self.assertEqual(Path(err.exception.filename), missing)

    def test_nonempty_mount_is_refused_before_building(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / 'previous-output'
            marker.touch()
            with patch.object(stock_access.sys, 'argv', ['stock_access.py', '--output', folder, '--image', 'missing', '--public-key', 'missing']):
                with self.assertRaises(SystemExit) as err:
                    stock_access.main()
            self.assertEqual(err.exception.code, 2)
            self.assertTrue(marker.is_file())


if __name__ == '__main__':
    unittest.main()
