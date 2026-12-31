"""
Phiên Zalo cá nhân phải TỰ khôi phục, không đợi người bấm.

LỖI ĐÃ XẢY RA THẬT
------------------
Phiên sống trong RAM của sidecar. Khởi động lại sidecar — hoặc máy chủ, hoặc
deploy bản mới — là phiên biến mất. Vault vẫn giữ session đã mã hoá và đã có
sẵn endpoint `restore-session`, nhưng KHÔNG có gì gọi nó.

Kết quả: kênh Zalo chết câm. Sidecar vẫn `healthz` xanh, app vẫn xanh, tài
khoản trên dashboard vẫn hiện "Sẵn sàng" — chỉ có tin khách là không tới
nữa. Không một dòng lỗi nào.

Đúng loại hỏng im lặng nguy hiểm nhất: mọi đèn đều xanh trong khi khách
nhắn vào hư không.
"""
from __future__ import annotations

import asyncio

from agent.omnichannel.accounts.zalo_session_keeper import khoi_phuc_phien_dut


class _Adapter:
    def __init__(self, trang_thai: str, khoi_phuc_duoc: bool = True):
        self._trang_thai = trang_thai
        self._khoi_phuc_duoc = khoi_phuc_duoc
        self.da_goi_status = 0
        self.da_goi_restore = 0

    async def status(self):
        self.da_goi_status += 1
        if self._trang_thai == "chu_ky_sai":
            raise RuntimeError("Chữ ký sidecar không hợp lệ")
        if self._trang_thai == "sidecar_tat":
            # Đúng chuỗi ZaloPersonalAdapter._request trả khi httpx ném.
            raise RuntimeError("ConnectError: sidecar không phản hồi")
        return {"status": self._trang_thai}

    async def restore_session(self, session):
        self.da_goi_restore += 1
        if not self._khoi_phuc_duoc:
            raise RuntimeError("session hết hạn")
        self._trang_thai = "connected"
        return {"status": "connected", "own_id": "own-1"}

    async def aclose(self):
        return None


def _chay(accounts, adapters, sessions, canh_bao=None):
    async def mo(account_id):
        return adapters[account_id], {"session": sessions.get(account_id)}

    return asyncio.run(
        khoi_phuc_phien_dut(accounts, mo, canh_bao=canh_bao or (lambda *_: None))
    )


def test_khoi_phuc_dung_phien_dang_dut():
    adapters = {"a": _Adapter("disconnected")}
    ket_qua = _chay(["a"], adapters, {"a": {"cookie": {}}})

    assert adapters["a"].da_goi_restore == 1
    assert ket_qua["da_khoi_phuc"] == ["a"]


def test_khong_dung_toi_phien_dang_song():
    """Gọi restore lên phiên đang chạy là tự tay ngắt kết nối đang tốt."""
    adapters = {"a": _Adapter("connected")}
    ket_qua = _chay(["a"], adapters, {"a": {"cookie": {}}})

    assert adapters["a"].da_goi_restore == 0
    assert ket_qua["da_khoi_phuc"] == []


def test_khong_co_session_luu_thi_bao_chu_khong_im_lang():
    """Chưa từng quét QR thì không khôi phục được — nhưng phải nói ra."""
    adapters = {"a": _Adapter("disconnected")}
    da_bao = []
    ket_qua = _chay(["a"], adapters, {}, canh_bao=lambda acc, ly_do: da_bao.append((acc, ly_do)))

    assert adapters["a"].da_goi_restore == 0
    assert ket_qua["can_quet_lai"] == ["a"]
    assert da_bao and da_bao[0][0] == "a"


def test_khoi_phuc_that_bai_thi_bao_de_nguoi_quet_lai():
    adapters = {"a": _Adapter("disconnected", khoi_phuc_duoc=False)}
    da_bao = []
    ket_qua = _chay(["a"], adapters, {"a": {"cookie": {}}},
                    canh_bao=lambda acc, ly_do: da_bao.append((acc, ly_do)))

    assert ket_qua["can_quet_lai"] == ["a"]
    assert da_bao and "hết hạn" in da_bao[0][1]


def test_mot_account_hong_khong_lam_chet_ca_vong():
    """Nhiều tài khoản Zalo dùng chung một sidecar; một cái lỗi không được kéo cả cụm."""
    adapters = {
        "a": _Adapter("disconnected", khoi_phuc_duoc=False),
        "b": _Adapter("disconnected"),
    }
    ket_qua = _chay(["a", "b"], adapters, {"a": {"cookie": {}}, "b": {"cookie": {}}})

    assert ket_qua["da_khoi_phuc"] == ["b"]
    assert ket_qua["can_quet_lai"] == ["a"]


def test_lech_bi_mat_khong_bi_goi_la_het_phien():
    """
    Sidecar từ chối CHỮ KÝ là bệnh khác hẳn hết phiên: quét QR lại không
    chữa được. Đo 04.09.2026: 1866 sự kiện "cần quét QR" cho đúng bệnh này.
    """
    from agent.omnichannel.accounts.zalo_session_keeper import DAU_LECH_BI_MAT

    bao = []
    adapters = {"a": _Adapter("chu_ky_sai")}
    ket_qua = _chay(["a"], adapters, {"a": {"cookie": {}}},
                    canh_bao=lambda acc, ly_do: bao.append((acc, ly_do)))

    assert ket_qua["lech_bi_mat"] == ["a"]
    assert ket_qua["can_quet_lai"] == []
    assert adapters["a"].da_goi_restore == 0
    assert bao and bao[0][1].startswith(DAU_LECH_BI_MAT)
    assert "chay_sidecar_zalo" in bao[0][1]


def test_sidecar_khong_toi_KHONG_bi_goi_la_het_phien():
    """
    CSDL thật: 2015 sự kiện "ConnectError: sidecar không phản hồi" bị ghi
    `can_quet_lai` — tài khoản sang REAUTH_REQUIRED, khôi phục hoãn 30 phút,
    dashboard bảo người đi quét QR trong khi phiên vẫn nguyên trong vault.
    """
    from agent.omnichannel.accounts.zalo_session_keeper import DAU_SIDECAR_KHONG_TOI

    bao = []
    adapters = {"a": _Adapter("sidecar_tat"), "b": _Adapter("disconnected")}
    ket_qua = _chay(["a", "b"], adapters, {"a": {"cookie": {}}, "b": {"cookie": {}}},
                    canh_bao=lambda acc, ly_do: bao.append((acc, ly_do)))

    assert ket_qua["sidecar_khong_toi"] == ["a"]
    assert ket_qua["can_quet_lai"] == []
    assert ket_qua["da_khoi_phuc"] == ["b"]          # nick khác vẫn được cứu
    assert bao == [("a", f"{DAU_SIDECAR_KHONG_TOI}: RuntimeError: ConnectError: "
                         "sidecar không phản hồi")]


def test_khoi_phuc_hong_vi_mang_cung_khong_phai_het_phien():
    """Sidecar trả `fetch failed` (nó không với tới Zalo) lúc restore -> phân tách sang mất mạng."""
    class _MangHong(_Adapter):
        async def restore_session(self, session):
            raise RuntimeError("fetch failed")

    adapters = {"a": _MangHong("disconnected")}
    ket_qua = _chay(["a"], adapters, {"a": {"cookie": {}}})
    assert ket_qua["mat_ket_noi_mang"] == ["a"]
    assert ket_qua["sidecar_khong_toi"] == [] and ket_qua["can_quet_lai"] == []


def test_loi_chua_xac_dinh_KHONG_bi_coi_la_het_han_phien():
    """Lỗi lạ từ zca-js / runtime không được đẩy sang cần quét QR."""
    class _LoiLa(_Adapter):
        async def restore_session(self, session):
            raise RuntimeError("Failed to encrypt params: unexpected state")

    bao = []
    adapters = {"a": _LoiLa("disconnected")}
    ket_qua = _chay(["a"], adapters, {"a": {"cookie": {}}},
                    canh_bao=lambda acc, ly_do: bao.append((acc, ly_do)))
    assert ket_qua["loi_chua_xac_dinh"] == ["a"]
    assert ket_qua["can_quet_lai"] == []
    assert bao and bao[0][1].startswith("LỖI CHƯA XÁC ĐỊNH:")


def test_phan_biet_read_timeout_theo_buoc_va_loi_het_phien_that():
    from agent.omnichannel.accounts.zalo_session_keeper import la_loi_het_phien, phan_loai_loi

    assert phan_loai_loi("RuntimeError: ReadTimeout: sidecar không phản hồi", buoc="status") == "sidecar_khong_toi"
    assert phan_loai_loi("RuntimeError: ReadTimeout: sidecar không phản hồi", buoc="restore") == "mat_ket_noi_mang"
    assert phan_loai_loi(
        "RuntimeError: Failed to fetch server info: zpw_sek bị thiếu hoặc không đúng",
        buoc="restore",
    ) == "can_quet_lai"
    assert phan_loai_loi("RuntimeError: Failed to fetch server info: Bad Gateway", buoc="restore") == "mat_ket_noi_mang"
    assert phan_loai_loi("RuntimeError: Unexpected token < in JSON", buoc="restore") == "loi_chua_xac_dinh"
    assert la_loi_het_phien("RuntimeError: zpw_sek bị thiếu hoặc không đúng") is True
    assert la_loi_het_phien("RuntimeError: Unexpected token < in JSON") is False


def test_dang_song_tra_ve_tai_khoan_da_connected_de_dong_bo_db():
    class _DaSong(_Adapter):
        async def status(self):
            return {"status": "connected", "own_id": "own-99"}

    adapters = {"a": _DaSong("connected")}
    ket_qua = _chay(["a"], adapters, {"a": {"cookie": {}}})
    assert ket_qua["dang_song"] == [("a", "own-99")]
    assert ket_qua["da_khoi_phuc"] == []


def test_phan_loai_loi_mang_va_loi_dang_nhap():
    from agent.omnichannel.accounts.zalo_session_keeper import la_loi_mang

    for loi in ("RuntimeError: ConnectError: sidecar không phản hồi",
                "RuntimeError: ReadTimeout: sidecar không phản hồi",
                "ConnectTimeout", "fetch failed", "sidecar HTTP 502"):
        assert la_loi_mang(loi), loi
    for loi in ("RuntimeError: Đăng nhập thất bại", "session hết hạn",
                "chưa có session đã lưu, cần quét QR lại"):
        assert not la_loi_mang(loi), loi

