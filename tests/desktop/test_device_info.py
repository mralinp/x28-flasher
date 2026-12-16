"""Identity values from productinfo pages. Run: python -m unittest tests.desktop.test_device_info"""
import sys
import unittest
from pathlib import Path
from unittest import mock

with mock.patch("common.ensure_venv"), mock.patch.dict(sys.modules, {"read_by_name": mock.MagicMock()}):
    import device_info  # noqa: E402


def page(text=b"", head=b""):
    return (head + text).ljust(0x1000, b"\xff")


class IdentityTests(unittest.TestCase):
    def test_values_are_told_apart_by_shape(self):
        data = page(b"\x00" * 10 + b"mac") + page(b"aa:bb:cc:00:11:22") + page(b"123456789012345") + page(b"A12345678901234567") + page(b"not an id")
        self.assertEqual(device_info.identity_values(data), [
            {"kind": "mac", "value": "aa:bb:cc:00:11:22"}, {"kind": "imei", "value": "123456789012345"},
            {"kind": "serial", "value": "A12345678901234567"}])

    def test_a_value_stored_twice_is_listed_once(self):
        data = page(b"A12345678901234567") + page(b"A12345678901234567")
        self.assertEqual(device_info.identity_values(data), [{"kind": "serial", "value": "A12345678901234567"}])

    def test_state_file_gives_flash_and_security_flags(self):
        import json, tempfile
        d = Path(tempfile.mkdtemp())
        (d / ".state").write_text(json.dumps({"flashtype": "nand", "flashsize": 1072693248, "flashmode": "XML", "target_config": {"sbc": False}}))
        self.assertEqual(device_info.read_state(d)["flashtype"], "nand")
        self.assertEqual(device_info.read_state(d / "none"), {})

    def test_boot_selection_reads_all_four_misc_copies(self):
        for slot, record in (("a", "0f0000000e000101"), ("b", "0e0001010f000101")):
            data = bytearray(b'\xff' * 0x100000)
            for k in range(4):
                off = 0x800 + k * 0x40000
                data[off:off + 16] = bytes.fromhex('00414230ffffffff' + record)
            self.assertEqual(device_info.selected_boot_slot(data), slot)
            data[0x800 + 3 * 0x40000 + 8] ^= 1
            self.assertIsNone(device_info.selected_boot_slot(data))
        for data in (None, b'', b'\xff' * 0x100000):
            self.assertIsNone(device_info.selected_boot_slot(data))

    def test_erased_and_key_pages_give_nothing(self):
        self.assertEqual(device_info.identity_values(b"\xff" * 0x3000 + page(b"imei", b"\x00" * 10)), [])


if __name__ == "__main__":
    unittest.main()
