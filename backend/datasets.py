"""V0.5 local-only dataset publication and consent lifecycle."""
from __future__ import annotations

import json
import re
import tempfile
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from zipfile import BadZipFile

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .db import DATA, db, now, one, rows, uid
from .security import admin, require
from .dataset_archive import MappingError, check_wav, dump, file_hash, verify_package, write_package

router = APIRouter(prefix="/api/datasets", dependencies=[Depends(admin)])
ARCHIVES = DATA / "datasets"


class Export(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field("", max_length=120)
    mode: Literal["general", "training"] = "training"
    formats: list[Literal["txt", "xlsx", "csv", "jsonl", "raw"]] = Field(
        default_factory=lambda: ["txt", "xlsx", "csv", "jsonl"], min_length=1)
    campaign_ids: list[str] = []
    corpus_id: str = ""
    participant_code: str = ""
    language: str = ""
    term: str = ""
    start: date | None = None
    end: date | None = None
    assistance: Literal["","none","heard"]=""
    quality: str = ""
    review: str = ""
    purpose: str = ""

    @model_validator(mode="after")
    def consistent(self):
        if self.start and self.end and self.start > self.end:
            raise ValueError("结束日期不能早于开始日期")
        if self.mode == "training" and "raw" in self.formats:
            raise ValueError("原音仅供通用检查")
        if self.mode == "general" and not {"csv", "xlsx", "jsonl"}.intersection(self.formats):
            raise ValueError("通用检查至少需要一份元数据清单")
        return self


SELECT = """
 SELECT r.*,coalesce(d.demo_state,'unknown') demo_state,d.demo_count,d.demo_completed,d.demo_speed,d.demo_source,d.demo_version,
   (h1.assignment_id IS NOT NULL OR coalesce(d.demo_ever,0)) demo_ever,d.demo_events,w.storage_key wav_key,w.sha256 wav_sha256,w.parent_asset_id,
   w.duration,w.size wav_size,h.storage_key raw_key,h.format raw_format,h.size raw_size,
   t.version consent_version,t.campaign_id consent_campaign_id,s.consent_id session_consent_id,
   (ac.id IS NOT NULL) authorized,
   (SELECT COUNT(*) FROM annotations n WHERE n.recording_id=r.id AND n.label_status='approved') approved_labels
 FROM recording_links r JOIN audio_assets w ON w.id=r.standard_asset_id
 JOIN audio_assets h ON h.id=r.raw_asset_id JOIN recording_sessions s ON s.id=r.recording_session_id
 JOIN consents t ON t.id=r.consent_id LEFT JOIN active_consents ac ON ac.id=t.id
 LEFT JOIN demo_attempt d ON d.recording_id=r.id LEFT JOIN demo_heard h1 ON h1.assignment_id=r.assignment_id
 ORDER BY r.received_at,r.id
"""

DOC_FIELDS = """assignment_id take_no upload_id recording_session_id campaign_id campaign_name
campaign_revision_id corpus_id item_id item_revision_id source_import_id source_line external_id
participant_id participant_code consent_id consent_version accepted_at recorded_at received_at
kind prompt_text reading language category terms source_asr_label candidate_label label_source
actual_transcript normalized_text label_status label_revision review_version reviewer_id reviewed_at
audio_status qc_state purpose campaign_purpose raw_asset_id raw_format wav_sha256 duration route demo_state demo_count demo_completed demo_speed demo_source demo_version demo_ever demo_events""".split()


def exported_ids(c):
    return {r[0] for r in c.execute("""SELECT DISTINCT m.recording_id FROM dataset_members m
        JOIN dataset_versions v ON v.id=m.dataset_version_id JOIN active_consents a ON a.id=m.consent_id
        WHERE v.status='published'""")}


def matches(r, f):
    if f.assistance=="none" and (r["demo_ever"] or r["demo_state"] not in ("unavailable","unclicked")):return False
    if f.assistance=="heard" and not r["demo_ever"]:return False
    if f.campaign_ids and r["campaign_id"] not in f.campaign_ids:
        return False
    for key, value in (("corpus_id", f.corpus_id), ("language", f.language), ("purpose", f.purpose),
                       ("audio_status", f.review), ("qc_state", f.quality),
                       ("participant_code", f.participant_code)):
        if value and r[key] != value:
            return False
    if f.term.strip() and f.term.strip().casefold() not in (r["terms"] or "").casefold():
        return False
    if f.start or f.end:
        day = datetime.fromisoformat(r["recorded_at"]).astimezone().date()
        if (f.start and day < f.start) or (f.end and day > f.end):
            return False
    return True


def source_path(key, role):
    p = (DATA / key).resolve()
    if not p.is_relative_to(DATA / "audio" / role):
        raise MappingError("音频存储路径越界")
    return p


def archive_path(vid):
    if not re.fullmatch("[a-f0-9]{32}", vid):
        raise HTTPException(404, "找不到该数据集")
    path = (ARCHIVES / (vid + ".zip")).resolve()
    require(path.parent == ARCHIVES, "数据集路径异常", 409)
    return path


def document(r, vid, formats):
    rid = r["id"]
    label = (r["training_label"] or "") if r["label_status"] == "approved" else ""
    doc = dict(dataset_version_id=vid, recording_id=rid, audio_asset_id=r["standard_asset_id"],
               annotation_revision_id=r["annotation_id"], training_label=label,
               wav_path=f"wav/{rid}.wav",
               txt_path=f"labels/{rid}.txt" if "txt" in formats and label else "",
               raw_path=f"raw/{rid}.{r['raw_format']}" if "raw" in formats else "",
               raw_sha256=r["file_hash"])
    doc.update({k: "" if r[k] is None else str(r[k]) for k in DOC_FIELDS})
    return doc


def exclusions(r, f, protected_speakers, protected_audio):
    if not r["authorized"]:
        return "已撤回、已删除或授权已过期"
    if (r["parent_asset_id"] != r["raw_asset_id"] or r["consent_campaign_id"] != r["campaign_id"]
            or r["session_consent_id"] != r["consent_id"]):
        raise MappingError("音频、会话、任务与授权关系异常")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{8,80}", r["id"]) or r["raw_format"] not in {"webm", "wav", "ogg", "m4a"}:
        raise MappingError("录音编号或封装格式异常")
    if f.mode == "general":
        return ""
    if r["purpose"] != "train" or r["campaign_purpose"] in ("test", "validation", "functional"):
        return "用途不属于训练"
    if r["approved_recording_id"] != r["id"] or r["audio_status"] != "approved" or not r["reviewer_id"]:
        return "非当前人工批准录音"
    if (r["approved_labels"] != 1 or r["label_status"] != "approved" or
            not (r["training_label"] or "").strip()):
        return "缺少唯一已确认训练标签"
    if any(ch in r["training_label"] for ch in ("\r", "\n", "\0")):
        return "标签需要单行有效文本"
    if r["qc_state"] == "damaged":
        return "质检判为技术损坏"
    if r["participant_id"] in protected_speakers:
        return "同一参与者跨训练与验证或测试分区"
    if r["wav_sha256"] in protected_audio:
        return "同一音频跨训练与验证或测试分区"
    return ""


def candidates(c, f, vid):
    # Test/validation membership is global, including out-of-filter tasks and frozen releases.
    protected = rows(c, """SELECT t.participant_id,m.wav_sha256 FROM dataset_members m
                JOIN consents t ON t.id=m.consent_id WHERE m.purpose IN ('test','validation')""")
    records = rows(c, SELECT)
    protected.extend(r for r in records if r["purpose"] in ("test", "validation")
                     or r["campaign_purpose"] in ("test", "validation"))
    speakers = {x["participant_id"] for x in protected}
    hashes = {x["wav_sha256"] for x in protected}
    accepted, excluded = [], []
    ids = set()
    for r in records:
        if not matches(r, f):
            continue
        reason = exclusions(r, f, speakers, hashes)
        if reason:
            excluded.append(dict(recording_id=r["id"], reason=reason))
            continue
        if r["id"].lower() in ids:
            raise MappingError("同一录音编号重复或文件名冲突")
        ids.add(r["id"].lower())
        doc = document(r, vid, f.formats)
        if any(len(v) > 32767 or re.search("[\x00-\x08\x0b\x0c\x0e-\x1f]", v) for v in doc.values()):
            excluded.append(dict(recording_id=r["id"], reason="字段含无效控制字符或过长"))
            continue
        accepted.append(dict(doc=doc, wav=source_path(r["wav_key"], "standard"),
                             raw=source_path(r["raw_key"], "raw"), size=r["wav_size"] +
                             (r["raw_size"] if "raw" in f.formats else 0)))
    return accepted, excluded


def screen(members, excluded, f):
    qualified = []
    seen = set()
    for m in members:
        doc = m["doc"]
        try:
            if file_hash(m["raw"]) != doc["raw_sha256"]:
                raise ValueError("原音 SHA-256 不匹配")
            pcm = check_wav(m["wav"].read_bytes(), doc["wav_sha256"])
            if f.mode == "training" and pcm in seen:
                raise ValueError("音频内容重复")
            seen.add(pcm)
            qualified.append(m)
        except OSError:
            excluded.append(dict(recording_id=doc["recording_id"], reason="原音或标准音频缺失、不可读"))
        except ValueError as e:
            excluded.append(dict(recording_id=doc["recording_id"], reason=str(e)))
    return qualified


def summary(vid, f, members, excluded, verified=False):
    return dict(dataset_version_id=vid, mode=f.mode, formats=f.formats, verified=verified,
                matched=len(members) + len(excluded), included=len(members),
                speakers=len({m["doc"]["participant_id"] for m in members}),
                seconds=round(sum(float(m["doc"]["duration"]) for m in members), 3),
                bytes=sum(m["size"] for m in members), excluded=excluded,
                reasons=dict(Counter(e["reason"] for e in excluded)),
                specification="RIFF WAV / 16000 Hz / mono / PCM signed 16-bit LE",
                note="按录音编号逐项核对。CSV 对公式前缀加单引号保护，TXT、Excel 与 JSONL 保留原值。"
                     "说话人按匿名身份识别，跨浏览器或设备可能重复。")


def freeze(path, vid, f, members, excluded):
    while members:
        report = summary(vid, f, members, excluded, True)
        write_package(path, members, f.formats, report)
        failures = verify_package(path, [m["doc"] for m in members], f.formats, report)
        if not failures:
            return members, report
        excluded.extend(dict(recording_id=k, reason=v) for k, v in failures.items())
        members = [m for m in members if m["doc"]["recording_id"] not in failures]
    return [], summary(vid, f, [], excluded)


def publish(c, vid, req, user, members, report, digest, size):
    # Recheck permission and every frozen metadata value under one short write lock.
    current, _ = candidates(c, req, vid)
    by_id = {m["doc"]["recording_id"]: m for m in current}
    for m in members:
        require(m == by_id.get(m["doc"]["recording_id"]),
                "授权、音频、分区或审核在生成过程中变化，请刷新后重试", 409)
    c.execute("""INSERT INTO dataset_versions
        (id,name,mode,status,created_at,admin_id,formats_json,filters_json,report_json,archive_sha256,archive_size)
        VALUES(?,?,?,'published',?,?,?,?,?,?,?)""",
        (vid, req.name.strip() or ("训练数据" if req.mode == "training" else "通用检查"),
         req.mode, now(), user["id"], dump(req.formats), req.model_dump_json(), dump(report), digest, size))
    for m in members:
        doc = m["doc"]
        c.execute("""INSERT INTO dataset_members
            (dataset_version_id,recording_id,campaign_id,consent_id,audio_asset_id,annotation_revision_id,
             purpose,wav_sha256,document) VALUES(?,?,?,?,?,?,?,?,?)""",
            (vid, doc["recording_id"], doc["campaign_id"], doc["consent_id"], doc["audio_asset_id"],
             doc["annotation_revision_id"], doc["purpose"], doc["wav_sha256"], dump(doc)))


@router.post("/preview")
def preview(data: Export):
    try:
        with db() as c:
            members, excluded = candidates(c, data, "")
        return summary("", data, members, excluded)
    except MappingError as exc:
        raise HTTPException(409, str(exc))


@router.post("")
def release(data: Export, user=Depends(admin)):
    vid = uid()
    try:
        with db() as c:
            members, excluded = candidates(c, data, vid)
        members = screen(members, excluded, data)
        with tempfile.TemporaryDirectory(dir=DATA / "temporary") as scratch:
            path = Path(scratch) / "bundle.zip"
            members, report = freeze(path, vid, data, members, excluded)
            if not members:
                return dict(published=False, report=report,
                            message="没有合格样本，请检查筛选条件、用途、授权、审核和排除原因。")
            digest, size = file_hash(path), path.stat().st_size
            ARCHIVES.mkdir(exist_ok=True)
            dst = archive_path(vid)
            moved = False
            try:
                with db(True) as c:
                    publish(c, vid, data, user, members, report, digest, size)
                    path.rename(dst)
                    moved = True
            except BaseException:
                if moved:
                    dst.unlink(missing_ok=True)
                raise
        return dict(published=True, report=report, message="已逐条回读并发布数据集。")
    except MappingError as exc:
        raise HTTPException(409, "关联或清单校验失败，已停止发布。" + str(exc))
    except (BadZipFile, KeyError, ValueError):
        raise HTTPException(409, "导出包不完整或内容不匹配，已停止发布。")
    except OSError:
        raise HTTPException(507, "本地读写失败，请检查文件占用和剩余空间。")


def revoke_packages(c, ids, message, status="restricted"):
    c.executemany("""UPDATE dataset_versions SET status=?,restriction=?,restricted_at=?
                    WHERE id=? AND status='published'""", [(status, message, now(), vid) for vid in ids])


def remove_files(paths):
    pending = 0
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pending += 1
    return pending


def expire():
    # Block whole packages if any member is now outside the authorized scope.
    with db(True) as c:
        stale = [x[0] for x in c.execute("""SELECT DISTINCT m.dataset_version_id FROM dataset_members m
              JOIN dataset_versions v ON v.id=m.dataset_version_id
              LEFT JOIN active_consents a ON a.id=m.consent_id
              WHERE v.status='published' AND a.id IS NULL""")]
        revoke_packages(c, stale, "成员授权失效")
        rejected = [x[0] for x in c.execute("""SELECT DISTINCT m.dataset_version_id FROM dataset_members m
              JOIN dataset_versions v ON v.id=m.dataset_version_id
              JOIN recording_reviews r ON r.recording_id=m.recording_id
              WHERE v.status='published' AND v.mode='training'
              AND (r.audio_status IN ('rejected','returned') OR r.qc_state='damaged')""")]
        revoke_packages(c, rejected, "包含已退回、已拒绝或损坏的训练录音")
    remove_files(archive_path(vid) for vid in stale + rejected)


@router.get("")
def index():
    expire()
    with db() as c:
        versions = rows(c, """SELECT id,name,mode,status,created_at,archive_sha256,archive_size,
            restriction,formats_json,report_json FROM dataset_versions ORDER BY created_at DESC""")
        for v in versions:
            v["formats"] = json.loads(v.pop("formats_json"))
            report = json.loads(v.pop("report_json"))
            v.update(included=report["included"], excluded=len(report["excluded"]))
        consents = rows(c, """SELECT t.id,t.accepted_at,t.withdrawn_at,t.deleted_at,p.code,v.name,
             t.campaign_id,datetime(t.accepted_at,'+24 months')||'Z' expires_at,
             julianday(t.accepted_at,'+24 months')<=julianday('now') expired,
             (SELECT COUNT(*) FROM recording_links r WHERE r.consent_id=t.id) recordings,
             (SELECT COUNT(DISTINCT m.dataset_version_id) FROM dataset_members m WHERE m.consent_id=t.id) packages
             FROM consents t JOIN participants p ON p.id=t.participant_id
             JOIN campaign_revisions v ON v.campaign_id=t.campaign_id ORDER BY t.accepted_at DESC""")
        languages = [r[0] for r in c.execute(
            "SELECT DISTINCT language FROM active_recordings WHERE language<>'' ORDER BY language")]
    return dict(versions=versions, consents=consents, languages=languages)


class ConsentChange(BaseModel):
    action: Literal["withdraw", "delete"]
    participant_code: str


@router.post("/consents/{cid}")
def change_consent(cid: str, data: ConsentChange, user=Depends(admin)):
    stamp = now()
    with db(True) as c:
        item = require(one(c, """SELECT t.*,p.code FROM consents t JOIN participants p ON p.id=t.participant_id
                      WHERE t.id=?""", (cid,)), "授权不存在", 404)
        require(item["code"] == data.participant_code, "参与编号不符，未执行", 409)
        ids = [r[0] for r in c.execute(
            "SELECT DISTINCT dataset_version_id FROM dataset_members WHERE consent_id=?", (cid,))]
        paths = [archive_path(vid) for vid in ids]
        revoke_packages(c, ids, "成员已撤回授权")
        c.execute("UPDATE consents SET withdrawn_at=coalesce(withdrawn_at,?) WHERE id=?", (stamp, cid))
        if data.action == "delete":
            c.execute("UPDATE consents SET deleted_at=coalesce(deleted_at,?) WHERE id=?", (stamp, cid))
            # Retain identity/version references for audit, remove speech and speaker-derived text.
            c.execute("UPDATE dataset_members SET document=NULL WHERE consent_id=?", (cid,))
            target = """SELECT r.id FROM recordings r JOIN assignments a ON r.assignment_id=a.id
                        WHERE a.consent_id=?"""
            for meta in rows(c, f"SELECT role,storage_key FROM audio_assets WHERE recording_id IN ({target})", (cid,)):
                paths.append(source_path(meta["storage_key"], meta["role"]))
            c.execute(f"""DELETE FROM model_predictions WHERE asset_id IN
                    (SELECT id FROM audio_assets WHERE recording_id IN ({target}))""", (cid,))
            c.execute(f"""UPDATE annotations SET label_status='pending',candidate_label=NULL,actual_transcript=NULL,
                        training_label=NULL, normalized_text=NULL WHERE recording_id IN ({target})""", (cid,))
            c.execute(f"DELETE FROM demo_attempt WHERE recording_id IN ({target})",(cid,))
            c.execute("DELETE FROM demo_heard WHERE assignment_id IN (SELECT id FROM assignments WHERE consent_id=?)",(cid,))
            c.execute(f"UPDATE recordings SET device_json='{{}}' WHERE id IN ({target})", (cid,))
            c.execute(f"UPDATE review_events SET reason='' WHERE recording_id IN ({target})", (cid,))
            c.execute(f"UPDATE recording_reviews SET reason='',qc_json='{{}}' WHERE recording_id IN ({target})", (cid,))
            c.execute("UPDATE assignments SET approved_recording_id=NULL,current_playable_recording_id=NULL WHERE consent_id=?", (cid,))
        c.execute("INSERT INTO consent_actions VALUES(?,?,?,?,?,?)",
                  (uid(), cid, user["id"], data.action, stamp, dump(ids)))
    pending = remove_files(paths)
    return dict(affected_versions=ids, pending_files=pending, action=data.action)


def accessible(c, vid):
    v = require(one(c, "SELECT * FROM dataset_versions WHERE id=?", (vid,)), "版本不存在", 404)
    require(v["status"] == "published", "数据包已停用，请查看版本记录", 403)
    require(not one(c, """SELECT 1 FROM dataset_members m LEFT JOIN active_consents a ON m.consent_id=a.id
            WHERE m.dataset_version_id=? AND (a.id IS NULL OR m.document IS NULL) LIMIT 1""", (vid,)),
            "授权已撤回、删除或到期，禁止下载", 403)
    return v


@router.get("/{vid}/report")
def report(vid: str, download: bool = False):
    with db() as c:
        v = accessible(c, vid)
    headers = {"Content-Disposition": f'attachment; filename="integrity-{vid}.json"'} if download else None
    return Response(content=v["report_json"], media_type="application/json", headers=headers)


@router.get("/{vid}/download")
def download(vid: str):
    expire()
    with db() as c:
        v = accessible(c, vid)
    path = archive_path(vid)
    require(path.is_file() and file_hash(path) == v["archive_sha256"], "数据包缺失或已被改动，请重新核验", 409)
    with db() as c:
        accessible(c, vid)
    return FileResponse(path, filename=f"ScopeVoice-{v['mode']}-{vid}.zip", media_type="application/zip")


@router.post("/{vid}/verify")
def check_release(vid: str):
    expire()
    with db() as c:
        v = accessible(c, vid)
        docs = [json.loads(x[0]) for x in c.execute(
            "SELECT document FROM dataset_members WHERE dataset_version_id=?", (vid,))]
    path = archive_path(vid)
    try:
        failures = verify_package(path, docs, json.loads(v["formats_json"]), json.loads(v["report_json"]))
        if failures:
            raise MappingError("音频核验失败 " + dump(failures))
        if file_hash(path) != v["archive_sha256"]:
            raise MappingError("数据包哈希变化")
    except (OSError, BadZipFile, ValueError, KeyError, EOFError, RuntimeError) as exc:
        message = str(exc)[:500] if isinstance(exc, MappingError) else "压缩包或清单受损"
        with db(True) as c:
            revoke_packages(c, [vid], message, "invalid")
        raise HTTPException(409, "复核失败，已禁用下载。" + message)
    with db() as c:
        accessible(c, vid)
    return dict(verified=True, included=len(docs))
