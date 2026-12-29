from test_api import ROOT, TEST_DATA, HEADERS, ADMIN, ok, TestClient, tempfile, pytest

@pytest.fixture(scope="session")
def application():
    # Refuse to start a client on a pre-imported application pointing at real data.
    TEST_DATA.mkdir(parents=True, exist_ok=False)
    old_temp = tempfile.tempdir
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("SCOPEVOICE_DATA_DIR", str(TEST_DATA))
        patch.delenv("SCOPEVOICE_PUBLIC_ORIGIN", raising=False)
        patch.syspath_prepend(str(ROOT))
        from backend.db import DATA, DB, engine
        assert DATA == TEST_DATA and DB == TEST_DATA / "studio.sqlite3"
        from backend.main import app
        try:
            assert not DB.exists()
            with TestClient(app, headers=HEADERS) as first:
                assert not ok(first.get("/api/auth/status"))["initialized"]
                assert ok(first.post("/api/auth/setup", json=ADMIN))["authenticated"]
                counts = ok(first.get("/api/overview"))["counts"]
                assert counts and not any(counts.values()), counts
                assert ok(first.get("/api/corpora")) == []
            yield app
        finally:
            engine.dispose()
            tempfile.tempdir = old_temp


@pytest.fixture
def admin(application):
    with TestClient(application, headers=HEADERS) as c:
        assert ok(c.post("/api/auth/login", json=ADMIN))["authenticated"]
        yield c



