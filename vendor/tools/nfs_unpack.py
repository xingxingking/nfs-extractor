"""Unpack a local Impact NFS installation and recover hash-verified virtual paths."""

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import zlib
from collections import Counter, defaultdict
from pathlib import Path
from uuid import uuid4

from nfs_tables import ROOT, name_hash, read_index, read_resource, resource_compressed_size

HEX64 = re.compile(r"[0-9a-fA-F]{16}\Z")
BUCKET = re.compile(r"[0-9a-fA-F]{1,8}\Z")
SAFE_PART = re.compile(r'[^<>:"|?*\x00-\x1f\x7f]+\Z')
RESERVED = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", re.IGNORECASE)
HASH_PLACEHOLDER = re.compile(r"resource_[0-9a-f]{16}(?:\.|$)", re.IGNORECASE)
CONTAINER = re.compile(r"nfs/([0-9a-f])/\1[0-9a-f]{7}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def virtual_path(text: str) -> str:
    """Accept relative Windows-safe paths and preserve the source spelling."""
    normalized = text.replace("\\", "/")
    parts = normalized.split("/")
    if not normalized.isascii() or any(
        not SAFE_PART.fullmatch(part) or part.endswith((".", " ")) or RESERVED.match(part)
        for part in parts
    ):
        raise ValueError(f"Invalid virtual path: {text!r}")
    return normalized


def path_key(path: str) -> int:
    directory, _, filename = path.lower().rpartition("/")
    return name_hash(filename + directory)


def package_lists(install: Path, index: dict):
    filelists = [
        install / "FileListPC.txt",
        *sorted(install.glob("GameDataTranslateFileList_*.txt")),
    ]
    buckets = {}
    paths = []
    for file in filelists:
        with file.open(encoding="utf-8-sig", newline="") as stream:
            next(stream)
            for row in csv.reader(stream):
                if len(row) < 2:
                    continue
                if HEX64.fullmatch(row[0]) and BUCKET.fullmatch(row[1]):
                    key, bucket = int(row[0], 16), row[1]
                elif len(row) >= 3 and BUCKET.fullmatch(row[2]):
                    directory = row[1].replace("\\", "/").strip("/")
                    try:
                        path = virtual_path(f"{directory}/{row[0]}" if directory else row[0])
                    except ValueError:
                        continue
                    key, bucket = path_key(path), row[2]
                    if key in index:
                        paths.append((key, path, file.name))
                else:
                    continue
                if key not in index:
                    continue
                group = f"{int(bucket, 16):08x}"
                if buckets.setdefault(key, group) != group:
                    raise ValueError(f"Conflicting NFS containers for {key:016x}")
    return buckets, paths


def data_manifest_paths(path: Path, index_sha256: str):
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    if doc["PackageIndexSha256"] != index_sha256:
        raise ValueError("Data manifest and packageindex have different SHA-256 fingerprints")

    def path_for(row, prefix):
        name = row["Name"]
        if not HASH_PLACEHOLDER.match(name):
            return prefix + name
        return None

    for row in doc["Sources"]:
        prefix = "data/scene/" if row["Kind"] == "scene" else "data/db/"
        yield row["ResourceHash"], path_for(row, prefix), path.name
    for row in doc["Models"]:
        yield row["ResourceHash"], path_for(row, ""), path.name
    for row in doc["Collisions"]:
        yield row["ResourceHash"], path_for(row, "map/sknodemap/"), path.name
    prefixes = {
        "collision": "map/sknodemap/",
        "path-map": "map/sknodemap/",
        "scene": "data/scene/",
        "scene-script": "data/scene/",
        "translation": "data/db/",
        "table": "data/db/",
        "config": "data/db/",
        "cutscene": "cutscene/",
    }
    for row in doc.get("SupplementalAssets", []):
        prefix = prefixes.get(row["Kind"])
        if prefix is not None:
            yield row["ResourceHash"], path_for(row, prefix), path.name
    cutscenes = path.parent / "cutscene" / "manifest.json"
    if cutscenes.is_file():
        movie_doc = json.loads(cutscenes.read_text(encoding="utf-8-sig"))
        if movie_doc["PackageIndexSha256"] != index_sha256:
            raise ValueError(
                "Cutscene manifest and packageindex have different SHA-256 fingerprints"
            )
        for row in movie_doc["Resources"]:
            yield row["ResourceHash"], f"cutscene/{row['Stem']}.txt", "cutscene/manifest.json"


def names_from_index(index: dict, list_paths, manifest: Path | None, dictionaries, index_sha256):
    candidates = defaultdict(dict)

    def add(path, source, expected_key=None):
        if path is None:
            return
        try:
            cleaned = virtual_path(path)
        except ValueError:
            return
        key = path_key(cleaned)
        if key in index and (expected_key is None or expected_key == key):
            candidates[key].setdefault(cleaned.lower(), (cleaned, source))

    for key, path, source in list_paths:
        add(path, source, key)
    if manifest:
        for key, path, source in data_manifest_paths(manifest, index_sha256):
            add(path, source, int(key, 16))
    for dictionary in dictionaries:
        with dictionary.open(encoding="utf-8-sig") as stream:
            for line in stream:
                path = line.strip().split(":", 1)[0]
                if path and not path.isdecimal() and not path.startswith("#"):
                    add(path, dictionary.name)
    return candidates


def known_extension(payload: bytes) -> str:
    prefixes = (
        (b"DDS ", ".dds"),
        (b"\x89PNG\r\n\x1a\n", ".png"),
        (b"\xff\xd8\xff", ".jpg"),
        (b"OggS", ".ogg"),
        (b"\x1bLua", ".lua"),
        (b"PathMapVer0001", ".pgp"),
    )
    for signature, extension in prefixes:
        if payload.startswith(signature):
            return extension
    if payload[:4] == b"RIFF" and payload[8:12] == b"WAVE":
        return ".wav"
    if payload[:24].removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<?xml"):
        return ".xml"
    return ".bin"


def save_payload(destination: Path, payload: bytes, directories: set[Path]) -> None:
    if destination.parent not in directories:
        destination.parent.mkdir(parents=True, exist_ok=True)
        directories.add(destination.parent)
    output = destination.open("xb")
    try:
        with output:
            output.write(payload)
    except OSError:
        destination.unlink(missing_ok=True)
        raise


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def plan_records(install, index, index_sha256, manifest, dictionaries):
    buckets, list_paths = package_lists(install, index)
    names = names_from_index(index, list_paths, manifest, dictionaries, index_sha256)
    for key, (offset, size, checksum, stamp) in index.items():
        group = buckets.get(key)
        options = list(names.get(key, {}).values())
        original, source = options[0] if len(options) == 1 else (None, None)
        record = {
            "hash": f"{key:016x}",
            "virtual_path": original,
            "name_source": source,
            "container": f"nfs/{group[0]}/{group}" if group is not None else None,
            "offset": offset,
            "bytes": size,
            "index_checksum_raw": f"{checksum:08x}",
            "index_stamp_raw": f"{stamp:08x}",
        }
        if len(options) > 1:
            record["name_candidates"] = options
        yield record


def open_plan(directory, index, index_sha256):
    summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
    if summary["packageindex_sha256"] != index_sha256:
        raise ValueError("Inventory plan and local packageindex have different fingerprints")
    fields = (
        "hash",
        "virtual_path",
        "name_source",
        "container",
        "offset",
        "bytes",
        "index_checksum_raw",
        "index_stamp_raw",
        "name_candidates",
    )
    records = {}
    with (directory / "manifest.jsonl").open(encoding="utf-8") as stream:
        for row in map(json.loads, stream):
            key = int(row["hash"], 16)
            offset, size, checksum, stamp = index[key]
            if row["hash"] != f"{key:016x}" or (
                row["offset"],
                row["bytes"],
                row["index_checksum_raw"],
                row["index_stamp_raw"],
            ) != (offset, size, f"{checksum:08x}", f"{stamp:08x}"):
                raise ValueError(f"Inventory plan differs from packageindex for {key:016x}")
            if key in records or (
                row["container"] is not None and not CONTAINER.fullmatch(row["container"])
            ):
                raise ValueError(f"Invalid inventory container for {key:016x}")
            if (
                row["virtual_path"] is not None
                and path_key(virtual_path(row["virtual_path"])) != key
            ):
                raise ValueError(f"Inventory name differs from packageindex for {key:016x}")
            records[key] = {field: row[field] for field in fields if field in row}
    if len(records) != len(index):
        raise ValueError("Inventory plan does not cover the complete packageindex")
    return records.values()


def completed_records(output, plan):
    expected = {row["hash"]: row for row in plan}
    complete = {}
    safe_directories = set()
    with (output / "manifest.jsonl").open(encoding="utf-8") as stream:
        for row in map(json.loads, stream):
            if row["status"] != "extracted":
                continue
            key = row["hash"]
            original = expected[key]
            for field in (
                "virtual_path",
                "container",
                "offset",
                "bytes",
                "index_checksum_raw",
                "index_stamp_raw",
            ):
                if row[field] != original[field]:
                    raise ValueError(f"Resume input differs for {key}: {field}")
            relative = row["output"]
            name = original["virtual_path"]
            valid_path = (
                relative == f"named/{name}"
                if name
                else re.fullmatch(rf"unknown/{key[:2]}/{key}\.[a-z0-9]+", relative)
            )
            if not valid_path or not SHA256.fullmatch(row["sha256"]):
                raise ValueError(f"Invalid recorded output for {key}")
            path = output / relative
            if path.parent not in safe_directories:
                if not path.parent.resolve(strict=True).is_relative_to(output):
                    raise ValueError(
                        f"Existing output escaped the extraction directory: {relative}"
                    )
                safe_directories.add(path.parent)
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size != original["bytes"]:
                raise ValueError(f"Existing output size or type differs: {relative}")
            complete[key] = row
    return complete


def data_payloads(manifest, index_sha256):
    if manifest is None:
        return {}
    doc = json.loads(manifest.read_text(encoding="utf-8-sig"))
    if doc["PackageIndexSha256"] != index_sha256:
        raise ValueError("Data manifest and packageindex have different SHA-256 fingerprints")
    return {
        row["ResourceHash"]: (row["File"], row["Sha256"])
        for group in ("Sources", "Collisions", "Models", "SupplementalAssets")
        for row in doc.get(group, [])
    }


def read_data_payload(manifest, metadata, size):
    root = manifest.parent.resolve()
    path = (root / metadata[0]).resolve(strict=True)
    if not path.is_relative_to(root) or path.stat().st_size != size:
        raise ValueError("Data payload path or size differs")
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != metadata[1]:
        raise ValueError("Data payload SHA-256 differs")
    return payload


def write_json_line(log, record):
    log.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")


def unpack(
    install: Path,
    output: Path,
    manifest: Path | None,
    dictionaries,
    list_only: bool,
    *,
    inventory: Path | None = None,
    resume: bool = False,
):
    packageindex = install / "packageindex"
    index_sha256 = digest(packageindex)
    index = read_index(packageindex)
    plan = list(
        open_plan(inventory, index, index_sha256)
        if inventory
        else plan_records(install, index, index_sha256, manifest, dictionaries)
    )
    records = completed_records(output, plan) if resume else {}
    if resume and (output / "summary.json").is_file():
        prior = json.loads((output / "summary.json").read_text(encoding="utf-8"))
        if prior["packageindex_sha256"] != index_sha256 or prior["counts"].get("listed"):
            raise ValueError("Existing output belongs to another package or is inventory-only")
    pending = [row for row in plan if row["hash"] not in records]
    needed_bytes = sum(row["bytes"] for row in pending)
    if not list_only and needed_bytes > shutil.disk_usage(output.parent).free:
        raise ValueError(f"Insufficient disk space for {needed_bytes:,} pending bytes")
    output.mkdir(exist_ok=resume)
    if resume:
        print(
            f"Resuming with {len(records):,} completed files and {len(pending):,} pending entries.",
            flush=True,
        )
    raw = data_payloads(manifest, index_sha256) if not list_only else {}
    directories = set()
    groups = defaultdict(list)
    for row in pending:
        groups[row["container"]].append(row)
    log_path = output / "manifest.jsonl"
    with log_path.open("a" if resume else "x", encoding="utf-8", newline="\n") as log:
        for relative_container, resources in groups.items():
            stream = None
            container_size = 0
            container_error = "NFS container unavailable"
            if relative_container:
                try:
                    path = (install / relative_container).resolve(strict=True)
                    if not path.is_relative_to(install):
                        raise ValueError("NFS container escaped the installation")
                    stream = path.open("rb")
                    container_size = os.fstat(stream.fileno()).st_size
                except (OSError, ValueError) as error:
                    if stream:
                        stream.close()
                        stream = None
                    container_error = str(error)
            try:
                for row in sorted(resources, key=lambda entry: entry["offset"]):
                    record = row.copy()
                    encoded_key = row["hash"]
                    offset, size, key = row["offset"], row["bytes"], int(encoded_key, 16)
                    original = row["virtual_path"]
                    payload = None
                    try:
                        if stream is None:
                            raise ValueError(container_error)
                        if list_only:
                            stream.seek(offset)
                            compressed = resource_compressed_size(
                                stream.read(16), key, container_size - offset - 16
                            )
                        else:
                            payload, compressed = read_resource(
                                stream, offset, key, size, container_size
                            )
                        record["compressed_bytes"] = compressed
                        record["status"] = "listed" if list_only else "extracted"
                    except (OSError, ValueError, zlib.error) as error:
                        record.update(status="error", error=str(error))
                    if record["status"] == "error" and encoded_key in raw:
                        try:
                            payload = read_data_payload(manifest, raw[encoded_key], size)
                            record.pop("error")
                            record.update(status="extracted", payload_source="data-manifest")
                        except (OSError, ValueError) as error:
                            record["fallback_error"] = str(error)
                    if payload is not None:
                        if original:
                            relative = "named/" + original
                        else:
                            relative = (
                                f"unknown/{encoded_key[:2]}/{encoded_key}{known_extension(payload)}"
                            )
                        destination = output / relative
                        sha = hashlib.sha256(payload).hexdigest()
                        if resume and destination.is_file():
                            if destination.is_symlink() or digest(destination) != sha:
                                raise ValueError(f"Existing recovered output differs: {relative}")
                        else:
                            save_payload(destination, payload, directories)
                        record.update(output=relative, sha256=sha)
                    records[encoded_key] = record
                    write_json_line(log, record)
                    if len(records) % 10000 == 0:
                        print(f"{len(records):,}/{len(index):,} entries", flush=True)
            finally:
                if stream:
                    stream.close()
    if digest(packageindex) != index_sha256:
        raise ValueError("packageindex changed during unpacking")
    if resume:
        staged = output / f".manifest-{uuid4().hex}.jsonl"
        with staged.open("x", encoding="utf-8", newline="\n") as log:
            for row in plan:
                write_json_line(log, records[row["hash"]])
        staged.replace(log_path)
    counts = Counter(row["status"] for row in records.values())
    by_source = Counter(row["name_source"] for row in records.values() if row["name_source"])
    counts["processed"] = len(records)
    counts["confirmed_names"] = sum(by_source.values())
    counts["unresolved_names"] = len(records) - counts["confirmed_names"]
    counts["ambiguous_names"] = sum(bool(row.get("name_candidates")) for row in records.values())
    counts["extracted_bytes"] = sum(
        row["bytes"] for row in records.values() if row["status"] == "extracted"
    )
    counts["data_payloads"] = sum(
        row.get("payload_source") == "data-manifest" for row in records.values()
    )
    summary = {
        "packageindex_sha256": index_sha256,
        "index_entries": len(index),
        "uncompressed_bytes": sum(entry[1] for entry in index.values()),
        "counts": dict(counts),
        "confirmed_names_by_source": dict(by_source),
    }
    staged = output / f".summary-{uuid4().hex}.json"
    with staged.open("x", encoding="utf-8") as log:
        json.dump(summary, log, ensure_ascii=False, indent=2)
        log.write("\n")
    staged.replace(output / "summary.json")
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return 1 if counts["error"] else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--install", type=Path, required=True, help="Client directory with packageindex and nfs"
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="New output directory below work/exports"
    )
    parser.add_argument("--data-manifest", type=Path, help="Optional matching server Data manifest")
    parser.add_argument(
        "--names",
        type=Path,
        action="append",
        default=[],
        help="UTF-8 virtual paths or GameDataFileList.txt. May be repeated.",
    )
    parser.add_argument(
        "--list-only",
        action="store_true",
        help="Check headers and write manifests without extracting",
    )
    parser.add_argument(
        "--plan", type=Path, help="Directory of an earlier inventory for the same packageindex"
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Retry pending entries without rewriting completed files",
    )
    args = parser.parse_args()
    if args.resume and args.list_only:
        parser.error("--resume and --list-only cannot be combined")
    if args.plan and args.names:
        parser.error("--plan already supplies original-name candidates")
    try:
        install = args.install.resolve(strict=True)
        output = args.output.resolve()
        exports = (ROOT / "work" / "exports").resolve()
        if (
            output == exports
            or not output.is_relative_to(exports)
            or (output.exists() != args.resume)
            or output.is_relative_to(install)
        ):
            raise ValueError(
                "Use a new work/exports directory, or pass --resume for an existing extraction"
            )
        output.parent.mkdir(parents=True, exist_ok=True)
        return unpack(
            install,
            output,
            args.data_manifest,
            args.names,
            args.list_only,
            inventory=args.plan,
            resume=args.resume,
        )
    except (OSError, ValueError, KeyError, StopIteration) as error:
        print(f"NFS unpack failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
