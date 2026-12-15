"""Spec for the overlay tail of rootfs_b, stock slot B (x28-flasher#5). Host-tested only; entry command is slot_b_entry.py.

Only the last 32 MiB of rootfs_b (the rootfs_data overlay) is written. The first 32 MiB (UBI layout copies and the signed
SquashFS) is guarded by hash before and after, like every other neighbour. The engine is slot_session.run_session, unchanged.
"""
from pathlib import Path
import sys

import slot_session as session
from slot_session import ROOTFS_B_HEAD, Spec, common_guards

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'build'))
from stock_access import PEB, ROOTFS_DATA, parse

ROOTFS_B_ADDR, ROOTFS_B_SIZE = 0x1fc00000, 0x4000000
TAIL_ADDR, TAIL_SIZE = ROOTFS_B_ADDR + ROOTFS_B_HEAD, ROOTFS_B_SIZE - ROOTFS_B_HEAD
ROOTFS_A_ADDR, ROOTFS_A_SIZE = 0x13600000, 0x4000000
UBIFS_MAGIC = bytes.fromhex('31181006')
# boot_a is guarded over its image extent only. The stock boot image (BOOT_SHA) ends at 0x8b5000; the rest is erased 0xFF padding,
# and on some units the download agent cannot read a page in it (one unit faults at +0x1600000 and then stops answering, which
# ends the session before any write). The first 16 MiB covers the whole image; this is the head of the same pinned BOOT_SHA image.
BOOT_A_HEAD = 0x1000000
BOOT_A_HEAD_SHA = '0059a0c3eb54ca70f4fcd3d6aea8c95151ada3d441fa7e3c7d872102aac3f1fe'
PREFIX_GUARDS = ('rootfs_b', 'boot_a')  # guards that cover only the head of their partition


def validate_tail(original, candidate):
    if len(original) != TAIL_SIZE or len(candidate) != TAIL_SIZE or candidate == original:
        raise ValueError('rootfs_b tail candidate must be a different 32 MiB image')
    mapped = {}
    for (index, old_ec, old_vol, _, _), (_, ec, vol, lnum, _) in zip(parse(original), parse(candidate)):
        block = slice(index * PEB, (index + 1) * PEB)
        if old_vol != ROOTFS_DATA:
            if candidate[block] != original[block]:
                raise ValueError('rootfs_b tail candidate changes a block outside the original rootfs_data volume')
            continue
        if ec != old_ec or vol not in (None, ROOTFS_DATA):
            raise ValueError('rootfs_b tail candidate changes overlay block geometry or volume type')
        if vol is not None:
            if lnum in mapped:
                raise ValueError('rootfs_b tail candidate maps one LEB twice')
            start = index * PEB + ec[2]
            mapped[lnum] = candidate[start:start + 4]
    # Gaps are fine: stock_access.splice leaves out the all-0xFF LEBs of the new UBIFS image, and UBI reads an unmapped LEB as erased.
    if mapped.get(0) != UBIFS_MAGIC:
        raise ValueError('rootfs_b tail candidate is not a UBIFS volume starting at LEB 0')


def rootfs_b_tail_spec(candidate_sha, original_tail_sha, rootfs_a_sha, pins):
    """Write the overlay tail. Every other partition the session reads, rootfs_a (the owner's image) and misc included, must be unchanged."""
    if len(candidate_sha) != 64 or candidate_sha == original_tail_sha:
        raise ValueError('rootfs_b tail candidate hash must be a new SHA-256')
    common = tuple(('boot_a', addr, BOOT_A_HEAD, BOOT_A_HEAD_SHA) if name == 'boot_a' else (name, addr, size, sha)
                   for name, addr, size, sha in common_guards(pins))
    guards = (*common, ('rootfs_a', ROOTFS_A_ADDR, ROOTFS_A_SIZE, rootfs_a_sha), ('misc', 0x700000, 0x100000, pins['misc']))
    return Spec('rootfs_b_tail', TAIL_ADDR, TAIL_SIZE, original_tail_sha, guards, validate_tail, candidate_sha, guards)
