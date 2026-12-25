"""
Kiểm thử bộ kiểm "sẵn sàng chạy thật". Không gọi API, không cần CSDL.

Một bộ kiểm báo XANH sai còn nguy hiểm hơn không có bộ kiểm: người ta bật
hệ thống lên cho khách thật vì tin vào dấu xanh đó.

Chuyện ấy đã suýt xảy ra ngay trong lần chạy đầu tiên của chính script này:
nó báo "đủ — không cổng nào mở ra LAN" trong khi Docker đang tắt. Không có
gì để nối thì tất nhiên không nối được. Dấu xanh vì lý do đó khiến người ta
bật dịch vụ lên rồi tưởng đã kiểm rồi.
"""
from __future__ import annotations

import asyncio
import base64
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from scripts.maintenance import san_sang as ss  # noqa: E402


# =====================================================================
#  Không bao giờ báo xanh vì "không kiểm được"
# =====================================================================

def test_dich_vu_tat_thi_khong_ket_luan_an_toan(monkeypatch):
    """Lỗi thật của lần chạy đầu tiên."""
    monkeypatch.setattr(ss, "_dang_chay", lambda _: False)
    m = ss.kiem_cong()
    assert m["muc"] != ss.DU
    assert "chưa kiểm được" in m["ghi"]


def test_dich_vu_chay_va_dong_kin_thi_moi_la_du(monkeypatch):
    monkeypatch.setattr(ss, "_dang_chay", lambda _: True)
    monkeypatch.setattr(ss, "_cong_mo_ra_ngoai", lambda _: False)
    assert ss.kiem_cong()["muc"] == ss.DU


def test_cong_mo_ra_lan_thi_canh_bao(monkeypatch):
    monkeypatch.setattr(ss, "_dang_chay", lambda _: True)
    monkeypatch.setattr(ss, "_cong_mo_ra_ngoai", lambda c: c == 3210)
    m = ss.kiem_cong()
    assert m["muc"] == ss.CANH_BAO
    assert "Zalo sidecar" in m["ghi"]


# =====================================================================
#  Không bao giờ in ra giá trị bí mật
# =====================================================================

def test_chi_in_ten_khoa_khong_in_gia_tri(monkeypatch, tmp_path):
    """
    Bộ kiểm bí mật mà in luôn bí mật ra màn hình thì nó chính là đường rò —
    và người ta hay dán nguyên output ấy vào chat để hỏi.
    """
    env = tmp_path / ".env"
    env.write_text("WEBHOOK_SECRET=changeme-bi-mat-that\n", encoding="utf-8")
    monkeypatch.setattr(ss, "ROOT", tmp_path)
    m = ss.kiem_bi_mat()
    assert m["muc"] == ss.CHAN
    assert "WEBHOOK_SECRET" in m["ghi"]
    assert "changeme-bi-mat-that" not in m["ghi"], "ĐANG IN RA BÍ MẬT"


def test_bi_mat_that_thi_qua(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text("WEBHOOK_SECRET=k3nD8sPqW2vXbY7mZ4tR\n", encoding="utf-8")
    monkeypatch.setattr(ss, "ROOT", tmp_path)
    assert ss.kiem_bi_mat()["muc"] == ss.DU


def test_bo_qua_dong_chu_thich(monkeypatch, tmp_path):
    """Chú thích trong .env.example giải thích các giá trị mặc định, nên
    chính nó chứa đúng những chữ đang bị cấm."""
    env = tmp_path / ".env"
    env.write_text("# đổi changeme thành giá trị thật\nA=gia-tri-that-roi\n",
                   encoding="utf-8")
    monkeypatch.setattr(ss, "ROOT", tmp_path)
    assert ss.kiem_bi_mat()["muc"] == ss.DU


# =====================================================================
#  Dữ liệu hư cấu là việc CHẶN, không phải cảnh báo
# =====================================================================

def test_thuong_hieu_hu_cau_thi_chan(monkeypatch, tmp_path):
    """
    Bán hàng bằng ảnh và danh mục không phải của mình là quảng cáo sai sự
    thật — không phải "chưa lý tưởng".
    """
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "catalog.json").write_text(
        '{"thuong_hieu": "Aurora Skin", "san_pham": []}', encoding="utf-8")
    monkeypatch.setattr(ss, "ROOT", tmp_path)
    m = ss.kiem_du_lieu_that()
    assert m["muc"] == ss.CHAN
    assert "thương hiệu mẫu cũ" in m["ghi"]


def test_chua_co_danh_muc_that_cung_chan(monkeypatch, tmp_path):
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(ss, "ROOT", tmp_path)
    assert ss.kiem_du_lieu_that()["muc"] == ss.CHAN


def test_du_lieu_mau_MANG_TEN_THAT_van_bi_chan(monkeypatch, tmp_path):
    """
    Ca này canh đúng cái bẫy vừa suýt sập.

    Bản đầu của phép kiểm dò chuỗi "aurora". Nó đúng đúng một lần — với
    đúng bộ dữ liệu mẫu ban đầu. Người tập dùng hệ thống rất hay dựng dữ
    liệu mẫu MANG TÊN THƯƠNG HIỆU THẬT của mình, và lúc đó phép kiểm báo
    XANH cho một danh mục vẫn hoàn toàn bịa: giá bịa, tồn kho bịa, số công
    bố bịa — nhưng `san_sang` nói "đã sẵn sàng chạy với khách thật".

    Xanh giả nguy hiểm hơn đỏ giả: đỏ giả thì người ta đi kiểm, xanh giả
    thì không ai kiểm.
    """
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "catalog.json").write_text(
        '{"thuong_hieu": "Blanica", "du_lieu_mau": true, "san_pham": []}',
        encoding="utf-8")
    (tmp_path / "data" / "knowledge").mkdir()
    (tmp_path / "data" / "knowledge" / "x.md").write_text("x", encoding="utf-8")
    monkeypatch.setattr(ss, "ROOT", tmp_path)
    m = ss.kiem_du_lieu_that()
    assert m["muc"] == ss.CHAN, "tên thật + dữ liệu bịa mà báo xanh"
    assert "MẪU" in m["ghi"]


def test_go_co_du_lieu_mau_thi_qua(monkeypatch, tmp_path):
    """Vế còn lại: gỡ cờ rồi mà vẫn chặn thì không ai chạy thật được."""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "catalog.json").write_text(
        '{"thuong_hieu": "Blanica", "san_pham": []}', encoding="utf-8")
    (tmp_path / "data" / "knowledge").mkdir()
    (tmp_path / "data" / "knowledge" / "x.md").write_text("x", encoding="utf-8")
    monkeypatch.setattr(ss, "ROOT", tmp_path)
    assert ss.kiem_du_lieu_that()["muc"] == ss.DU


def test_danh_muc_mau_di_theo_repo_luon_mang_co():
    """
    `data/catalog.example.json` là thứ mã tự dùng khi chưa có danh mục
    thật. Thiếu cờ ở đó thì mọi bản clone sạch đều báo xanh sai.
    """
    import json
    from pathlib import Path
    goc = Path(__file__).resolve().parents[3]
    d = json.loads((goc / "data" / "catalog.example.json").read_text(encoding="utf-8"))
    assert d.get("du_lieu_mau") is True, "danh mục mẫu thiếu cờ du_lieu_mau"


# =====================================================================
#  Ba mức, không phải hai
# =====================================================================

def test_du_ba_muc():
    """
    Gộp "chưa lý tưởng" chung với "nguy hiểm" thì danh sách đỏ rực và
    người ta bỏ qua cả hai.
    """
    assert len({ss.CHAN, ss.CANH_BAO, ss.DU}) == 3


def test_bao_dong_trong_thi_canh_bao(monkeypatch):
    monkeypatch.setattr(ss.settings, "canh_gac_webhook", "")
    m = ss.kiem_bao_dong()
    assert m["muc"] == ss.CANH_BAO
    assert "KHÔNG ai nhận được tin" in m["ghi"]


def test_co_credential_ma_thieu_master_key_thi_chan(monkeypatch):
    """Ciphertext không có key giải mã là mất quyền vận hành mọi account."""
    from agent import db

    async def init_db():
        return None

    async def fetch(sql, *args):
        return [{"key_version": 1}]

    monkeypatch.setattr(db, "init_db", init_db)
    monkeypatch.setattr(db, "fetch", fetch)
    monkeypatch.setattr(ss.settings, "credential_master_keys", "")
    monkeypatch.setattr(ss.settings, "credential_active_key_version", 1)

    result = asyncio.run(ss.kiem_kho_bi_mat_tai_khoan())

    assert result["muc"] == ss.CHAN
    assert "key version" in result["ghi"]
    assert "ciphertext" not in result["ghi"]


def test_master_key_du_phien_ban_thi_vault_san_sang(monkeypatch):
    from agent import db

    async def init_db():
        return None

    async def fetch(sql, *args):
        return [{"key_version": 1}]

    key = base64.b64encode(bytes.fromhex("01" * 32)).decode()
    monkeypatch.setattr(db, "init_db", init_db)
    monkeypatch.setattr(db, "fetch", fetch)
    monkeypatch.setattr(ss.settings, "credential_master_keys", f"1:{key}")
    monkeypatch.setattr(ss.settings, "credential_active_key_version", 1)

    result = asyncio.run(ss.kiem_kho_bi_mat_tai_khoan())

    assert result["muc"] == ss.DU
    assert key not in result["ghi"]


def test_outbox_co_queue_ma_worker_khong_heartbeat_thi_chan(monkeypatch):
    from agent import db

    async def init_db():
        return None

    async def fetchrow(sql, *args):
        return {"pending": 4, "dead": 0, "last_seen_at": None}

    monkeypatch.setattr(db, "init_db", init_db)
    monkeypatch.setattr(db, "fetchrow", fetchrow)

    result = asyncio.run(ss.kiem_outbox())

    assert result["muc"] == ss.CHAN
    assert "4" in result["ghi"]
    assert "heartbeat" in result["ghi"]


def test_outbox_worker_song_va_queue_khong_tac_thi_du(monkeypatch):
    from datetime import datetime, timezone
    from agent import db

    async def init_db():
        return None

    async def fetchrow(sql, *args):
        return {
            "pending": 0,
            "dead": 0,
            "last_seen_at": datetime.now(timezone.utc),
        }

    monkeypatch.setattr(db, "init_db", init_db)
    monkeypatch.setattr(db, "fetchrow", fetchrow)

    assert asyncio.run(ss.kiem_outbox())["muc"] == ss.DU


# =====================================================================
#  Kho tri thức: đếm tệp là chưa đủ, phải xem nó nói về thương hiệu nào
# =====================================================================
#
# Bản trước chỉ kiểm `data/knowledge/` có tệp `.md` hay không, nên nó báo
# XANH cho một kho toàn tài liệu của thương hiệu MẪU.
#
# Đo được thật: sau khi nạp danh mục BLANICA, 12/19 tài liệu vẫn nói về
# Aurora — kèm con số cụ thể như "miễn phí vận chuyển từ 500.000đ". Agent
# trích dẫn nguyên văn, KÈM TÊN TÀI LIỆU, và nói đó là chính sách của cửa
# hàng. Không gì nổ: tài liệu có thật, trích dẫn đúng, chỉ là của một cửa
# hàng không tồn tại.
#
# Xanh giả ngay trong phép kiểm gác cửa đi vào chạy thật.


def _dung_du_lieu(tmp_path, monkeypatch, thuong_hieu: str, tai_lieu: dict):
    import json as _json

    monkeypatch.setattr(ss, "ROOT", tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "catalog.json").write_text(
        _json.dumps({"thuong_hieu": thuong_hieu, "san_pham": []}),
        encoding="utf-8",
    )
    kho = tmp_path / "data" / "knowledge"
    kho.mkdir()
    for ten, noi_dung in tai_lieu.items():
        (kho / ten).write_text(noi_dung, encoding="utf-8")


def test_tai_lieu_con_ten_thuong_hieu_mau_thi_CHAN(tmp_path, monkeypatch):
    _dung_du_lieu(tmp_path, monkeypatch, "BLANICA", {
        "chinh-sach.md": "Miễn phí vận chuyển đơn từ 500.000đ — Aurora Skin.",
        "that.md": "Tài liệu thật của BLANICA.",
    })

    m = ss.kiem_du_lieu_that()

    assert m["muc"] == ss.CHAN
    assert "1/2" in m["ghi"]
    assert "chinh-sach.md" in m["ghi"]


def test_goi_y_sua_phai_noi_ve_TRI_THUC_khong_phai_anh(tmp_path, monkeypatch):
    """
    Bản trước luôn in câu về ẢNH, kể cả khi thứ thiếu là tài liệu. Người
    đọc đi sửa ảnh trong khi lỗi nằm ở chỗ khác — một lời khuyên sai chỗ
    tệ hơn không có lời khuyên nào.
    """
    _dung_du_lieu(tmp_path, monkeypatch, "BLANICA",
                  {"x.md": "Aurora Skin xin chào."})

    m = ss.kiem_du_lieu_that()

    assert "sinh_kho_tri_thuc" in m["sua"]
    assert "quảng cáo sai sự thật" not in m["sua"]


def test_tai_lieu_da_doi_het_thi_QUA(tmp_path, monkeypatch):
    _dung_du_lieu(tmp_path, monkeypatch, "BLANICA", {
        "a.md": "Chính sách đổi trả của BLANICA.",
        "b.md": "Hướng dẫn dùng sản phẩm BLANICA.",
    })

    assert ss.kiem_du_lieu_that()["muc"] == ss.DU


def test_khong_bat_khi_chinh_thuong_hieu_la_aurora(tmp_path, monkeypatch):
    """
    Cửa hàng tên thật là Aurora thì tài liệu nhắc Aurora là ĐÚNG. Bắt ở đây
    là đỏ giả vĩnh viễn không sửa được — và người ta sẽ gỡ phép kiểm.
    """
    _dung_du_lieu(tmp_path, monkeypatch, "Aurora Skin",
                  {"a.md": "Chính sách của Aurora Skin."})

    m = ss.kiem_du_lieu_that()

    assert "tri thức" not in m["ghi"]


# =====================================================================
#  Bí mật sidecar Zalo (từ test_san_sang_bi_mat_sidecar.py)
# =====================================================================

from scripts.maintenance import san_sang  # noqa: E402


def test_sai_chu_ky_thi_CHAN_va_bao_khoi_dong_lai_sidecar():
    kq = san_sang.doc_tham_do_sidecar("Chữ ký sidecar không hợp lệ", True)
    assert kq["muc"] == san_sang.CHAN
    assert "chay_sidecar_zalo" in kq["sua"]
    # Đây là bệnh mà nút Quét QR từng chẩn sai; bản kiểm phải nói ngược lại.
    assert "ĐANG CHẠY" in kq["ghi"]


def test_khong_phan_hoi_ma_co_tai_khoan_thi_CANH_BAO():
    kq = san_sang.doc_tham_do_sidecar("ConnectError: sidecar không phản hồi", True)
    assert kq["muc"] == san_sang.CANH_BAO
    assert "chay_sidecar_zalo" in kq["sua"]


def test_khong_phan_hoi_ma_khong_co_tai_khoan_thi_DU():
    """Máy chưa nối Zalo cá nhân không được bị bắt bật một sidecar vô dụng."""
    kq = san_sang.doc_tham_do_sidecar("ConnectError: sidecar không phản hồi", False)
    assert kq["muc"] == san_sang.DU


def test_tra_loi_duoc_thi_DU():
    assert san_sang.doc_tham_do_sidecar(None, True)["muc"] == san_sang.DU


def test_phep_kiem_bi_mat_sidecar_nam_trong_bang_tong():
    """Viết hàm mà quên đưa vào `chay()` thì bảng readiness vẫn xanh giả."""
    nguon = (ROOT / 'scripts/maintenance/san_sang.py').read_text(encoding="utf-8")
    than_chay = nguon.split("async def chay()", 1)[1]
    assert "kiem_bi_mat_sidecar()" in than_chay


# =====================================================================
#  URL callback công khai (từ test_san_sang_callback.py)
# =====================================================================


URL = "https://vi-du.trycloudflare.com/webhook"


def test_chua_co_https_thi_CANH_BAO():
    """Chạy nội bộ không tunnel là mặc định xuất xưởng hợp lệ, không phải lỗi."""
    kq = san_sang.doc_callback_cong_khai("http://host.docker.internal:8000/webhook", None, None, False)
    assert kq["muc"] == san_sang.CANH_BAO


def test_goi_khong_toi_thi_CHAN():
    """Tunnel chết = Zalo OA và Facebook mất chiều nhận. Đó là mất tin thật."""
    kq = san_sang.doc_callback_cong_khai(URL, None, "ConnectError", False)
    assert kq["muc"] == san_sang.CHAN
    # Lời sửa phải nói ra bước hay bị quên nhất, không chỉ "bật tunnel lên".
    assert "DÁN LẠI" in kq["sua"]


def test_toi_duoc_nhung_khong_phai_app_nay_thi_CANH_BAO():
    """Tên miền cũ có thể đã được cấp cho tunnel của người khác."""
    kq = san_sang.doc_callback_cong_khai(URL, 404, None, False)
    assert kq["muc"] == san_sang.CANH_BAO
    assert "404" in kq["ghi"]


def test_toi_dung_app_thi_DU():
    """
    Tên miền CỐ ĐỊNH, gọi tới được, trả đúng app này -> đủ.

    Dùng tên miền riêng chứ không `trycloudflare`: một tunnel TẠM đang sống
    vẫn là tunnel sẽ chết ở lần chạy lại tiếp theo, nên nó có nhánh cảnh báo
    riêng (xem tests/unit/platform/test_tunnel_co_dinh.py). Ca này đo nhánh "tới đúng app",
    nên đầu vào không được lẫn với ca kia.
    """
    co_dinh = "https://api.tenmien.vn/webhook"
    assert san_sang.doc_callback_cong_khai(co_dinh, 200, None, True)["muc"] == san_sang.DU


def test_phep_kiem_callback_nam_trong_bang_tong():
    """Viết hàm mà quên đưa vào `chay()` thì bảng readiness vẫn xanh giả."""
    nguon = (ROOT / 'scripts/maintenance/san_sang.py').read_text(encoding="utf-8")
    than_chay = nguon.split("async def chay()", 1)[1]
    assert "await kiem_callback_cong_khai()" in than_chay


def test_van_con_goi_mang_that():
    """
    Canh chính chỗ đã hỏng một lần.

    Bốn phép kiểm trên chỉ lái hàm phán quyết thuần — chúng vẫn xanh nguyên
    nếu ai đó bỏ phần gọi mạng và quay về so chuỗi, vì lúc ấy không nhánh
    nào trong số đó được gọi tới nữa. Phép kiểm này canh việc hàm thật sự
    ra ngoài hỏi.
    """
    nguon = (ROOT / 'scripts/maintenance/san_sang.py').read_text(encoding="utf-8")
    than = nguon.split("async def kiem_callback_cong_khai()", 1)[1].split("\nasync def ", 1)[0]
    assert "httpx" in than, "phép kiểm không còn gọi mạng — đã quay về so chuỗi"
    assert "/healthz" in than, "không còn xác minh URL trỏ về đúng ứng dụng này"


# =====================================================================
#  Khóa API provider hiện hành (từ test_san_sang_khoa_api.py)
# =====================================================================



def test_provider_can_khoa_ma_khong_co_thi_CHAN():
    kq = san_sang.doc_khoa_api("gemini_api", "trong", False, 0)
    assert kq["muc"] == san_sang.CHAN and "Cấu hình AI Agent" in kq["sua"]


def test_co_khoa_tu_csdl_thi_DU_va_noi_nguon():
    kq = san_sang.doc_khoa_api("anthropic", "csdl", True, 0)
    assert kq["muc"] == san_sang.DU and "dashboard" in kq["ghi"]


def test_vertex_khong_can_khoa():
    assert san_sang.doc_khoa_api("gemini", "trong", False, 0)["muc"] == san_sang.DU


def test_giai_ma_hong_thi_CHAN():
    kq = san_sang.doc_khoa_api("gemini_api", "csdl", True, 2)
    assert kq["muc"] == san_sang.CHAN and "khoá chủ" in kq["sua"]


def test_nam_trong_bang_tong():
    nguon = (ROOT / 'scripts/maintenance/san_sang.py').read_text(encoding="utf-8")
    assert "kiem_khoa_api()" in nguon.split("async def chay()", 1)[1]


# ---------------------------------------------------------------
#  Embedding: kho nạp bằng model A mà hỏi bằng model B
# ---------------------------------------------------------------

def test_embedding_khop_thi_DU():
    from agent.tri_thuc import rag

    kq = san_sang.doc_embedding(rag.EMBED_MODEL_API, rag.EMBED_MODEL_API)
    assert kq["muc"] == san_sang.DU


def test_embedding_lech_thi_CANH_BAO_va_goi_ten_ca_hai_model():
    from agent.tri_thuc import rag

    kq = san_sang.doc_embedding(rag.EMBED_MODEL, rag.EMBED_MODEL_API)
    assert kq["muc"] == san_sang.CANH_BAO
    assert rag.EMBED_MODEL in kq["ghi"] and rag.EMBED_MODEL_API in kq["ghi"]
    assert "Nạp lại kho tri thức" in kq["sua"]


def test_chua_ghi_nhan_lan_nap_nao_ma_doi_provider_thi_CANH_BAO():
    """
    Bookkeeping mới có gần đây: kho nạp trước đó không để lại dòng nào, và
    mọi kho như vậy dùng model mặc định. Vắng dòng KHÔNG phải là an toàn.
    """
    from agent.tri_thuc import rag

    kq = san_sang.doc_embedding(None, rag.EMBED_MODEL_API)
    assert kq["muc"] == san_sang.CANH_BAO
    assert rag.EMBED_MODEL in kq["ghi"] and rag.EMBED_MODEL_API in kq["ghi"]
    assert "Nạp lại kho tri thức" in kq["sua"]


def test_chua_ghi_nhan_lan_nap_nao_va_van_model_mac_dinh_thi_DU():
    from agent.tri_thuc import rag

    assert san_sang.doc_embedding(None, rag.EMBED_MODEL)["muc"] == san_sang.DU


def test_embedding_nam_trong_bang_tong():
    nguon = (ROOT / 'scripts/maintenance/san_sang.py').read_text(encoding="utf-8")
    assert "kiem_embedding()" in nguon.split("async def chay()", 1)[1]


# =====================================================================
#  Người canh bên ngoài (từ test_san_sang_nguoi_canh.py)
# =====================================================================



def test_chua_tung_chay_thi_CANH_BAO_va_chi_cach_dang_ky():
    kq = san_sang.doc_nguoi_canh(None)
    assert kq["muc"] == san_sang.CANH_BAO
    assert "canh_gac_ngoai" in kq["sua"]


def test_qua_15_phut_thi_CANH_BAO():
    kq = san_sang.doc_nguoi_canh(47.0)
    assert kq["muc"] == san_sang.CANH_BAO
    assert "47 phút" in kq["ghi"]


def test_vua_chay_thi_DU():
    assert san_sang.doc_nguoi_canh(3.0)["muc"] == san_sang.DU


def test_doc_tu_file_trang_thai_that(monkeypatch, tmp_path):
    """Đọc mtime của đúng file người canh ghi — không phải file nào khác."""
    monkeypatch.setattr(san_sang, "ROOT", tmp_path)
    assert san_sang.kiem_nguoi_canh()["muc"] == san_sang.CANH_BAO
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / ".canh_gac_ngoai").write_text('{"trang_thai": "tot"}', encoding="utf-8")
    assert san_sang.kiem_nguoi_canh()["muc"] == san_sang.DU


def test_phep_kiem_nguoi_canh_nam_trong_bang_tong():
    """Viết hàm mà quên đưa vào `chay()` thì bảng readiness vẫn xanh giả."""
    nguon = (ROOT / 'scripts/maintenance/san_sang.py').read_text(encoding="utf-8")
    assert "kiem_nguoi_canh()" in nguon.split("async def chay()", 1)[1]


def test_bat_nguoi_canh_ghi_nhat_ky_va_khong_co_dau():
    """
    Task Scheduler nuốt stdout: không ghi ra file thì "đêm qua người canh có
    dựng lại app không" là câu không ai trả lời được. Và file .bat có dấu
    tiếng Việt là Windows đọc sai lệnh mà vẫn báo thành công.
    """
    tho = (ROOT / "scripts" / "canh_gac_ngoai.bat").read_bytes()
    tho.decode("ascii")                       # ném UnicodeDecodeError nếu có dấu
    van_ban = tho.decode("ascii")
    assert "canh_gac_ngoai.log" in van_ban and "2>&1" in van_ban
    assert "%DATE% %TIME%" in van_ban         # mỗi lần chạy một mốc giờ
    assert "canh_gac_ngoai.log.1" in van_ban  # có xoay, không phình vô hạn


# =====================================================================
#  Container silo VPS (từ test_san_sang_silo.py)
# =====================================================================

import json
from datetime import datetime, timedelta, timezone




def _luc(gio_truoc: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=gio_truoc)).isoformat()


def test_co_silo_chi_bat_khi_dat_ro(monkeypatch):
    monkeypatch.delenv("CSKH_SILO", raising=False)
    assert not ss.trong_silo()
    monkeypatch.setenv("CSKH_SILO", "1")
    assert ss.trong_silo()


def test_mau_env_cua_hang_bat_co_silo():
    mau = (ROOT / "trien_khai" / "mau" / "env.cua_hang").read_text(encoding="utf-8")
    assert "\nCSKH_SILO=1\n" in mau


def test_silo_bi_mat_doc_bien_moi_truong(monkeypatch, tmp_path):
    monkeypatch.setattr(ss, "ROOT", tmp_path)            # không có tệp .env
    monkeypatch.setenv("CSKH_SILO", "1")
    monkeypatch.setenv("WEBHOOK_SECRET", "k3nD8sPqW2vXbY7mZ4tR")
    assert ss.kiem_bi_mat()["muc"] == ss.DU
    monkeypatch.setenv("WEBHOOK_SECRET", "changeme-bi-mat-that")
    m = ss.kiem_bi_mat()
    assert m["muc"] == ss.CHAN and "changeme" not in m["ghi"]


def test_ngoai_silo_thieu_env_van_chan(monkeypatch, tmp_path):
    monkeypatch.setattr(ss, "ROOT", tmp_path)
    monkeypatch.delenv("CSKH_SILO", raising=False)
    assert ss.kiem_bi_mat()["muc"] == ss.CHAN


def test_sao_luu_silo_ba_muc():
    assert ss.doc_sao_luu_silo(None, None)["muc"] == ss.CHAN
    assert ss.doc_sao_luu_silo({"luc": _luc(50)}, None)["muc"] == ss.CANH_BAO
    m = ss.doc_sao_luu_silo({"luc": _luc(3)}, None)
    assert m["muc"] == ss.CANH_BAO and "CHƯA TỪNG thử phục hồi" in m["ghi"]
    assert ss.doc_sao_luu_silo({"luc": _luc(3)}, {"luc": _luc(24 * 40)})["muc"] == ss.CANH_BAO
    m = ss.doc_sao_luu_silo({"luc": _luc(3)}, {"luc": _luc(48), "so_bang": 61})
    assert m["muc"] == ss.DU and "61 bảng" in m["ghi"]


def test_sao_luu_silo_doc_dau_moc_trong_volume(monkeypatch, tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / ".sao_luu_ngoai").write_text(json.dumps({"luc": _luc(2)}), encoding="utf-8")
    monkeypatch.setattr(ss, "ROOT", tmp_path)
    monkeypatch.setenv("CSKH_SILO", "1")
    assert "CHƯA TỪNG" in ss.kiem_sao_luu()["ghi"]
    (tmp_path / "data" / ".sao_luu_ngoai").write_text("không phải json", encoding="utf-8")
    assert ss.kiem_sao_luu()["muc"] == ss.CHAN, "dấu mốc hỏng không được thành xanh"


def test_erp_khong_tra_loi_la_chan():
    assert ss.doc_erp_song("tep", None)["muc"] == ss.DU
    assert ss.doc_erp_song("erpnext", None)["muc"] == ss.DU
    m = ss.doc_erp_song("erpnext", "ConnectError")
    assert m["muc"] == ss.CHAN and "số cũ" in m["ghi"]


def test_erp_kiem_that_bang_mang(monkeypatch):
    """Không chỉ đọc công tắc: phải gọi ERP. Địa chỉ không ai nghe -> CHẶN."""
    import asyncio

    monkeypatch.setattr(ss.settings, "erp_loai", "erpnext")
    monkeypatch.setattr(ss.settings, "erpnext_url", "http://127.0.0.1:9")
    assert asyncio.run(ss.kiem_erp_song())["muc"] == ss.CHAN
    monkeypatch.setattr(ss.settings, "erp_loai", "odoo")
    assert asyncio.run(ss.kiem_erp_song())["muc"] == ss.CANH_BAO


def test_duong_dan_tep_khong_bi_coi_la_bi_mat_mac_dinh(monkeypatch, tmp_path):
    """`/run/secrets/gcp.json` chứa chữ "secret" — từng bị báo CHẶN oan."""
    monkeypatch.setattr(ss, "ROOT", tmp_path)
    monkeypatch.setenv("CSKH_SILO", "1")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/run/secrets/gcp.json")
    monkeypatch.delenv("WEBHOOK_SECRET", raising=False)
    assert ss.kiem_bi_mat()["muc"] == ss.DU


def test_sao_luu_may_can_thu_phuc_hoi_moi_du():
    """Máy chạy tay: có bản sao lưu thôi chưa đủ — phải đã phục hồi thử được."""
    m = ss.doc_sao_luu_may(28, 0, None)
    assert m["muc"] == ss.CANH_BAO and "CHƯA TỪNG" in m["ghi"] and "--thu-phuc-hoi" in m["sua"]
    assert ss.doc_sao_luu_may(28, 0, {"luc": _luc(24 * 40)})["muc"] == ss.CANH_BAO
    m = ss.doc_sao_luu_may(28, 0, {"luc": _luc(2), "so_bang": 61})
    assert m["muc"] == ss.DU and "61 bảng" in m["ghi"]
    assert ss.doc_sao_luu_may(28, 5, {"luc": _luc(2)})["muc"] == ss.CANH_BAO, "bản cũ vẫn là cảnh báo"


# =====================================================================
#  Vận chuyển GHN/GHTK (từ test_san_sang_van_chuyen.py)
# =====================================================================

import pytest


from scripts.maintenance.san_sang import CANH_BAO, CHAN, DU, doc_van_chuyen  # noqa: E402


def test_nha_cung_cap_gia_thi_canh_bao():
    m = doc_van_chuyen(provider="mock", co_token=False, co_shop_id=False, url="")
    assert m["muc"] == CANH_BAO
    assert "giả" in m["ghi"].lower() or "mock" in m["ghi"].lower()


def test_noi_ro_hau_qua_chu_khong_chi_neu_ten_cau_hinh():
    """
    "SHIPPING_PROVIDER=mock" là một sự thật kỹ thuật. Người trực cần biết
    HẬU QUẢ: mã vận đơn phát ra không tra được ở đâu cả.
    """
    m = doc_van_chuyen(provider="mock", co_token=False, co_shop_id=False, url="")
    chu = (m["ghi"] + " " + m.get("sua", "")).lower()
    assert "vận đơn" in chu


def test_ghn_du_cau_hinh_thi_du():
    m = doc_van_chuyen(provider="ghn", co_token=True, co_shop_id=True,
                       url="https://online-gateway.ghn.vn/shiip/public-api/v2")
    assert m["muc"] == DU


def test_ghn_thieu_token_thi_chan():
    """Bật GHN mà thiếu khoá là cấu hình MÂU THUẪN: mỗi lần tạo vận đơn sẽ
    hỏng, và đơn nào cũng hỏng."""
    m = doc_van_chuyen(provider="ghn", co_token=False, co_shop_id=True, url="x")
    assert m["muc"] == CHAN


def test_ghn_thieu_shop_id_thi_chan():
    m = doc_van_chuyen(provider="ghn", co_token=True, co_shop_id=False, url="x")
    assert m["muc"] == CHAN


def test_ghn_tro_vao_moi_truong_thu_thi_canh_bao():
    """
    `dev-online-gateway` là sandbox của GHN. Đủ khoá, gọi thành công, trả
    mã vận đơn — nhưng không có kiện hàng nào được lấy. Xanh hoàn toàn và
    sai hoàn toàn.
    """
    m = doc_van_chuyen(provider="ghn", co_token=True, co_shop_id=True,
                       url="https://dev-online-gateway.ghn.vn/shiip/public-api/v2")
    assert m["muc"] == CANH_BAO
    chu = (m["ghi"] + " " + m.get("sua", "")).lower()
    assert "thử" in chu or "sandbox" in chu or "dev" in chu


@pytest.mark.parametrize("provider", ["", "khong_dung"])
def test_khong_dung_hang_nao_thi_khong_bat_loi(provider):
    """Cửa hàng tự đi gửi hàng là cách vận hành hợp lệ — đừng bắt họ cấu
    hình thứ họ không dùng."""
    m = doc_van_chuyen(provider=provider, co_token=False, co_shop_id=False, url="")
    assert m["muc"] in (DU, CANH_BAO)


def test_muc_nay_co_trong_bang_san_sang():
    """Viết hàm mà không gọi thì bảng vẫn xanh y như cũ."""
    import inspect

    from scripts.maintenance import san_sang

    # Bảng nằm trong `chay()`; `main()` chỉ bọc asyncio.run quanh nó.
    assert "kiem_van_chuyen" in inspect.getsource(san_sang.chay)


# ------------------------------------------------------------------ GHTK

def test_ghtk_staging_thi_canh_bao():
    m = doc_van_chuyen(provider="ghtk", co_token=True, co_shop_id=True,
                       url="https://services-staging.ghtklab.com",
                       ten_token="GHTK_TOKEN", ten_shop="GHTK_KHO_ID")
    assert m["muc"] == CANH_BAO


def test_ghtk_that_du_khoa_thi_du():
    m = doc_van_chuyen(provider="ghtk", co_token=True, co_shop_id=True,
                       url="https://services.giaohangtietkiem.vn",
                       ten_token="GHTK_TOKEN", ten_shop="GHTK_KHO_ID")
    assert m["muc"] == DU


def _gia_lap(monkeypatch, provider: str, khoa: dict[str, str]):
    from agent import cau_hinh_dong
    from scripts.maintenance import san_sang

    monkeypatch.setattr(san_sang.settings, "shipping_provider", provider)
    monkeypatch.setattr(cau_hinh_dong, "lay", lambda k: khoa.get(k, ""))
    return san_sang.kiem_van_chuyen()


def test_ghtk_thieu_token_chi_dung_ten_khoa_GHTK(monkeypatch):
    m = _gia_lap(monkeypatch, "ghtk", {"GHTK_KHO_ID": "1"})
    assert m["muc"] == CHAN and "GHTK_TOKEN" in m["ghi"] and "GHN" not in m["ghi"]


def test_ghtk_dia_chi_lay_hang_thay_cho_ma_kho(monkeypatch):
    from agent.shipping.ghtk import KHOA_LAY_HANG

    m = _gia_lap(monkeypatch, "ghtk", {"GHTK_TOKEN": "t", **dict.fromkeys(KHOA_LAY_HANG, "x")})
    assert m["muc"] != CHAN


def test_khoa_dien_tren_dashboard_duoc_tinh(monkeypatch):
    """
    Token điền trên dashboard nằm trong CSDL, không trong .env. Đọc thẳng
    settings là báo CHẶN "thiếu token" cho cửa hàng đã cấu hình đúng — đỏ
    giả, và một bảng đỏ giả là bảng người ta thôi đọc.
    """
    monkeypatch.setattr("scripts.maintenance.san_sang.settings.ghn_token", "")
    m = _gia_lap(monkeypatch, "ghn", {"GHN_TOKEN": "tu-dashboard", "GHN_SHOP_ID": "1"})
    assert m["muc"] != CHAN


# =====================================================================
#  Webhook Zalo OA cũ (từ test_san_sang_webhook_zalo_oa.py)
# =====================================================================


MOI = "https://moi.trycloudflare.com"


def _oa(host=None, ten="OA CSKH"):
    meta = {}
    if host:
        meta["webhook_da_toi"] = {"host": host, "luc": "2026-09-14T10:00:00+00:00"}
    return {"display_name": ten, "metadata": meta}


def test_khong_co_tai_khoan_OA_thi_DU_va_khong_lam_phien():
    """Cửa hàng chưa nối OA không được bị bắt sửa một thứ họ không dùng."""
    assert san_sang.doc_webhook_zalo_oa([], MOI)["muc"] == san_sang.DU


def test_ten_mien_lech_thi_CHAN():
    """
    Đây là cái hỏng thật: tunnel đổi tên miền, người quên dán lại vào Zalo
    Console, và tin khách ngừng vào mà không có gì báo.
    """
    kq = san_sang.doc_webhook_zalo_oa([_oa("cu.trycloudflare.com")], MOI)
    assert kq["muc"] == san_sang.CHAN
    assert "cu.trycloudflare.com" in kq["ghi"]
    # Phải nói ra ĐỊA CHỈ CẦN DÁN, không chỉ nói là sai.
    assert "webhook/native/zalo-oa/" in kq["sua"]


def test_ten_mien_khop_thi_DU():
    kq = san_sang.doc_webhook_zalo_oa([_oa("moi.trycloudflare.com")], MOI)
    assert kq["muc"] == san_sang.DU


def test_chua_tung_nhan_webhook_thi_CANH_BAO_chu_khong_phai_DU():
    """
    Xanh giả nguy hiểm hơn đỏ giả. "Chưa ai nhắn" và "URL sai nên từ chối
    hết" nhìn từ đây giống hệt nhau, nên không được gọi là đủ.
    """
    kq = san_sang.doc_webhook_zalo_oa([_oa(None)], MOI)
    assert kq["muc"] == san_sang.CANH_BAO
    assert "chưa" in kq["ghi"].lower()


def test_mot_OA_lech_giua_nhieu_OA_van_CHAN():
    """Kết luận lấy theo mục TỆ NHẤT, không lấy theo đa số."""
    kq = san_sang.doc_webhook_zalo_oa(
        [_oa("moi.trycloudflare.com", "OA A"), _oa("cu.trycloudflare.com", "OA B")],
        MOI)
    assert kq["muc"] == san_sang.CHAN
    assert "OA B" in kq["ghi"]


def test_muc_da_duoc_gan_vao_bang_ket_qua():
    """Viết phép kiểm mà quên đưa vào danh sách chạy thì nó không canh gì."""
    nguon = (ROOT / 'scripts/maintenance/san_sang.py').read_text(encoding="utf-8")
    assert "kiem_webhook_zalo_oa()" in nguon


# =====================================================================
#  Cửa hàng nhận tin QUA CỔNG NỀN TẢNG (bắt được khi chạy cổng thật, 25.12.2026)
# =====================================================================


def test_qua_cong_thi_khong_bao_khai_webhook_ve_ten_mien_cua_hang():
    """
    Qua cổng, Zalo gọi vào CỔNG; cổng chuyển tiếp với Host là tên container
    nên "tên miền Zalo đã gọi vào" không bao giờ ghi được — mục này vàng
    vĩnh viễn và gợi ý "khai địa chỉ theo tên miền cửa hàng". Làm theo gợi ý
    ấy trên ứng dụng dùng chung là cắt tin của MỌI cửa hàng khác.
    """
    kq = san_sang.doc_webhook_zalo_oa([_oa(None)], MOI, qua_cong=True)
    assert kq["muc"] == san_sang.DU
    assert "cổng" in kq["ghi"].lower()
    assert "webhook/native/zalo-oa" not in kq["sua"] and MOI not in kq["sua"]
    # Không qua cổng thì giữ nguyên hành vi cũ.
    assert san_sang.doc_webhook_zalo_oa([_oa(None)], MOI)["muc"] == san_sang.CANH_BAO


def test_goi_y_webhook_in_dia_chi_that_cua_tung_OA():
    """Tài liệu hứa lệnh này in đúng địa chỉ; in nguyên chữ `<account_id>` là bắt người ta đi dò."""
    oa = dict(_oa("cu.trycloudflare.com"), id="11111111-2222-3333-4444-555555555555")
    kq = san_sang.doc_webhook_zalo_oa([oa], MOI)
    assert f"{MOI}/webhook/native/zalo-oa/11111111-2222-3333-4444-555555555555" in kq["sua"]
    assert "<account_id>" not in kq["sua"]


def _ket_qua_khai(**kw):
    import time as _t

    from agent.omnichannel.accounts.cong_nen_tang import KetQuaKhai
    return KetQuaKhai(**{"ok": True, "luc": _t.time(), **kw})


@pytest.mark.parametrize("kq, muc, co", [
    (None, "DU", "không dùng cổng"),
    ({"so_tuyen": 2}, "DU", "2 Trang/OA"),
    ({"ok": False, "loi": "cổng không nhận khoá của cửa hàng"}, "CHAN", "không nhận khoá"),
    ({"xung_dot": ("Trang A",)}, "CHAN", "Trang A"),
    ({"chua_chung_minh": ("OA B",)}, "CHAN", "OA B"),
])
def test_muc_cong_nen_tang_lay_theo_lan_khai_that(kq, muc, co):
    """
    Qua cổng thì "tin có về không" do CỔNG quyết: nó có nhận khoá của cửa
    hàng không, có đang dẫn Trang/OA về đây không. Không có mục này thì bảng
    sẵn sàng xanh trong khi cổng đang giao tin của mình cho cửa hàng khác.
    """
    ra = san_sang.doc_cong_nen_tang(_ket_qua_khai(**kq) if kq is not None else None)
    assert ra["ten"] == "Cổng nền tảng" and ra["muc"] == getattr(san_sang, muc)
    assert co in ra["ghi"]


def test_muc_cong_nen_tang_nam_trong_bang_tong_va_khai_that():
    nguon = (ROOT / 'scripts/maintenance/san_sang.py').read_text(encoding="utf-8")
    assert "await kiem_cong_nen_tang()" in nguon.split("async def chay()", 1)[1]
    than = nguon.split("async def kiem_cong_nen_tang()", 1)[1].split("\nasync def ", 1)[0]
    assert "khai_tuyen()" in than, "phải HỎI cổng thật, không đọc trạng thái nhớ của tiến trình khác"


def test_callback_provider_doc_dia_chi_cong_khai_that_khong_phai_bien_khong_ai_dung():
    """
    Silo chỉ đặt PUBLIC_BASE_URL; WEBHOOK_PUBLIC_URL không được mang theo và
    không chỗ nào trong `agent/` đọc nó. Phép kiểm đọc đúng biến ấy nên mọi
    cửa hàng trên VPS vàng mãi "chưa có HTTPS công khai" — một dòng luôn vàng
    là dòng người ta thôi đọc.
    """
    chon = san_sang.dia_chi_kiem_callback
    assert chon("https://shop.vn", "http://host.docker.internal:8000/webhook") == "https://shop.vn"
    assert chon("http://host.docker.internal:8000", "https://x.trycloudflare.com/webhook") \
        == "https://x.trycloudflare.com/webhook"
    assert chon("", "") == ""
    nguon = (ROOT / 'scripts/maintenance/san_sang.py').read_text(encoding="utf-8")
    than = nguon.split("async def kiem_callback_cong_khai()", 1)[1].split("\nasync def ", 1)[0]
    assert "dia_chi_kiem_callback(" in than
