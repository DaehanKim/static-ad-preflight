#!/usr/bin/env python3
"""Check a folder or ZIP of static display ads against a brief and/or earlier delivery."""
import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
import unicodedata
import zipfile
import zlib

try:
    from PIL import Image, ImageOps
except ImportError:
    raise SystemExit("Install Pillow first with python -m pip install -U Pillow")

DEFAULT_SIZES = {
    (200, 200), (240, 400), (250, 250), (250, 360), (300, 250), (336, 280),
    (580, 400), (120, 600), (160, 600), (300, 600), (300, 1050), (468, 60),
    (728, 90), (930, 180), (970, 90), (970, 250), (980, 120), (300, 50),
    (320, 50), (320, 100),
}
MAX_ITEMS = 500
MAX_TOTAL = 100_000_000
MAX_FILE = 8_000_000
MAX_PIXELS = 12_000_000
TYPES = {".png": "PNG", ".jpeg": "JPEG", ".jpg": "JPEG"}
SIZE_TOKEN = re.compile(r"(?<!\d)(\d{2,5})[xX×](\d{2,5})(?!\d)")


class InputError(ValueError):
    """The input cannot be compared reliably."""


def clean_name(value):
    path = unicodedata.normalize("NFC", value.replace("\\", "/"))
    parts = path.split("/")
    if (len(path) > 1024 or any(x in ("", ".", "..") for x in parts)
            or ":" in path or any(unicodedata.category(x) in {"Cf", "Cc", "Cs"} for x in path)):
        raise InputError("Ambiguous filename. Use simple relative paths.")
    return path


def ignore(name):
    parts = name.split("/")
    return ("__MACOSX" in parts or parts[-1] in (".DS_Store", "Thumbs.db")
            or parts[-1].startswith("._"))


def files(source):
    """Read each member in memory. Never unpack an archive to disk."""
    if source.is_symlink():
        raise InputError("Select the original folder or archive, not a symlink.")
    if source.is_dir():
        n = 0
        for parent, dirs, names in os.walk(source, onerror=raise_error):
            n += len(dirs) + len(names)
            if n > 2 * MAX_ITEMS:
                raise InputError("Too many directory entries.")
            for item in sorted(dirs + names):
                child = Path(parent) / item
                if child.is_symlink():
                    raise InputError("Symlinks are not supported.")
                if child.is_dir():
                    continue
                if not child.is_file():
                    raise InputError("Only regular files are supported.")
                name = clean_name(child.relative_to(source).as_posix())
                if not ignore(name):
                    yield name, child.stat().st_size, child.open
        return
    if not source.is_file() or source.stat().st_size > MAX_TOTAL + 5_000_000:
        raise InputError("Select a folder or a ZIP no larger than 105 MB.")
    with zipfile.ZipFile(source) as bundle:
        if len(bundle.infolist()) > 2 * MAX_ITEMS:
            raise InputError("Too many ZIP entries.")
        for member in bundle.infolist():
            if member.is_dir():
                continue
            name = clean_name(member.orig_filename)
            if ignore(name):
                continue
            if (stat.S_ISLNK(member.external_attr >> 16) or member.flag_bits & 1
                    or member.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED)):
                raise InputError("Use an unencrypted ZIP with ordinary stored or deflated files.")
            yield name, member.file_size, lambda mode: bundle.open(member, "r")


def raise_error(error):
    raise error


def inspect(name, data):
    record = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
              "size": None, "issues": []}
    suffix = Path(name).suffix.lower()
    if suffix not in TYPES:
        record["issues"].append("unsupported file type")
        return record
    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as pic:
            if pic.width * pic.height > MAX_PIXELS or pic.width > 16384 or pic.height > 16384:
                raise InputError("Image too large to inspect: " + name)
            if pic.format != TYPES[suffix]:
                record["issues"].append("extension does not match the image format")
            if getattr(pic, "n_frames", 1) != 1:
                record["issues"].append("expected a still image")
            pic.verify()
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as pic:
            pic.load()
            oriented = ImageOps.exif_transpose(pic)
            size = oriented.size
            if pic.size != size:
                record["issues"].append("EXIF rotation changes dimensions")
            record["size"] = list(size)
            tokens = SIZE_TOKEN.findall(name.split("/")[-1])
            if tokens and any(tuple(map(int, t)) != size for t in tokens):
                record["issues"].append("filename size does not match pixels")
    except InputError:
        raise
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError,
            RuntimeError, zlib.error):
        record["issues"].append("unreadable image")
    return record


def load_set(source):
    records, seen, total = {}, set(), 0
    for name, length, opener in files(Path(source)):
        if name.casefold() in seen:
            raise InputError("Duplicate or case-conflicting path: " + name)
        seen.add(name.casefold())
        total += length
        if length > MAX_FILE or total > MAX_TOTAL or len(seen) > MAX_ITEMS:
            raise InputError("Limit per set: 500 files, 8 MB each and 100 MB combined.")
        with opener("rb") as f:
            data = f.read(length + 1)
        if len(data) != length:
            raise InputError("Unexpected length for " + name)
        records[name] = inspect(name, data)
    if not records:
        raise InputError("No files to inspect.")
    return records


def positive(text):
    if not re.fullmatch(r"[1-9][0-9]{0,6}", str(text)):
        raise ValueError("Expected a positive whole number")
    return int(text)


def read_brief(path, default_limit):
    rules, seen = {}, set()
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream, strict=True)
        for i, row in enumerate(rows, start=2):
            cols = set(row)
            if (not {"Filename", "Width", "Height"} <= cols
                    or cols - {"Filename", "Width", "Height", "Max KB"}
                    or len(rows.fieldnames) != len(cols) or None in row.values()):
                raise InputError("Use Filename,Width,Height with optional Max KB.")
            name = clean_name(row["Filename"])
            if name.casefold() in seen or len(rules) >= MAX_ITEMS:
                raise InputError("Duplicate, conflicting or excess entry on brief row %d." % i)
            seen.add(name.casefold())
            size = [positive(row["Width"]), positive(row["Height"])]
            rules[name] = (size, positive(row.get("Max KB") or default_limit))
    if not rules:
        raise InputError("The brief is empty.")
    return rules


def compare(latest, earlier=None, rules=None, max_kb=150, any_size=False):
    old = earlier or {}
    names = set(latest) | set(old) | set(rules or {})
    results = []
    for name in sorted(names):
        prev, item = old.get(name), latest.get(name)
        if item is None:
            status = "missing"
            issues = ["missing file"]
        else:
            issues = list(item["issues"])
            status = "checked"
            if earlier is not None:
                status = ("added" if prev is None else "unchanged"
                          if prev["sha256"] == item["sha256"] else "changed")
            limit = max_kb
            if rules is not None and name in rules:
                size, limit = rules[name]
                if item["size"] != size:
                    issues.append("brief requires %dx%d" % tuple(size))
            elif rules is not None:
                issues.append("not in brief")
            elif not any_size and item["size"] and tuple(item["size"]) not in DEFAULT_SIZES:
                issues.append("outside the 20 display sizes")
            if item["bytes"] > limit * 1000:
                issues.append("over %d KB" % limit)
        results.append({"path": name, "status": status, "issues": issues,
                        "bytes": item["bytes"] if item else None,
                        "size": item["size"] if item else None,
                        "sha256": item["sha256"] if item else None,
                        "prior_sha256": prev["sha256"] if prev else None})
    counts = {k: sum(x["status"] == k for x in results)
              for k in ("checked", "unchanged", "changed", "added", "missing")}
    counts["flagged"] = sum(bool(x["issues"]) for x in results)
    return {"summary": counts, "files": results}


def render(result):
    print("  ".join("%d %s" % (v, k) for k, v in result["summary"].items() if v))
    for item in result["files"]:
        if item["issues"] or item["status"] in ("changed", "added", "missing"):
            print("%-10s %s%s" % (item["status"].upper(), item["path"],
                  "  | " + ", ".join(item["issues"]) if item["issues"] else ""))


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("delivery", type=Path)
    cli.add_argument("--baseline", type=Path, help="Compare paths and SHA-256 digests with this delivery.")
    group = cli.add_mutually_exclusive_group()
    group.add_argument("--brief", type=Path, help="CSV with Filename,Width,Height and optional Max KB.")
    group.add_argument("--any-size", action="store_true", help="Skip the default display size list.")
    cli.add_argument("--max-kb", type=positive, default=150, help="Default decimal KB cap per file.")
    cli.add_argument("--json", action="store_true", help="Machine-readable output, including every file.")
    cli.add_argument("--require-match", action="store_true", help="Fail on additions and byte changes.")
    args = cli.parse_args(argv)
    if args.require_match and not args.baseline:
        cli.error("--require-match needs --baseline")
    try:
        rules = read_brief(args.brief, args.max_kb) if args.brief else None
        before = load_set(args.baseline) if args.baseline else None
        result = compare(load_set(args.delivery), before, rules, args.max_kb, args.any_size)
    except (OSError, EOFError, ValueError, csv.Error, zipfile.BadZipFile,
            RuntimeError, zlib.error) as error:
        print("Input error: " + str(error), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        render(result)
    counts = result["summary"]
    return int(bool(counts["flagged"] or (args.require_match and (counts["changed"] or counts["added"]))))


if __name__ == "__main__":
    sys.exit(main())
