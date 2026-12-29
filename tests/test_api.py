r"""V0.1 API regression suite, using a private SQLite database and synthetic tones.

Run from the project root: .venv\Scripts\python.exe -m pytest -q tests/test_api.py
No browser, physical microphone, speaker or network listener is used.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
import sqlite3
import struct
import subprocess
import tempfile
import wave
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
TEST_DATA = ROOT / "artifacts" / "api-tests" / uuid4().hex
HEADERS = {"X-ScopeVoice": "1"}
ADMIN = {"username": "local_tester", "password": uuid4().hex}
PROMPT = "打开通道一"
ASR = "打开 CH1"


def ok(response):
    assert response.status_code == 200, (response.request.url, response.text[:500])
    return response.json()


def sql(statement, *args):
    # A separate read-only connection observes committed state, not pending ORM objects.
    db = TEST_DATA / "studio.sqlite3"
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(statement, args)]


def sheet(*rows):
    book = Workbook()
    buf = io.BytesIO()
    for row in rows:
        book.active.append(row)
    book.save(buf)
    book.close()
    return {"file": ("prompts.xlsx", buf.getvalue(),
                     "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}


def corpus(c):
    return ok(c.post("/api/corpora", json={"name": f"接口测试 {uuid4().hex[:8]}"}))["id"]


def preview(c, files):
    return ok(c.post("/api/imports/preview", data={"header": "true"}, files=files))


def commit(c, cid, prep, mapping=None):
    return ok(c.post(f"/api/corpora/{cid}/import",
                     json={"token": prep["token"], "mapping": mapping or prep["mapping"]}))


def items(c, cid):
    return ok(c.get(f"/api/corpora/{cid}/items"))


def make_source(c):
    cid = corpus(c)
    prep = preview(c, sheet(("朗读文本", "ASR"), (PROMPT, ASR)))
    commit(c, cid, prep, {"text": 0, "asr": 1})
    return cid


def publish(c, cid=None, **overrides):
    body = {"name": f"采集 {uuid4().hex[:8]}", "description": "测试环境使用合成音频",
            "corpus_id": cid or make_source(c), "kind": "read", "per_person": 1,
            "target_people": 3, "allow_retake": True, "allow_skip": True,
            "min_seconds": 0.2, "max_seconds": 10}
    response = c.post("/api/campaigns", json={**body, **overrides})
    info = ok(response)
    return info["id"], "/api" + urlsplit(info["link"]).path


def join(c, link):
    consent = ok(c.get(link))["consent_version"]
    return ok(c.post(link + "/join", json={"consent_version": consent}))


def tone(hz=440):
    """One second of mono 48 kHz PCM16. It contains no speech."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        frame = struct.pack("<48000h", *(int(10000 * math.sin(2 * math.pi * hz * i / 48000))
                                         for i in range(48000)))
        out.writeframes(frame)
    return buffer.getvalue()


def upload_fields(member, take=1, route="pcm"):
    return {"assignment_id": member["items"][0]["id"], "recording_id": str(uuid4()),
            "upload_id": str(uuid4()), "take_no": str(take), "route": route,
            "recorded_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "device_json": json.dumps({"source": "automated synthetic signal"})}


def send(c, link, fields, payload):
    name, mime = ("synthetic.wav", "audio/wav") if fields["route"] == "pcm" else (
        "synthetic.webm", "audio/webm")
    return c.post(link + "/upload", files={"file": (name, payload, mime)}, data=fields)


def record(c, link, hz=440, take=1):
    fields = upload_fields(join(c, link), take)
    signal = tone(hz)
    result = ok(send(c, link, fields, signal))
    assert result["sha256"] == hashlib.sha256(signal).hexdigest()
    return result["recording_id"]


def recording(rid):
    row, = sql("SELECT * FROM recording_links WHERE id=?", rid)
    return row


def assert_wav(data):
    with wave.open(io.BytesIO(data)) as inp:
        assert (inp.getframerate(), inp.getnchannels(), inp.getsampwidth(), inp.getcomptype()) == (
            16000, 1, 2, "NONE")
        assert 15000 < inp.getnframes() < 17000
        frames = inp.readframes(inp.getnframes())
        assert len(frames) == inp.getnframes() * 2 and any(frames)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", "pipe:0"],
                           input=data, capture_output=True, timeout=12, check=True)
    stream, = json.loads(probe.stdout)["streams"]
    assert stream["codec_name"] == "pcm_s16le"


def test_01_02_empty_database_setup_only_once_and_login(application):
    assert (TEST_DATA / "studio.sqlite3").is_file()
    with TestClient(application, headers=HEADERS) as c:
        assert ok(c.get("/api/health"))["ok"]
        assert c.post("/api/auth/setup", json=ADMIN).status_code == 409
        assert c.post("/api/auth/login", json={**ADMIN, "password": "wrong-pass"}).status_code == 401
        assert ok(c.post("/api/auth/login", json=ADMIN))["authenticated"]
        assert ok(c.get("/api/auth/status"))["username"] == ADMIN["username"]
        ok(c.post("/api/auth/logout", json={}))
        assert c.get("/api/overview").status_code == 401
        assert sql("SELECT password_hash FROM admins")[0]["password_hash"] != ADMIN["password"]


def test_03_single_column_excel_preview_and_duplicate_text(admin):
    cid = corpus(admin)
    prep = preview(admin, sheet(("朗读文本",), (PROMPT,), (PROMPT,), ("FFT",)))
    assert prep["mapping"]["text"] == 0
    assert items(admin, cid) == []
    counts = commit(admin, cid, prep)
    assert counts["added"] == 3 and counts["duplicates"] == 1
    rows = items(admin, cid)
    assert [r["text"] for r in rows] == [PROMPT, PROMPT, "FFT"]
    assert len({r["id"] for r in rows}) == 3
    _, link = publish(admin, cid, per_person=3)
    assert len(join(admin, link)["items"]) == 3


def test_04_excel_map_custom_asr_and_duplicate_business_id(admin):
    cid = corpus(admin)
    prep = preview(admin, sheet(("编号", "黄金答案", "稿件"), ("dup", ASR, PROMPT),
                                ("dup", "通道 2", "通道二")))
    commit(admin, cid, prep, {"external_id": 0, "asr": 1, "text": 2})
    rows = items(admin, cid)
    assert [(r["external_id"], r["text"], r["asr"]) for r in rows] == [
        ("dup", PROMPT, ASR), ("dup", "通道二", "通道 2")]
    assert rows[0]["id"] != rows[1]["id"]
    _, link = publish(admin, cid, item_ids=[rows[1]["id"]])
    assert join(admin, link)["items"][0]["text"] == "通道二"


def test_05_csv_paste_and_invalid_rows(admin):
    cid = corpus(admin)
    csv = 'text,language\r\n"test, one",en\r\n,zh\r\n语句二,zh\r\n'.encode("utf-8-sig")
    report = commit(admin, cid, preview(admin, {"file": ("words.csv", csv, "text/csv")}))
    assert report["added"] == 2
    assert report["issues"] or report["skipped"]
    prep = ok(admin.post("/api/imports/preview", data={"text": "行一\n行二", "header": "false"}))
    commit(admin, cid, prep, {"text": 0})
    assert [r["text"] for r in items(admin, cid)] == ["test, one", "语句二", "行一", "行二"]


def test_06_07_repeat_publication_and_historical_binding(admin, application):
    cid = make_source(admin)
    original, = items(admin, cid)
    aid, a = publish(admin, cid)
    bid, b = publish(admin, cid)
    assert a != b and aid != bid
    with TestClient(application, headers=HEADERS) as person:
        rid = record(person, a)
        ok(admin.put("/api/items/" + original["id"], json={"text": "打开通道二", "asr": "打开 CH2"}))
        revised, = items(admin, cid)
        assert revised["revision_id"] != original["revision_id"]
        assert revised["revision"] > original["revision"]
        assert join(person, b)["items"][0]["text"] == PROMPT
        _, new_link = publish(admin, cid)
        assert join(person, new_link)["items"][0]["text"] == "打开通道二"
    row = recording(rid)
    assert row["campaign_id"] == aid and row["item_revision_id"] == original["revision_id"]
    assert (row["prompt_text"], row["candidate_label"]) == (PROMPT, ASR)


def test_08_pause_resume_and_end_affect_only_one_task(admin, application):
    cid = make_source(admin)
    aid, a = publish(admin, cid)
    _, b = publish(admin, cid)
    state = f"/api/campaigns/{aid}/state"
    with TestClient(application, headers=HEADERS) as person:
        consent = {"consent_version": ok(person.get(a))["consent_version"]}
        ok(admin.post(state, json={"status": "paused"}))
        assert 400 <= person.post(a + "/join", json=consent).status_code < 500
        assert join(person, b)["participant_code"]
        ok(admin.post(state, json={"status": "open"}))
        assert join(person, a)["participant_code"]
    ok(admin.post(state, json={"status": "ended"}))
    with TestClient(application, headers=HEADERS) as other:
        assert 400 <= other.post(a + "/join", json=consent).status_code < 500


def test_09_consent_and_identity_restore(admin, application):
    _, link = publish(admin)
    with TestClient(application, headers=HEADERS) as person:
        refusal = person.post(link + "/join", json={"consent_version": "invalid-version"})
        assert 400 <= refusal.status_code < 500
        first = join(person, link)
        again = join(person, link)
        assert first["participant_code"] and first["participant_code"] == again["participant_code"]
        assert first["items"][0]["id"] == again["items"][0]["id"]



@pytest.mark.parametrize("route", ["pcm", "mediarecorder"])
def test_10_13_real_ffmpeg_conversion_from_synthetic_input(admin, application, route):
    cid = make_source(admin)
    campaign_id, link = publish(admin, cid)
    payload = tone(521)
    if route == "mediarecorder":
        payload = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", "pipe:0", "-c:a", "libopus", "-f", "webm", "pipe:1"],
            input=payload, check=True, capture_output=True, timeout=15).stdout
        assert payload.startswith(b"\x1a\x45\xdf\xa3")
    with TestClient(application, headers=HEADERS) as person:
        member = join(person, link)
        data = upload_fields(member, route=route)
        result = ok(send(person, link, data, payload))
        assert result["current"]
        assert result["sha256"] == hashlib.sha256(payload).hexdigest()
        progress = ok(person.get(link))["items"][0]
        assert progress["done"] and progress["playable_id"] == result["recording_id"]
    rid = result["recording_id"]
    row = recording(rid)
    assert row["route"] == route and row["take_no"] == 1
    assert row["corpus_id"] == cid and row["campaign_id"] == campaign_id
    assert row["participant_code"] == member["participant_code"]
    assert row["assignment_id"] == data["assignment_id"]
    assert row["file_hash"] == result["sha256"] and row["is_current"]
    for key in ("recording_session_id", "consent_id", "participant_id", "campaign_revision_id",
                "item_revision_id", "upload_id", "recorded_at", "received_at", "annotation_id"):
        assert row[key]
    assert sql("SELECT consent_id FROM recording_sessions WHERE id=?", row["recording_session_id"]) == [
        {"consent_id": row["consent_id"]}]
    assets = sql("SELECT * FROM audio_assets WHERE recording_id=? ORDER BY role", rid)
    raw, wav = assets
    assert raw["id"] == row["raw_asset_id"] and wav["id"] == row["standard_asset_id"]
    assert wav["parent_asset_id"] == raw["id"]
    assert raw["sample_rate"] == 48000
    assert (wav["sample_rate"], wav["channels"], wav["codec"]) == (16000, 1, "pcm_s16le")
    for asset in assets:
        path = (TEST_DATA / asset["storage_key"]).resolve()
        assert path.is_relative_to(TEST_DATA)
        stored = path.read_bytes()
        assert asset["size"] == len(stored)
        assert asset["sha256"] == hashlib.sha256(stored).hexdigest()
        if asset["role"] == "raw":
            assert stored == payload
        else:
            assert_wav(stored)


def test_14_15_upload_retry_is_idempotent_conflicting_bytes_rejected(admin, application):
    _, link = publish(admin)
    with TestClient(application, headers=HEADERS) as person:
        data = upload_fields(join(person, link))
        payload = tone()
        first = ok(send(person, link, data, payload))
        again = ok(send(person, link, data, payload))
        assert again["recording_id"] == first["recording_id"]
        assert send(person, link, data, tone(660)).status_code == 409
    rows = sql("SELECT * FROM recording_links WHERE assignment_id=?", data["assignment_id"])
    row, = rows
    assert row["id"] == first["recording_id"] and row["file_hash"] == first["sha256"]
    assert admin.get(f"/api/recordings/{row['id']}/raw").content == payload
    assert len(sql("SELECT id FROM annotations WHERE recording_id=?", row["id"])) == 1
    assert len(sql("SELECT id FROM audio_assets WHERE recording_id=?", row["id"])) == 2


def test_16_17_independent_labels_same_prompt_and_text(admin, application):
    _, link = publish(admin)
    with TestClient(application, headers=HEADERS) as alice:
        a = recording(record(alice, link))
    with TestClient(application, headers=HEADERS) as bob:
        b = recording(record(bob, link, 770))
    for key in ("id", "participant_id", "recording_session_id", "consent_id", "assignment_id",
                "annotation_id", "raw_asset_id", "standard_asset_id"):
        assert a[key] != b[key], key
    assert a["item_revision_id"] == b["item_revision_id"]
    for row in (a, b):
        assert row["prompt_text"] == PROMPT
        assert row["source_asr_label"] == row["candidate_label"] == ASR
        assert row["label_status"] == "pending" and row["label_revision"] == 1
        assert not row["actual_transcript"] and not row["training_label"]
        assert row["is_current"]


def test_17_fallback_text_free_expression_and_skip(admin, application):
    cid = corpus(admin)
    ok(admin.post(f"/api/corpora/{cid}/items", json={"text": PROMPT, "language": "zh"}))
    assert len(ok(admin.get(f"/api/corpora/{cid}/items", params={"q": "通道", "language": "zh"}))) == 1
    assert not ok(admin.get(f"/api/corpora/{cid}/items", params={"language": "en"}))
    _, fixed = publish(admin, cid)
    _, free = publish(admin, cid, kind="free")
    with TestClient(application, headers=HEADERS) as person:
        task = join(person, fixed)["items"][0]
        ok(person.post(fixed + "/skip", json={"assignment_id": task["id"]}))
        assert ok(person.get(fixed))["items"][0]["skipped"]
        row = recording(record(person, fixed))
        assert row["candidate_label"] == PROMPT
        assert not row["training_label"] and row["label_status"] == "pending"
        assert ok(person.get(fixed))["items"][0]["done"]
        free_row = recording(record(person, free, 521))
        assert free_row["kind"] == "free" and free_row["label_status"] == "pending"
        assert not free_row["training_label"]


def test_18_out_of_order_retakes_keep_newest_playable_and_require_review(admin, application):
    _, link = publish(admin)
    with TestClient(application, headers=HEADERS) as person:
        member = join(person, link)
        attempts = {i: upload_fields(member, i) for i in (1, 2, 3)}
        newest = ok(send(person, link, attempts[3], tone(730)))["recording_id"]
        for i in (1, 2):
            old = ok(send(person, link, attempts[i], tone(500 + i * 50)))
            assert not old["current"] and old["recording_id"] != newest
        # A corrupt new take must not displace a good recording.
        response = send(person, link, upload_fields(member, 4), b"not valid audio")
        assert 400 <= response.status_code < 500
        task = ok(person.get(link))["items"][0]
        assert task["done"] and task["playable_id"] == newest
    assignment, = sql("SELECT * FROM assignments WHERE id=?", task["id"])
    assert assignment["current_playable_recording_id"] == newest
    assert assignment["approved_recording_id"] is None
    rows = sql("SELECT * FROM recording_links WHERE assignment_id=? ORDER BY take_no", task["id"])
    assert [r["take_no"] for r in rows] == [1, 2, 3]
    assert [r["is_current"] for r in rows] == [0, 0, 1]
    assert assignment["latest_take_id"] == newest
    assert len({r["annotation_id"] for r in rows}) == 3
    assert all(r["label_status"] == "pending" and not r["training_label"] for r in rows)


def test_18_retake_disabled_still_allows_retry(admin, application):
    _, link = publish(admin, allow_retake=False)
    with TestClient(application, headers=HEADERS) as person:
        member = join(person, link)
        first = upload_fields(member)
        rid = ok(send(person, link, first, tone()))["recording_id"]
        assert ok(send(person, link, first, tone()))["recording_id"] == rid
        refused = send(person, link, upload_fields(member, 2), tone(330))
        assert 400 <= refused.status_code < 500
        assert ok(person.get(link))["items"][0]["playable_id"] == rid


def test_19_admin_and_owner_playback_download(admin, application):
    _, link = publish(admin)
    with TestClient(application, headers=HEADERS) as person:
        rid = record(person, link)
        item, = [r for r in ok(admin.get("/api/recordings")) if r["id"] == rid]
        assert (item["prompt_text"], item["candidate_label"]) == (PROMPT, ASR)
        assert item["participant_code"] == ok(person.get(link))["participant_code"]
        for role in ("raw", "standard"):
            path = f"/api/recordings/{rid}/{role}"
            play = admin.get(path)
            assert play.status_code == 200
            own = person.get(link + f"/audio/{rid}/{role}")
            assert own.status_code == 200 and own.content == play.content
            download = admin.get(path, params={"download": "1"})
            assert download.status_code == 200 and download.content == play.content
            assert download.headers["content-disposition"].startswith("attachment")
            if role == "raw":
                assert play.content == tone()
            else:
                assert_wav(play.content)


def test_20_reopen_database_between_application_lifespans(application):
    # ASGI shutdown/startup. A full Windows service restart is checked separately.
    with TestClient(application, headers=HEADERS) as first:
        ok(first.post("/api/auth/login", json=ADMIN))
        _, link = publish(first)
        rid = record(first, link)
        before = recording(rid)
        saved = first.get(f"/api/recordings/{rid}/standard").content
    with TestClient(application, headers=HEADERS) as second:
        assert ok(second.get("/api/auth/status"))["initialized"]
        ok(second.post("/api/auth/login", json=ADMIN))
        assert recording(rid) == before
        assert second.get(f"/api/recordings/{rid}/standard").content == saved
        assert_wav(saved)
        assert not sql("PRAGMA foreign_key_check")
        assert sql("PRAGMA integrity_check") == [{"integrity_check": "ok"}]


def test_21_private_recordings_admin_auth_and_cross_user_access(admin, application):
    _, link = publish(admin)
    with TestClient(application, headers=HEADERS) as owner:
        rid = record(owner, link)
        owner_data = upload_fields(ok(owner.get(link)), 2)
    with TestClient(application, headers=HEADERS) as stranger:
        for resource in ("overview", "recordings", "corpora", "campaigns",
                         f"recordings/{rid}/raw", f"recordings/{rid}/standard?download=1"):
            assert stranger.get("/api/" + resource).status_code in (401, 403)
        assert stranger.post("/api/corpora", json={"name": "forbidden"}).status_code in (401, 403)
        private = link + f"/audio/{rid}"
        assert stranger.get(private + "/raw").status_code in (401, 403, 404)
        join(stranger, link)
        for suffix in ("/raw", "/standard"):
            assert stranger.get(private + suffix).status_code in (401, 403, 404)
        assert send(stranger, link, owner_data, tone()).status_code in (401, 403, 404)
        assert stranger.post("/api/auth/login", json=ADMIN,
                             headers={"Origin": "https://invalid.example"}).status_code == 403
    assert recording(rid)["is_current"]


def test_header_detection_and_formula_isolation(admin):
    cid = corpus(admin)
    prep = ok(admin.post("/api/imports/preview", files=sheet((PROMPT,), ("=2+2",), ("AC",))))
    assert not prep['header'] and prep['rows'][1]['issue']
    result = commit(admin, cid, prep)
    assert result['added']==2 and result['skipped']==1
    assert [r['text'] for r in items(admin,cid)] == [PROMPT,'AC']
    prep = ok(admin.post("/api/imports/preview", files=sheet(("ASR 标签","朗读文本"), (ASR,PROMPT))))
    assert prep["header"] and prep["mapping"] == {"text":1,"asr":0}


def test_bad_retake_and_aac_in_mp4(admin,application):
    _,link = publish(admin)
    with TestClient(application,headers=HEADERS) as person:
        member = join(person,link)
        good = record(person,link)
        data = upload_fields(member,2,"mediarecorder")
        assert send(person,link,data,b"not an audio file").status_code == 422
        assert recording(good)["is_current"] and not sql("SELECT id FROM recordings WHERE id=?",data["recording_id"])
        payload = subprocess.run(
            ["ffmpeg","-v","error","-i","pipe:0","-c:a","aac","-f","mp4","-movflags","frag_keyframe+empty_moov","pipe:1"],
            input=tone(),capture_output=True,check=True,timeout=15).stdout
        assert send(person,link,data,payload).status_code == 409  # Different bytes require a new attempt
        data = upload_fields(member,3,'mediarecorder')
        rid = ok(send(person,link,data,payload))['recording_id']
        assert recording(rid)['is_current'] and not recording(good)['is_current']
        assert sql("SELECT format,codec FROM audio_assets WHERE role='raw' AND recording_id=?",rid)==[{"format":"m4a","codec":"aac"}]
        assert_wav(admin.get(f"/api/recordings/{rid}/standard").content)



