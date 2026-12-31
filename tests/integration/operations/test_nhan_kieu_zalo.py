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


def test_bo_tuy_chon_dong_va_giu_gioi_han_ky_thuat():
    from agent import cau_hinh_dong as cd
    from agent.operations import nhan

    for k in ("NHAN_HIEN_THE_KHACH", "NHAN_TOI_DA_HOI_THOAI", "NHAN_NV_TAO_THE"):
        assert k not in cd.DANH_MUC
        with pytest.raises(cd.KhoaKhongHopLe):
            cd.kiem_gia_tri(k, "bat")

    assert nhan.toi_da_hoi_thoai() == nhan.TOI_DA_HOI_THOAI_MAC_DINH == 5
    assert nhan.hien_the_khach() is True
    assert nhan.nv_tao_the() is False


def test_khong_cho_tao_the_tai_man_hinh_nghiep_vu():
    from agent.operations import nhan

    nv = {"hoi_thoai.doc", "hoi_thoai.ghi_chu", "khach.doc", "khach.sua"}
    assert not nhan.duoc_tao_khi_gan({"cau_hinh.sua"}, "khach")
    assert not nhan.duoc_tao_khi_gan({"cau_hinh.sua"}, "hoi_thoai")
    assert not nhan.duoc_tao_khi_gan(nv, "hoi_thoai")
    assert not nhan.duoc_tao_khi_gan(nv, "khach")
    assert not nhan.duoc_tao_khi_gan({"hoi_thoai.doc"}, "hoi_thoai")


# ------------------------------------------------------------------ API (Postgres thật)

def test_xep_thu_tu_quyen_nhat_ky_va_id_khong_doi(csdl_kiem_thu):
    with TestClient(_app(csdl_kiem_thu, nguoi_thu(*QT))) as k:
        h = _dung(csdl_kiem_thu)
        a, b, c = (_tao(k, "hoi_thoai", t) for t in ("A", "B", "C"))
        khach = _tao(k, "khach", "VIP")
        assert k.post(f"/api/inbox/conversations/{h['ca']}/nhan", json={"nhan_id": b}).status_code == 201

        r = k.patch("/api/nhan/thu-tu", json={"loai": "hoi_thoai", "ids": [c, a, b]})
        assert r.status_code == 200, r.text
        assert [x["id"] for x in r.json()["nhan"]] == [c, a, b]
        assert [x["ten"] for x in k.get("/api/nhan/hoi-thoai").json()["nhan"]] == ["C", "A", "B"]
        # Bộ lọc hộp thư theo cùng thứ tự.
        assert [x["ten"] for x in k.get("/api/inbox/nhan").json()["nhan"]] == ["C", "A", "B"]
        # id không đổi: hội thoại đã gắn thẻ vẫn trỏ đúng thẻ B.
        ct = k.get(f"/api/inbox/conversations/{h['ca']}").json()
        assert [(x["id"], x["ten"]) for x in ct["nhan_chi_tiet"]] == [(b, "B")]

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


def test_gioi_han_the_tren_mot_hoi_thoai(csdl_kiem_thu):
    with TestClient(_app(csdl_kiem_thu, nguoi_thu(*QT))) as k:
        h = _dung(csdl_kiem_thu)
        ds = [_tao(k, "hoi_thoai", f"Thẻ {i}") for i in range(1, 7)]
        duong = f"/api/inbox/conversations/{h['ca']}/nhan"
        for tid in ds[:5]:
            assert k.post(duong, json={"nhan_id": tid}).status_code == 201
        r = k.post(duong, json={"nhan_id": ds[5]})
        assert r.status_code == 422 and "tối đa 5" in r.json()["detail"]
        # Gắn lại thẻ đã có không tính là thẻ mới.
        assert k.post(duong, json={"nhan_id": ds[0]}).json()["moi_gan"] is False
        cd = k.get("/api/nhan/hoi-thoai").json()["cai_dat"]
        assert cd["toi_da_hoi_thoai"] == 5 and cd["duoc_tao"] is False
    assert len(_sql(csdl_kiem_thu, "SELECT 1 FROM hoi_thoai_gan_nhan")) == 5


def test_khoa_tao_the_tai_man_nghiep_vu(csdl_kiem_thu):
    nv = nguoi_thu("hoi_thoai.doc", "hoi_thoai.ghi_chu", "khach.doc", "khach.sua")
    with TestClient(_app(csdl_kiem_thu, nguoi_thu(*QT))) as k:
        h = _dung(csdl_kiem_thu)
        _tao(k, "hoi_thoai", "Khiếu nại")
        duong = f"/api/inbox/conversations/{h['ca']}/nhan/tao"
        # Kể cả tài khoản có cau_hinh.sua cũng không được tạo thẻ qua đường hội thoại.
        assert k.get("/api/nhan/hoi-thoai").json()["cai_dat"]["duoc_tao"] is False
        assert k.get("/api/nhan/khach").json()["cai_dat"]["duoc_tao"] is False
        r = k.post(duong, json={"ten": "Tạo nhanh"})
        assert r.status_code == 403 and "Thẻ phân loại" in r.json()["detail"]
    with TestClient(_app(csdl_kiem_thu, nv)) as k:
        assert k.get("/api/nhan/hoi-thoai").json()["cai_dat"]["duoc_tao"] is False
        assert k.get("/api/nhan/khach").json()["cai_dat"]["duoc_tao"] is False
        assert k.post(f"/api/inbox/conversations/{h['ca']}/nhan/tao", json={"ten": "Gọi lại"}).status_code == 403
    assert [r["ten"] for r in _sql(csdl_kiem_thu, "SELECT ten FROM nhan ORDER BY ten")] == ["Khiếu nại"]


def test_the_khach_tren_danh_sach_mac_dinh_hien_va_ton_trong_quyen(csdl_kiem_thu):
    with TestClient(_app(csdl_kiem_thu, nguoi_thu(*QT))) as k:
        h = _dung(csdl_kiem_thu)
        vip = _tao(k, "khach", "VIP")
        k.post(f"/api/contacts/{h['a']}/nhan", json={"nhan_id": vip})

        dong = next(x for x in k.get("/api/inbox/conversations").json()["items"] if x["id"] == h["ca"])
        assert [x["ten"] for x in dong["nhan_khach_chi_tiet"]] == ["VIP"]
        ct = k.get(f"/api/inbox/conversations/{h['ca']}").json()
        assert [x["ten"] for x in ct["nhan_khach_chi_tiet"]] == ["VIP"]
        assert k.get("/api/nhan/hoi-thoai").json()["cai_dat"]["hien_the_khach"] is True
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
    # Thẻ hội thoại luôn đứng trước, thẻ khách hàng đứng sau.
    assert kq["chip"].index("Khiếu nại") < kq["chip"].index("VIP")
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
PL.mo = { neo: null, loai: "hoi_thoai", dich: "c1", cd: __CD__, tim: "",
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
    assert "+ Thêm phân loại" not in kq["ve"], "tại màn nghiệp vụ chỉ gán/gỡ thẻ có sẵn"
    assert kq["sauGioiHan"] == 0 and kq["goi"] == 1
    assert kq["gan"] == ["a"], "lạc quan nhưng phải trả lại khi máy chủ từ chối"
    assert all(bad for _, bad in kq["toasts"]) and len(kq["toasts"]) == 2


def test_o_phan_loai_gan_o_body_va_dong_bang_esc_hoac_bam_ngoai():
    src = (SRC / "cai-dat/21-nhan.js").read_text(encoding="utf-8")
    assert "document.body.appendChild(p)" in _ham("moPhanLoai")
    assert 'ev.key === "Escape"' in src and "stopImmediatePropagation()" in src and "_plDong(false)" in src
    assert "confirm(" not in src and "prompt(" not in src
    assert "+ Thêm phân loại" not in src and "data-pl-form" not in src and "/nhan/tao" not in src
    ql = (SRC / "cai-dat/21b-nhan-quan-ly.js").read_text(encoding="utf-8")
    assert "hoiHop(" in ql and "confirm(" not in ql
    # Đã bỏ nút bộ gợi ý, tab chuyển loại, sắp xếp, công tắc bật/tắt và khối Tùy chọn khỏi giao diện.
    assert "data-ql-goi-y" not in ql and "data-pl-goi-y" not in src
    assert "data-ql-loai=" not in ql and "data-ql-bat=" not in ql and "data-ql-tuy=" not in ql
    assert "data-ql-len=" not in ql and "data-ql-xuong=" not in ql and 'draggable="true"' not in ql
    assert "cai-dat-api" not in ql
    # Popup Phân loại nằm trên #khachModal (112) nhưng dưới #congHoi (115).
    css = (ROOT / "dashboard" / "app.css").read_text(encoding="utf-8")
    m_pl = re.search(r"\.pl-pop\s*\{[^}]*z-index:\s*(\d+)", css)
    m_kh = re.search(r"\.cong\.cong--hop\.sp-modal-hop\s*\{[^}]*z-index:\s*(\d+)", css)
    m_hoi = re.search(r"#cong,\s*\.cong\.cong--hop\s*\{[^}]*z-index:\s*(\d+)", css)
    assert m_pl and m_kh and m_hoi
    assert int(m_kh.group(1)) < int(m_pl.group(1)) < int(m_hoi.group(1))


def test_giao_dien_quan_ly_the_hai_cot_va_form_ba_truong():
    ma = (
        ESC
        + "".join(_hang(t) for t in ("LOAI_NHAN", "MAU_NHAN_MAC_DINH", "GOI_Y_NGUNG", "_coQ", "_NHAN_LOAI_LUA_CHON"))
        + "".join(_ham(f) for f in (
            "_mauNhan", "mauChuNhan", "chipNhan", "bangMauHtml",
            "_tongDangDung", "_moTaDangDung", "_chuanTenClient",
            "_veQuanLyNhan", "_moFormThe", "_xoaThe",
        ))
        + """
const state = { toiQuyen: new Set(["cau_hinh.doc", "cau_hinh.sua"]) };
const coQuyen = (q) => state.toiQuyen.has(q);
const toasts = [];
function toast(m, bad) { toasts.push([m, !!bad]); }
const goiApi = [];
const dsNhan = {
  nhan: [
    { id: "ht-1", loai: "hoi_thoai", ten: "Chờ hàng về", mau: "#1d4ed8", dang_dung: true, thu_tu: 10, so_hoi_thoai: 2, so_hoi_thoai_mo: 1, so_khach: 0, so_quy_tac: 0 },
    { id: "ht-2", loai: "hoi_thoai", ten: "Chưa dùng", mau: "#15803d", dang_dung: true, thu_tu: 20, so_hoi_thoai: 0, so_hoi_thoai_mo: 0, so_khach: 0, so_quy_tac: 0 },
    { id: "kh-1", loai: "khach", ten: "VIP", mau: "#a16207", dang_dung: true, thu_tu: 10, so_hoi_thoai: 0, so_hoi_thoai_mo: 0, so_khach: 3, so_quy_tac: 0 },
  ],
  bang_mau_chon: [{ ten: "Xanh dương", mau: "#1d4ed8" }, { ten: "Đỏ", mau: "#b91c1c" }],
};
async function api(p, o = {}) {
  goiApi.push([o.method || "GET", p, o.body || ""]);
  if (p === "/nhan") return dsNhan;
  return {};
}
let hoiCfg = null;
let hoiTra = null;
async function hoiHop(cfg) { hoiCfg = cfg; return hoiTra; }

(async () => {
  const el = { innerHTML: "" };
  await _veQuanLyNhan(el);
  const html = el.innerHTML;

  // Mở form thêm thẻ mới -> đúng 2 field đầu (loai, ten) + onRender thêm màu & xem trước, không có thu_tu/mo_ta.
  hoiTra = { loai: "khach", ten: "Khách mới", mau: "#b91c1c" };
  await _moFormThe(el, null);
  const truongThem = hoiCfg.truong.map((t) => t.name);
  const loaiOptions = hoiCfg.truong[0].options.map((o) => o.label);

  // Mở form sửa thẻ đang dùng -> gợi ý khoá loại; gửi PUT giữ loại cũ.
  hoiTra = { loai: "khach", ten: "VIP 2", mau: "#b91c1c" };
  await _moFormThe(el, dsNhan.nhan[2]);
  const hintDangDung = hoiCfg.truong[0].hint;

  // Xóa thẻ đang dùng -> chặn trước khi gọi DELETE và báo lỗi.
  await _xoaThe(el, "ht-1");
  const deleteKhiDangDung = goiApi.filter((x) => x[0] === "DELETE").length;

  // Xóa thẻ chưa dùng -> mở xác nhận và gọi DELETE.
  hoiTra = {};
  await _xoaThe(el, "ht-2");
  const deleteSauXacNhan = goiApi.filter((x) => x[0] === "DELETE");

  console.log(JSON.stringify({
    html,
    truongThem,
    loaiOptions,
    hintDangDung,
    deleteKhiDangDung,
    deleteSauXacNhan,
    postBody: goiApi.find((x) => x[0] === "POST")?.[2] || "",
    putBody: goiApi.find((x) => x[0] === "PUT")?.[2] || "",
    toasts,
  }));
})();
"""
    )
    kq = _node(ma)
    html = kq["html"]
    assert "the-ql__head" in html and "+ Thêm thẻ" in html
    assert html.index('id="the-ql-hoi_thoai"') < html.index('id="the-ql-khach"')
    assert "Thẻ hội thoại" in html and "Thẻ khách hàng" in html
    assert 'role="tab"' not in html and "Tạo bộ gợi ý" not in html and 'role="switch"' not in html
    assert "Tuỳ chọn" not in html and "data-ql-tuy" not in html
    assert 'data-ql-sua="ht-1"' in html and 'data-ql-xoa="ht-1"' in html
    assert kq["truongThem"] == ["loai", "ten"]
    assert kq["loaiOptions"] == ["Hội thoại", "Khách hàng"]
    assert "không thể đổi loại" in kq["hintDangDung"]
    assert kq["deleteKhiDangDung"] == 0
    assert any("Không thể xóa thẻ «Chờ hàng về»" in m and bad for m, bad in kq["toasts"])
    assert kq["deleteSauXacNhan"] == [["DELETE", "/nhan/ht-2", ""]]
    assert json.loads(kq["postBody"]) == {"loai": "khach", "ten": "Khách mới", "mau": "#b91c1c"}
    assert json.loads(kq["putBody"]) == {"loai": "khach", "ten": "VIP 2", "mau": "#b91c1c"}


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
