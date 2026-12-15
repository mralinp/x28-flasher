"""Bounded rootfs_a / misc session engine (#99, #100). Host-tested only; no entry CLI yet.

One write of a pre-approved image to one fixed partition, with every neighbor re-read before and after.
No connect, retry, erase, slot-switch, reboot or generic image/range option exists. Device use needs the
attested entry command and separate approval; merging this file approves nothing. See
docs/research/rootfs-a-write-plan.md.
"""
import functools
import hashlib
import json
import os
import re
import zlib
from pathlib import Path
import sys
import tempfile
from typing import Callable, NamedTuple

from common import sha256_file

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'build'))
from package_ubi import inspect as inspect_ubi

ROOTFS_SIG = '1ebb121adfbac5603dca0e65c3b276a315fda1450bdbd573f3c600b5f399d4b6'
MISC_SHA = 'd8a5b852d2336a8a39a3a09894797de4cd9e14b84425cc12db8d02e4f8cbc780'
ROOTFS_A_SHA = '5f0c997ddbc0a8380b4785d58048659f26efff5e7d173825972f3ca45646cc36'
BOOT_SHA = 'c8cc8244078cb6539c72842540250bc7ca40b8fb9b66123a6bd85a529e47b120'
# Live stock B writes its overlay into the last 127 erase blocks of rootfs_b; only the first 128 blocks (32 MiB) are static.
ROOTFS_B_HEAD_SHA = '33ef0fc046592bf2ef64c1604c829252013a6c656c66cf2b903d92ef5fb648b6'
ROOTFS_B_SHA = 'c4e3f3d25b3aefca70995c070faa177931a61738b4997acd52a6446daee4cf01'
MISC_A_SHA = 'cd512c873dd4bf290135989e6da4b4b542e277ea2c01239f331ddccae253a543'  # original with the four-copy A selection
LK_A = '0ad94f065ebcfeefd157640d179b1b52779829a85179d07d38dd818b79007156'
TEE_A = '11ff271cde406bd47cd4ded010906b900ccf63bcbdd02e450bec678398400b10'  # A and B copies of boot/lk/tee/rootfs_sig are byte-identical
BOOT_PARA = '11fe64ca9cf44765dc451767b862b5ce4c7759fe38b79fd7949297992e054636'

# Per-copy A-selection edit from docs/research/slot-selection.md; copies sit one 256 KiB erase block apart.
MISC_BEFORE = bytes.fromhex('00414230ffffffff0e0001000f000100')
MISC_AFTER = bytes.fromhex('00414230ffffffff0f0300000e000100')
MISC_COPIES = tuple(0x800 + k * 0x40000 for k in range(4))


class Spec(NamedTuple):
    name: str
    addr: int
    size: int
    original_sha: str
    guards: tuple          # (name, addr, size, sha256 or tuple of accepted sha256) re-read around every write
    validate: Callable     # (original, candidate) -> None, raises ValueError
    candidate_sha: str     # the only image `write` may put on the target (pinned by whoever builds the spec)
    restore_guards: tuple  # guards for `restore`: wider, because stock B may have repaired slot A after a fallback
    base_sha: str = ''     # image already on the target that identical/write start from (#137); '' = the original
    base_head: int = 0     # bytes of that base that must match before a write: a booted slot A rewrites its overlay tail (#139)


def validate_rootfs_a(original, candidate):
    if len(candidate) != 0x4000000 or candidate == original:
        raise ValueError('rootfs_a candidate must be a different 64 MiB image')
    inspect_ubi(candidate)  # UBI headers, volumes, geometry and SquashFS/UBIFS checks from the build tooling


def validate_rootfs_b(original, candidate):
    if len(candidate) != 0x4000000 or candidate == original:
        raise ValueError('rootfs_b candidate must be a different 64 MiB image')
    inspect_ubi(candidate)


def validate_misc(original, candidate):
    expected = bytearray(original)
    for off in MISC_COPIES:
        if original[off:off + 16] != MISC_BEFORE:
            raise ValueError('misc original is not the expected B-selected record')
        expected[off:off + 16] = MISC_AFTER
    if bytes(expected) != candidate:
        raise ValueError('misc candidate is not exactly the four-copy A selection')


# Static modem-side partitions (identical A/B copies); the 80 MiB md1img pair and the live nvdata/nvram are not re-read.
MODEM_SIDE = (('proinfo', 0x600000, 0x100000, 'f5fb04aa5b882706b9309e885f19477261336ef76a150c3b4d3489dfac3953ec'), ('md1dsp_a', 0x10000000, 0xa00000, '1bfda52e00b6a792e4b2c47abb7d7efc3ed5cea8f97e4dcd18e816b0e758bbb0'), ('md1dsp_b', 0x1c600000, 0xa00000, '1bfda52e00b6a792e4b2c47abb7d7efc3ed5cea8f97e4dcd18e816b0e758bbb0'),
              ('mcf1_a', 0x6d00000, 0x800000, 'c01bb4545be6644cb666943b501d20ecc447208b25ad06879e7a29bb70c32351'), ('mcf1_b', 0x7d00000, 0x800000, 'c01bb4545be6644cb666943b501d20ecc447208b25ad06879e7a29bb70c32351'),
              ('mcf2_a', 0x7500000, 0x800000, '6762592011405cc420e001697b0d245b8a01871f7934f2b132b4ca9d231bd154'), ('mcf2_b', 0x8500000, 0x800000, '6762592011405cc420e001697b0d245b8a01871f7934f2b132b4ca9d231bd154'))
# What differs between units (docs/research/flash-other-units.md): rootfs, misc and boot_para. Upstream keeps the boot chain, modem
# side and slot-selection layout above pinned for every unit and refuses a unit without them. slot_entry.py instead takes the chain
# of the unit in front of it from its own verified backup (chain_pins): see built_from() there for what an image must then match.
FIRST_UNIT = {'rootfs_a': ROOTFS_A_SHA, 'rootfs_b': ROOTFS_B_SHA, 'rootfs_b_head': ROOTFS_B_HEAD_SHA, 'misc': MISC_SHA, 'boot_para': BOOT_PARA}
ROOTFS_B_HEAD = 0x2000000
MISC_B_SELECTED = re.compile(rb'\x00AB0\xff\xff\xff\xff\x0e\x00\x01[\x00\x01]\x0f\x00\x01[\x00\x01]')  # per-slot priority, tries, successful, verity flag


def unit_pins(images, boot_order=True):
    """The per-unit pins of a verified backup. images: {partition name: bytes}. Raises unless misc is the stock B-selected record
    and rootfs_a/rootfs_b/boot_para are full-size and not blank. boot_order=False (a plain image flash, which never touches misc) only
    needs misc to be whole and consistent: which slot boots is the next step's business, not the flash's."""
    misc = images['misc']
    if len(misc) != 0x100000 or len({misc[off:off + 16] for off in MISC_COPIES}) != 1:
        raise ValueError('misc is not one consistent record in all four copies')
    if boot_order and any(not MISC_B_SELECTED.fullmatch(misc[off:off + 16]) for off in MISC_COPIES):
        raise ValueError('misc is not the stock B-selected record in all four copies')
    for name, size in (('rootfs_a', 0x4000000), ('rootfs_b', 0x4000000), ('boot_para', 0x200000)):
        if len(images[name]) != size or len(set(images[name])) < 3:  # right size, and not blank (all 0xff or zero)
            raise ValueError(f'{name} is not a plausible stock image')
    if images['rootfs_b'][:4] != b'UBI#':
        raise ValueError('rootfs_b is not a stock UBI image')
    return {'rootfs_a': digest(images['rootfs_a']), 'rootfs_b': digest(images['rootfs_b']),
            'rootfs_b_head': digest(images['rootfs_b'][:ROOTFS_B_HEAD]), 'misc': digest(misc), 'boot_para': digest(images['boot_para'])}


def misc_boots_b(misc):
    """True when all four misc copies are one record in which slot B has the higher priority (stock, or a native unit that booted B).
    Record: magic, four 0xff, then per slot priority, tries, success, up-type (A at +8, B at +12); the preloader boots the higher priority."""
    if len(misc) != 0x100000 or len({misc[off:off + 16] for off in MISC_COPIES}) != 1:
        return False
    rec = misc[MISC_COPIES[0]:MISC_COPIES[0] + 16]
    return rec[:8] == b'\x00AB0\xff\xff\xff\xff' and rec[12] > rec[8] and rec[13] < 6  # and B has tries left (the preloader switches slots at 6)


# The chain partitions whose A and B copies must be byte-identical, and the first unit's values of all of them.
CHAIN_PAIRS = (('boot', 'boot_a', 'boot_b'), ('lk', 'lk_a', 'lk_b'), ('tee', 'tee_a', 'tee_b'), ('rootfs_sig', 'rootfs_sig_a', 'rootfs_sig_b'),
               ('md1dsp', 'md1dsp_a', 'md1dsp_b'), ('mcf1', 'mcf1_a', 'mcf1_b'), ('mcf2', 'mcf2_a', 'mcf2_b'))
CHAIN = (*[n for _, a, b in CHAIN_PAIRS for n in (a, b)], 'proinfo')
REFERENCE_CHAIN = {'boot_a': BOOT_SHA, 'boot_b': BOOT_SHA, 'lk_a': LK_A, 'lk_b': LK_A, 'tee_a': TEE_A, 'tee_b': TEE_A,
                   'rootfs_sig_a': ROOTFS_SIG, 'rootfs_sig_b': ROOTFS_SIG, **{name: sha for name, _, _, sha in MODEM_SIDE}}
KERNEL_VERSION = '4.19.205'  # the only kernel stage_native.py takes stock modules of, and the one first_boot.py records


def common_guards(pins=FIRST_UNIT):
    chain = pins.get('chain', REFERENCE_CHAIN)  # this unit's own (slot_entry.py), else the first unit's
    fixed = lambda name, addr, size: (name, addr, size, chain[name])
    return (fixed('boot_a', 0x11500000, 0x2000000), fixed('rootfs_sig_a', 0x13500000, 0x100000),
            fixed('rootfs_sig_b', 0x1fb00000, 0x100000), ('boot_para', 0x8e00000, 0x200000, pins['boot_para']),
            fixed('lk_a', 0x11200000, 0x200000), fixed('tee_a', 0x11400000, 0x100000),
            fixed('boot_b', 0x1db00000, 0x2000000), ('rootfs_b', 0x1fc00000, ROOTFS_B_HEAD, pins['rootfs_b_head']),
            fixed('lk_b', 0x1d800000, 0x200000), fixed('tee_b', 0x1da00000, 0x100000), *tuple(fixed(*g[:3]) for g in MODEM_SIDE))


COMMON = common_guards()


@functools.lru_cache(maxsize=None)
def _blank(size):
    return digest(b'\xff' * size), digest(b'\0' * size)


def kernel_version(boot):
    """'4.19.205' from the banner of the kernel in a boot image: plain text, or gzip-packed behind an Android boot header.
    None when there is no banner."""
    data = boot
    if boot[:8] == b'ANDROID!':  # kernel_size at 8, page_size at 36, both little-endian; the kernel starts on the first page
        data = boot[int.from_bytes(boot[36:40], 'little'):][:int.from_bytes(boot[8:12], 'little')]
    if data[:2] == b'\x1f\x8b':
        try:
            data = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(data)
        except zlib.error:
            return None
    found = re.search(rb'Linux version (\d+\.\d+\.\d+)', data)
    return found[1].decode() if found else None


def chain_pins(by_name):
    """The boot chain and modem side of THIS unit as {partition: sha256}, from `by_name`, the partition index of a verified backup.
    Kept from the constants they replace: both slots carry the same chain (the image boots from either slot) and none of it is blank.
    Added: the kernel in the backup's boot_a image must be KERNEL_VERSION, because the stock modules of an image built from this
    backup have to load on it. proinfo only names the unit; it is blank on every unit seen."""
    chain = {}
    for _, a, b in CHAIN_PAIRS:
        if by_name[a]['sha256'] != by_name[b]['sha256']:
            raise ValueError(f'{a} and {b} differ: the two slots of this unit do not carry the same {a[:-2]}')
        for name in (a, b):
            if by_name[name]['sha256'] in _blank(by_name[name]['size']):
                raise ValueError(f'{name} is blank in this backup')
            chain[name] = by_name[name]['sha256']
    chain['proinfo'] = by_name['proinfo']['sha256']
    version = kernel_version(Path(by_name['boot_a']['image']).read_bytes())
    if version != KERNEL_VERSION:
        raise ValueError(f'boot_a holds kernel {version or "unknown"}, not {KERNEL_VERSION}: stock modules built from this backup would not load')
    return chain


def rootfs_a_spec(candidate_sha, base_sha='', base_head=0, pins=FIRST_UNIT):
    """Write rootfs_a. `restore` is refused unless misc still selects B: restore misc first once A is selected.

    With base_sha (#137) the target already holds that earlier native image and misc may select A: misc is then only
    required to stay unchanged during the session (it is never written here), and the caller checks the live slot is A.
    """
    if len(candidate_sha) != 64 or candidate_sha in (pins['rootfs_a'], pins['rootfs_b'], base_sha):
        raise ValueError('rootfs_a candidate hash must be a new SHA-256')
    if base_sha and (len(base_sha) != 64 or base_sha in (pins['rootfs_a'], pins['rootfs_b'])):
        raise ValueError('rootfs_a base hash must be a native image SHA-256')
    if bool(base_sha) != bool(base_head) or not 0 <= base_head < 0x4000000 or base_head % 0x40000:
        raise ValueError('base head must be a whole number of erase blocks inside rootfs_a, with a base')
    guards = (*common_guards(pins), ('misc', 0x700000, 0x100000, None if base_sha else pins['misc']))
    return Spec('rootfs_a', 0x13600000, 0x4000000, pins['rootfs_a'], guards, validate_rootfs_a, candidate_sha, guards, base_sha, base_head)


def rootfs_b_spec(candidate_sha, pins=FIRST_UNIT):
    """Write rootfs_b over DL regardless of boot selection, leaving misc unchanged.

    Slot A stays what the backup holds and is a guard, as are the boot chain, the modem
    side and misc. Only the static head of rootfs_b is compared before the write: a booted slot
    rewrites its overlay tail. `restore` writes the backup's rootfs_b back (stock B).
    """
    if len(candidate_sha) != 64 or candidate_sha in (pins['rootfs_a'], pins['rootfs_b']):
        raise ValueError('rootfs_b candidate hash must be a new SHA-256')
    guards = (*(g for g in common_guards(pins) if g[0] != 'rootfs_b'), ('rootfs_a', 0x13600000, 0x4000000, pins['rootfs_a']),
              ('misc', 0x700000, 0x100000, pins['misc']))  # boot order must stay unchanged
    return Spec('rootfs_b', 0x1fc00000, 0x4000000, pins['rootfs_b'], guards, validate_rootfs_b, candidate_sha, guards, '', ROOTFS_B_HEAD)


def backup_rootfs_spec(target, original_sha, candidate_sha, guards):
    """Restore exact verified backup bytes, including vendor layouts and images equal to the original."""
    addresses = {'rootfs_a': 0x13600000, 'rootfs_b': 0x1fc00000}
    if target not in addresses or any(not re.fullmatch(r'[0-9a-f]{64}', value) for value in (original_sha, candidate_sha)):
        raise ValueError('choose a rootfs target and a verified backup SHA-256')

    def validate(original, candidate):
        # Vendor backups do not necessarily use the native image builder's UBI layout.
        if len(candidate) != 0x4000000 or digest(candidate) != candidate_sha:
            raise ValueError('backup rootfs bytes differ from the verified source')

    return Spec(target, addresses[target], 0x4000000, original_sha, guards, validate, candidate_sha, guards)


def misc_spec(rootfs_a_sha):
    """Select A (write) or return to B (restore). misc is a live, whole-partition (1 MiB) erase and rewrite."""
    if len(rootfs_a_sha) != 64 or rootfs_a_sha in (ROOTFS_A_SHA, ROOTFS_B_SHA):
        raise ValueError('misc session needs the approved new rootfs_a hash')
    rootfs_a = ('rootfs_a', 0x13600000, 0x4000000)
    # After a fallback, stock B's ab_image_sync may have copied B over A: rootfs_a then equals rootfs_b.
    return Spec('misc', 0x700000, 0x100000, MISC_SHA, (*COMMON, (*rootfs_a, rootfs_a_sha)), validate_misc, MISC_A_SHA,
                (*COMMON, (*rootfs_a, (rootfs_a_sha, ROOTFS_A_SHA, ROOTFS_B_SHA))))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def run_session(da, spec, original, candidate, output, *, mode, base=None, guards=True):
    """identical: base (default original) over itself. write: candidate over base. restore: original over anything.

    The caller owns the session on failure. The journal is evidence, never authority to resume.

    guards=False (a plain rootfs_a/rootfs_b flash or rehearsal, no base): no read of the target or the ~17 neighbour partitions before the write and
    none after it, only the write and a read-back of the target compared with what was written. The unit may have changed since its backup,
    and that is the owner's business; a restore and a base-image session always keep the full checks.
    """
    if mode not in ('identical', 'write', 'restore'):
        raise ValueError('mode must be identical, write or restore')
    if not guards and (mode == 'restore' or spec.base_sha):
        raise ValueError('the neighbour checks can only be skipped for a plain write or rehearsal')
    if not isinstance(original, bytes) or len(original) != spec.size or digest(original) != spec.original_sha:
        raise ValueError('original source identity mismatch')
    start, start_sha = original, spec.original_sha
    if spec.base_sha:
        if not isinstance(base, bytes) or len(base) != spec.size or digest(base) != spec.base_sha:
            raise ValueError('base source identity mismatch')
        start, start_sha = base, spec.base_sha
    elif base is not None:
        raise ValueError('base image given for a spec without a base')
    if mode == 'write':
        if not isinstance(candidate, bytes) or len(candidate) != spec.size or digest(candidate) != spec.candidate_sha:
            raise ValueError('candidate differs from the hash pinned in the spec')
        spec.validate(original, candidate)
    out = Path(tempfile.mkdtemp(prefix=f'{spec.name}-{mode}-', dir=Path(output).resolve()))
    with (out / 'journal.jsonl').open('x') as journal:
        def record(**event):
            journal.write(json.dumps(event) + '\n')
            journal.flush()
            os.fsync(journal.fileno())  # Preserve the attempted-write boundary before USB I/O.

        steps = {'n': 0, 'of': 0}

        def say(text):
            print(text, flush=True)  # the page streams this: a long session must show what it is doing

        def read(label, name, addr, size):
            path = out / f'{label}-{name}.bin'
            steps['n'] += 1
            say(f'[{label} {steps["n"]}/{steps["of"]}] reading {name} ({size / 2**20:.1f} MiB)')
            ack = da.readflash(addr=addr, length=size, filename=str(path), parttype=None, display=True)
            length = path.stat().st_size if path.is_file() else None
            actual = sha256_file(path) if length == size else None
            record(read=label, name=name, acknowledged=ack is True, length=length, sha256=actual)
            if ack is not True or length != size:
                raise ValueError(f'STOP: {label} {name} read failed; no retry or reboot')
            return actual

        pinned = {}

        def check(label, expected_target):
            # restore tolerates any target state (an interrupted write); everything else must match exactly.
            steps['n'], steps['of'] = 0, 1 + len(spec.restore_guards if mode == 'restore' else spec.guards)
            say(f'--- {label}: reading the target and {steps["of"] - 1} guard partitions to prove nothing else changed (a few minutes)')
            actual = read(label, spec.name, spec.addr, spec.size)
            if expected_target is not None:
                if spec.base_head and label == 'before':  # static head only; the overlay tail of a booted slot is volatile
                    with (out / f'before-{spec.name}.bin').open('rb') as f:
                        same = f.read(spec.base_head) == start[:spec.base_head]
                else:
                    same = actual == expected_target
                if not same:
                    raise ValueError(f'STOP: {label} {spec.name} did not match; no retry or reboot')
            for name, addr, size, sha in (spec.restore_guards if mode == 'restore' else spec.guards):
                got = read(label, name, addr, size)
                if sha is None:  # unchanged during this session
                    if pinned.setdefault(name, got) != got:
                        raise ValueError(f'STOP: {label} guard {name} changed during the session; no retry or reboot')
                elif got not in ((sha,) if isinstance(sha, str) else sha):
                    raise ValueError(f'STOP: {label} guard {name} did not match; no retry or reboot')

        try:
            record(mode=mode, target=spec.name, target_offset=spec.addr, target_length=spec.size,
                   candidate_sha256=spec.candidate_sha if mode == 'write' else None)
            if guards:
                check('before', None if mode == 'restore' else start_sha)
            data, want = (candidate, spec.candidate_sha) if mode == 'write' else ((original, spec.original_sha) if mode == 'restore' else (start, start_sha))
            source = out / 'source.bin'
            with source.open('xb') as stream:
                stream.write(data)
            source.chmod(0o400)
            if source.stat().st_size != spec.size or sha256_file(source) != want:
                raise ValueError('source changed before writing')
            record(write_attempt=mode, sha256=want)
            say(f'--- writing {spec.name}: {spec.size / 2**20:.0f} MiB ({mode}). Do not unplug anything.')
            ack = da.writeflash(addr=spec.addr, length=spec.size, filename=str(source), parttype=None, display=True)
            record(write_result=mode, acknowledged=ack is True)
            if ack is not True:
                raise ValueError('STOP: write was not acknowledged; no retry or reboot')
            if guards:
                say('--- write acknowledged; reading everything back to verify')
                check('after', want)
                say('--- verified: target and guards match')
                record(status='TARGET_AND_GUARDS_VERIFIED')
            else:
                steps['n'], steps['of'] = 0, 1
                say('--- write acknowledged; reading the target back to verify')
                if read('after', spec.name, spec.addr, spec.size) != want:
                    raise ValueError(f'STOP: after {spec.name} did not match; no retry or reboot')
                say('--- verified: the target holds exactly the image that was written')
                record(status='TARGET_VERIFIED')
        except BaseException:
            record(status='STOP_UNVERIFIED_NO_RETRY_OR_REBOOT')
            raise
    return out
