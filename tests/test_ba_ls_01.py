"""BA-LS-01: API search, service scope and pagination after deduplication."""
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from tests.test_nghiem_thu_saas import _quan_tri_vao, _sql, _nhan_vien_moi, _kenh_webchat


def test_search_subject_actor_and_historical_names(app_that):
    from agent import db

    qt = _quan_tri_vao(app_that)
    uid, _ = _nhan_vien_moi(qt, "ls01_employee")
    actor, _ = _nhan_vien_moi(qt, "ls01_actor")
    role = uuid4()  # Intentionally absent from the live role table.

    async def seed():
        await db.execute("UPDATE nguoi_dung SET ho_ten='Nguyễn Nhân Viên' WHERE id=$1", UUID(uid))
        await db.execute("UPDATE nguoi_dung SET ho_ten='Trần Thực Hiện' WHERE id=$1", UUID(actor))
        for who in ("ls01_actor", actor):
            await db.log_event("nguoi_dung.sua", actor=who, ref_id=UUID(uid),
                               ten_dang_nhap="ls01_employee", truoc={"ho_ten": "Tên Cũ Nhân Viên"},
                               sau={"ho_ten": "Nguyễn Nhân Viên"})
        await db.log_event("vai_tro.sua", actor="ls01_actor", ref_id=role,
                           ten="Vai Trò Đã Xóa", truoc={"ten": "Vai Trò Cũ", "quyen": ["don.doc"]},
                           sau={"ten": "Vai Trò Đã Xóa", "quyen": ["kho.doc"]})

    _sql(app_that, seed)

    def search(q, tim_theo="tat_ca", **kw):
        r = qt.get("/api/nhan-su/lich-su", params={"q": q, "tim_theo": tim_theo, **kw})
        assert r.status_code == 200, r.text
        return r.json()["lich_su"]

    for name in ("Nguyễn Nhân Viên", "Tên Cũ Nhân Viên", "ls01_employee"):
        assert len(search(name, "doi_tuong", ref_id=uid)) >= 2
        assert not search(name, "nguoi_thuc_hien", ref_id=uid)
    for name in ("Trần Thực Hiện", "ls01_actor"):
        assert len(search(name, "nguoi_thuc_hien", ref_id=uid)) == 2
        assert not search(name, "doi_tuong", ref_id=uid)
        assert len(search(name, ref_id=uid)) == 2
    for name in ("Vai Trò Cũ", "Vai Trò Đã Xóa"):
        assert len(search(name, "doi_tuong", loai="vai_tro")) == 1
    assert qt.get("/api/nhan-su/lich-su?tim_theo=invalid").status_code == 422
    assert qt.get("/api/nhan-su/lich-su?q=Vai Trò Cũ").json()["lich_su"]


def test_history_redacts_legacy_secrets(app_that):
    from agent import db

    qt = _quan_tri_vao(app_that)
    rid = uuid4()

    async def seed():
        await db.log_event("nguoi_dung.dat_lai_mat_khau", actor="sep", ref_id=rid,
                           ten_dang_nhap="ls01_safe", mat_khau="SECRET-LS01",
                           sau={"password": "SECRET-LS01", "api_key": "SECRET-LS01"},
                           tu_sinh=True, so_phien_thu_hoi=3, phai_doi_mat_khau=True)

    _sql(app_that, seed)
    r = qt.get("/api/nhan-su/lich-su", params={"ref_id": str(rid)})
    assert "SECRET-LS01" not in r.text
    assert r.json()["lich_su"][0]["chi_tiet"]["tu_sinh"] is True


def test_service_catalog_and_null_channel_rows(app_that):
    from agent import db, ket_noi_tich_hop as kn

    qt = _quan_tri_vao(app_that)

    async def seed():
        for service in ("ghn", "ai", "thong_bao_ai", "facebook", "zalo_oa", "webchat"):
            await db.execute("INSERT INTO lich_su_ket_noi(dich_vu,truong,hanh_dong,sua_boi) "
                             "VALUES($1,'test','dat','ls01')", service)

    _sql(app_that, seed)
    catalog = qt.get("/api/ket-noi/lich-su/dich-vu")
    assert catalog.status_code == 200
    assert {x["ma"]: x["ten"] for x in catalog.json()} == {k: v.ten for k, v in kn.DICH_VU.items()}
    rows = qt.get("/api/ket-noi/lich-su?chi_dich_vu=true").json()
    assert {x["dich_vu"] for x in rows} == {"ghn", "ai", "thong_bao_ai"}
    assert qt.get("/api/ket-noi/lich-su?chi_dich_vu=true&dich_vu=facebook").json() == []
    assert qt.get("/api/ket-noi/lich-su?dich_vu=facebook").json()  # old API scope retained


def test_pagination_dense_duplicates_and_tied_timestamps(app_that):
    from agent import db

    qt = _quan_tri_vao(app_that)
    kid = _kenh_webchat(qt, ten="LS01 phân trang")
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)

    async def seed():
        # 140 events coalesce into one health row; twice-page-size is insufficient.
        await db.execute("INSERT INTO account_health_events(account_id,status,code,detail,observed_at) "
                         "VALUES($1,'active','ok','{}',$2)", UUID(kid), t)
        for i in range(140):
            await db.execute("INSERT INTO events(kind,actor,ref_id,detail,created_at) "
                             "VALUES('channel_account.status_changed','system',$1,'{\"status\":\"active\"}',$2)",
                             UUID(kid), t + timedelta(milliseconds=i))
        for i in range(95):
            # Tied timestamps exercise deterministic ordering at page boundaries.
            when = t - timedelta(seconds=10 + i // 5 * 10)
            await db.execute("INSERT INTO events(kind,actor,ref_id,detail,created_at) "
                             "VALUES('channel_account.credentials_rotated','sep',$1,'{}',$2)", UUID(kid), when)
            await db.execute("INSERT INTO lich_su_ket_noi(dich_vu,truong,hanh_dong,sua_boi,account_id,sua_luc) "
                             "VALUES('webchat',$1,'doi_credential','sep',$2,$3)", f"ls01_{i}", UUID(kid), when)

    _sql(app_that, seed)
    path = f"/api/ket-noi/kenh/{kid}/dong-thoi-gian"
    params = {"tu": (t-timedelta(days=1)).isoformat(), "den": (t+timedelta(days=1)).isoformat()}
    whole = qt.get(path, params={**params, "gioi_han": 300}).json()["su_kien"]
    assert len(whole) == 96
    pages = []
    for offset in range(0, 120, 20):
        rows = qt.get(path, params={**params, "gioi_han": 21, "bo_qua": offset}).json()["su_kien"]
        pages.extend(rows[:20])
        if len(rows) <= 20:
            break
    assert pages == whole
    assert len({x["ky_thuat"].get("truong") for x in pages if x["loai"] == "cau_hinh"}) == 95
