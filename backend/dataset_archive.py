"""Private export files. Validate by identity and content, never by row position."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import wave
from pathlib import Path
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell


class MappingError(ValueError):
    """A package-level error: publishing even a subset would be unsafe."""


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def file_hash(path: Path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_wav(blob: bytes, expected_hash: str):
    if sha(blob) != expected_hash:
        raise ValueError("标准 WAV SHA-256 不匹配")
    try:
        if blob[:4] != b"RIFF" or int.from_bytes(blob[4:8], "little") + 8 != len(blob):
            raise ValueError("WAV 容器长度异常")
        with wave.open(io.BytesIO(blob), "rb") as w:
            if (w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getcomptype()) != (
                    16000, 1, 2, "NONE"):
                raise ValueError("需要 16 kHz 单声道 16 位 PCM WAV")
            n = w.getnframes()
            samples = w.readframes(n)
            if not n or len(samples) != n * 2:
                raise ValueError("WAV 为空或不完整")
            # Compare decoded samples as well as files with potentially different headers.
            return sha(samples)
    except (EOFError, wave.Error, OSError) as exc:
        raise ValueError("WAV 无法完整解码") from exc


def csv_safe(value):
    # Preserve textual metadata without allowing Excel to evaluate it as a formula.
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@", "'")) else value


def write_tables(z, docs, formats):
    keys = list(docs[0])
    if "csv" in formats:
        buf = io.StringIO(newline="")
        writer = csv.writer(buf)
        writer.writerow(keys)
        for doc in docs:
            writer.writerow([csv_safe(doc[k]) for k in keys])
        z.writestr("metadata.csv", buf.getvalue().encode("utf-8-sig"))
    if "xlsx" in formats:
        book = Workbook(write_only=True)
        sheet = book.create_sheet("metadata")
        sheet.freeze_panes = "B2"
        sheet.append(keys)
        for doc in docs:
            cells = []
            for k in keys:
                cell = WriteOnlyCell(sheet, value=doc[k])
                cell.data_type = "s"
                cells.append(cell)
            sheet.append(cells)
        data = io.BytesIO()
        book.save(data)
        book.close()
        z.writestr("metadata.xlsx", data.getvalue())
    if "jsonl" in formats:
        z.writestr("manifest.jsonl", "".join(dump(doc) + "\n" for doc in docs).encode("utf-8"))


def write_package(path, members, formats, report):
    with ZipFile(path, "w", compression=ZIP_DEFLATED, compresslevel=2) as z:
        for member in members:
            doc = member["doc"]
            try:
                standard = member["wav"].read_bytes()
                original = member["raw"].read_bytes() if doc["raw_path"] else b""
            except OSError:
                # Missing files are isolated by per-member readback and the package is rebuilt.
                standard = original = b""
            z.writestr(doc["wav_path"], standard)
            if doc["txt_path"]:
                z.writestr(doc["txt_path"], doc["training_label"].encode("utf-8"))
            if doc["raw_path"]:
                z.writestr(doc["raw_path"], original)
        write_tables(z, [m["doc"] for m in members], formats)
        z.writestr("integrity.json", dump(report).encode("utf-8"))
        z.writestr("excluded.jsonl", "".join(dump(x) + "\n" for x in report["excluded"]).encode("utf-8"))


def compare_table(source, iterable, expected):
    seen = set()
    for item in iterable:
        rid = item.get("recording_id")
        if rid not in expected or rid in seen:
            raise MappingError(f"{source} 含无关或重复的录音编号")
        target = expected[rid]
        if source == "metadata.csv":
            target = {k: csv_safe(v) for k, v in target.items()}
        if item != target:
            raise MappingError(f"{source} 与冻结清单不一致，录音 {rid}")
        seen.add(rid)
    if seen != expected.keys():
        raise MappingError(f"{source} 有录音缺失")


def compare_rows(source, records, expected):
    header = next(records, [])
    if list(header) != list(next(iter(expected.values()))):
        raise MappingError(f"{source} 表头与冻结字段不一致")
    def read():
        for row in records:
            if len(row) != len(header):
                raise MappingError(f"{source} 列数异常")
            yield dict(zip(header, ("" if x is None else x for x in row)))
    compare_table(source, read(), expected)


def verify_package(path, docs, formats, report):
    """Isolate unreadable audio. Stop on ambiguous mappings, duplicate IDs or label mixups."""
    expected = {d["recording_id"]: d for d in docs}
    if not docs or len(expected) != len(docs):
        raise MappingError("成员清单为空或录音重复")
    failures = {}
    with ZipFile(path) as z:
        names = {"integrity.json", "excluded.jsonl"}
        if len(set(z.namelist())) != len(z.namelist()):
            raise MappingError("压缩包内路径重复")
        if json.loads(z.read("integrity.json")) != report or (
            [json.loads(line) for line in z.read("excluded.jsonl").splitlines()] != report["excluded"]
        ):
            raise MappingError("完整性报告或排除清单不一致")
        if "xlsx" in formats:
            names.add("metadata.xlsx")
            book = load_workbook(io.BytesIO(z.read("metadata.xlsx")), read_only=True, data_only=False)
            try:
                compare_rows("metadata.xlsx", book.active.iter_rows(values_only=True), expected)
            finally:
                book.close()
        if "csv" in formats:
            names.add("metadata.csv")
            buf = io.StringIO(z.read("metadata.csv").decode("utf-8-sig"), newline="")
            compare_rows("metadata.csv", csv.reader(buf), expected)
        if "jsonl" in formats:
            names.add("manifest.jsonl")
            compare_table("manifest.jsonl", (json.loads(x) for x in z.read("manifest.jsonl").splitlines()), expected)
        seen = set()
        for rid, doc in expected.items():
            wav_name = f"wav/{rid}.wav"
            txt_name = f"labels/{rid}.txt" if "txt" in formats and doc["training_label"] else ""
            raw_name = f"raw/{rid}.{doc['raw_format']}" if "raw" in formats else ""
            if (doc["wav_path"], doc["txt_path"], doc["raw_path"]) != (wav_name, txt_name, raw_name):
                raise MappingError(f"文件名和录音编号不一致，录音 {rid}")
            names.update(x for x in (wav_name, txt_name, raw_name) if x)
            if txt_name and z.read(txt_name) != doc["training_label"].encode("utf-8"):
                raise MappingError(f"TXT 与确认标签不一致，录音 {rid}")
            try:
                pcm = check_wav(z.read(wav_name), doc["wav_sha256"])
                if pcm in seen and report["mode"] == "training":
                    raise ValueError("音频内容重复")
                if raw_name and sha(z.read(raw_name)) != doc["raw_sha256"]:
                    raise ValueError("原音 SHA-256 不匹配")
                seen.add(pcm)
            except (KeyError, BadZipFile, ValueError) as e:
                failures[rid] = str(e)
        if (set(z.namelist()) != names and not failures) or set(z.namelist()) - names:
            raise MappingError("压缩包文件与冻结清单不匹配")
    return failures
