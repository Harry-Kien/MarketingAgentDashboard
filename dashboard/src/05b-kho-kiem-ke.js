/* ---------------- WP-CM-08 GĐ2: Form kiểm kê nhỏ gọn (Mục 4.4) ---------------- */

(function () {
  const kkState = {
    mo: false,
    idempotencyKey: "",
    dangGui: false,
    loi: "",
    sp: null,
    countedRaw: "",
    lyDo: "",
    canDonGiaVon: false,
    valuationRateRaw: "",
    timText: "",
    timDangMo: false,
    dsGoiY: [],
    timSeq: 0,
    timTimer: null,
  };

  let modalKkEl = null;

  function dongPopTim() {
    kkState.timDangMo = false;
    const pop = modalKkEl?.querySelector("[data-kho-kk-pop]");
    if (pop) pop.hidden = true;
  }

  function veDanhSachGoiY() {
    const pop = modalKkEl?.querySelector("[data-kho-kk-pop]");
    if (!pop) return;
    if (!kkState.timDangMo) {
      pop.hidden = true;
      return;
    }
    pop.hidden = false;
    if (!kkState.dsGoiY.length) {
      pop.innerHTML = '<span class="hint" style="padding:8px 10px">Không tìm thấy sản phẩm phù hợp.</span>';
      return;
    }
    pop.innerHTML = kkState.dsGoiY.map((sp) => {
      const tonTxt = sp.co_bin ? `Tồn: ${num(sp.actual_qty)} · Giữ: ${num(sp.reserved_stock)}` : "Chưa có Bin";
      return `
        <button type="button" class="kho-sku-tim-muc" data-kho-kk-chon="${esc(sp.item_code)}">
          <span>
            <b>${esc(sp.item_name || sp.item_code)}</b>
            <span class="dh-sub"><code class="sp-code">${esc(sp.item_code)}</code> · ${esc(tonTxt)}${sp.hold_active ? " · Đang khóa tồn" : ""}</span>
          </span>
          <span class="hint">${esc(sp.stock_uom || "")}</span>
        </button>`;
    }).join("");
  }

  async function timSanPhamChoKiemKe(tuKhoa) {
    const seq = ++kkState.timSeq;
    try {
      const ds = await window.khoTimSanPhamGoiY(tuKhoa);
      if (seq !== kkState.timSeq) return;
      kkState.dsGoiY = ds;
      veDanhSachGoiY();
    } catch {
      if (seq !== kkState.timSeq) return;
      kkState.dsGoiY = [];
      veDanhSachGoiY();
    }
  }

  function chonSkuKiemKe(sp) {
    if (!sp || !sp.item_code) return;
    const doiSku = !kkState.sp || kkState.sp.item_code !== sp.item_code;
    kkState.sp = {
      item_code: sp.item_code,
      item_name: sp.item_name || sp.item_code,
      stock_uom: sp.stock_uom || "",
      co_bin: Boolean(sp.co_bin),
      actual_qty: sp.co_bin ? Number(sp.actual_qty || 0) : 0,
      reserved_stock: sp.co_bin ? Number(sp.reserved_stock || 0) : 0,
      hold_active: Boolean(sp.hold_active),
    };
    kkState.timText = `${kkState.sp.item_name} (${kkState.sp.item_code})`;
    if (doiSku) {
      kkState.canDonGiaVon = false;
      kkState.valuationRateRaw = "";
      kkState.loi = "";
      kkState.idempotencyKey = khoTaoKhoaChongTrung("kiemke");
    }
    dongPopTim();
    veModalKiemKe();
    setTimeout(() => {
      modalKkEl?.querySelector('input[name="counted_qty"]')?.focus();
    }, 10);
  }

  function capNhatChenhLechVaCanhBao() {
    const lechEl = modalKkEl?.querySelector("[data-kho-kk-lech]");
    const cbHoldEl = modalKkEl?.querySelector("[data-kho-kk-canh-bao-hold]");
    if (!lechEl) return;

    if (!kkState.sp || kkState.countedRaw.trim() === "" || !/^\d+$/.test(kkState.countedRaw.trim())) {
      lechEl.textContent = "—";
      lechEl.className = "mono";
      if (cbHoldEl) cbHoldEl.hidden = true;
      return;
    }

    const counted = parseInt(kkState.countedRaw.trim(), 10);
    const heThong = kkState.sp.co_bin ? Number(kkState.sp.actual_qty || 0) : 0;
    const dangGiu = kkState.sp.co_bin ? Number(kkState.sp.reserved_stock || 0) : 0;
    const lech = counted - heThong;

    if (lech > 0) {
      lechEl.textContent = `+${num(lech)}`;
      lechEl.className = "mono kho-delta--in";
    } else if (lech < 0) {
      lechEl.textContent = num(lech);
      lechEl.className = "mono kho-delta--out";
    } else {
      lechEl.textContent = "0 (khớp)";
      lechEl.className = "mono";
    }

    if (cbHoldEl) {
      cbHoldEl.hidden = !(counted < dangGiu);
    }
  }

  function veModalKiemKe() {
    const modal = damBaoModalKiemKe();
    if (!kkState.mo) return;
    const sp = kkState.sp;
    const tonHt = !sp ? "—" : (sp.co_bin ? `${num(sp.actual_qty)} ${sp.stock_uom || ""}`.trim() : "Chưa có Bin (0)");
    const slGiu = !sp ? "—" : `${num(sp.reserved_stock)} ${sp.stock_uom || ""}`.trim();

    modal.innerHTML = `
      <form class="cong__form">
        <div class="sp-modal__dau">
          <div>
            <h2 class="sp-modal__tieu-de">Kiểm kê tồn kho</h2>
            <p class="sp-modal__phu">${sp ? `<code class="sp-code">${esc(sp.item_code)}</code> · ${esc(sp.item_name)}` : "Chọn sản phẩm cần đối chiếu số đếm thực tế"}</p>
          </div>
          <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-kho-kk-dong="1" aria-label="Đóng hộp thoại">✕</button>
        </div>
        <div class="sp-modal__than">
          ${kkState.loi ? `<div class="sp-canh-bao sp-canh-bao--do" role="alert">${esc(kkState.loi)}</div>` : ""}

          <div class="field kho-sku-tim-boc">
            <span>Sản phẩm *</span>
            <input type="search" data-kho-kk-tim="1" ${!sp ? 'data-sp-focus-dau="1"' : ""}
              value="${esc(kkState.timText)}"
              placeholder="Tìm theo tên sản phẩm hoặc mã SKU…"
              autocomplete="off"${kkState.dangGui ? " disabled" : ""}>
            <div class="kho-sku-tim-pop" data-kho-kk-pop="1" hidden></div>
          </div>

          <div class="kho-kk-doc">
            <div>
              <span>Tồn hệ thống</span>
              <b>${esc(tonHt)}</b>
            </div>
            <div>
              <span>Số lượng đang giữ</span>
              <b>${esc(slGiu)}</b>
            </div>
          </div>

          <label class="field">
            <span>Số lượng kiểm đếm thực tế *</span>
            <input type="number" name="counted_qty" min="0" step="1" required
              ${sp && !kkState.canDonGiaVon ? 'data-sp-focus-dau="1"' : ""}
              value="${esc(kkState.countedRaw)}"
              placeholder="Nhập số nguyên không âm đếm được tại kệ…"
              ${kkState.dangGui ? "disabled" : ""}>
          </label>

          <div class="kho-kk-lech">
            <span class="hint">Chênh lệch tự động tính:</span>
            <b class="mono" data-kho-kk-lech="1">—</b>
          </div>

          <div class="sp-canh-bao sp-canh-bao--vang" data-kho-kk-canh-bao-hold="1" role="alert" hidden>
            <span>Số lượng kiểm đếm nhỏ hơn số lượng đang giữ cho đơn hàng — hệ thống sẽ tự động khóa tồn khi xác nhận (không tự hủy các đơn đang giữ).</span>
          </div>

          ${kkState.canDonGiaVon ? `
            <label class="field">
              <span>Đơn giá nhập cho phần tồn tăng (VND) *</span>
              <input type="number" name="valuation_rate" min="1" step="1" required
                data-sp-focus-dau="1"
                value="${esc(kkState.valuationRateRaw)}"
                placeholder="Nhập đơn giá nhập nguyên dương (VND)…"
                ${kkState.dangGui ? "disabled" : ""}>
            </label>` : ""}

          <label class="field">
            <span>Lý do kiểm kê *</span>
            <textarea name="ly_do" rows="2" required minlength="3" maxlength="500"
              placeholder="Ví dụ: Kiểm kê định kỳ cuối ca, đối chiếu thực tế kệ hàng…"
              ${kkState.dangGui ? "disabled" : ""}>${esc(kkState.lyDo)}</textarea>
          </label>
        </div>
        <div class="sp-modal__chan">
          <button type="button" class="btn btn--sm btn--ghost" data-kho-kk-dong="1"${kkState.dangGui ? " disabled" : ""}>Hủy</button>
          <button type="submit" class="btn btn--sm btn--primary"${kkState.dangGui ? " disabled" : ""}>${kkState.dangGui ? "Đang ghi nhận…" : "Xác nhận kiểm kê"}</button>
        </div>
      </form>`;

    capNhatChenhLechVaCanhBao();
  }

  function damBaoModalKiemKe() {
    if (modalKkEl) return modalKkEl;
    const div = document.createElement("div");
    div.id = "khoModalKiemKe";
    div.className = "cong cong--hop sp-modal-hop sp-modal-hop--kho-nho is-off";
    div.setAttribute("role", "dialog");
    div.setAttribute("aria-modal", "true");
    div.setAttribute("aria-label", "Kiểm kê tồn kho");
    document.body.append(div);
    modalKkEl = div;

    div.addEventListener("mousedown", (e) => {
      if (kkState.timDangMo && !e.target.closest(".kho-sku-tim-boc")) {
        dongPopTim();
      }
    });

    div.addEventListener("focusin", (e) => {
      if (e.target.matches("[data-kho-kk-tim]") && !kkState.dangGui) {
        kkState.timDangMo = true;
        const q = kkState.sp && e.target.value.includes(kkState.sp.item_code) ? "" : (e.target.value || "");
        timSanPhamChoKiemKe(q);
      }
    });

    div.addEventListener("input", (e) => {
      if (e.target.matches("[data-kho-kk-tim]")) {
        kkState.timText = e.target.value || "";
        kkState.timDangMo = true;
        clearTimeout(kkState.timTimer);
        kkState.timTimer = setTimeout(() => timSanPhamChoKiemKe(kkState.timText), 200);
        return;
      }
      if (e.target.name === "counted_qty") {
        kkState.countedRaw = e.target.value || "";
        capNhatChenhLechVaCanhBao();
        return;
      }
      if (e.target.name === "valuation_rate") {
        kkState.valuationRateRaw = e.target.value || "";
        return;
      }
      if (e.target.name === "ly_do") {
        kkState.lyDo = e.target.value || "";
      }
    });

    div.addEventListener("click", (e) => {
      if (e.target === div || e.target.closest("[data-kho-kk-dong]")) {
        if (!kkState.dangGui) dongModalKiemKe(true);
        return;
      }
      const btnChon = e.target.closest("[data-kho-kk-chon]");
      if (btnChon) {
        const sku = btnChon.dataset.khoKkChon;
        const sp = kkState.dsGoiY.find((x) => x.item_code === sku);
        if (sp) chonSkuKiemKe(sp);
      }
    });

    div.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (kkState.dangGui) return;
      if (!coQuyen("kho.sua")) {
        toast("Tài khoản không có quyền kiểm kê kho (kho.sua).", true);
        return;
      }

      if (!kkState.sp || !kkState.sp.item_code) {
        kkState.loi = "Vui lòng chọn sản phẩm cần kiểm kê từ danh sách.";
        veModalKiemKe();
        return;
      }

      const sku = kkState.sp.item_code;
      const lenhTreoCu = khoTimLenhTreoTheoLoai("stocktake", sku);
      if (lenhTreoCu && lenhTreoCu.indeterminate) {
        kkState.loi = `Đang có giao dịch kiểm kê chưa rõ kết quả cho SKU ${sku}. Vui lòng bấm Đối soát giao dịch ở thanh cảnh báo trước khi gửi lại.`;
        veModalKiemKe();
        return;
      }

      const cStr = (kkState.countedRaw || "").trim();
      if (cStr === "" || !/^\d+$/.test(cStr)) {
        kkState.loi = "Số lượng kiểm đếm thực tế phải là số nguyên không âm (0, 1, 2…).";
        veModalKiemKe();
        return;
      }
      const countedInt = parseInt(cStr, 10);

      const lyDoSach = (kkState.lyDo || "").trim();
      if (lyDoSach.length < 3) {
        kkState.loi = "Vui lòng nhập lý do kiểm kê (tối thiểu 3 ký tự).";
        veModalKiemKe();
        return;
      }

      let valRateInt = null;
      if (kkState.canDonGiaVon) {
        const vStr = (kkState.valuationRateRaw || "").trim();
        if (!/^\d+$/.test(vStr) || parseInt(vStr, 10) < 1) {
          kkState.loi = "Vui lòng nhập Đơn giá nhập nguyên dương (VND) cho phần tồn tăng thêm.";
          veModalKiemKe();
          return;
        }
        valRateInt = parseInt(vStr, 10);
      }

      if (!kkState.idempotencyKey) {
        kkState.idempotencyKey = khoTaoKhoaChongTrung("kiemke");
      }
      const idemKey = kkState.idempotencyKey;
      kkState.dangGui = true;
      kkState.loi = "";
      veModalKiemKe();

      const payload = {
        idempotency_key: idemKey,
        item_code: sku,
        counted_qty: countedInt,
        ly_do: lyDoSach,
      };
      if (valRateInt !== null) {
        payload.valuation_rate = valRateInt;
      }

      khoLuuThamChieuLenhTruocKhiGui({
        idempotency_key: idemKey,
        command_type: "stocktake",
        item_code: sku,
        nhan: `Kiểm kê ${sku}`,
      });

      try {
        const kq = await api("/kho-quan-tri/kiem-ke", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        khoXoaThamChieuLenh(idemKey);
        await Promise.all([
          loadKho({ imLang: true }),
          typeof window.khoLamMoiChiTietNeuDangMo === "function"
            ? window.khoLamMoiChiTietNeuDangMo(sku)
            : Promise.resolve(),
        ]);
        kkState.dangGui = false;
        dongModalKiemKe(false);
        const lech = Number(kq.delta_qty || 0);
        const lechTxt = lech > 0 ? `+${num(lech)}` : num(lech);
        toast(`Đã kiểm kê ${sku}: ${num(kq.previous_actual_qty)} → ${num(kq.new_actual_qty)} (lệch ${lechTxt}).`);
      } catch (err) {
        kkState.dangGui = false;
        const ct = err?.chi_tiet || {};
        const maLoi = String(ct.ma_loi || "");
        const chiTietCon = (ct.chi_tiet && typeof ct.chi_tiet === "object") ? ct.chi_tiet : {};

        // Nhánh C: HTTP 409 STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED ĐÃ COMMIT khóa tồn bền vững (không phải rollback!)
        if (
          err?.ma === 409 &&
          (maLoi === "STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED" ||
            ct.tx_committed === true ||
            ct.outcome_class === "business_error_with_committed_side_effect")
        ) {
          khoXoaThamChieuLenh(idemKey);
          await Promise.all([
            loadKho({ imLang: true }),
            typeof window.khoLamMoiChiTietNeuDangMo === "function"
              ? window.khoLamMoiChiTietNeuDangMo(sku)
              : Promise.resolve(),
          ]);
          dongModalKiemKe(false);
          toast(
            ct.thong_diep || `Đã ghi nhận chênh lệch kiểm kê và bật khóa tồn cho ${sku} (các đơn đang giữ hàng vẫn được bảo toàn).`,
            true
          );
          return;
        }

        // HTTP 504 hoặc rớt mạng: giữ nguyên giao dịch để đối soát, tuyệt đối không xoay key mới
        if (err?.ma === 504 || ct.trang_thai_giao_dich === "chua_ro_ket_qua" || !err?.ma) {
          khoDanhDauLenhChuaRoKetQua(idemKey, err.message || "Quá thời gian chờ phản hồi khi kiểm kê.");
          kkState.loi = "Quá thời gian chờ phản hồi từ ERPNext. Giữ nguyên giao dịch hiện tại để đối soát ở thanh cảnh báo, không gửi lại bằng khóa mới.";
          veModalKiemKe();
          return;
        }

        // HTTP 422 VALUATION_RATE_REQUIRED: mở thêm ô Đơn giá nhập cho phần tồn tăng, giữ dữ liệu form
        if (
          err?.ma === 422 &&
          (maLoi === "VALUATION_RATE_REQUIRED" || chiTietCon.requires_valuation_input === true)
        ) {
          khoXoaThamChieuLenh(idemKey);
          const daRollbackSach = ct.tx_rolled_back === true || chiTietCon.tx_rolled_back === true;
          const choPhepKeyMoi = chiTietCon.cho_phep_tao_khoa_moi !== false;
          if (daRollbackSach && choPhepKeyMoi) {
            kkState.idempotencyKey = khoTaoKhoaChongTrung("kiemke");
          }
          kkState.canDonGiaVon = true;
          kkState.loi = err.message || "Sản phẩm chưa có đơn giá nhập căn cứ cho phần tồn tăng thêm. Vui lòng nhập Đơn giá nhập (VND) rồi xác nhận lại.";
          veModalKiemKe();
          setTimeout(() => modalKkEl?.querySelector('input[name="valuation_rate"]')?.focus(), 10);
          return;
        }

        // Các lỗi 4xx đã hoàn tác sạch khác
        khoXoaThamChieuLenh(idemKey);
        if (ct.tx_rolled_back !== false) {
          kkState.idempotencyKey = khoTaoKhoaChongTrung("kiemke");
        }
        kkState.loi = err.message || "Không thể ghi nhận kết quả kiểm kê.";
        veModalKiemKe();
      }
    });

    return div;
  }

  function dongModalKiemKe(traFocus = true) {
    kkState.mo = false;
    kkState.timDangMo = false;
    if (modalKkEl && !modalKkEl.classList.contains("is-off")) {
      window.spDongModalLop(modalKkEl, traFocus);
      modalKkEl.innerHTML = "";
    }
  }

  window.khoMoModalKiemKe = async function khoMoModalKiemKe({ itemCode = "", spGoiY = null, triggerEl = null } = {}) {
    if (!coQuyen("kho.sua")) {
      toast("Tài khoản không có quyền kiểm kê kho (kho.sua).", true);
      return;
    }
    const modal = damBaoModalKiemKe();
    kkState.mo = true;
    kkState.idempotencyKey = khoTaoKhoaChongTrung("kiemke");
    kkState.dangGui = false;
    kkState.loi = "";
    kkState.sp = null;
    kkState.countedRaw = "";
    kkState.lyDo = "";
    kkState.canDonGiaVon = false;
    kkState.valuationRateRaw = "";
    kkState.timText = "";
    kkState.timDangMo = false;
    kkState.dsGoiY = [...(khoState.items || [])].slice(0, 25);

    veModalKiemKe();
    if (modal.classList.contains("is-off")) {
      window.spMoModalLop(modal, {
        triggerEl,
        onClose: () => {
          kkState.mo = false;
          kkState.timDangMo = false;
        },
        truocKhiEscape: () => {
          if (kkState.timDangMo) {
            dongPopTim();
            return true;
          }
          return false;
        },
      });
    }

    if (itemCode) {
      try {
        const sp = await window.khoLayThongTinSku(itemCode, spGoiY);
        if (sp && kkState.mo) {
          chonSkuKiemKe(sp);
        }
      } catch { /* giữ ô tìm kiếm để người dùng chọn */ }
    }
  };

  window.khoDongTatCaModalPhu = function khoDongTatCaModalPhu() {
    if (typeof window.khoDongModalNhap === "function") window.khoDongModalNhap(false);
    dongModalKiemKe(false);
  };
})();
