"""A08. All changes, swaps and file damage target the isolated test_api fixture."""
import csv
import io
import json
from datetime import date
from zipfile import ZipFile

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from test_api import (TEST_DATA, HEADERS, ok, sql, publish, record,
                      recording, assert_wav, corpus, preview, sheet, commit)


def review(c, rid, text, purpose="train"):
    version = recording(rid)["review_version"]
    ok(c.post(f"/api/review/{rid}", json={"action": "approve", "review_version": version,
        "actual_transcript": text, "training_label": text, "normalized_text": "", "purpose": purpose}))


def source(c):
    cid = corpus(c)
    f = sheet(("朗读文本", "ASR", "语言", "术语"), ("设置 500 mV", "设置五百毫伏", "zh", "Trigger Level"))
    commit(c, cid, preview(c, f), {"text": 0, "asr": 1, "language": 2, "terms": 3})
    return cid


def sample(c, app, hz, text="", purpose="train"):
    campaign, link = publish(c, source(c), purpose=purpose)
    with TestClient(app, headers=HEADERS) as person:
        rid = record(person, link, hz)
    if text:
        review(c, rid, text, purpose)
    return campaign, rid


def release(c, campaigns, **options):
    return ok(c.post("/api/datasets", json={"campaign_ids": list(campaigns), **options}))


def package(c, campaigns, **options):
    data = release(c, campaigns, **options)
    assert data["published"], data["report"]["excluded"]
    report = data["report"]
    assert report["verified"]
    path = "/api/datasets/" + report["dataset_version_id"]
    assert ok(c.get(path + "/report")) == report
    response = c.get(path + "/download")
    assert response.status_code == 200
    return path, report, response.content


def swap_txt(path):
    assert path.resolve().is_relative_to(TEST_DATA)
    with ZipFile(path) as original:
        contents = {k: original.read(k) for k in original.namelist()}
    a, b = [k for k in contents if k.endswith(".txt")]
    assert contents[a] != contents[b]
    contents[a], contents[b] = contents[b], contents[a]
    with ZipFile(path, "w") as changed:
        for k, data in contents.items():
            changed.writestr(k, data)


def test_A08_manifest_pairing_and_swapped_txt(admin, application, monkeypatch):
    from backend import datasets
    a, first = sample(admin, application, 941, "设置五百毫伏")
    b, second = sample(admin, application, 942, "设为五百毫伏")
    expected = {first: "设置五百毫伏", second: "设为五百毫伏"}
    path, report, content = package(admin, [a, b], language="zh", term="trigger", purpose="train",
                                    start=date.today().isoformat(), end=date.today().isoformat(),
                                    review="approved")
    assert report["included"] == 2 and not report["excluded"]
    with ZipFile(io.BytesIO(content)) as z:
        assert not z.read("excluded.jsonl")
        manifest = [json.loads(x) for x in z.read("manifest.jsonl").splitlines()]
        csv_rows = list(csv.DictReader(io.StringIO(z.read("metadata.csv").decode("utf-8-sig"))))
        assert manifest == csv_rows
        book = load_workbook(io.BytesIO(z.read("metadata.xlsx")), read_only=True)
        records = book.active.iter_rows(values_only=True)
        keys = next(records)
        assert [dict(zip(keys, ("" if x is None else x for x in row))) for row in records] == manifest
        book.close()
        assert {m["recording_id"] for m in manifest} == expected.keys()
        for m in manifest:
            rid = m["recording_id"]
            r = recording(rid)
            assert m["dataset_version_id"] == report["dataset_version_id"]
            assert m["annotation_revision_id"] == r["annotation_id"]
            assert m["audio_asset_id"] == r["standard_asset_id"]
            assert m["training_label"] == expected[rid]
            assert z.read(f"labels/{rid}.txt").decode() == expected[rid]
            assert_wav(z.read(f"wav/{rid}.wav"))
    with TestClient(application, headers=HEADERS) as guest:
        assert guest.get(path + "/download").status_code == 401
        assert guest.get(path + "/report").status_code == 401
        assert guest.post(path + "/verify", json={}).status_code == 401
    assert ok(admin.post(path + "/verify", json={}))["verified"]
    # Simulate a generation bug. Publication must fail, not silently drop both samples.
    original = datasets.write_package
    def swapped(dst, *args):
        original(dst, *args)
        swap_txt(dst)
    monkeypatch.setattr(datasets, "write_package", swapped)
    before = sql("SELECT id FROM dataset_versions")
    response = admin.post("/api/datasets", json={"campaign_ids": [a, b]})
    assert response.status_code == 409 and "TXT" in response.json()["detail"]
    assert sql("SELECT id FROM dataset_versions") == before
    # Also catch changes on disk after publication even when the file count matches.
    swap_txt(datasets.archive_path(report["dataset_version_id"]))
    response = admin.post(path + "/verify", json={})
    assert response.status_code == 409 and "TXT" in response.json()["detail"]
    assert admin.get(path + "/download").status_code == 403


def test_A08_no_txt_pending_corrupt_duplicate_and_general(admin, application):
    first, good = sample(admin, application, 952, "完整")
    second, bad = sample(admin, application, 953, "待损坏")
    third, pending = sample(admin, application, 954, purpose="train")
    fourth, duplicate = sample(admin, application, 952, "相同音频")
    meta, = sql("SELECT * FROM audio_assets WHERE recording_id=? AND role='standard'", bad)
    target = (TEST_DATA / meta["storage_key"]).resolve()
    assert target.is_relative_to(TEST_DATA)
    original = target.read_bytes()
    try:
        target.write_bytes(original[:43])
        _, report, content = package(admin, [first, second, third, fourth], formats=["jsonl"])
    finally:
        target.write_bytes(original)
    assert report["included"] == 1
    problems = {r["recording_id"]: r["reason"] for r in report["excluded"]}
    assert "SHA-256" in problems[bad]
    assert "批准" in problems[pending]
    assert "重复" in problems[duplicate]
    with ZipFile(io.BytesIO(content)) as z:
        assert json.loads(z.read("manifest.jsonl"))["recording_id"] == good
        assert not any(x.endswith(".txt") for x in z.namelist())
    empty = release(admin, [third])
    assert not empty["published"] and empty["report"]["included"] == 0
    _, _, content = package(admin, [third], mode="general", formats=["raw", "csv", "txt"])
    with ZipFile(io.BytesIO(content)) as z:
        assert z.read(f"raw/{pending}.wav")
        assert f"labels/{pending}.txt" not in z.namelist()


def test_A08_split_leakage_across_other_campaigns(admin, application):
    a, a_link = publish(admin)
    b, b_link = publish(admin)
    with TestClient(application, headers=HEADERS) as person:
        train = record(person, a_link, 961)
        heldout = record(person, b_link, 962)
    assert recording(train)["participant_id"] == recording(heldout)["participant_id"]
    review(admin, train, "训练用")
    review(admin, heldout, "独立测试", "test")
    c, _ = sample(admin, application, 962, "同一音频")
    data = release(admin, [a, c])
    assert not data["published"]
    assert any("参与者跨" in x for x in data["report"]["reasons"])
    assert any("音频跨" in x for x in data["report"]["reasons"])


def test_A08_retakes_withdrawal_and_purge(admin, application):
    from backend.datasets import archive_path
    campaign, link = publish(admin)
    with TestClient(application, headers=HEADERS) as person:
        first = record(person, link, 971)
        review(admin, first, "第一版")
        second = record(person, link, 972, 2)
        path, report, contents = package(admin, [campaign], formats=["txt"])
        with ZipFile(io.BytesIO(contents)) as z:
            assert z.read(f"labels/{first}.txt").decode() == "第一版"
            assert f"wav/{second}.wav" not in z.namelist()
        review(admin, second, "第二版")
        other, _, contents = package(admin, [campaign], formats=["txt"])
        with ZipFile(io.BytesIO(contents)) as z:
            assert f"wav/{first}.wav" not in z.namelist()
            assert z.read(f"labels/{second}.txt").decode() == "第二版"
        row = recording(first)
        url = "/api/datasets/consents/" + row["consent_id"]
        payload = {"action": "withdraw", "participant_code": row["participant_code"]}
        assert person.post(url, json=payload).status_code == 401
        result = ok(admin.post(url, json=payload))
        assert result["pending_files"] == 0 and len(result["affected_versions"]) == 2
        assert not archive_path(report["dataset_version_id"]).exists()
        for prefix in (path, other):
            assert admin.get(prefix + "/download").status_code == 403
            assert admin.get(prefix + "/report").status_code == 403
        assert person.get(link + f"/audio/{first}/raw").status_code in (403, 404)
        assert admin.get(f"/api/recordings/{first}/raw").status_code in (403, 404)
        assert not release(admin, [campaign], mode="general")["published"]
        payload["action"] = "delete"
        assert ok(admin.post(url, json=payload))["pending_files"] == 0
        for rid in (first, second):
            for asset in sql("SELECT storage_key FROM audio_assets WHERE recording_id=?", rid):
                assert not (TEST_DATA / asset["storage_key"]).exists()
            assert not sql("SELECT id FROM annotations WHERE recording_id=? AND training_label IS NOT NULL", rid)
            assert not sql("SELECT recording_id FROM dataset_members WHERE recording_id=? AND document IS NOT NULL", rid)


def test_A08_expired_permission_and_unconfirmed_label(admin, application):
    from backend.db import db, DATA
    assert DATA == TEST_DATA
    campaign, rid = sample(admin, application, 983, "授权将到期")
    path, _, _ = package(admin, [campaign])
    with db(True) as c:
        c.execute("UPDATE annotations SET label_status='pending' WHERE recording_id=?", (rid,))
    result = release(admin, [campaign])
    assert not result["published"] and "缺少唯一已确认训练标签" in result["report"]["reasons"]
    cid = recording(rid)["consent_id"]
    with db(True) as c:
        c.execute("UPDATE consents SET accepted_at='2020-01-01T00:00:00Z' WHERE id=?", (cid,))
    assert not release(admin, [campaign], mode="general")["published"]
    assert admin.get(path + "/download").status_code == 403


def test_A08_protected_purpose_review_and_filtering(admin, application):
    ids = []
    for idx, kind in enumerate(("unknown", "functional", "test")):
        campaign, _ = sample(admin, application, 991 + idx, "仅限检查", kind)
        ids.append(campaign)
    preview = ok(admin.post("/api/datasets/preview", json={"campaign_ids": ids}))
    assert preview["matched"] == 3 and preview["included"] == 0
    assert not release(admin, ids)["published"]
    campaign, rid = sample(admin, application, 997, "示例")
    details = recording(rid)
    path, report, _ = package(admin, [campaign], quality=details["qc_state"],
        participant_code=details["participant_code"], corpus_id=details["corpus_id"])
    assert report["included"] == 1
    ok(admin.post("/api/review/" + rid, json={"action":"reject", "reason":"误读",
        "review_version": details["review_version"]}))
    assert not release(admin, [campaign])["published"]
    assert admin.get(path + "/download").status_code == 403

