"""Read selected Aura Kingdom Impact NFS tables from a local sample snapshot."""

import argparse
import csv
import hashlib
import json
import struct
import zlib
from pathlib import Path
from typing import BinaryIO

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TABLES = ("C_Item.ini", "C_Biology.ini", "T_Item_cn.ini", "T_Biology_cn.ini")
WORLD_TABLES = DEFAULT_TABLES + (
    "C_Mission.ini",
    "T_Mission_cn.ini",
    "C_MissionList.ini",
    "C_Node.ini",
    "T_Node_cn.ini",
    "C_Transport.ini",
    "C_Partner.ini",
    "T_Partner_cn.ini",
    "C_PartnerGrow.ini",
    "C_PartnerTalk.ini",
    "C_PartnerMission.ini",
    "C_PartnerMemories.ini",
    "C_PartnerCombo.ini",
    "C_PartnerSoulInfusion.ini",
    "T_PartnerSoulInfusion_cn.ini",
    "C_EudemonStarAbility.ini",
    "C_EudemonBackground.ini",
    "T_EudemonBackground_cn.ini",
    "C_EudemonCollect.ini",
    "T_EudemonCollect_cn.ini",
    "C_EudemonTalk.ini",
    "C_EudemonRank.ini",
    "T_EudemonRank_cn.ini",
    "C_EudemonBattle.ini",
    "T_EudemonBattle_cn.ini",
    "C_EudemonBattleItem.ini",
    "C_EudemonBattleMap.ini",
    "C_EudemonBattleMission.ini",
    "C_EudemonBattleBiology.ini",
    "C_EudemonBattleSpell.ini",
    "C_EudemonBattleEnchant.ini",
    "T_EudemonBattleMap_cn.ini",
    "T_EudemonBattleMission_cn.ini",
    "T_EudemonBattleBiology_cn.ini",
    "T_EudemonBattleSpell_cn.ini",
    "T_EudemonBattleEnchant_cn.ini",
)


def name_hash(text: str, bits: int = 64) -> int:
    """ASCII resource-name hash observed in game.bin 18.0.1.57 via IDA MCP."""
    value = 0
    for byte in text.encode("ascii"):
        value = ((value * 16777619) ^ byte) & ((1 << bits) - 1)
    return value


def read_index(path: Path) -> dict[int, tuple[int, int, int, int]]:
    data = path.read_bytes()
    if len(data) < 4 or struct.unpack_from("<I", data)[0] != 0x20190503:
        raise ValueError("Unsupported packageindex magic")
    if (len(data) - 4) % 24:
        raise ValueError("Truncated packageindex")
    entries = {}
    for key, offset, size, checksum, stamp in struct.iter_unpack("<QIIII", data[4:]):
        if key in entries:
            raise ValueError(f"Duplicate resource hash: {key:016x}")
        entries[key] = (offset ^ (key & 0xFFFFFFFF), size ^ (key & 0xFFFFFFFF), checksum, stamp)
    return entries


def resource_compressed_size(header: bytes, key: int, available: int) -> int:
    if len(header) != 16:
        raise ValueError("Resource header is outside container")
    stored_key, _checksum, encoded_length = struct.unpack("<QII", header)
    length = encoded_length ^ (key & 0xFFFFFFFF)
    if stored_key != key or length > available:
        raise ValueError("Resource hash mismatch or truncated compressed payload")
    return length


def inflate_resource(compressed: bytes, size: int) -> bytes:
    decoder = zlib.decompressobj()
    result = decoder.decompress(compressed, size + 1)
    if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail or len(result) != size:
        raise ValueError("Zlib stream or uncompressed size does not match index")
    return result


def read_table(blob: bytes, offset: int, key: int, size: int) -> tuple[bytes, int]:
    if offset < 0:
        raise ValueError("Resource header is outside container")
    start = offset + 16
    length = resource_compressed_size(blob[offset:start], key, len(blob) - start)
    return inflate_resource(blob[start : start + length], size), length


def read_resource(
    stream: BinaryIO, offset: int, key: int, size: int, container_size: int
) -> tuple[bytes, int]:
    stream.seek(offset)
    length = resource_compressed_size(stream.read(16), key, container_size - offset - 16)
    compressed = stream.read(length)
    if len(compressed) != length:
        raise ValueError("Compressed payload ended before its declared length")
    return inflate_resource(compressed, size), length


def parse_records(data: bytes, encoding: str = "utf-8-sig") -> tuple[str, int, list[list[str]]]:
    # Fields can contain LF and CRLF. Only the pipe delimiter establishes record boundaries.
    text = data.decode(encoding)
    if text.startswith("|"):
        text = text[1:]
    tokens = text.split("|")
    version, columns_text = tokens[:2]
    columns = int(columns_text)
    fields = tokens[2:]
    if columns <= 0 or fields[-1].strip():
        raise ValueError("Unsupported table header or missing final delimiter")
    fields.pop()
    if len(fields) % columns:
        raise ValueError("Table field count is not a multiple of its declared column count")
    records = [fields[i : i + columns] for i in range(0, len(fields), columns)]
    for record in records:
        record[0] = record[0].strip("\r\n")
        if not record[0].isdigit():
            raise ValueError(f"Invalid record ID: {record[0]!r}")
    return version, columns, records


def parse_table(data: bytes, encoding: str = "utf-8-sig", translation: bool = False):
    version, columns, records = parse_records(data, encoding)
    layout = None
    if translation:
        # Client translation reader skips this group before reading ID/text records.
        if not records or records[0][0] != "1" or not all(x.isdigit() for x in records[0]):
            raise ValueError("Invalid translation column mapping")
        layout = records.pop(0)
    ids = [int(row[0]) for row in records]
    if len(set(ids)) != len(ids) or any(x > 0xFFFFFFFF for x in ids):
        raise ValueError("Duplicate or out-of-range client ID")
    return version, columns, records, layout


def resource_location(name: str, directory: str, index: dict):
    normalized = name.lower()
    key = name_hash(normalized + directory)
    group = name_hash(normalized[:4], 32)
    relative = Path("nfs") / f"{group >> 28:x}" / f"{group:08x}"
    offset, size, checksum, stamp = index[key]
    return key, relative, offset, size, checksum, stamp


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--table", action="append", help="Virtual table basename; may be repeated")
    parser.add_argument(
        "--preset",
        choices=("world", "world-skills"),
        help="Export world tables, optionally including ordinary skills/effects",
    )
    parser.add_argument("--scene", action="append", help="Scene key such as S001; may be repeated")
    args = parser.parse_args()
    sample, output = args.sample.resolve(), args.output.resolve()
    if not sample.is_relative_to((ROOT / "work" / "samples").resolve()):
        parser.error("--sample must be inside work/samples/")
    if not output.is_relative_to((ROOT / "work" / "exports").resolve()):
        parser.error("--output must be inside work/exports/")
    if output.exists() and any(output.iterdir()):
        parser.error("--output must be empty; existing exports are never overwritten")
    index = read_index(sample / "packageindex")
    extracted = {}
    evidence = []
    if args.table and args.preset:
        parser.error("--table and --preset cannot be combined")
    presets = {
        "world": WORLD_TABLES,
        "world-skills": WORLD_TABLES + ("C_Spell.ini", "C_Enchant.ini"),
    }
    for name in args.table or presets.get(args.preset, DEFAULT_TABLES):
        if Path(name).name != name or not name.lower().endswith(".ini"):
            parser.error("--table must be an .ini basename")
        key, relative, offset, size, checksum, stamp = resource_location(name, "data/db", index)
        blob = (sample / relative).read_bytes()
        data, compressed_size = read_table(blob, offset, key, size)
        encoding = "big5" if name in ("C_MissionList.ini", "C_Transport.ini") else "utf-8-sig"
        version, columns, records, layout = parse_table(data, encoding, name.startswith("T_"))
        extracted[name] = (data, records)
        evidence.append(
            {
                "virtual_path": f"data/db/{name}",
                "resource_hash": f"{key:016x}",
                "container": relative.as_posix(),
                "container_sha256": hashlib.sha256(blob).hexdigest(),
                "offset": offset,
                "compressed_size": compressed_size,
                "uncompressed_size": size,
                "index_checksum_raw": f"{checksum:08x}",
                "index_stamp_raw": f"{stamp:08x}",
                "table_sha256": hashlib.sha256(data).hexdigest(),
                "version": version,
                "columns": columns,
                "record_count": len(records),
                "encoding": encoding,
                "translation_layout": layout,
            }
        )
    output.mkdir(parents=True, exist_ok=True)
    for name, (data, _records) in extracted.items():
        (output / name).write_bytes(data)
    for base, translated, name_column, translated_column in (
        ("C_Item.ini", "T_Item_cn.ini", 7, 1),
        ("C_Biology.ini", "T_Biology_cn.ini", 5, 1),
        ("C_Mission.ini", "T_Mission_cn.ini", 2, 1),
        ("C_Node.ini", "T_Node_cn.ini", 1, 1),
        ("C_Partner.ini", "T_Partner_cn.ini", 4, 2),
    ):
        if base not in extracted or translated not in extracted:
            continue
        translations = {int(row[0]): row[translated_column] for row in extracted[translated][1]}
        with (output / base.replace(".ini", "-names.tsv")).open(
            "w", encoding="utf-8-sig", newline=""
        ) as stream:
            writer = csv.writer(stream, delimiter="\t")
            writer.writerow(("id", "name_base", "name_cn"))
            for row in extracted[base][1]:
                writer.writerow((row[0], row[name_column], translations.get(int(row[0]), "")))
    scenes = []
    for scene in args.scene or []:
        if not scene.isascii() or not scene.isalnum():
            parser.error("--scene must be an ASCII alphanumeric key")
        name = scene + ".ini"
        key, relative, offset, size, _checksum, _stamp = resource_location(
            name, "data/scene", index
        )
        blob = (sample / relative).read_bytes()
        data, compressed_size = read_table(blob, offset, key, size)
        text = data.decode("utf-8-sig")
        (output / "scenes").mkdir(exist_ok=True)
        (output / "scenes" / name).write_bytes(data)
        scenes.append(
            {
                "virtual_path": f"data/scene/{name}",
                "container": relative.as_posix(),
                "container_sha256": hashlib.sha256(blob).hexdigest(),
                "offset": offset,
                "resource_hash": f"{key:016x}",
                "uncompressed_size": size,
                "compressed_size": compressed_size,
                "sha256": hashlib.sha256(data).hexdigest(),
                "sections": [
                    line.split("]", 1)[0][1:] for line in text.splitlines() if line.startswith("[")
                ],
            }
        )
    if "C_Node.ini" in extracted:
        scene_index = []
        for row in extracted["C_Node.ini"][1]:
            scene = row[11]
            if not scene:
                continue
            key, relative, offset, size, _checksum, _stamp = resource_location(
                scene + ".ini", "data/scene", index
            )
            scene_index.append(
                {
                    "map_id": int(row[0]),
                    "name_base": row[1],
                    "scene_key": scene,
                    "resource_hash": f"{key:016x}",
                    "container": relative.as_posix(),
                    "offset": offset,
                    "uncompressed_size": size,
                    "exported": any(x["virtual_path"] == f"data/scene/{scene}.ini" for x in scenes),
                }
            )
        (output / "scene-index.json").write_text(
            json.dumps(scene_index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    summary = {
        "format_version": 2,
        "sample": sample.name,
        "game_sha256": hashlib.sha256((sample / "game.bin").read_bytes()).hexdigest(),
        "packageindex_sha256": hashlib.sha256((sample / "packageindex").read_bytes()).hexdigest(),
        "validation": (
            "resource hash, index size, zlib EOF and Adler-32; custom checksum unverified"
        ),
        "tables": evidence,
        "scenes": scenes,
    }
    (output / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
