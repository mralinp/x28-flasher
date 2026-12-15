"""Synthetic images shared by tests, never real device captures."""
import struct

import package_ubi as p


def crc(data):
    return struct.pack('>I', p.crc(data))


def ubi_image():
    records = bytearray()
    for reserve, name in ((124, b'rootfs'), (116, b'rootfs_data')):
        record = bytearray(168)
        struct.pack_into('>III', record, 0, reserve, 1, 0)
        record[12] = 1
        struct.pack_into('>H', record, 14, len(name))
        record[16:16 + len(name)] = name
        records.extend(record + crc(record))
    records.extend((bytes(168) + crc(bytes(168))) * 126)

    squashfs = bytearray(96)
    squashfs[:4] = b'hsqs'
    struct.pack_into('<I', squashfs, 12, 262144)
    struct.pack_into('<H', squashfs, 20, 4)
    struct.pack_into('<Q', squashfs, 40, len(squashfs))

    overlay = bytearray(4096)
    struct.pack_into('<I', overlay, 0, 0x06101831)
    struct.pack_into('<I', overlay, 16, 4096)
    overlay[20] = 6
    struct.pack_into('<IIII', overlay, 32, 4096, p.LEB, 13, 116)
    struct.pack_into('<I', overlay, 4, p.crc(overlay[8:]))

    blocks = []
    entries = [(p.LAYOUT, 0, records), (p.LAYOUT, 1, records), (0, 0, squashfs)]
    entries.extend((1, lnum, overlay if lnum == 0 else b'') for lnum in range(13))
    for volume, lnum, data in entries:
        block = bytearray(b'\xff' * p.PEB)
        ec = bytearray(60)
        ec[:4] = b'UBI#'
        ec[4] = 1
        struct.pack_into('>II', ec, 16, 4096, 8192)
        block[:64] = ec + crc(ec)
        vid = bytearray(60)
        vid[:4] = b'UBI!'
        vid[4] = vid[5] = 1
        vid[7] = 5 if volume == p.LAYOUT else 0
        struct.pack_into('>II', vid, 8, volume, lnum)
        block[4096:4160] = vid + crc(vid)
        block[8192:8192 + len(data)] = data
        blocks.append(block)
    return b''.join(blocks)
