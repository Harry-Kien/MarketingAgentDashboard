/* ---------------- WP-CM-08 GĐ3: Khôi phục giao dịch Đơn hàng sau timeout / refresh (Mục 4, 0 PII) ---------------- */

function dhDocLenhTreo() {
  try {
    const raw = sessionStorage.getItem(DH_SS_LENH_TREO);
    if (!raw) return null;
    const obj = JSON.parse(raw);
    if (!obj || (!obj.idempotency_key && !obj.quote_token)) return null;
    // Bảo vệ quyền riêng tư: chỉ đọc đúng các khóa kỹ thuật, không giữ PII người nhận
    return {
      idempotency_key: obj.idempotency_key ? String(obj.idempotency_key) : "",
      quote_token: obj.quote_token ? String(obj.quote_token) : "",
      order_id: obj.order_id ? String(obj.order_id) : "",
      ma_don: obj.ma_don ? String(obj.ma_don) : "",
      command_type: obj.command_type ? String(obj.command_type) : "",
      la_tao_truc_tiep: Boolean(obj.la_tao_truc_tiep),
      tao_luc: obj.tao_luc || "",
    };
  } catch {
    return null;
  }
}

function dhLuuLenhTreo(thongTin) {
  if (!thongTin || (!thongTin.idempotency_key && !thongTin.quote_token)) return;
  const banGhi = {
    idempotency_key: thongTin.idempotency_key ? String(thongTin.idempotency_key) : "",
    quote_token: thongTin.quote_token ? String(thongTin.quote_token) : "",
    order_id: thongTin.order_id ? String(thongTin.order_id) : "",
    ma_don: thongTin.ma_don ? String(thongTin.ma_don) : "",
    command_type: thongTin.command_type ? String(thongTin.command_type) : "",
    la_tao_truc_tiep: Boolean(thongTin.la_tao_truc_tiep),
    tao_luc: thongTin.tao_luc || new Date().toISOString(),
  };
  dhState.lenhTreo = banGhi;
  try {
    sessionStorage.setItem(DH_SS_LENH_TREO, JSON.stringify(banGhi));
  } catch { /* bỏ qua nếu trình duyệt khóa storage */ }
  dhVeBannerDoiSoat();
}

function dhXoaLenhTreo(idempotencyKey = "", quoteToken = "") {
  const hienTai = dhState.lenhTreo || dhDocLenhTreo();
  if (idempotencyKey && hienTai && hienTai.idempotency_key && hienTai.idempotency_key !== idempotencyKey) return;
  if (quoteToken && hienTai && hienTai.quote_token && hienTai.quote_token !== quoteToken && !idempotencyKey) return;
  dhState.lenhTreo = null;
  try {
    sessionStorage.removeItem(DH_SS_LENH_TREO);
  } catch { /* bỏ qua */ }
  dhVeBannerDoiSoat();
}

function dhDuQuyenDoiSoatLoaiLenh(commandType, laTaoTrucTiep = false) {
  if (commandType === "confirm_order") {
    return laTaoTrucTiep ? (coQuyen("don.tao") || coQuyen("don.duyet")) : coQuyen("don.duyet");
  }
  if (commandType === "amend_order" || commandType === "cancel_order") {
    return coQuyen("don.sua");
  }
  if (commandType === "deliver_order") {
    return coQuyen("van_chuyen.ban_giao");
  }
  return coQuyen("don.duyet");
}

function dhMoTaLoaiLenh(commandType) {
  if (commandType === "confirm_order") return "xác nhận / phê duyệt đơn hàng";
  if (commandType === "amend_order") return "chỉnh sửa đơn hàng";
  if (commandType === "cancel_order") return "hủy đơn hàng";
  if (commandType === "deliver_order") return "xuất kho bàn giao";
  return "giao dịch đơn hàng";
}

function dhVeBannerDoiSoat() {
  const box = $("#dhBannerDoiSoat");
  if (!box) return;
  const lt = dhState.lenhTreo;
  if (!lt) {
    box.hidden = true;
    box.innerHTML = "";
    return;
  }
  const duQuyen = dhDuQuyenDoiSoatLoaiLenh(lt.command_type, lt.la_tao_truc_tiep);
  const nhanDon = lt.ma_don ? `đơn <b>${esc(lt.ma_don)}</b>` : "giao dịch vừa gửi";
  box.hidden = false;
  box.innerHTML = `
    <div class="kho-banner-doi-soat__noi-dung">
      <strong>Giao dịch ${esc(dhMoTaLoaiLenh(lt.command_type))} chưa xác định kết quả cuối</strong>
      <span>Hệ thống đang giữ khóa chống trùng cho ${nhanDon}${lt.idempotency_key ? ` (<code>${esc(lt.idempotency_key)}</code>)` : ""}. Tuyệt đối không tạo lại đơn mới cho tới khi kiểm tra hoặc đối soát xong.</span>
      ${!duQuyen ? '<span class="dh-sub">Tài khoản hiện tại chỉ có quyền tra cứu trạng thái chỉ đọc; cần người có quyền của lệnh gốc để kích hoạt đối soát phát lại.</span>' : ""}
    </div>
    <div class="kho-banner-doi-soat__nut">
      <button type="button" class="btn btn--sm" data-dh-kiem-lenh-treo="1" ${dhState.dangDoiSoatLenh ? "disabled" : ""}>Kiểm tra trạng thái</button>
      ${duQuyen && lt.order_id ? `<button type="button" class="btn btn--sm btn--primary" data-dh-doi-soat-treo="${esc(lt.order_id)}" ${dhState.dangDoiSoatLenh ? "disabled" : ""}>${dhState.dangDoiSoatLenh ? "Đang đối soát…" : "Đối soát giao dịch"}</button>` : ""}
    </div>`;
}

async function dhKhoiPhucLenhTreo(thongBao = false) {
  const lt = dhState.lenhTreo || dhDocLenhTreo();
  if (!lt || !coQuyen("don.doc")) {
    dhVeBannerDoiSoat();
    return null;
  }
  dhState.lenhTreo = lt;
  dhVeBannerDoiSoat();

  try {
    if (lt.idempotency_key) {
      const kq = await api(`/don-hang-thuong-mai/lenh/${encodeURIComponent(lt.idempotency_key)}`);
      if (kq.order_id && !lt.order_id) {
        lt.order_id = String(kq.order_id);
        lt.ma_don = String(kq.ma_don || lt.ma_don || "");
        dhLuuLenhTreo(lt);
      }
      if (kq.outcome_state === "committed") {
        dhXoaLenhTreo(lt.idempotency_key);
        toast(`Giao dịch ${kq.ma_don || ""} đã hoàn tất trên ERPNext${kq.erp_ma_don ? ` (${kq.erp_ma_don})` : ""}.`);
        return kq;
      }
      if (kq.outcome_state === "rolled_back") {
        dhXoaLenhTreo(lt.idempotency_key);
        toast(kq.error_message || "Giao dịch trước đã hoàn tác sạch; bạn có thể thao tác lại.", true);
        return kq;
      }
      if (thongBao) {
        toast("Lệnh giao dịch vẫn đang ở trạng thái chờ đối soát.", true);
      }
      return kq;
    }

    if (lt.quote_token) {
      const bq = await api(`/don-hang-thuong-mai/bao-gia/${encodeURIComponent(lt.quote_token)}`);
      if (bq.consumed_order_id) {
        lt.order_id = String(bq.consumed_order_id);
        lt.ma_don = String(bq.ma_don || lt.ma_don || "");
      }
      if (bq.active_command && bq.active_command.idempotency_key) {
        lt.idempotency_key = String(bq.active_command.idempotency_key);
        lt.command_type = String(bq.active_command.command_type || lt.command_type || "confirm_order");
        dhLuuLenhTreo(lt);
        if (bq.active_command.outcome_state === "committed") {
          dhXoaLenhTreo(lt.idempotency_key, lt.quote_token);
          toast(`Đơn hàng ${bq.ma_don || ""} đã được tạo thành công.`);
          return bq;
        }
        if (bq.active_command.outcome_state === "rolled_back") {
          dhXoaLenhTreo(lt.idempotency_key, lt.quote_token);
          toast("Lệnh tạo đơn từ báo giá trước đã hoàn tác sạch.", true);
          return bq;
        }
      } else if (bq.status === "order_request_pending" && bq.consumed_order_id) {
        dhXoaLenhTreo("", lt.quote_token);
        toast(`Yêu cầu chờ duyệt ${bq.ma_don || ""} đã được ghi nhận.`);
        return bq;
      }
      dhLuuLenhTreo(lt);
      return bq;
    }
  } catch (err) {
    if (err && err.ma === 404) {
      dhXoaLenhTreo(lt.idempotency_key, lt.quote_token);
    } else if (thongBao) {
      toast((err && err.message) || "Chưa tra cứu được trạng thái giao dịch.", true);
    }
  }
  return null;
}

async function dhThucThiDoiSoatDon(orderId, commandId = "") {
  if (!orderId || dhState.dangDoiSoatLenh) return;
  dhState.dangDoiSoatLenh = true;
  dhVeBannerDoiSoat();
  try {
    const body = commandId ? { command_id: commandId } : {};
    const kq = await api(`/don-hang-thuong-mai/${encodeURIComponent(orderId)}/doi-soat-lenh`, {
      method: "POST",
      body: JSON.stringify(body),
    });
    if (kq && (kq.ok || kq.status === "succeeded" || kq.reconciled)) {
      dhXoaLenhTreo();
      toast(`Đã đối soát thành công đơn ${kq.ma_don || ""}.`);
    } else {
      toast("Đã chạy đối soát; vui lòng kiểm tra trạng thái mới nhất của đơn.");
    }
    await loadOrders({ imLang: true });
    if (dhState.openId === String(orderId) && typeof dhTaiChiTiet === "function") {
      await dhTaiChiTiet(orderId, false, { lichSu: "none" });
    }
  } catch (err) {
    const pt = window.spPhanTichLoiERP ? window.spPhanTichLoiERP(err) : { thongDiep: err?.message || "Lỗi đối soát" };
    if (pt.rolledBack || (err && err.ma === 422)) {
      dhXoaLenhTreo();
    }
    toast(pt.thongDiep, true);
    await loadOrders({ imLang: true });
    if (dhState.openId === String(orderId) && typeof dhTaiChiTiet === "function") {
      await dhTaiChiTiet(orderId, false, { lichSu: "none" });
    }
  } finally {
    dhState.dangDoiSoatLenh = false;
    dhVeBannerDoiSoat();
  }
}
