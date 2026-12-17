"""
Thẻ phân loại kiểu Zalo — "Thẻ hội thoại" / "Thẻ khách hàng".

Ràng buộc canh ở đây, mỗi cái một lý do đã ghi trong mã:
  · bảng màu dựng sẵn đủ tương phản và chứa bảng màu chia vòng cũ;
  · xếp thứ tự: đúng quyền, có nhật ký, áp ở mọi nơi, id KHÔNG đổi (quy
    tắc tự động còn trỏ đúng), danh sách cũ thì 409;
  · bộ thẻ gợi ý: bấm lại vô hại, không trùng tên sẵn có (kể cả khác hoa
    thường);
  · số đếm của bộ lọc tính trong phạm vi kênh người xem thấy;
  · ba tuỳ chọn (agent/cau_hinh_dong.py, nhóm `nhan`): hiện thẻ khách trên
    danh sách, giới hạn thẻ/hội thoại (chốt ở LÕI, 422 rõ ràng), cho nhân
    viên tạo thẻ hội thoại khi gắn — thẻ khách thì không bao giờ;
  · giao diện: dòng danh sách có dấu màu và thẻ khách chỉ xem, ô Phân loại
    gọi đúng đường gắn/gỡ, trả lại khi máy chủ từ chối, ẩn "+ Thêm phân
    loại" khi không được tạo.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.conftest import nguoi_thu
from tests.integration.operations.test_nhan_dong import QT, _app, _dung, _sql, _tao
from tests.node_tam import chay_node  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
JS = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")
SRC = ROOT / "dashboard" / "src"


# ------------------------------------------------------------------ thuần

def test_bang_mau_chon_du_tuong_phan_va_chua_bang_mau_cu():
    from agent.operations import nhan

    mau = [m for _, m in nhan.BANG_MAU_CHON]
    assert 8 <= len(mau) <= 10 and len(set(mau)) == len(mau)
    for ten, m in nhan.BANG_MAU_CHON:
        assert nhan.ti_le_tuong_phan(m, "#ffffff") >= 4.5, ten
    # Thẻ cũ chia màu vòng vẫn thấy ô của mình được chọn.
    assert set(nhan.BANG_MAU) <= set(mau)
    for loai, ds in nhan.BO_GOI_Y.items():
        assert all(m in mau for _, m in ds), loai


def test_bo_goi_y_dung_danh_sach_chu_du_an():
    from agent.operations import nhan

    assert [t for t, _ in nhan.BO_GOI_Y["hoi_thoai"]] == [
        "Chờ hàng về", "Chờ thanh toán", "Đã chốt đơn", "Khiếu nại", "Trả lời sau", "Khách sỉ"]
    assert [t for t, _ in nhan.BO_GOI_Y["khach"]] == ["VIP", "Khách quen", "Khách sỉ", "Cần chăm sóc"]


def test_ba_tuy_chon_mac_dinh_va_kiem_gia_tri(monkeypatch):
    from agent import cau_hinh_dong as cd
    from agent.config import Settings
    from agent.operations import nhan

    f = Settings.model_fields
    assert f["nhan_hien_the_khach"].default == "bat"
    assert f["nhan_toi_da_hoi_thoai"].default == 5
    assert f["nhan_nv_tao_the"].default == "tat"
    for k in ("NHAN_HIEN_THE_KHACH", "NHAN_TOI_DA_HOI_THOAI", "NHAN_NV_TAO_THE"):
        assert cd.DANH_MUC[k].nhom == "nhan"
    assert cd.kiem_gia_tri("NHAN_TOI_DA_HOI_THOAI", "10") == "10"
    for xau in ("0", "11", "abc"):
        with pytest.raises(cd.KhoaKhongHopLe):
            cd.kiem_gia_tri("NHAN_TOI_DA_HOI_THOAI", xau)
    with pytest.raises(cd.KhoaKhongHopLe):
        cd.kiem_gia_tri("NHAN_NV_TAO_THE", "co")

    assert nhan.toi_da_hoi_thoai() == 5 and nhan.hien_the_khach() and not nhan.nv_tao_the()
    monkeypatch.setitem(cd._gia_tri, "NHAN_TOI_DA_HOI_THOAI", "99")
    assert nhan.toi_da_hoi_thoai() == 10, "giá trị hỏng bị kẹp về trần, không mở toang"
    monkeypatch.setitem(cd._gia_tri, "NHAN_HIEN_THE_KHACH", "tat")
    assert not nhan.hien_the_khach()


def test_ai_duoc_tao_the_khi_gan(monkeypatch):
    from agent import cau_hinh_dong as cd
    from agent.operations import nhan

    nv = {"hoi_thoai.doc", "hoi_thoai.ghi_chu"}
    assert nhan.duoc_tao_khi_gan({"cau_hinh.sua"}, "khach")
    assert nhan.duoc_tao_khi_gan({"cau_hinh.sua"}, "hoi_thoai")
    assert not nhan.duoc_tao_khi_gan(nv, "hoi_thoai"), "mặc định TẮT"
    monkeypatch.setitem(cd._gia_tri, "NHAN_NV_TAO_THE", "bat")
    assert nhan.duoc_tao_khi_gan(nv, "hoi_thoai")
    assert not nhan.duoc_tao_khi_gan(nv | {"khach.sua"}, "khach"), "thẻ khách không bao giờ mở"
    assert not nhan.duoc_tao_khi_gan({"hoi_thoai.doc"}, "hoi_thoai")


# ------------------------------------------------------------------ API (Postgres thật)

def test_xep_thu_tu_quyen_nhat_ky_va_quy_tac_van_tro_dung(csdl_kiem_thu):
    with TestClient(_app(csdl_kiem_thu, nguoi_thu(*QT, "dinh_tuyen.doc", "dinh_tuyen.sua"))) as k:
        a, b, c = (_tao(k, "hoi_thoai", t) for t in ("A", "B", "C"))
        khach = _tao(k, "khach", "VIP")
        qt = k.post("/api/tu-dong", json={"ten": "q", "dieu_kien": {"nhan_hoi_thoai_co": [b]},
                                          "hanh_dong": [{"loai": "gan_nhan_hoi_thoai", "nhan_id": c}]})
        assert qt.status_code == 201, qt.text

        r = k.patch("/api/nhan/thu-tu", json={"loai": "hoi_thoai", "ids": [c, a, b]})
        assert r.status_code == 200, r.text
        assert [x["id"] for x in r.json()["nhan"]] == [c, a, b]
        assert [x["ten"] for x in k.get("/api/nhan/hoi-thoai").json()["nhan"]] == ["C", "A", "B"]
        # Bộ lọc hộp thư theo cùng thứ tự.
        assert [x["ten"] for x in k.get("/api/inbox/nhan").json()["nhan"]] == ["C", "A", "B"]
        # id không đổi: quy tắc vẫn trỏ đúng thẻ.
        q = k.get("/api/tu-dong").json()
        ds = q["quy_tac"] if isinstance(q, dict) else q
        assert ds[0]["dieu_kien"] == {"nhan_hoi_thoai_co": [b]}

        # Danh sách cũ (thiếu thẻ) -> 409; lặp -> 422; lẫn thẻ loại khác -> 409.
        assert k.patch("/api/nhan/thu-tu", json={"loai": "hoi_thoai", "ids": [a, b]}).status_code == 409
        assert k.patch("/api/nhan/thu-tu", json={"loai": "hoi_thoai", "ids": [a, a, b]}).status_code == 422
        assert k.patch("/api/nhan/thu-tu",
                       json={"loai": "hoi_thoai", "ids": [a, b, c, khach]}).status_code == 409

        # Đổi màu ngay trên dòng KHÔNG làm thẻ nhảy khỏi chỗ đã xếp.
        assert k.put(f"/api/nhan/{a}", json={"mau": "#a16207"}).status_code == 200
        assert [x["ten"] for x in k.get("/api/nhan/hoi-thoai").json()["nhan"]] == ["C", "A", "B"]

    with TestClient(_app(csdl_kiem_thu, nguoi_thu("cau_hinh.doc", "hoi_thoai.doc"))) as k:
        assert k.patch("/api/nhan/thu-tu",
                       json={"loai": "hoi_thoai", "ids": [a, b, c]}).status_code == 403

    ev = _sql(csdl_kiem_thu, "SELECT actor, detail FROM events WHERE kind = 'nhan.sap_xep'")
    assert len(ev) == 1 and ev[0]["actor"] == "kt"
    assert ev[0]["detail"]["truoc"] == ["A", "B", "C"] and ev[0]["detail"]["sau"] == ["C", "A", "B"]


def test_bo_goi_y_bam_lai_vo_hai_va_khong_trung_ten(csdl_kiem_thu):
    with TestClient(_app(csdl_kiem_thu, nguoi_thu(*QT))) as k:
        _tao(k, "khach", "vip")
        r = k.post("/api/nhan/bo-goi-y", json={"loai": "khach"})
        assert r.status_code == 201, r.text
        assert [x["ten"] for x in r.json()["tao"]] == ["Khách quen", "Khách sỉ", "Cần chăm sóc"]
        assert r.json()["bo_qua"] == 1
        assert k.post("/api/nhan/bo-goi-y", json={"loai": "khach"}).json()["tao"] == []
        ten = [x["ten"] for x in k.get("/api/nhan/khach").json()["nhan"]]
        assert ten == ["vip", "Khách quen", "Khách sỉ", "Cần chăm sóc"], "thẻ mới đứng cuối"
        r = k.post("/api/nhan/bo-goi-y", json={"loai": "hoi_thoai"})
        assert len(r.json()["tao"]) == 6
        assert k.post("/api/nhan/bo-goi-y", json={"loai": "khac"}).status_code == 422
    with TestClient(_app(csdl_kiem_thu, nguoi_thu("hoi_thoai.doc", "cau_hinh.doc"))) as k:
        assert k.post("/api/nhan/bo-goi-y", json={"loai": "khach"}).status_code == 403
    ev = _sql(csdl_kiem_thu, "SELECT detail FROM events WHERE kind = 'nhan.tao' "
                             "AND detail->>'nguon' = 'bo_goi_y'")
    assert len(ev) == 9


def test_dem_cua_bo_loc_theo_pham_vi_kenh_va_dang_mo(csdl_kiem_thu):
    with TestClient(_app(csdl_kiem_thu, nguoi_thu(*QT))) as k:
        h = _dung(csdl_kiem_thu)
        kn = _tao(k, "hoi_thoai", "Khiếu nại")
        _tao(k, "hoi_thoai", "Chưa dùng")
        vip = _tao(k, "khach", "VIP")
        for cid in (h["ca"], h["ca2"]):
            assert k.post(f"/api/inbox/conversations/{cid}/nhan", json={"nhan_id": kn}).status_code == 201
        assert k.post(f"/api/contacts/{h['a']}/nhan", json={"nhan_id": vip}).status_code == 201
    # Hội thoại kênh B (người thử KHÔNG thấy) cũng mang hai thẻ — không được đếm.
    _sql(csdl_kiem_thu, "INSERT INTO hoi_thoai_gan_nhan (conversation_id, nhan_id) VALUES ($1,$2)",
         __import__("uuid").UUID(h["cb"]), __import__("uuid").UUID(kn))
    _sql(csdl_kiem_thu, "INSERT INTO khach_gan_nhan (contact_id, nhan_id) VALUES ($1,$2)",
         __import__("uuid").UUID(h["b"]), __import__("uuid").UUID(vip))
    _sql(csdl_kiem_thu, "UPDATE conversations SET state = 'resolved' WHERE id = $1",
         __import__("uuid").UUID(h["ca2"]))

    with TestClient(_app(csdl_kiem_thu, nguoi_thu(*QT))) as k:
        d = k.get("/api/inbox/nhan").json()
        dong = {x["ten"]: x for x in d["nhan"]}
        assert (dong["Khiếu nại"]["so"], dong["Khiếu nại"]["so_mo"]) == (2, 1)
        assert dong["Chưa dùng"]["so"] == 0, "thẻ đang dùng mà chưa gắn vẫn có trong ô lọc"
        assert [(x["ten"], x["so"]) for x in d["nhan_khach"]] == [("VIP", 1)]
        assert [(x["ten"], x["so"]) for x in k.get("/api/nhan/khach").json()["nhan"]] == [("VIP", 1)]
        loc = k.get("/api/inbox/conversations", params={"nhan_khach_id": vip}).json()["items"]
        assert [x["id"] for x in loc] == [h["ca"]]
    with TestClient(_app(csdl_kiem_thu, nguoi_thu("hoi_thoai.doc"))) as k:
        assert "nhan_khach" not in k.get("/api/inbox/nhan").json()
        assert k.get("/api/inbox/conversations", params={"nhan_khach_id": vip}).status_code == 403


def test_gioi_han_the_tren_mot_hoi_thoai(csdl_kiem_thu, monkeypatch):
    from agent import cau_hinh_dong as cd

    monkeypatch.setitem(cd._gia_tri, "NHAN_TOI_DA_HOI_THOAI", "2")
    with TestClient(_app(csdl_kiem_thu, nguoi_thu(*QT))) as k:
        h = _dung(csdl_kiem_thu)
        a, b, c = (_tao(k, "hoi_thoai", t) for t in ("A", "B", "C"))
        duong = f"/api/inbox/conversations/{h['ca']}/nhan"
        assert k.post(duong, json={"nhan_id": a}).status_code == 201
        assert k.post(duong, json={"nhan_id": b}).status_code == 201
        r = k.post(duong, json={"nhan_id": c})
        assert r.status_code == 422 and "tối đa 2" in r.json()["detail"]
        # Gắn lại thẻ đã có không tính là thẻ mới.
        assert k.post(duong, json={"nhan_id": a}).json()["moi_gan"] is False
        assert k.get("/api/nhan/hoi-thoai").json()["cai_dat"]["toi_da_hoi_thoai"] == 2
    assert len(_sql(csdl_kiem_thu, "SELECT 1 FROM hoi_thoai_gan_nhan")) == 2


def test_tao_va_gan_theo_cong_tac_nhan_vien(csdl_kiem_thu, monkeypatch):
    from agent import cau_hinh_dong as cd

    nv = nguoi_thu("hoi_thoai.doc", "hoi_thoai.ghi_chu", "khach.doc", "khach.sua")
    with TestClient(_app(csdl_kiem_thu, nguoi_thu(*QT))) as k:
        h = _dung(csdl_kiem_thu)
        kn = _tao(k, "hoi_thoai", "Khiếu nại")
    with TestClient(_app(csdl_kiem_thu, nv)) as k:
        duong = f"/api/inbox/conversations/{h['ca']}/nhan/tao"
        assert k.get("/api/nhan/hoi-thoai").json()["cai_dat"]["duoc_tao"] is False
        assert k.post(duong, json={"ten": "Gọi lại"}).status_code == 403
        monkeypatch.setitem(cd._gia_tri, "NHAN_NV_TAO_THE", "bat")
        assert k.get("/api/nhan/hoi-thoai").json()["cai_dat"]["duoc_tao"] is True
        # Thẻ khách hàng: không bao giờ, kể cả khi công tắc bật.
        assert k.get("/api/nhan/khach").json()["cai_dat"]["duoc_tao"] is False
        r = k.post(duong, json={"ten": " Gọi  lại ", "mau": "#A16207"})
        assert r.status_code == 201, r.text
        assert (r.json()["ten"], r.json()["mau"], r.json()["moi_tao"]) == ("Gọi lại", "#a16207", True)
        # Tên đã có -> gắn thẻ sẵn có, không tạo bản thứ hai.
        r = k.post(duong, json={"ten": "khiếu nại"})
        assert r.status_code == 201 and r.json()["id"] == kn and r.json()["moi_tao"] is False
        # Ngoài kênh: 404, không tạo gì.
        assert k.post(f"/api/inbox/conversations/{h['cb']}/nhan/tao",
                      json={"ten": "Ngoài kênh"}).status_code == 404
    assert [r["ten"] for r in _sql(csdl_kiem_thu, "SELECT ten FROM nhan ORDER BY ten")] == [
        "Gọi lại", "Khiếu nại"]
    ev = [r["kind"] for r in _sql(csdl_kiem_thu, "SELECT kind FROM events WHERE kind LIKE 'nhan.%' "
                                  "AND actor = 'kt' ORDER BY id")]
    assert ev[-3:] == ["nhan.tao", "nhan.gan_hoi_thoai", "nhan.gan_hoi_thoai"]


def test_the_khach_tren_danh_sach_theo_cong_tac_va_quyen(csdl_kiem_thu, monkeypatch):
    from agent import cau_hinh_dong as cd

    with TestClient(_app(csdl_kiem_thu, nguoi_thu(*QT))) as k:
        h = _dung(csdl_kiem_thu)
        vip = _tao(k, "khach", "VIP")
        k.post(f"/api/contacts/{h['a']}/nhan", json={"nhan_id": vip})

        def dong():
            return next(x for x in k.get("/api/inbox/conversations").json()["items"]
                        if x["id"] == h["ca"])
        assert [x["ten"] for x in dong()["nhan_khach_chi_tiet"]] == ["VIP"]
        monkeypatch.setitem(cd._gia_tri, "NHAN_HIEN_THE_KHACH", "tat")
        assert dong()["nhan_khach_chi_tiet"] == []
        # Ô Phân loại (chi tiết hội thoại) vẫn thấy: công tắc chỉ dọn dòng danh sách.
        ct = k.get(f"/api/inbox/conversations/{h['ca']}").json()
        assert [x["ten"] for x in ct["nhan_khach_chi_tiet"]] == ["VIP"]
    monkeypatch.setitem(cd._gia_tri, "NHAN_HIEN_THE_KHACH", "bat")
    with TestClient(_app(csdl_kiem_thu, nguoi_thu("hoi_thoai.doc"))) as k:
        x = next(x for x in k.get("/api/inbox/conversations").json()["items"] if x["id"] == h["ca"])
        assert x["nhan_khach_chi_tiet"] == [], "không có khach.doc thì không thấy thẻ khách"
        assert k.get(f"/api/inbox/conversations/{h['ca']}").json()["nhan_khach_chi_tiet"] == []


# ------------------------------------------------------------------ giao diện (chạy thật bằng node)

ESC = ("function esc(s){return String(s??'').replace(/[&<>\"']/g,c=>({'&':'&amp;','<':'&lt;',"
       "'>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c]));}\n")


def _ham(ten: str) -> str:
    m = re.search(r"(?m)^(?:async )?function " + ten + r"\(.*?\n\}\n", JS, re.S)
    assert m, f"không thấy hàm {ten}()"
    return m.group(0)


def _hang(ten: str) -> str:
    m = re.search(r"(?m)^const " + ten + r" = (.)", JS)
    assert m, f"không thấy hằng {ten}"
    if m.group(1) == "{" and JS[m.end():].startswith("\n"):
        het = JS.index("\n};\n", m.start()) + 3
    else:
        het = JS.index(";\n", m.start()) + 1
    return JS[m.start():het] + "\n"


def _node(ma: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("không có node trên PATH")
    r = chay_node(node, ma, capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _ma_the() -> str:
    return (ESC + "".join(_hang(t) for t in ("LOAI_NHAN", "MAU_NHAN_MAC_DINH", "GOI_Y_NGUNG", "_coQ",
                                            "ICON_THE", "PL"))
            + "".join(_ham(f) for f in ("khongDau", "_mauNhan", "mauChuNhan", "chipNhan", "chipTheKhach",
                                        "dauMauDong", "chipNhanDong", "nutPhanLoaiDong",
                                        "bangMauHtml", "_plVe", "_plDuongGan", "_plBat", "_plDongBo")))


def test_dong_danh_sach_co_dau_mau_the_khach_va_nut_phan_loai():
    kq = _node(_ma_the() + """
const state = { toiQuyen: new Set(["hoi_thoai.ghi_chu"]) };
const c = { id: "c1", customer_name: "Lan",
  nhan_chi_tiet: [{ id: "1", ten: "Khiếu nại", mau: "#b91c1c" }, { id: "2", ten: "Chờ hàng", mau: "#1d4ed8" },
                  { id: "3", ten: "Trả lời sau", mau: "#6d28d9" }],
  nhan_khach_chi_tiet: [{ id: "k", ten: "VIP", mau: "#a16207" }] };
const ra = { dau: dauMauDong(c), chip: chipNhanDong(c), nut: nutPhanLoaiDong(c) };
state.toiQuyen = new Set();
ra.khongQuyen = nutPhanLoaiDong(c);
ra.trong = dauMauDong({ nhan_chi_tiet: [] }) + chipNhanDong({ nhan_chi_tiet: [], nhan_khach_chi_tiet: [] });
console.log(JSON.stringify(ra));
""")
    assert "the-cham" in kq["dau"] and "--nhan-nen:#b91c1c" in kq["dau"], "màu thẻ ĐẦU theo thứ tự danh mục"
    assert kq["chip"].count('class="nhan nhan--mau"') == 2 and "+1" in kq["chip"]
    assert 'class="the-khach"' in kq["chip"] and "VIP" in kq["chip"] and "data-nhan-go" not in kq["chip"]
    assert 'data-phan-loai="c1"' in kq["nut"] and kq["khongQuyen"] == "" and kq["trong"] == ""


def _ma_o_phan_loai(cai_dat: dict, hong: bool = False) -> str:
    return _ma_the() + """
const pop = { innerHTML: "", contains: () => false };
const document = { activeElement: null };
const CSS = { escape: (s) => s };
const $ = (s) => (s === "#phanLoaiPop" ? pop : null);
const goi = [];
const toasts = [];
function toast(m, bad) { toasts.push([m, !!bad]); }
function loadConversations() {}
async function api(p, o = {}) { goi.push([o.method || "GET", p, o.body || ""]); if (__HONG__) throw new Error("máy chủ từ chối"); return {}; }
const state = { toiQuyen: new Set(["hoi_thoai.ghi_chu", "khach.doc"]) };
PL.mo = { neo: null, loai: "hoi_thoai", dich: "c1", cd: __CD__, tim: "", tao: false, mau: "#1d4ed8",
  ds: [{ id: "a", ten: "Khiếu nại", mau: "#b91c1c" }, { id: "b", ten: "Chờ hàng", mau: "#1d4ed8" }],
  ht: { id: "c1", contact_id: "k1", nhan_chi_tiet: [{ id: "a", ten: "Khiếu nại", mau: "#b91c1c" }],
        nhan_khach_chi_tiet: [{ id: "v", ten: "VIP", mau: "#a16207" }] },
  gan: new Set(["a"]), dangGui: new Set() };
""".replace("__CD__", json.dumps(cai_dat)).replace("__HONG__", "true" if hong else "false")


def test_o_phan_loai_bat_tat_goi_dung_duong_va_an_tao_khi_khong_duoc():
    kq = _node(_ma_o_phan_loai({"duoc_tao": False, "toi_da_hoi_thoai": 5}) + """
(async () => {
  _plVe();
  const ve = pop.innerHTML;
  await _plBat("b");
  await _plBat("a");
  console.log(JSON.stringify({ ve, goi, gan: [...PL.mo.gan] }));
})();
""")
    assert "+ Thêm phân loại" not in kq["ve"], "không được tạo thì không có nút tạo"
    assert 'aria-checked="true"' in kq["ve"] and "Thẻ khách hàng" in kq["ve"]
    assert 'data-pl-c360="k1"' in kq["ve"] and "Sửa trong Customer 360" in kq["ve"]
    assert kq["goi"] == [["POST", "/inbox/conversations/c1/nhan", '{"nhan_id":"b"}'],
                         ["DELETE", "/inbox/conversations/c1/nhan/a", ""]]
    assert kq["gan"] == ["b"]


def test_o_phan_loai_tra_lai_khi_hong_va_chan_vuot_gioi_han():
    kq = _node(_ma_o_phan_loai({"duoc_tao": True, "toi_da_hoi_thoai": 1}, hong=True) + """
(async () => {
  _plVe();
  const ve = pop.innerHTML;
  await _plBat("b");                // vượt giới hạn 1: không gọi máy chủ
  const sauGioiHan = goi.length;
  PL.mo.cd.toi_da_hoi_thoai = 5;
  await _plBat("b");                // máy chủ từ chối: trả lại
  console.log(JSON.stringify({ ve, sauGioiHan, goi: goi.length, gan: [...PL.mo.gan], toasts }));
})();
""")
    assert "+ Thêm phân loại" in kq["ve"]
    assert kq["sauGioiHan"] == 0 and kq["goi"] == 1
    assert kq["gan"] == ["a"], "lạc quan nhưng phải trả lại khi máy chủ từ chối"
    assert all(bad for _, bad in kq["toasts"]) and len(kq["toasts"]) == 2


def test_o_phan_loai_gan_o_body_va_dong_bang_esc_hoac_bam_ngoai():
    src = (SRC / "cai-dat/21-nhan.js").read_text(encoding="utf-8")
    assert "document.body.appendChild(p)" in _ham("moPhanLoai")
    assert 'ev.key === "Escape"' in src and "_plDong(false)" in src
    assert "confirm(" not in src and "prompt(" not in src
    # Ô tên thẻ mới KHÔNG dùng chung biến với ô tìm: dùng chung là gõ tên thì
    # danh sách co lại dưới tay, nút "Tạo và gắn" chạy mất.
    assert 'value="${esc(m.tenMoi)}"' in _ham("_plVe")
    ql = (SRC / "cai-dat/21b-nhan-quan-ly.js").read_text(encoding="utf-8")
    assert "hoiHop(" in ql and "confirm(" not in ql
    # Xếp lại đi đường riêng, gửi TOÀN BỘ id; không PUT từng thẻ.
    assert '"/nhan/thu-tu"' in _ham("_xepNhan") and 'method: "PATCH"' in _ham("_xepNhan")
    # Hai lần ↑ nhanh không được bay song song (cái tới sau thắng): nối đuôi.
    assert "QL.hang = gui" in _ham("_xepNhan")


def test_app_css_dong_du_ngoac():
    """
    Một `@media {` thiếu `}` nuốt MỌI quy tắc phía sau vào khổ ≤560px — đo
    được trên bản xem trước 03.12.2026: kiểu của ô Phân loại, màn Công việc,
    Nhân sự chỉ có hiệu lực trên điện thoại; máy tính hiện nút trần. Không
    nổ, không cảnh báo — trình duyệt lặng lẽ coi phần còn lại là bên trong.
    """
    css = re.sub(r"/\*.*?\*/", "", (ROOT / "dashboard" / "app.css").read_text(encoding="utf-8"), flags=re.S)
    sau = 0
    for i, ch in enumerate(css):
        sau += {"{": 1, "}": -1}.get(ch, 0)
        assert sau >= 0, f"thừa '}}' ở ký tự {i}"
    assert sau == 0, f"thiếu {sau} dấu '}}' trong app.css"
    # Quy tắc của ô Phân loại nằm ở cấp ngoài cùng, không lọt vào @media nào.
    i = css.index(".pl-pop {")
    assert css[:i].count("{") == css[:i].count("}")


def test_ten_hai_loai_thong_nhat_tren_giao_dien():
    html = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
    assert 'data-tab="cc-nhan"' in html and ">Thẻ phân loại</button>" in html
    nhan = (SRC / "cai-dat/21-nhan.js").read_text(encoding="utf-8")
    assert 'ten: "Thẻ khách hàng"' in nhan and 'ten: "Thẻ hội thoại"' in nhan
    # Bộ lọc thẻ của hộp thư là bộ ba cột ở 14-cskh.js (thay nút "Phân loại ▾" cũ của 21a).
    loc = (SRC / "hoi-thoai/14-cskh.js").read_text(encoding="utf-8")
    assert "Thẻ hội thoại" in loc and "Thẻ khách hàng" in loc
    # Thẻ khách KHÔNG quay lại thanh thông tin hội thoại (mục 6.4).
    assert "nhanKhachHtml" not in (SRC / "hoi-thoai/03b-thanh-hoi-thoai.js").read_text(encoding="utf-8")
