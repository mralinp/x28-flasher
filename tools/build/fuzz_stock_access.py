#!/usr/bin/env python3
"""Fuzz the UBI headers accepted by the stock overlay builder and write guard."""
import struct
import sys

import atheris

with atheris.instrument_imports():
    from stock_access import PEB, ROOTFS_DATA, crc, ec_header, parse, vid_header

ERASED = b'\xff' * PEB


def test_one_input(data):
    # Keep valid checksums so mutations reach geometry and volume parsing, not just the CRC checks.
    ec = bytearray(ec_header(1, 4096, 8192, 5))
    vid = bytearray(vid_header(0, 10))
    if data:
        header = ec if data[0] & 1 else vid
        patch = data[1:57]
        header[4:4 + len(patch)] = patch
        struct.pack_into('>I', header, 60, crc(header[:60]))
    block = bytearray(ERASED)
    block[:64] = ec
    vid_at = int.from_bytes(ec[16:20], 'big')
    if 64 <= vid_at <= PEB - 64:
        block[vid_at:vid_at + 64] = vid
    try:
        [(index, geometry, volume, lnum, sqnum)] = parse(block)
    except ValueError:
        return
    assert index == 0
    _, vid_off, data_off, _ = geometry
    assert 64 <= vid_off <= data_off - 64 and data_off <= PEB - 4
    if not data:
        assert (volume, lnum, sqnum) == (ROOTFS_DATA, 0, 10)


if __name__ == '__main__':
    test_one_input(b'')
    atheris.Setup(sys.argv, test_one_input)
    atheris.Fuzz()
