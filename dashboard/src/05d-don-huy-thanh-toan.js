/* ---------------- WP-CM-08 GĐ3: Modal Hủy Đơn (Mục 3.5), Ghi nhận Thanh toán (Mục 3.6), Duyệt & Xuất kho ---------------- */

(function () {
  const LY_DO_HUY_CHUAN = [
    "Khách yêu cầu hủy",
    "Đặt nhầm",
    "Không liên hệ được khách",
    "Không đủ hàng",
    "Đơn trùng",
    "Lý do khác",
  ];

  const huyState = {
    mo: false,
    orderId: "",
    tomTat: null,
    lyDoChon: LY_DO_HUY_CHUAN[0],
    lyDoKhac: "",
    dangGui: false,
    idempotencyKey: "",
    loi: "",
  };

  const ttState = {
    mo: false,
    orderId: "",
    tomTat: null,
    amountVnd: "",
    paymentMethod: "bank_transfer",
    carrierWaybillRef: "",
    paidAtLocal: "",
    referenceCode: "",
    note: "",
    dangGui: false,
    idempotencyKey: "",
    loi: "",
  };

  const bgState = {
    mo: false,
    orderId: "",
    tomTat: null,
    handoffSource: "staff_handover_scan",
    handoffRef: "",
    dangGui: false,
    idempotencyKey: "",
    loi: "",
  };

  let modalHuyEl = null;
  let modalTtEl = null;
  let modalBgEl = null;

  function _chuanHoaTomTatDon(orderId, nguon) {
    if (nguon && nguon.order) {
      // Từ chi tiết đơn
      return {
        id: String(nguon.order.id || orderId),
        ma_don: String(nguon.order.ma_don || ""),
        erp_ma_don: nguon.order.erp_ma_don || "",
        erp_order_revision: Number(nguon.order.erp_order_revision || 0),
        khach_ten: nguon.receiver_info?.receiver_name || nguon.customer_360?.display_name || "Khách hàng",
        axes: nguon.axes || {},
        financial: nguon.financial || {},
        shipping: nguon.shipping || {},
      };
    }
    if (nguon && nguon.ma_don) {
      // Từ dòng danh sách đơn
      return {
        id: String(nguon.id || orderId),
        ma_don: String(nguon.ma_don || ""),
        erp_ma_don: nguon.erp_ma_don || "",
        erp_order_revision: Number(nguon.erp_order_revision || 0),
        khach_ten: nguon.receiver?.receiver_name || nguon.customer_360?.display_name || "Khách hàng",
        axes: nguon.axes || {},
        financial: nguon.financial || {},
        shipping: nguon.shipping || {},
      };
    }
    return null;
  }

  async function _damBaoTomTatDon(orderId, goiY) {
    const coSan = _chuanHoaTomTatDon(orderId, goiY);
    if (coSan) return coSan;
    const ct = await api(`/don-hang-thuong-mai/${encodeURIComponent(orderId)}`);
    return _chuanHoaTomTatDon(orderId, ct);
  }

  function _nowDatetimeLocalVn() {
    const now = new Date();
    const sv = new Date(now.toLocaleString("en-US", { timeZone: "Asia/Ho_Chi_Minh" }));
    const pad = (n) => String(n).padStart(2, "0");
    return `${sv.getFullYear()}-${pad(sv.getMonth() + 1)}-${pad(sv.getDate())}T${pad(sv.getHours())}:${pad(sv.getMinutes())}`;
  }

  /* ---------------- 1. Phê duyệt đơn hàng chờ duyệt (don.duyet) ---------------- */

  window.dhMoHopDuyetDon = async function (orderId, goiY = null) {
    if (!coQuyen("don.duyet")) {
      toast("Tài khoản cần quyền don.duyet để phê duyệt đơn hàng chờ duyệt.", true);
      return;
    }
    let tt = null;
    try {
      tt = await _damBaoTomTatDon(orderId, goiY);
    } catch (e) {
      toast(e.message || "Không tải được thông tin đơn hàng.", true);
      return;
    }

    const dongY = await hoiHop({
      tieu_de: `Phê duyệt đơn hàng ${tt.ma_don}?`,
      phu: `Hệ thống sẽ kiểm tra lại giá bán, khuyến mãi và tồn khả dụng thực tế trên ERPNext để lập Sales Order và giữ 100% tồn kho (SRE) cho tổng thanh toán ${vnd0(tt.financial.payable_total_vnd)}.`,
      nut: "Phê duyệt & Giữ hàng",
    });
    if (!dongY) return;

    const idemKey = dhSinhIdempotencyKey("duyet");
    dhLuuLenhTreo({
      idempotency_key: idemKey,
      order_id: tt.id,
      ma_don: tt.ma_don,
      command_type: "confirm_order",
      la_tao_truc_tiep: false,
    });

    try {
      const kq = await api(`/don-hang-thuong-mai/${encodeURIComponent(tt.id)}/duyet`, {
        method: "POST",
        body: JSON.stringify({ idempotency_key: idemKey }),
      });
      dhXoaLenhTreo(idemKey);
      toast(`Đã phê duyệt đơn ${tt.ma_don}${kq?.erp_ma_don ? ` · ${kq.erp_ma_don}` : ""} (đã giữ 100% tồn).`);
      await loadOrders({ imLang: true });
      if (dhState.openId === String(tt.id)) {
        await dhTaiChiTiet(tt.id, false, { lichSu: "none" });
      }
      if (typeof loadKho === "function" && khoState?.daTaiBoChon) loadKho({ imLang: true });
    } catch (err) {
      const pt = window.spPhanTichLoiERP ? window.spPhanTichLoiERP(err) : { thongDiep: err?.message || "Lỗi phê duyệt", indeterminate: false };
      if (!pt.indeterminate && (!err || err.ma !== 504)) {
        dhXoaLenhTreo(idemKey);
      }
      toast(pt.thongDiep, true);
      await loadOrders({ imLang: true });
      if (dhState.openId === String(tt.id)) {
        await dhTaiChiTiet(tt.id, false, { lichSu: "none" });
      }
    }
  };

  /* ---------------- 2. Modal Hủy Đơn hàng nhỏ gọn (Mục 3.5) ---------------- */

  function damBaoModalHuy() {
    if (modalHuyEl) return modalHuyEl;
    const div = document.createElement("div");
    div.id = "dhModalHuyDon";
    div.className = "cong cong--hop sp-modal-hop sp-modal-hop--kho-nho is-off";
    div.setAttribute("role", "dialog");
    div.setAttribute("aria-modal", "true");
    div.setAttribute("aria-label", "Hủy đơn hàng");
    div.hidden = true;
    document.body.append(div);
    modalHuyEl = div;

    div.addEventListener("change", (e) => {
      if (e.target.hasAttribute("data-huy-lydo")) {
        huyState.lyDoChon = e.target.value;
        huyState.idempotencyKey = "";
        veModalHuy();
      }
    });

    div.addEventListener("input", (e) => {
      if (e.target.hasAttribute("data-huy-mota")) {
        huyState.lyDoKhac = e.target.value;
        huyState.idempotencyKey = "";
      }
    });

    div.addEventListener("click", (e) => {
      if (e.target === div || e.target.closest("[data-huy-dong]")) {
        if (!huyState.dangGui) dongModalHuy(true);
        return;
      }
      if (e.target.closest("[data-huy-xacnhan]")) {
        guiHuyDon();
      }
    });
    return div;
  }

  function dongModalHuy(traFocus = true) {
    if (!huyState.mo) return;
    huyState.mo = false;
    if (modalHuyEl) {
      if (typeof window.spDongModalLop === "function") window.spDongModalLop(modalHuyEl, traFocus);
      else modalHuyEl.classList.add("is-off");
      modalHuyEl.hidden = true;
      modalHuyEl.innerHTML = "";
    }
  }

  function veModalHuy() {
    if (!huyState.mo || !huyState.tomTat) return;
    const modal = damBaoModalHuy();
    const tt = huyState.tomTat;
    const fin = tt.financial || {};
    const ax = tt.axes || {};
    const sh = tt.shipping || {};
    const daThu = Number(fin.actual_received_vnd || 0);

    modal.innerHTML = `
      <div class="cong__form">
        <div class="sp-modal__dau">
          <div>
            <h2 class="sp-modal__tieu-de">Hủy đơn hàng · <span class="mono">${esc(tt.ma_don)}</span></h2>
            <p class="sp-modal__phu">Giải phóng 100% giữ hàng (SRE) và hoàn lượt voucher trước bàn giao</p>
          </div>
          <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-huy-dong="1" aria-label="Đóng">✕</button>
        </div>
        <div class="sp-modal__than">
          ${huyState.loi ? `<div class="kho-hold-khung" role="alert"><div class="dh-sub">${esc(huyState.loi)}</div></div>` : ""}
          <div class="kho-kk-doc">
            <div><span>Khách hàng / Người nhận</span><b>${esc(tt.khach_ten)}</b></div>
            <div><span>Tổng phải thanh toán</span><b class="mono">${esc(vnd0(fin.payable_total_vnd))}</b></div>
            <div><span>Trạng thái đơn &amp; thanh toán</span><b>${esc(dhNhanTruc("thuong_mai", ax.thuong_mai))} · ${esc(dhNhanTruc("thanh_toan", ax.thanh_toan))}</b></div>
            <div><span>Trạng thái vận chuyển</span><b>${esc(dhNhanTruc("van_chuyen", ax.van_chuyen))}${sh.ma_van_don ? ` (${esc(sh.ma_van_don)})` : ""}</b></div>
          </div>

          ${sh.ma_van_don && ax.van_chuyen !== "da_huy_van_don" ? `
            <div class="kho-hold-khung" role="status">
              <div class="kho-hold-khung__tieu-de">Đơn đã có vận đơn ${esc(sh.ma_van_don)} (chưa bàn giao)</div>
              <div class="dh-sub">Hệ thống sẽ gọi hủy vận đơn phía hãng vận chuyển trước; chỉ khi hãng xác nhận hủy thành công mới tiến hành hủy đơn hàng và giải phóng tồn giữ.</div>
            </div>` : ""}

          ${daThu > 0 ? `
            <div class="kho-hold-khung" role="status">
              <div class="kho-hold-khung__tieu-de">Đơn đã ghi nhận thu ${esc(vnd0(daThu))}</div>
              <div class="dh-sub">Sau khi hủy đơn, hệ thống sẽ chuyển trục hoàn tiền sang <b>Cần hoàn tiền</b> (${esc(vnd0(daThu))}) và <b>không tự động đánh dấu đã hoàn tiền</b>.</div>
            </div>` : ""}

          <label class="field">
            <span>Lý do hủy đơn *</span>
            <select data-huy-lydo="1">
              ${LY_DO_HUY_CHUAN.map((ld) => `<option value="${esc(ld)}" ${ld === huyState.lyDoChon ? "selected" : ""}>${esc(ld)}</option>`).join("")}
            </select>
          </label>

          ${huyState.lyDoChon === "Lý do khác" ? `
            <label class="field">
              <span>Mô tả chi tiết lý do hủy * <em class="hint">bắt buộc khi chọn Lý do khác</em></span>
              <textarea rows="2" maxlength="400" data-huy-mota="1" placeholder="Nhập lý do hủy cụ thể để lưu kiểm toán…">${esc(huyState.lyDoKhac)}</textarea>
            </label>` : ""}

          <p class="dh-sub">Lưu ý nghiệp vụ: Hủy đơn thương mại tách biệt với hủy vận đơn của hãng vận chuyển. Đơn đã bàn giao xuất kho hoặc đang có vận đơn hiệu lực sẽ bị chặn hủy.</p>
        </div>
        <div class="sp-modal__chan">
          <button type="button" class="btn btn--sm btn--ghost" data-huy-dong="1" ${huyState.dangGui ? "disabled" : ""}>Quay lại</button>
          <button type="button" class="btn btn--sm btn--halt" data-huy-xacnhan="1" ${huyState.dangGui ? "disabled" : ""}>${huyState.dangGui ? "Đang hủy đơn…" : "Xác nhận hủy đơn"}</button>
        </div>
      </div>`;
  }

  async function guiHuyDon() {
    if (huyState.dangGui || !huyState.tomTat) return;
    huyState.loi = "";
    let lyDoGui = huyState.lyDoChon;
    if (lyDoGui === "Lý do khác") {
      const moTa = String(huyState.lyDoKhac || "").trim();
      if (moTa.length < 3) {
        huyState.loi = "Vui lòng nhập mô tả chi tiết lý do hủy tối thiểu 3 ký tự.";
        veModalHuy();
        return;
      }
      lyDoGui = `Lý do khác: ${moTa}`;
    }

    const tt = huyState.tomTat;
    if (!huyState.idempotencyKey) {
      huyState.idempotencyKey = dhSinhIdempotencyKey("huy");
    }
    const laDonDaChot = Number(tt.erp_order_revision || 0) > 0;
    if (laDonDaChot) {
      dhLuuLenhTreo({
        idempotency_key: huyState.idempotencyKey,
        order_id: tt.id,
        ma_don: tt.ma_don,
        command_type: "cancel_order",
      });
    }

    huyState.dangGui = true;
    veModalHuy();

    try {
      const body = {
        cancel_reason: lyDoGui,
        idempotency_key: huyState.idempotencyKey,
      };
      if (laDonDaChot) body.expected_revision = Number(tt.erp_order_revision);

      const kq = await api(`/don-hang-thuong-mai/${encodeURIComponent(tt.id)}/huy`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      dhXoaLenhTreo(huyState.idempotencyKey);
      const hoan = Number(kq?.so_tien_can_hoan_vnd || 0);
      toast(
        hoan > 0
          ? `Đã hủy đơn ${tt.ma_don} và ghi nhận nghĩa vụ cần hoàn ${vnd0(hoan)}.`
          : `Đã hủy đơn ${tt.ma_don} và giải phóng giữ hàng.`,
      );
      await Promise.all([
        loadOrders({ imLang: true }),
        dhState.openId === String(tt.id) ? dhTaiChiTiet(tt.id, false, { lichSu: "none" }) : Promise.resolve(),
      ]);
      if (typeof loadKho === "function" && khoState?.daTaiBoChon) loadKho({ imLang: true });
      dongModalHuy(true);
    } catch (err) {
      const pt = window.spPhanTichLoiERP ? window.spPhanTichLoiERP(err) : { thongDiep: err?.message || "Lỗi hủy đơn", indeterminate: false };
      if (pt.indeterminate || (err && err.ma === 504)) {
        toast("Lệnh hủy đơn chưa rõ kết quả từ ERPNext; đã chuyển sang trạng thái chờ đối soát.", true);
        await Promise.all([
          loadOrders({ imLang: true }),
          dhState.openId === String(tt.id) ? dhTaiChiTiet(tt.id, false, { lichSu: "none" }) : Promise.resolve(),
        ]);
        dongModalHuy(true);
        return;
      }
      dhXoaLenhTreo(huyState.idempotencyKey);
      huyState.idempotencyKey = "";
      huyState.loi = pt.thongDiep;
      veModalHuy();
    } finally {
      huyState.dangGui = false;
    }
  }

  window.dhMoModalHuyDon = async function (orderId, goiY = null, triggerEl = null) {
    if (!coQuyen("don.sua")) {
      toast("Tài khoản không có quyền hủy đơn hàng (don.sua).", true);
      return;
    }
    try {
      const tt = await _damBaoTomTatDon(orderId, goiY);
      huyState.mo = true;
      huyState.orderId = tt.id;
      huyState.tomTat = tt;
      huyState.lyDoChon = LY_DO_HUY_CHUAN[0];
      huyState.lyDoKhac = "";
      huyState.dangGui = false;
      huyState.idempotencyKey = "";
      huyState.loi = "";

      const modal = damBaoModalHuy();
      modal.hidden = false;
      if (typeof window.spMoModalLop === "function") window.spMoModalLop(modal, { triggerEl: triggerEl || null });
      else modal.classList.remove("is-off");
      veModalHuy();
    } catch (e) {
      toast(e.message || "Không tải được thông tin đơn cần hủy.", true);
    }
  };

  /* ---------------- 3. Modal Ghi nhận Thanh toán nhỏ gọn (Mục 3.6) ---------------- */

  function damBaoModalThanhToan() {
    if (modalTtEl) return modalTtEl;
    const div = document.createElement("div");
    div.id = "dhModalThanhToan";
    div.className = "cong cong--hop sp-modal-hop sp-modal-hop--kho-nho is-off";
    div.setAttribute("role", "dialog");
    div.setAttribute("aria-modal", "true");
    div.setAttribute("aria-label", "Ghi nhận thanh toán đơn hàng");
    div.hidden = true;
    document.body.append(div);
    modalTtEl = div;

    div.addEventListener("input", (e) => {
      const t = e.target;
      if (t.hasAttribute("data-tt-sotien")) {
        ttState.amountVnd = t.value;
        ttState.idempotencyKey = "";
        _capNhatDuKienSauThanhToan();
      } else if (t.hasAttribute("data-tt-thamchieu")) {
        ttState.referenceCode = t.value;
      } else if (t.hasAttribute("data-tt-vandon")) {
        ttState.carrierWaybillRef = t.value;
      } else if (t.hasAttribute("data-tt-luc")) {
        ttState.paidAtLocal = t.value;
      } else if (t.hasAttribute("data-tt-ghichu")) {
        ttState.note = t.value;
      }
    });

    div.addEventListener("change", (e) => {
      if (e.target.hasAttribute("data-tt-phuongthuc")) {
        ttState.paymentMethod = e.target.value;
        ttState.idempotencyKey = "";
        if (ttState.paymentMethod === "cod_manual" && !ttState.carrierWaybillRef && ttState.tomTat?.shipping?.ma_van_don) {
          ttState.carrierWaybillRef = ttState.tomTat.shipping.ma_van_don;
        }
        veModalThanhToan();
      }
    });

    div.addEventListener("click", (e) => {
      if (e.target === div || e.target.closest("[data-tt-dong]")) {
        if (!ttState.dangGui) dongModalThanhToan(true);
        return;
      }
      if (e.target.closest("[data-tt-dien-het]")) {
        const conLai = Number(ttState.tomTat?.financial?.remaining_payable_vnd || 0);
        ttState.amountVnd = String(Math.max(0, conLai));
        ttState.idempotencyKey = "";
        veModalThanhToan();
        return;
      }
      if (e.target.closest("[data-tt-xacnhan]")) {
        guiThanhToan();
      }
    });
    return div;
  }

  function dongModalThanhToan(traFocus = true) {
    if (!ttState.mo) return;
    ttState.mo = false;
    if (modalTtEl) {
      if (typeof window.spDongModalLop === "function") window.spDongModalLop(modalTtEl, traFocus);
      else modalTtEl.classList.add("is-off");
      modalTtEl.hidden = true;
      modalTtEl.innerHTML = "";
    }
  }

  function _capNhatDuKienSauThanhToan() {
    const hop = modalTtEl?.querySelector("[data-tt-dukien]");
    if (!hop || !ttState.tomTat) return;
    const fin = ttState.tomTat.financial || {};
    const daThu = Number(fin.actual_received_vnd || 0);
    const conLai = Number(fin.remaining_payable_vnd || 0);
    const nhap = Number(ttState.amountVnd || 0);
    if (!Number.isInteger(nhap) || nhap <= 0) {
      hop.innerHTML = '<span class="dh-sub">Nhập số tiền nguyên dương (VND) để xem dự kiến sau ghi nhận.</span>';
      return;
    }
    if (nhap > conLai) {
      hop.innerHTML = `<span class="nk-kq nk-kq--err">Số tiền nhập (${esc(vnd0(nhap))}) vượt quá số còn phải thanh toán (${esc(vnd0(conLai))}).</span>`;
      return;
    }
    const daThuMoi = daThu + nhap;
    const conLaiMoi = conLai - nhap;
    const ttMoi = conLaiMoi === 0 ? "Đã thanh toán đủ" : "Thanh toán một phần";
    hop.innerHTML = `<span>Dự kiến sau ghi nhận: Đã thu <b>${esc(vnd0(daThuMoi))}</b> · Còn lại <b>${esc(vnd0(conLaiMoi))}</b> → <b>${esc(ttMoi)}</b></span>`;
  }

  function veModalThanhToan() {
    if (!ttState.mo || !ttState.tomTat) return;
    const modal = damBaoModalThanhToan();
    const tt = ttState.tomTat;
    const fin = tt.financial || {};
    const conLai = Number(fin.remaining_payable_vnd || 0);

    modal.innerHTML = `
      <div class="cong__form">
        <div class="sp-modal__dau">
          <div>
            <h2 class="sp-modal__tieu-de">Ghi nhận thanh toán · <span class="mono">${esc(tt.ma_don)}</span></h2>
            <p class="sp-modal__phu">Sổ giao dịch chỉ-thêm (append-only) · Không sửa hoặc xóa bút toán đã lưu</p>
          </div>
          <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-tt-dong="1" aria-label="Đóng">✕</button>
        </div>
        <div class="sp-modal__than">
          ${ttState.loi ? `<div class="kho-hold-khung" role="alert"><div class="dh-sub">${esc(ttState.loi)}</div></div>` : ""}

          <div class="kho-kk-doc">
            <div><span>Tổng phải thanh toán</span><b class="mono">${esc(vnd0(fin.payable_total_vnd))}</b></div>
            <div><span>Tiền doanh nghiệp đã thực nhận</span><b class="mono">${esc(vnd0(fin.actual_received_vnd))}</b></div>
            <div><span>Còn phải thanh toán</span><b class="mono">${esc(vnd0(conLai))}</b></div>
            <div>
              <span>Đối soát COD vận chuyển</span>
              <span class="dh-sub">COD yêu cầu: ${esc(vnd0(fin.cod_yeu_cau_thu_ho_vnd))} · Hãng báo thu: ${esc(vnd0(fin.cod_hang_bao_da_thu_vnd))}</span>
            </div>
          </div>

          <div class="field">
            <div class="dh-ct-khoi__dau">
              <span>Số tiền thực nhận lần này (VND) *</span>
              <button type="button" class="btn btn--sm btn--ghost" data-tt-dien-het="1">Điền toàn bộ số còn lại (${esc(vnd0(conLai))})</button>
            </div>
            <input type="number" min="1" max="${conLai}" step="1000" value="${esc(ttState.amountVnd)}" data-tt-sotien="1" placeholder="Nhập số nguyên dương ≤ số còn phải thu">
          </div>

          <div class="kho-kk-lech" data-tt-dukien="1"></div>

          <div class="dh-form-luoi-2">
            <label class="field">
              <span>Phương thức thanh toán *</span>
              <select data-tt-phuongthuc="1">
                ${Object.entries(DH_PT_THANH_TOAN_LABEL).map(([k, nhan]) => `<option value="${esc(k)}" ${k === ttState.paymentMethod ? "selected" : ""}>${esc(nhan)}</option>`).join("")}
              </select>
            </label>
            <label class="field">
              <span>Thời điểm nhận tiền</span>
              <input type="datetime-local" value="${esc(ttState.paidAtLocal)}" data-tt-luc="1">
            </label>
          </div>

          ${ttState.paymentMethod === "cod_manual" ? `
            <label class="field">
              <span>Mã vận đơn đối soát COD <em class="hint">chống ghi trùng quyết toán cùng vận đơn</em></span>
              <input type="text" maxlength="120" value="${esc(ttState.carrierWaybillRef)}" data-tt-vandon="1" placeholder="Mã vận đơn GHN / GHTK…">
            </label>` : ""}

          <label class="field">
            <span>Mã tham chiếu / chứng từ ngân hàng</span>
            <input type="text" maxlength="120" value="${esc(ttState.referenceCode)}" data-tt-thamchieu="1" placeholder="VD: FT26341890212 / UNC-01…">
          </label>

          <label class="field">
            <span>Ghi chú bút toán</span>
            <textarea rows="2" maxlength="500" data-tt-ghichu="1" placeholder="Ghi chú đối chiếu sao kê hoặc biên nhận…">${esc(ttState.note)}</textarea>
          </label>
        </div>
        <div class="sp-modal__chan">
          <button type="button" class="btn btn--sm btn--ghost" data-tt-dong="1" ${ttState.dangGui ? "disabled" : ""}>Hủy</button>
          <button type="button" class="btn btn--sm btn--primary" data-tt-xacnhan="1" ${ttState.dangGui ? "disabled" : ""}>${ttState.dangGui ? "Đang ghi sổ…" : "Ghi nhận thanh toán"}</button>
        </div>
      </div>`;

    _capNhatDuKienSauThanhToan();
  }

  async function guiThanhToan() {
    if (ttState.dangGui || !ttState.tomTat) return;
    ttState.loi = "";
    const tt = ttState.tomTat;
    const conLai = Number(tt.financial?.remaining_payable_vnd || 0);
    const soTien = Number(ttState.amountVnd);

    if (!Number.isInteger(soTien) || soTien <= 0) {
      ttState.loi = "Số tiền thực nhận phải là số nguyên dương (VND > 0).";
      veModalThanhToan();
      return;
    }
    if (soTien > conLai) {
      ttState.loi = `Số tiền thực nhận (${vnd0(soTien)}) không được vượt quá số còn phải thanh toán (${vnd0(conLai)}).`;
      veModalThanhToan();
      return;
    }

    if (!ttState.idempotencyKey) {
      ttState.idempotencyKey = dhSinhIdempotencyKey("pay");
    }

    ttState.dangGui = true;
    veModalThanhToan();

    try {
      const paidIso = ttState.paidAtLocal ? `${ttState.paidAtLocal}:00+07:00` : null;
      const body = {
        idempotency_key: ttState.idempotencyKey,
        amount_vnd: soTien,
        payment_method: ttState.paymentMethod,
        reference_code: ttState.referenceCode.trim() || null,
        carrier_waybill_ref: ttState.paymentMethod === "cod_manual" ? (ttState.carrierWaybillRef.trim() || null) : null,
        note: ttState.note.trim() || null,
        paid_at: paidIso,
      };
      const kq = await api(`/don-hang-thuong-mai/${encodeURIComponent(tt.id)}/thanh-toan`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      toast(`Đã ghi nhận +${vnd0(soTien)} cho đơn ${tt.ma_don} (còn lại ${vnd0(kq?.remaining_payable_vnd || 0)}).`);
      await Promise.all([
        loadOrders({ imLang: true }),
        dhState.openId === String(tt.id) ? dhTaiChiTiet(tt.id, false, { lichSu: "none" }) : Promise.resolve(),
      ]);
      dongModalThanhToan(true);
    } catch (err) {
      const pt = window.spPhanTichLoiERP ? window.spPhanTichLoiERP(err) : { thongDiep: err?.message || "Lỗi ghi nhận thanh toán" };
      ttState.idempotencyKey = "";
      ttState.loi = pt.thongDiep;
      veModalThanhToan();
    } finally {
      ttState.dangGui = false;
    }
  }

  window.dhMoModalThanhToan = async function (orderId, goiY = null, triggerEl = null) {
    if (!coQuyen("don.sua")) {
      toast("Tài khoản không có quyền ghi nhận thanh toán (don.sua).", true);
      return;
    }
    try {
      const tt = await _damBaoTomTatDon(orderId, goiY);
      const conLai = Number(tt.financial?.remaining_payable_vnd || 0);
      if (conLai <= 0) {
        toast(`Đơn hàng ${tt.ma_don} đã thanh toán đủ.`, true);
        return;
      }
      ttState.mo = true;
      ttState.orderId = tt.id;
      ttState.tomTat = tt;
      ttState.amountVnd = String(conLai);
      ttState.paymentMethod = "bank_transfer";
      ttState.carrierWaybillRef = tt.shipping?.ma_van_don || "";
      ttState.paidAtLocal = _nowDatetimeLocalVn();
      ttState.referenceCode = "";
      ttState.note = "";
      ttState.dangGui = false;
      ttState.idempotencyKey = "";
      ttState.loi = "";

      const modal = damBaoModalThanhToan();
      modal.hidden = false;
      if (typeof window.spMoModalLop === "function") window.spMoModalLop(modal, { triggerEl: triggerEl || null });
      else modal.classList.remove("is-off");
      veModalThanhToan();
    } catch (e) {
      toast(e.message || "Không tải được thông tin thanh toán của đơn.", true);
    }
  };

  /* ---------------- 4. Modal Xuất kho Bàn giao hãng vận chuyển (van_chuyen.ban_giao) ---------------- */

  function damBaoModalBanGiao() {
    if (modalBgEl) return modalBgEl;
    const div = document.createElement("div");
    div.id = "dhModalBanGiao";
    div.className = "cong cong--hop sp-modal-hop sp-modal-hop--kho-nho is-off";
    div.setAttribute("role", "dialog");
    div.setAttribute("aria-modal", "true");
    div.setAttribute("aria-label", "Xác nhận xuất kho bàn giao");
    div.hidden = true;
    document.body.append(div);
    modalBgEl = div;

    div.addEventListener("change", (e) => {
      if (e.target.hasAttribute("data-bg-nguon")) {
        bgState.handoffSource = e.target.value;
        bgState.idempotencyKey = "";
      }
    });
    div.addEventListener("input", (e) => {
      if (e.target.hasAttribute("data-bg-ma")) {
        bgState.handoffRef = e.target.value;
        bgState.idempotencyKey = "";
      }
    });
    div.addEventListener("click", (e) => {
      if (e.target === div || e.target.closest("[data-bg-dong]")) {
        if (!bgState.dangGui) dongModalBanGiao(true);
        return;
      }
      if (e.target.closest("[data-bg-xacnhan]")) {
        guiBanGiao();
      }
    });
    return div;
  }

  function dongModalBanGiao(traFocus = true) {
    if (!bgState.mo) return;
    bgState.mo = false;
    if (modalBgEl) {
      if (typeof window.spDongModalLop === "function") window.spDongModalLop(modalBgEl, traFocus);
      else modalBgEl.classList.add("is-off");
      modalBgEl.hidden = true;
      modalBgEl.innerHTML = "";
    }
  }

  function veModalBanGiao() {
    if (!bgState.mo || !bgState.tomTat) return;
    const modal = damBaoModalBanGiao();
    const tt = bgState.tomTat;
    const daCoEv = Boolean(tt.shipping?.handoff_evidence_ref && tt.axes?.giu_hang === "cho_xuat_kho_ban_giao");

    modal.innerHTML = `
      <div class="cong__form">
        <div class="sp-modal__dau">
          <div>
            <h2 class="sp-modal__tieu-de">Xuất kho bàn giao · <span class="mono">${esc(tt.ma_don)}</span></h2>
            <p class="sp-modal__phu">Lập phiếu xuất kho Delivery Note 100% đơn hàng trên ERPNext</p>
          </div>
          <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-bg-dong="1" aria-label="Đóng">✕</button>
        </div>
        <div class="sp-modal__than">
          ${bgState.loi ? `<div class="kho-hold-khung" role="alert"><div class="dh-sub">${esc(bgState.loi)}</div></div>` : ""}
          <div class="kho-kk-doc">
            <div><span>Sales Order ERPNext</span><b class="mono">${esc(tt.erp_ma_don || "—")} (rev ${num(tt.erp_order_revision)})</b></div>
            <div><span>Người nhận</span><b>${esc(tt.khach_ten)}</b></div>
          </div>
          ${daCoEv ? `<p class="dh-sub">Đơn đã có bằng chứng bàn giao lưu trữ <code>${esc(tt.shipping.handoff_evidence_ref)}</code>; bạn có thể phát lại xuất kho sau khi gỡ khóa tồn hoặc nhập mã mới.</p>` : ""}
          <label class="field">
            <span>Nguồn xác minh bàn giao *</span>
            <select data-bg-nguon="1">
              <option value="staff_handover_scan" ${bgState.handoffSource === "staff_handover_scan" ? "selected" : ""}>Nhân viên quét / ký biên bản bàn giao bưu tá</option>
              <option value="carrier_webhook_picked" ${bgState.handoffSource === "carrier_webhook_picked" ? "selected" : ""}>Đối chiếu mã lấy hàng từ hãng vận chuyển</option>
            </select>
          </label>
          <label class="field">
            <span>Mã biên bản / mã vận đơn bàn giao * <em class="hint">tối thiểu 4 ký tự</em></span>
            <input type="text" maxlength="120" value="${esc(bgState.handoffRef)}" data-bg-ma="1" placeholder="VD: BB-20261207-01 hoặc mã vận đơn…">
          </label>
          <p class="dh-sub">Sau khi xuất kho bàn giao, đơn hàng chuyển sang trạng thái đã xuất kho và không thể chỉnh sửa hoặc hủy đơn.</p>
        </div>
        <div class="sp-modal__chan">
          <button type="button" class="btn btn--sm btn--ghost" data-bg-dong="1" ${bgState.dangGui ? "disabled" : ""}>Hủy</button>
          <button type="button" class="btn btn--sm btn--primary" data-bg-xacnhan="1" ${bgState.dangGui ? "disabled" : ""}>${bgState.dangGui ? "Đang xuất kho…" : "Xác nhận xuất kho"}</button>
        </div>
      </div>`;
  }

  async function guiBanGiao() {
    if (bgState.dangGui || !bgState.tomTat) return;
    bgState.loi = "";
    const tt = bgState.tomTat;
    const daCoEv = Boolean(tt.shipping?.handoff_evidence_ref && tt.axes?.giu_hang === "cho_xuat_kho_ban_giao");
    const ref = String(bgState.handoffRef || "").trim();
    if (!daCoEv && ref.length < 4) {
      bgState.loi = "Vui lòng nhập mã biên bản / tham chiếu bàn giao tối thiểu 4 ký tự.";
      veModalBanGiao();
      return;
    }

    if (!bgState.idempotencyKey) bgState.idempotencyKey = dhSinhIdempotencyKey("handoff");
    dhLuuLenhTreo({
      idempotency_key: bgState.idempotencyKey,
      order_id: tt.id,
      ma_don: tt.ma_don,
      command_type: "deliver_order",
    });

    bgState.dangGui = true;
    veModalBanGiao();

    try {
      const body = {
        expected_revision: Number(tt.erp_order_revision),
        idempotency_key: bgState.idempotencyKey,
      };
      if (ref.length >= 4) {
        body.bang_chung_ban_giao = { handoff_source: bgState.handoffSource, handoff_ref: ref };
      }
      const kq = await api(`/don-hang-thuong-mai/${encodeURIComponent(tt.id)}/xuat-kho-ban-giao`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      dhXoaLenhTreo(bgState.idempotencyKey);
      toast(`Đã xuất kho bàn giao đơn ${tt.ma_don}${kq?.erp_delivery_note ? ` · ${kq.erp_delivery_note}` : ""}.`);
      await Promise.all([
        loadOrders({ imLang: true }),
        dhState.openId === String(tt.id) ? dhTaiChiTiet(tt.id, false, { lichSu: "none" }) : Promise.resolve(),
      ]);
      if (typeof loadKho === "function" && khoState?.daTaiBoChon) loadKho({ imLang: true });
      dongModalBanGiao(true);
    } catch (err) {
      const pt = window.spPhanTichLoiERP ? window.spPhanTichLoiERP(err) : { thongDiep: err?.message || "Lỗi xuất kho bàn giao", indeterminate: false };
      if (pt.indeterminate || (err && err.ma === 504)) {
        toast("Lệnh xuất kho chưa rõ kết quả từ ERPNext; đã chuyển sang trạng thái chờ đối soát.", true);
        await Promise.all([
          loadOrders({ imLang: true }),
          dhState.openId === String(tt.id) ? dhTaiChiTiet(tt.id, false, { lichSu: "none" }) : Promise.resolve(),
        ]);
        dongModalBanGiao(true);
        return;
      }
      dhXoaLenhTreo(bgState.idempotencyKey);
      bgState.idempotencyKey = "";
      bgState.loi = pt.thongDiep;
      await Promise.all([
        loadOrders({ imLang: true }),
        dhState.openId === String(tt.id) ? dhTaiChiTiet(tt.id, false, { lichSu: "none" }) : Promise.resolve(),
      ]);
      veModalBanGiao();
    } finally {
      bgState.dangGui = false;
    }
  }

  window.dhMoModalBanGiao = async function (orderId, goiY = null, triggerEl = null) {
    if (!coQuyen("van_chuyen.ban_giao")) {
      toast("Tài khoản không có quyền xác nhận bàn giao xuất kho (van_chuyen.ban_giao).", true);
      return;
    }
    try {
      const tt = await _damBaoTomTatDon(orderId, goiY);
      bgState.mo = true;
      bgState.orderId = tt.id;
      bgState.tomTat = tt;
      bgState.handoffSource = "staff_handover_scan";
      bgState.handoffRef = tt.shipping?.ma_van_don || "";
      bgState.dangGui = false;
      bgState.idempotencyKey = "";
      bgState.loi = "";

      const modal = damBaoModalBanGiao();
      modal.hidden = false;
      if (typeof window.spMoModalLop === "function") window.spMoModalLop(modal, { triggerEl: triggerEl || null });
      else modal.classList.remove("is-off");
      veModalBanGiao();
    } catch (e) {
      toast(e.message || "Không tải được thông tin bàn giao của đơn.", true);
    }
  };

  window.dhCoModalPhuDangMo = function () {
    return Boolean(huyState.mo || ttState.mo || bgState.mo);
  };

  window.dhDongTatCaModalPhu = function () {
    dongModalHuy(false);
    dongModalThanhToan(false);
    dongModalBanGiao(false);
  };

  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape") return;
    if (bgState.mo && !bgState.dangGui) { ev.preventDefault(); ev.stopImmediatePropagation(); dongModalBanGiao(true); return; }
    if (ttState.mo && !ttState.dangGui) { ev.preventDefault(); ev.stopImmediatePropagation(); dongModalThanhToan(true); return; }
    if (huyState.mo && !huyState.dangGui) { ev.preventDefault(); ev.stopImmediatePropagation(); dongModalHuy(true); }
  });
})();
