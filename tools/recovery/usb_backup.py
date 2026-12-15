#!/usr/bin/env python3
"""Full read-only backup of the X28's NAND over USB (download agent), in the layout the guarded tools read (#284).

Reads every partition of the fixed X28 layout (x28-mtd.txt) twice, keeps it only if both reads agree, and writes
OUT/images/*, OUT/mtd.txt, OUT/SHA256SUMS, OUT/complete-captured-partitions.tar and OUT/ARCHIVE.sha256. The router must be
unpowered when this starts; plug it in when mtkclient is waiting. Nothing is written to the router. Re-run with the same
--out to resume after an interruption.

    python3 tools/recovery/usb_backup.py --out DIR --loader DA_BR.bin [--no-verify] [--allow-incomplete]
"""
import argparse
import json
import os
import sys
import tarfile
import time
from pathlib import Path

from common import CHIP_IDENTITY, SLOT_B_SNAPSHOT, chip_identity, fmt_eta, image_name, parse_mtd, sha256_file

LAYOUT = Path(__file__).with_name("x28-mtd.txt")
PARTIAL = "SHA256SUMS.partial"
DEGRADED = "DEGRADED.json"
NOTES = "BACKUP-NOTES.txt"
BEST_EFFORT = frozenset({"expdb"})  # Crash logs; see #284.
# Add only partitions verified not to hold firmware, settings needed to boot, or device identity/calibration.
OPTIONAL_PARTITIONS = BEST_EFFORT | {"user_data"}  # User storage may contain data the owner wants to keep.
CHUNK = 4 << 20  # one 20 MiB READ-FLASH came back at 18 MiB on this DA, twice; small reads also show which piece fails


def read_chunked(readflash, part, path, chunk=CHUNK, say=print, clock=time.monotonic):
    """readflash(addr, length, filename) -> bool for one piece; the pieces are joined into path. False at the first bad piece."""
    tmp = Path(str(path) + ".chunk")
    with open(path, "wb") as out:
        for off in range(0, part["size"], chunk):
            n = min(chunk, part["size"] - off)
            tmp.unlink(missing_ok=True)
            t0 = clock()
            ok = readflash(part["offset"] + off, n, str(tmp))
            got = tmp.stat().st_size if tmp.exists() else 0
            if not ok or got != n:
                say(f"\n  piece at +{off:#x} of {part['name']} failed: {got:#x} of {n:#x} bytes")
                tmp.unlink(missing_ok=True)
                return False
            out.write(tmp.read_bytes())
            say(f"\r  {part['name']}: {off + n >> 20} of {part['size'] >> 20} MiB  {n / 2**20 / max(clock() - t0, 1e-9):.2f} MiB/s", end="")
    tmp.unlink(missing_ok=True)
    say("")
    return True


class NeedsRestart(Exception):
    """A best-effort partition was cut short: the session is over but the backup can be resumed."""


def read_whole(read, p, path, best_effort):
    """Read a partition into path. Returns the bytes really read: the full size, or for a best-effort partition the whole pieces
    before the fault with the rest filled with 0xFF. Zero bytes or non-best-effort short reads raise."""
    if read(p, path) and path.stat().st_size == p["size"]:
        return p["size"]
    good = path.stat().st_size if path.exists() else 0
    if p["name"] not in best_effort or not 0 < good < p["size"]:
        hint = (" If the failure repeats and you accept losing the unread data, enable incomplete backup (--allow-incomplete)."
                if best_effort and p["name"] in OPTIONAL_PARTITIONS and p["name"] not in best_effort and 0 < good < p["size"] else "")
        raise RuntimeError(f"read of {p['name']} failed or came back short; power-cycle and run again with the same --out to resume.{hint}")
    remaining = p["size"] - good
    padding = b"\xff" * min(CHUNK, remaining)
    with open(path, "ab") as f:
        for start in range(0, remaining, len(padding)):
            f.write(padding[:remaining - start])
    return good


def write_backup(out, parts, read, verify=True, say=print, *, allow_incomplete=False):
    """read(part, path) -> bool fills path with the partition's bytes. Returns the list of (sha256, relative path)."""
    best_effort = OPTIONAL_PARTITIONS if allow_incomplete else BEST_EFFORT
    degraded_path = out / DEGRADED
    degraded = json.loads(degraded_path.read_text()) if degraded_path.exists() else {}
    if unknown := degraded.keys() - OPTIONAL_PARTITIONS:
        raise RuntimeError(f"cannot resume: non-optional partitions were incomplete: {', '.join(sorted(unknown))}")
    if degraded.keys() - best_effort:
        raise RuntimeError("this folder already has unread ranges; use --allow-incomplete to resume, or choose a new folder")
    images = out / "images"
    images.mkdir(parents=True, exist_ok=True)
    partial = out / PARTIAL
    done = dict(reversed(l.split("  ", 1)) for l in partial.read_text().splitlines()) if partial.exists() else {}
    total, finished, started = sum(p["size"] for p in parts), 0, time.monotonic()
    sums = []
    for i, p in enumerate(parts, 1):
        name, path = image_name(p), images / image_name(p)
        rel = f"images/{name}"
        if rel in done and path.is_file() and path.stat().st_size == p["size"] and sha256_file(path) == done[rel]:
            say(f"[{i}/{len(parts)}] {p['name']}: already read, kept")
            sums.append((done[rel], rel))
            finished += p["size"]
            continue
        say(f"[{i}/{len(parts)}] reading {p['name']} ({p['size'] / 2**20:.1f} MiB)")
        good = read_whole(read, p, path, best_effort)
        digest = sha256_file(path)
        incomplete = good < p["size"]
        if verify and not incomplete:
            again = out / (name + ".verify")
            try:
                read_whole(read, p, again, ())  # A full first read still requires a full second read.
                if sha256_file(again) != digest:
                    raise RuntimeError(f"two reads of {p['name']} disagree; nothing was kept for it")
            finally:
                again.unlink(missing_ok=True)
        if incomplete:
            degraded[p["name"]] = {"read": good, "size": p["size"]}
            degraded_path.write_text(json.dumps(degraded, indent=1))
        elif p["name"] in degraded:
            del degraded[p["name"]]
            degraded_path.write_text(json.dumps(degraded, indent=1))
        with partial.open("a") as f:
            f.write(f"{digest}  {rel}\n")
        sums.append((digest, rel))
        finished += p["size"]
        if incomplete:
            say(f"  {p['name']}: bytes {good:#x}..{p['size']:#x} unread, filled with 0xFF")
            if i < len(parts):  # The download agent stops answering after a fault.
                raise NeedsRestart("Power-cycle the router and run Backup again with the same folder and options to continue.")
            continue
        rate = finished / max(time.monotonic() - started, 1e-9)
        say(f"  ok  {digest[:12]}   overall {finished / total:6.1%}  ETA {fmt_eta((total - finished) / rate)}")
    return sums


def save_snapshot_chip(out, config):
    """Bind a slot B snapshot before recording any partition, including when the GUI reuses a connection."""
    path = out / CHIP_IDENTITY
    chip = chip_identity(config.hwcode, config.meid)
    if path.exists():
        if json.loads(path.read_text()) != chip:
            raise ValueError('this snapshot belongs to another unit; choose a new folder')
    elif (out / PARTIAL).exists():
        raise ValueError('unfinished snapshot has no recorded chip identity; choose a new folder')
    else:
        path.write_text(json.dumps(chip))


def seal(out, sums, layout_text):
    """Write the files the guarded tools expect and the archive used as the second copy."""
    (out / "mtd.txt").write_text(layout_text)
    (out / "SHA256SUMS").write_text("".join(f"{d}  {r}\n" for d, r in sums))
    degraded = json.loads((out / DEGRADED).read_text()) if (out / DEGRADED).exists() else {}
    files = [*(rel for _, rel in sums), "mtd.txt", "SHA256SUMS"]
    files.extend(name for name in ("SNAPSHOT.json", CHIP_IDENTITY) if (out / name).is_file())
    if degraded:
        (out / NOTES).write_text("Degraded backup: the following byte ranges were not read.\n"
                                 "They are filled with 0xFF as placeholders, not verified as erased.\n" + "".join(
            f"{n}: bytes {d['read']:#x}..{d['size']:#x} not read (read {d['read'] >> 20} of {d['size'] >> 20} MiB)\n" for n, d in degraded.items()))
        files.extend((DEGRADED, NOTES))
    else:
        (out / NOTES).unlink(missing_ok=True)
    archive = out / "complete-captured-partitions.tar"
    with tarfile.open(archive, "w") as tar:
        for rel in files:
            tar.add(out / rel, arcname=rel)
    (out / "ARCHIVE.sha256").write_text(f"{sha256_file(archive)}  {archive.name}\n")
    (out / PARTIAL).unlink(missing_ok=True)
    return archive


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--loader", type=Path, required=True, help="download agent file (DA_BR.bin)")
    ap.add_argument("--chunk-mib", type=int, default=CHUNK >> 20, help="size of one READ-FLASH piece (the DA stops at 18 MiB, so keep it small)")
    ap.add_argument("--only", help="comma-separated partition names: a snapshot of just these (SNAPSHOT.json marks it); only slot_b_entry.py accepts one")
    ap.add_argument("--no-verify", action="store_true", help="read each partition once (half the time, no cross-check)")
    ap.add_argument("--allow-incomplete", action="store_true",
                    help="allow unread tails in optional partitions (expdb, user_data); unread data is not backed up")
    args = ap.parse_args()
    if args.chunk_mib <= 0:
        ap.error("--chunk-mib must be positive")
    out, loader = args.out.expanduser().resolve(), args.loader.expanduser().resolve()
    if (out / "ARCHIVE.sha256").exists():
        sys.exit("this folder already contains a sealed backup; choose a new folder")
    layout_text = LAYOUT.read_text()
    parts = parse_mtd(layout_text)
    if args.only:
        names = args.only.split(",")
        unknown = [n for n in names if n not in {p["name"] for p in parts}]
        if unknown:
            sys.exit(f"no such partition: {', '.join(unknown)}")
        parts = [p for p in parts if p["name"] in names]
    print(f"{len(parts)} partitions, {sum(p['size'] for p in parts) / 2**20:.0f} MiB"
          f"{'' if args.no_verify else ', each read twice'}; writing to {out}")
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    import read_by_name  # re-runs this script under the mtkclient venv when not frozen
    os.chdir(out)  # mtkclient drops its hwparam/state files in the working directory
    mtk = read_by_name.connect(out, loader)
    read_failed = False
    try:
        if args.only and {p['name'] for p in parts} == set(SLOT_B_SNAPSHOT):
            save_snapshot_chip(out, mtk.config)

        def read(p, path):
            nonlocal read_failed
            read_by_name.problems.attach()
            read_failed = True  # A transfer exception also leaves the download agent in an unknown state.
            read_failed = not read_chunked(
                lambda addr, n, name: mtk.daloader.readflash(addr=addr, length=n, filename=name, parttype=None, display=False) is True,
                p, path, chunk=args.chunk_mib << 20, say=lambda m, **kw: print(m, flush=True, **kw))
            return not read_failed

        sums = write_backup(out, parts, read, verify=not args.no_verify, allow_incomplete=args.allow_incomplete)
    except NeedsRestart as stop:
        print(f"\n{stop}")
        sys.exit(3)
    except (RuntimeError, ValueError) as stop:
        sys.exit(str(stop))
    finally:
        if read_failed and read_by_name.LIVE is mtk:
            read_by_name.release()
        else:
            read_by_name.power_cycle_note()
            mtk.port.close()
    if args.only:
        (out / "SNAPSHOT.json").write_text(json.dumps({"partitions": [p["name"] for p in parts]}))
    archive = seal(out, sums, layout_text)
    status = "sealed with unread ranges" if (out / NOTES).exists() else "complete"
    print(f"{'snapshot' if args.only else 'backup'} {status}: {len(sums)} partitions, archive {archive} ({sha256_file(archive)[:12]})")
    if status != "complete":
        print((out / NOTES).read_text().rstrip())
    read_by_name.problems.report()


if __name__ == "__main__":
    main()
