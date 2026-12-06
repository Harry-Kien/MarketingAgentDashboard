"""
MA TRẬN "AI THẤY GÌ VỀ KHÁCH" — đo trên app thật, Postgres thật.

Đây là câu hỏi sống còn của một CRM doanh nghiệp: ai được thấy TÊN khách,
ai được thấy SỐ ĐIỆN THOẠI và EMAIL, ai không được thấy gì cả.

Hệ thống có BA TRỤC chặn độc lập, và chúng dễ bị nhầm là một:

  1. KÊNH   `account_memberships` — không là thành viên kênh thì không thấy
            khách của kênh ấy. Trục cứng nhất, luôn áp dụng.
  2. QUYỀN  `khach.doc` để xem danh sách; `khach.xem_tat_ca` để vượt trục 1;
            `khach.pii` cho ba route tra cứu PDPD (KHÔNG phải cho danh sách).
  3. TẦM NHÌN  bốn mức, chỉ áp dụng cho khách ĐÃ GIAO cho ai đó.

Còn PII trong danh sách khách lại do một thứ thứ tư quyết định: VAI TRÒ
TRONG KÊNH (`account_memberships.role` = owner/manager). Ba tên gọi khác
nhau cho ba thứ khác nhau, và bộ test này ghim từng cái xuống bằng số liệu
thật thay vì bằng cách đọc mã.

Mỗi test là một hàng của ma trận. Hỏng một hàng là một cách rò dữ liệu
khách hàng — hoặc một cách khoá nhân viên khỏi việc của họ.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("GCP_PROJECT_ID", "test")

from tests.test_nghiem_thu_saas import (  # noqa: E402
    _kenh_webchat, _khach_nhan, _nhan_vien_moi, _quan_tri_vao, _sql, _them_thanh_vien,
)

SDT = "0909123456"
EMAIL = "chihoa@example.com"


def _khach_co_pii(app, qt, tk: str, ten: str = "Chị Hoa") -> str:
    """
    Một khách có SĐT và email thật để đo việc che.

    Đặt thẳng vào CSDL: không có endpoint sửa PII của khách, và dựng dữ liệu
    qua đúng con đường agent ghi vào (webhook -> contacts) rồi bổ sung hai
    cột là cách gần thực tế nhất mà không phải gọi model.
    """
    from agent import db

    _khach_nhan(app, tk, ten, "Shop còn hàng không?")
    cid = next(c["id"] for c in qt.get("/api/contacts").json() if c["display_name"] == ten)

    async def dat(cid_: str):
        await db.execute(
            "UPDATE contacts SET phone = $2, email = $3 WHERE id = $1::uuid",
            cid_, SDT, EMAIL)
    _sql(app, dat, cid)
    return cid


def _thay(nguoi, cid: str) -> dict | None:
    return next((c for c in nguoi.get("/api/contacts").json() if c["id"] == cid), None)


# ---------------------------------------------------------------- trục 1: KÊNH

def test_khong_la_thanh_vien_kenh_thi_khong_thay_ten_khach(app_that):
    """
    Trục cứng nhất. Nhân viên có đủ quyền `khach.doc` nhưng không được vào
    kênh thì không thấy khách của kênh ấy — kể cả tên.
    """
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    cid = _khach_co_pii(app_that, qt, tk)
    _, ngoai = _nhan_vien_moi(qt, "ngoai")          # không cho vào kênh nào

    assert ngoai.get("/api/contacts").json() == []
    # Và mở thẳng bằng id cũng không được: chặn ở máy chủ, không phải ẩn nút.
    assert ngoai.get(f"/api/contacts/{cid}").status_code == 404


def test_vao_kenh_roi_thi_thay_ten(app_that):
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    cid = _khach_co_pii(app_that, qt, tk)
    uid, nv = _nhan_vien_moi(qt, "lan")
    _them_thanh_vien(app_that, tk, uid)

    k = _thay(nv, cid)
    assert k is not None and k["display_name"] == "Chị Hoa"


# ---------------------------------------------------------------- trục PII

def test_thanh_vien_thuong_KHONG_thay_sdt_va_email(app_that):
    """
    `role='agent'` thấy tên khách nhưng SĐT/email bị che. Đây là mặc định
    an toàn: nhân viên trả lời khách không cần số điện thoại của họ.
    """
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    cid = _khach_co_pii(app_that, qt, tk)
    uid, nv = _nhan_vien_moi(qt, "lan")
    _them_thanh_vien(app_that, tk, uid, role="agent")

    k = _thay(nv, cid)
    assert k["pii_masked"] is True
    # Che GIỮ BA SỐ CUỐI (`*******456`) có chủ ý: nhân viên đối chiếu được
    # "đúng chị Hoa số đuôi 456" khi khách đọc số qua điện thoại, mà không
    # cầm được số đầy đủ để mang đi. Che sạch thành `***` thì họ phải hỏi
    # quản trị mỗi lần — và đường đi vòng ấy mới là chỗ dữ liệu rò ra.
    assert k["phone"].startswith("*") and k["phone"] != SDT
    assert SDT[:6] not in k["phone"]
    assert k["email"] != EMAIL and EMAIL.split("@")[0] not in k["email"]


def test_manager_kenh_THI_thay_sdt_va_email(app_that):
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    cid = _khach_co_pii(app_that, qt, tk)
    uid, nv = _nhan_vien_moi(qt, "truong")
    _them_thanh_vien(app_that, tk, uid, role="manager")

    k = _thay(nv, cid)
    assert k["pii_masked"] is False
    assert k["phone"] == SDT and k["email"] == EMAIL


def test_quyen_khach_pii_KHONG_mo_sdt_trong_danh_sach(app_that):
    """
    ĐIỂM DỄ HIỂU NHẦM NHẤT, ghim lại bằng số liệu.

    Nhãn của quyền `khach.pii` là "Xem số điện thoại, email, địa chỉ", nên
    người quản trị tick nó và tin rằng nhân viên ấy giờ đọc được SĐT trong
    màn Khách hàng. KHÔNG: danh sách che PII theo VAI TRÒ TRONG KÊNH, còn
    `khach.pii` mở ba route tra cứu PDPD (tìm theo số điện thoại).

    Hai thứ khác nhau, và nếu ngày nào đó chúng được gộp thì phải gộp có
    chủ ý — không phải vì ai đó đọc nhãn rồi sửa cho "khớp".
    """
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    cid = _khach_co_pii(app_that, qt, tk)
    uid, nv = _nhan_vien_moi(qt, "lan")             # vai trò Nhân viên CÓ khach.pii
    _them_thanh_vien(app_that, tk, uid, role="agent")

    assert "khach.pii" in nv.get("/api/toi").json()["quyen"]
    assert _thay(nv, cid)["pii_masked"] is True     # vẫn che
    # …nhưng route PDPD thì mở, và đó mới là chỗ quyền ấy có tác dụng.
    assert nv.get(f"/api/pdpd/{SDT}").status_code == 200


def test_khong_co_khach_pii_thi_route_pdpd_bi_chan(app_that):
    qt = _quan_tri_vao(app_that)
    vt = qt.post("/api/vai-tro", json={
        "ten": "Chỉ xem khách", "mo_ta": "", "quyen": ["khach.doc"]}).json()
    uid, nv = _nhan_vien_moi(qt, "hep", vai_tro=None)
    assert qt.put(f"/api/nguoi-dung/{uid}/vai-tro",
                  json={"vai_tro": [vt["id"]]}).status_code == 200

    assert nv.get(f"/api/pdpd/{SDT}").status_code == 403


# ---------------------------------------------------------------- trục QUYỀN

def test_khong_co_khach_doc_thi_khong_vao_duoc_danh_sach(app_that):
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    _khach_co_pii(app_that, qt, tk)
    vt = qt.post("/api/vai-tro", json={
        "ten": "Chỉ hội thoại", "mo_ta": "", "quyen": ["hoi_thoai.doc"]}).json()
    uid, nv = _nhan_vien_moi(qt, "chihoithoai", vai_tro=None)
    qt.put(f"/api/nguoi-dung/{uid}/vai-tro", json={"vai_tro": [vt["id"]]})
    _them_thanh_vien(app_that, tk, uid)

    assert nv.get("/api/contacts").status_code == 403


def test_khong_co_vai_tro_nao_thi_dang_nhap_duoc_ma_khong_thay_gi(app_that):
    """Hỏng-đóng: không được cấp thì không thấy, chứ không phải thấy rồi bị chặn."""
    qt = _quan_tri_vao(app_that)
    _, nv = _nhan_vien_moi(qt, "trong", vai_tro=None)

    assert nv.get("/api/toi").status_code == 200        # vẫn đăng nhập được
    assert nv.get("/api/contacts").status_code == 403
    assert nv.get("/api/inbox/conversations").status_code == 403


def test_xem_tat_ca_vuot_duoc_truc_kenh_va_thay_pii(app_that):
    """Quyền dành cho trưởng nhóm: thấy khách mọi kênh, và thấy PII."""
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    cid = _khach_co_pii(app_that, qt, tk)
    vt = qt.post("/api/vai-tro", json={
        "ten": "Trưởng nhóm", "mo_ta": "",
        "quyen": ["khach.doc", "khach.xem_tat_ca"]}).json()
    uid, nv = _nhan_vien_moi(qt, "sep2", vai_tro=None)
    qt.put(f"/api/nguoi-dung/{uid}/vai-tro", json={"vai_tro": [vt["id"]]})
    # KHÔNG cho vào kênh nào — `xem_tat_ca` phải tự vượt được trục kênh.

    k = _thay(nv, cid)
    assert k is not None and k["pii_masked"] is False and k["phone"] == SDT


# ---------------------------------------------------------------- trục TẦM NHÌN

def test_muc_an_thi_khach_cua_nguoi_khac_bien_mat_khoi_danh_sach(app_that):
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    cid = _khach_co_pii(app_that, qt, tk)
    lan_id, lan = _nhan_vien_moi(qt, "lan")
    minh_id, minh = _nhan_vien_moi(qt, "minh")
    _them_thanh_vien(app_that, tk, lan_id)
    _them_thanh_vien(app_that, tk, minh_id)
    qt.put(f"/api/contacts/{cid}/chu-so-huu",
           json={"owner_user_id": lan_id, "ly_do": "Phân công"})

    assert qt.put("/api/tam-nhin-khach", json={"muc": "an"}).status_code == 200
    assert _thay(minh, cid) is None          # người khác: biến mất
    assert _thay(lan, cid) is not None       # chủ: vẫn thấy


def test_muc_an_noi_dung_thi_thay_ten_nhung_khong_thay_pii(app_that):
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    cid = _khach_co_pii(app_that, qt, tk)
    lan_id, _ = _nhan_vien_moi(qt, "lan")
    minh_id, minh = _nhan_vien_moi(qt, "minh")
    _them_thanh_vien(app_that, tk, lan_id)
    # `manager` để chứng minh mức tầm nhìn SIẾT ĐƯỢC cả người vốn xem được PII.
    _them_thanh_vien(app_that, tk, minh_id, role="manager")
    qt.put(f"/api/contacts/{cid}/chu-so-huu",
           json={"owner_user_id": lan_id, "ly_do": "Phân công"})

    assert qt.put("/api/tam-nhin-khach", json={"muc": "an_noi_dung"}).status_code == 200
    k = _thay(minh, cid)
    assert k is not None and k["display_name"] == "Chị Hoa"   # vẫn thấy TÊN
    assert k["pii_masked"] is True and k["phone"] != SDT      # nhưng mất PII
    assert k["an_noi_dung"] is True


def test_mau_nhan_su_noi_ra_ai_doc_duoc_sdt(app_that):
    """
    Quản trị phải BIẾT ai đang đọc được số điện thoại khách, không phải tự
    đi đọc bảng trong CSDL. `so_kenh_pii` là con số ấy.
    """
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    thuong_id, _ = _nhan_vien_moi(qt, "lan")
    truong_id, _ = _nhan_vien_moi(qt, "truong")
    _them_thanh_vien(app_that, tk, thuong_id, role="agent")
    _them_thanh_vien(app_that, tk, truong_id, role="manager")

    ds = {n["id"]: n for n in qt.get("/api/nguoi-dung").json()["nguoi_dung"]}
    assert ds[thuong_id]["so_kenh"] == 1 and ds[thuong_id]["so_kenh_pii"] == 0
    assert ds[truong_id]["so_kenh"] == 1 and ds[truong_id]["so_kenh_pii"] == 1


def test_dat_muc_trong_kenh_qua_api_nhan_su(app_that):
    """
    Đường DUY NHẤT trên giao diện để cấp quyền đọc PII cho một kênh cụ thể.
    Không có nó, quản trị chỉ còn cách cấp `khach.xem_tat_ca` — thứ mở toang
    danh bạ của MỌI kênh.
    """
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    cid = _khach_co_pii(app_that, qt, tk)
    uid, nv = _nhan_vien_moi(qt, "truong")

    assert qt.put(f"/api/nguoi-dung/{uid}/kenh",
                  json={"kenh": [tk], "role": "agent"}).status_code == 200
    assert _thay(nv, cid)["pii_masked"] is True

    assert qt.put(f"/api/nguoi-dung/{uid}/kenh",
                  json={"kenh": [tk], "role": "manager"}).status_code == 200
    k = _thay(nv, cid)
    assert k["pii_masked"] is False and k["phone"] == SDT


def test_khach_chua_giao_luon_la_cua_chung(app_that):
    """Bỏ vế này là khách mới nhắn tới thành vô hình với tất cả mọi người."""
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    cid = _khach_co_pii(app_that, qt, tk)                  # chưa giao cho ai
    uid, nv = _nhan_vien_moi(qt, "lan")
    _them_thanh_vien(app_that, tk, uid)

    assert qt.put("/api/tam-nhin-khach", json={"muc": "an"}).status_code == 200
    assert _thay(nv, cid) is not None


# ---------------------------------------------------------------- trục KÊNH, các cửa phụ
#
# Rà soát 16.11.2026: bốn đường lách bộ lọc kênh. Màn Khách hàng lọc đúng,
# nhưng màn Đơn hàng, trang PDPD và hai route sửa/xem lịch sử khách trả dữ
# liệu MỌI kênh — bộ lọc ở màn chính chỉ còn là lớp sơn.

def _don_cua_kenh(app, tk: str, ma_don: str = "DH-KENH-1") -> None:
    """Đơn nối kênh qua hội thoại sinh ra nó — đúng cách agent ghi đơn."""
    from agent import db

    async def tao(tk_, ma_):
        cv = await db.fetchrow(
            "SELECT id FROM conversations WHERE account_id = $1::uuid LIMIT 1", tk_)
        await db.execute(
            "INSERT INTO orders (ma_don, conversation_id, khach_ten, khach_sdt, "
            "khach_dia_chi, tong_tien, trang_thai) "
            "VALUES ($1, $2, 'Chị Hoa', $3, '12 Lý Thường Kiệt', 350000, 'cho_duyet')",
            ma_, cv["id"], SDT)
    _sql(app, tao, tk, ma_don)


def test_don_hang_kenh_khac_khong_lo_sdt_dia_chi(app_that):
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    _khach_co_pii(app_that, qt, tk)
    _don_cua_kenh(app_that, tk)
    _, ngoai = _nhan_vien_moi(qt, "ngoai")                 # có don.doc, không vào kênh
    uid, trong = _nhan_vien_moi(qt, "trong")
    _them_thanh_vien(app_that, tk, uid)

    r = ngoai.get("/api/orders")
    assert r.status_code == 200
    assert not any(o["ma_don"] == "DH-KENH-1" for o in r.json()), "lộ đơn kênh khác"
    assert any(o["ma_don"] == "DH-KENH-1" for o in trong.get("/api/orders").json())
    # Quản trị (xem mọi kênh) vẫn thấy — siết mà khoá luôn người phải thấy là hỏng kiểu khác.
    assert any(o["ma_don"] == "DH-KENH-1" for o in qt.get("/api/orders").json())


def test_pdpd_tra_cuu_chi_trong_kenh_nhung_noi_ra_con_du_lieu_ngoai(app_that):
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    _khach_co_pii(app_that, qt, tk)
    _don_cua_kenh(app_that, tk)
    _, ngoai = _nhan_vien_moi(qt, "ngoai")                 # Nhân viên CÓ khach.pii
    uid, trong = _nhan_vien_moi(qt, "trong")
    _them_thanh_vien(app_that, tk, uid)

    d = ngoai.get(f"/api/pdpd/{SDT}").json()
    assert d["don_hang"] == [] and d["ho_so_khach"] == [] and d["co_du_lieu"] is False
    assert "12 Lý Thường Kiệt" not in str(d)
    # Không im lặng: "không giữ gì" trong khi kênh khác có là xanh giả.
    assert d["con_ngoai_pham_vi"] is True and d["loc_theo_kenh"] is True

    d = trong.get(f"/api/pdpd/{SDT}").json()
    assert [o["ma_don"] for o in d["don_hang"]] == ["DH-KENH-1"]
    assert d["con_ngoai_pham_vi"] is False

    d = qt.get(f"/api/pdpd/{SDT}").json()
    assert d["loc_theo_kenh"] is False and d["so_don_hang"] == 1


def test_sua_truong_khach_ngoai_kenh_bi_404(app_that):
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    cid = _khach_co_pii(app_that, qt, tk)
    _, ngoai = _nhan_vien_moi(qt, "ngoai")                 # có khach.sua, không vào kênh
    uid, trong = _nhan_vien_moi(qt, "trong")
    _them_thanh_vien(app_that, tk, uid)

    assert ngoai.put(f"/api/contacts/{cid}/truong", json={"gia_tri": {}}).status_code == 404
    assert trong.put(f"/api/contacts/{cid}/truong", json={"gia_tri": {}}).status_code == 200


def test_lich_su_chu_so_huu_ngoai_kenh_bi_404(app_that):
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    cid = _khach_co_pii(app_that, qt, tk)
    _, ngoai = _nhan_vien_moi(qt, "ngoai")
    uid, trong = _nhan_vien_moi(qt, "trong")
    _them_thanh_vien(app_that, tk, uid)
    qt.put(f"/api/contacts/{cid}/chu-so-huu", json={"owner_user_id": uid, "ly_do": "Phân công"})

    assert ngoai.get(f"/api/contacts/{cid}/chu-so-huu/lich-su").status_code == 404
    r = trong.get(f"/api/contacts/{cid}/chu-so-huu/lich-su")
    assert r.status_code == 200 and r.json()["lich_su"]


def test_c360_chi_tiet_5_tab_don_hang_ai_memory_lich_su_va_rbac(app_that):
    """
    BA-KH-01: xác minh trên Postgres thật:
      1. Tìm kiếm theo tên, SĐT, email (chặn tìm theo SĐT/email nếu bị che PII).
      2. Lọc nhiều nhãn khách (`nhan_ids`) kết hợp tìm kiếm và trả danh sách `channels`.
      3. Chi tiết trả `platform_name`, `conversations` có trạng thái, `ai_memory` từ `ho_so_khach`,
         `orders` chỉ liên kết qua `orders.conversation_id` (KHÔNG đoán theo tên/SĐT), và `retention_jobs`.
      4. RBAC: thiếu `don.doc` -> `can_view_orders=False, orders=[]`; ngoài kênh -> 404 cả detail & `/lich-su`;
         mức `an_noi_dung` ẩn `ai_memory`, `orders`, `notes` và che PII.
      5. `/api/contacts/{id}/lich-su` gom đủ phân công, hợp nhất và sự kiện cập nhật hồ sơ.
    """
    from agent import db

    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    cid = _khach_co_pii(app_that, qt, tk, ten="Chị Lan C360")
    _don_cua_kenh(app_that, tk, ma_don="DH-C360-LINKED")

    # Tạo 1 đơn hàng KHÔNG gắn conversation_id nhưng trùng tên & SĐT -> tuyệt đối không được ghép!
    # Đồng thời ghi 1 mẩu trí nhớ AI trong `ho_so_khach` đúng cặp (external_user_id, channel).
    async def _seed_phu(cid_: str):
        pt = await db.fetchrow(
            "SELECT pt.external_user_id, acc.channel FROM contact_points pt "
            "JOIN channel_accounts acc ON acc.id = pt.channel_account_id "
            "WHERE pt.contact_id = $1::uuid LIMIT 1",
            cid_,
        )
        await db.execute(
            "INSERT INTO ho_so_khach (customer_ref, channel, ten, ghi_nho) "
            "VALUES ($1, $2, 'Chị Lan C360', $3)",
            pt["external_user_id"],
            pt["channel"],
            [{"noi_dung": "Loại da: da dầu", "nguon": "khach_noi", "luc": "2026-12-01T10:00:00+00:00", "so_lan": 1}],
        )
        await db.execute(
            "INSERT INTO orders (ma_don, conversation_id, khach_ten, khach_sdt, "
            "khach_dia_chi, tong_tien, trang_thai) "
            "VALUES ('DH-C360-ORPHAN', NULL, 'Chị Lan C360', $1, 'Địa chỉ lạ', 990000, 'cho_duyet')",
            SDT,
        )

    _sql(app_that, _seed_phu, cid)

    # Tạo 2 nhãn khách và gắn nhãn 1 cho khách
    n1 = qt.post("/api/nhan", json={"loai": "khach", "ten": "Khách thân thiết C360", "mau": "#15803d"}).json()["id"]
    n2 = qt.post("/api/nhan", json={"loai": "khach", "ten": "Nhãn khác C360", "mau": "#1d4ed8"}).json()["id"]
    assert qt.post(f"/api/contacts/{cid}/nhan", json={"nhan_id": n1}).status_code == 201

    # Ghi chú, consent và phân công để tạo dữ liệu thật cho Tab Lịch sử
    assert qt.post(f"/api/contacts/{cid}/notes", json={"body": "Bàn giao da dầu", "visibility": "team"}).status_code == 201
    assert qt.put(
        f"/api/contacts/{cid}/consents/cham_soc",
        json={"status": "granted", "source": "chat"},
    ).status_code == 200

    # Tạo 3 nhân viên: agent trong kênh (không xem PII), manager trong kênh (xem PII),
    # và chỉ xem khách không có `don.doc`, và người ngoài kênh.
    ag_id, ag = _nhan_vien_moi(qt, "c360_ag")
    mgr_id, mgr = _nhan_vien_moi(qt, "c360_mgr")
    _, ngoai = _nhan_vien_moi(qt, "c360_out")
    vt_no_don = qt.post("/api/vai-tro", json={"ten": "C360 Khong Don", "mo_ta": "", "quyen": ["khach.doc"]}).json()
    nodon_id, nodon = _nhan_vien_moi(qt, "c360_nodon", vai_tro=None)
    qt.put(f"/api/nguoi-dung/{nodon_id}/vai-tro", json={"vai_tro": [vt_no_don["id"]]})
    _them_thanh_vien(app_that, tk, ag_id, role="agent")
    _them_thanh_vien(app_that, tk, mgr_id, role="manager")
    _them_thanh_vien(app_that, tk, nodon_id, role="agent")

    assert qt.put(f"/api/contacts/{cid}/chu-so-huu", json={"owner_user_id": ag_id, "ly_do": "Phân công ca sáng"}).status_code == 200

    # 1. Tìm kiếm theo SĐT / email: quản trị & manager tìm ra; agent bị che PII không tìm ra bằng SĐT/email
    assert any(c["id"] == cid for c in qt.get(f"/api/contacts?q={SDT}").json())
    assert any(c["id"] == cid for c in mgr.get(f"/api/contacts?q={EMAIL}").json())
    assert not any(c["id"] == cid for c in ag.get(f"/api/contacts?q={SDT}").json())
    assert not any(c["id"] == cid for c in ag.get(f"/api/contacts?q={EMAIL}").json())

    # 2. Lọc theo nhãn khách (`nhan_ids`) và kiểm tra `channels`
    ds_loc = qt.get("/api/contacts", params=[("nhan_ids", n1), ("q", "Lan")]).json()
    assert len(ds_loc) == 1 and ds_loc[0]["id"] == cid
    assert "webchat" in ds_loc[0]["channels"]
    assert qt.get("/api/contacts", params=[("nhan_ids", n2)]).json() == []

    # 3. Chi tiết khách cho quản trị: đủ 5 tab dữ liệu thật, không ghép đơn mồ côi
    ct = qt.get(f"/api/contacts/{cid}").json()
    assert ct["contact_points"] and ct["contact_points"][0]["platform_name"]
    assert ct["conversations"] and "mode" in ct["conversations"][0] and "state" in ct["conversations"][0]
    assert any(m["noi_dung"] == "Loại da: da dầu" for m in ct["ai_memory"])
    assert ct["can_view_orders"] is True
    assert [o["ma_don"] for o in ct["orders"]] == ["DH-C360-LINKED"]
    assert all(o["ma_don"] != "DH-C360-ORPHAN" for o in ct["orders"])

    # 4. RBAC chi tiết: thiếu `don.doc` -> không trả đơn; ngoài kênh -> 404
    ct_nodon = nodon.get(f"/api/contacts/{cid}").json()
    assert ct_nodon["can_view_orders"] is False and ct_nodon["orders"] == []
    assert ngoai.get(f"/api/contacts/{cid}").status_code == 404
    assert ngoai.get(f"/api/contacts/{cid}/lich-su").status_code == 404

    # Mức tầm nhìn `an_noi_dung`: manager không phải chủ bị ẩn AI memory, đơn hàng, ghi chú và PII
    assert qt.put("/api/tam-nhin-khach", json={"muc": "an_noi_dung"}).status_code == 200
    ct_an = mgr.get(f"/api/contacts/{cid}").json()
    assert ct_an["an_noi_dung"] is True and ct_an["pii_masked"] is True
    assert ct_an["ai_memory"] == [] and ct_an["orders"] == [] and ct_an["notes"] == []

    # 5. Lịch sử tổng hợp gồm phân công + sự kiện cập nhật hồ sơ (ghi chú, consent, gắn nhãn)
    ls = qt.get(f"/api/contacts/{cid}/lich-su").json()["su_kien"]
    loai_co = {x["loai"] for x in ls}
    assert {"phan_cong", "cap_nhat"} <= loai_co
    assert any("Phân công ca sáng" in x["mo_ta"] for x in ls)
    assert any("Khách thân thiết C360" in x["mo_ta"] for x in ls)
