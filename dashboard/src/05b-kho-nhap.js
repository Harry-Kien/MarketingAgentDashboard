/* ---------------- WP-CM-08 GĐ2: Form tạo phiếu nhập kho nhiều SKU (Mục 4.3) & Tìm kiếm SKU dùng chung ---------------- */

(function () {
  window.khoTimSanPhamGoiY = async function khoTimSanPhamGoiY(tuKhoa = "") {
    const tk = String(tuKhoa || "").trim();
    const p = new URLSearchParams({ limit: "25", offset: "0" });
    if (tk) p.set("q", tk);
    const kq = await api(`/kho-quan-tri/ton-kho?${p.toString()}`);
    return kq.items || [];
  };

  window.khoLayThongTinSku = async function khoLayThongTinSku(itemCode, spGoiY = null) {
    if (spGoiY && spGoiY.item_code === itemCode && spGoiY.co_gia_von_can_cu !== undefined) {
      return spGoiY;
    }
    const tuDanhSach = (khoState.items || []).find((x) => x.item_code === itemCode);
    if (tuDanhSach) return tuDanhSach;
    const ds = await window.khoTimSanPhamGoiY(itemCode);
    return ds.find((x) => x.item_code === itemCode) || spGoiY || null;
  };

  const nhapState = {
    mo: false,
    idempotencyKey: "",
    dangGui: false,
    loi: "",
    lyDo: "",
    dong: [],
    timText: "",
    timDangMo: false,
    dsGoiY: [],
    timSeq: 0,
    timTimer: null,
  };

  let modalNhapEl = null;

  function dongPopTim() {
    nhapState.timDangMo = false;
    const pop = modalNhapEl?.querySelector("[data-kho-nhap-pop]");
    if (pop) pop.hidden = true;
  }

  function veDanhSachGoiY() {
    const pop = modalNhapEl?.querySelector("[data-kho-nhap-pop]");
    if (!pop) return;
    if (!nhapState.timDangMo) {
      pop.hidden = true;
      return;
    }
    pop.hidden = false;
    if (!nhapState.dsGoiY.length) {
      pop.innerHTML = '<span class="hint" style="padding:8px 10px">Không tìm thấy sản phẩm phù hợp.</span>';
      return;
    }
    pop.innerHTML = nhapState.dsGoiY.map((sp) => {
      const daCo = nhapState.dong.some((d) => d.item_code === sp.item_code);
      const tonTxt = sp.co_bin ? `Tồn: ${num(sp.actual_qty)} ${sp.stock_uom || ""}` : "Chưa có Bin";
      return `
        <button type="button" class="kho-sku-tim-muc" data-kho-nhap-chon="${esc(sp.item_code)}">
          <span>
            <b>${esc(sp.item_name || sp.item_code)}</b>
            <span class="dh-sub"><code class="sp-code">${esc(sp.item_code)}</code> · ${esc(tonTxt)}${sp.hold_active ? " · Đang khóa tồn" : ""}</span>
          </span>
          <span class="hint">${daCo ? "+ Cộng dòng đã chọn" : "Chọn"}</span>
        </button>`;
    }).join("");
  }

  async function timSanPhamChoNhap(tuKhoa) {
    const seq = ++nhapState.timSeq;
    try {
      const ds = await window.khoTimSanPhamGoiY(tuKhoa);
      if (seq !== nhapState.timSeq) return;
      nhapState.dsGoiY = ds;
      veDanhSachGoiY();
    } catch {
      if (seq !== nhapState.timSeq) return;
      nhapState.dsGoiY = [];
      veDanhSachGoiY();
    }
  }

  function themHoacCongDongSku(sp) {
    if (!sp || !sp.item_code) return;
    const cu = nhapState.dong.find((d) => d.item_code === sp.item_code);
    if (cu) {
      const slHienTai = parseInt(cu.qtyRaw, 10);
      cu.qtyRaw = String((Number.isFinite(slHienTai) && slHienTai >= 1 ? slHienTai : 0) + 1);
      dongPopTim();
      veBangVaTongHop();
      toast(`SKU ${sp.item_code} đã có trong phiếu — đã cộng thêm 1 vào dòng hiện tại.`);
      setTimeout(() => {
        const inp = modalNhapEl?.querySelector(`input[data-kho-nhap-qty="${CSS.escape(sp.item_code)}"]`);
        inp?.focus();
      }, 10);
      return;
    }

    nhapState.dong.push({
      item_code: sp.item_code,
      item_name: sp.item_name || sp.item_code,
      stock_uom: sp.stock_uom || "",
      co_bin: Boolean(sp.co_bin),
      actual_qty: sp.co_bin ? Number(sp.actual_qty || 0) : 0,
      hold_active: Boolean(sp.hold_active),
      co_gia_von_can_cu: Boolean(sp.co_gia_von_can_cu),
      gia_von_tham_chieu: sp.gia_von_tham_chieu != null ? Number(sp.gia_von_tham_chieu) : null,
      bat_buoc_don_gia: !sp.co_gia_von_can_cu,
      qtyRaw: "1",
      unitCostRaw: "",
    });
    nhapState.timText = "";
    const oTim = modalNhapEl?.querySelector("[data-kho-nhap-tim]");
    if (oTim) oTim.value = "";
    dongPopTim();
    veBangVaTongHop();
    setTimeout(() => {
      const inp = modalNhapEl?.querySelector(`input[data-kho-nhap-qty="${CSS.escape(sp.item_code)}"]`);
      inp?.focus();
      inp?.select();
    }, 10);
  }

  function tinhTongHopNhap() {
    const soSku = nhapState.dong.length;
    const tapUom = new Set();
    let tongSoLuong = 0;
    let duSoLuong = soSku > 0;
    let tongGiaTri = 0;
    let xacDinhDuGiaTri = soSku > 0;
    let dungGiaHeThong = false;

    for (const d of nhapState.dong) {
      if (d.stock_uom) tapUom.add(d.stock_uom);
      else tapUom.add("__KHAC__");

      const q = /^\d+$/.test(d.qtyRaw.trim()) ? parseInt(d.qtyRaw.trim(), 10) : NaN;
      if (!Number.isFinite(q) || q < 1) {
        duSoLuong = false;
        xacDinhDuGiaTri = false;
        continue;
      }
      tongSoLuong += q;

      const gRaw = d.unitCostRaw.trim();
      if (gRaw !== "") {
        const g = /^\d+$/.test(gRaw) ? parseInt(gRaw, 10) : NaN;
        if (Number.isFinite(g) && g > 0) {
          tongGiaTri += q * g;
        } else {
          xacDinhDuGiaTri = false;
        }
      } else if (d.co_gia_von_can_cu && d.gia_von_tham_chieu != null && Number(d.gia_von_tham_chieu) > 0) {
        tongGiaTri += Math.round(q * Number(d.gia_von_tham_chieu));
        dungGiaHeThong = true;
      } else {
        xacDinhDuGiaTri = false;
      }
    }

    const cungUom = soSku > 0 && tapUom.size === 1 && !tapUom.has("__KHAC__");
    const uomChung = cungUom ? [...tapUom][0] : "";
    return {
      soSku,
      cungUom,
      uomChung,
      duSoLuong,
      tongSoLuong,
      xacDinhDuGiaTri,
      tongGiaTri,
      dungGiaHeThong,
    };
  }

  function veMotDongTinhToan(d) {
    const row = modalNhapEl?.querySelector(`tr[data-kho-nhap-row="${CSS.escape(d.item_code)}"]`);
    if (!row) return;
    const q = /^\d+$/.test(d.qtyRaw.trim()) ? parseInt(d.qtyRaw.trim(), 10) : NaN;
    const duKienEl = row.querySelector("[data-kho-nhap-dukien]");
    const thanhTienEl = row.querySelector("[data-kho-nhap-thanhtien]");
    if (duKienEl) {
      duKienEl.textContent = Number.isFinite(q) && q >= 1
        ? num((d.co_bin ? d.actual_qty : 0) + q)
        : "—";
    }
    if (thanhTienEl) {
      const gRaw = d.unitCostRaw.trim();
      if (!Number.isFinite(q) || q < 1) {
        thanhTienEl.innerHTML = "—";
      } else if (gRaw !== "") {
        const g = /^\d+$/.test(gRaw) ? parseInt(gRaw, 10) : NaN;
        thanhTienEl.innerHTML = Number.isFinite(g) && g > 0 ? `<b>${esc(vnd0(q * g))}</b>` : '<span class="kho-delta--out">Đơn giá không hợp lệ</span>';
      } else if (d.co_gia_von_can_cu && d.gia_von_tham_chieu != null && Number(d.gia_von_tham_chieu) > 0) {
        thanhTienEl.innerHTML = `<span>${esc(vnd0(Math.round(q * Number(d.gia_von_tham_chieu))))}</span><div class="dh-sub">theo đơn giá hệ thống</div>`;
      } else if (d.co_gia_von_can_cu) {
        thanhTienEl.innerHTML = '<span class="hint">Theo đơn giá hệ thống</span>';
      } else {
        thanhTienEl.innerHTML = '<span class="tag tag--duyet">Cần nhập đơn giá</span>';
      }
    }
  }

  function veThanhTongHop() {
    const box = modalNhapEl?.querySelector("[data-kho-nhap-tong]");
    if (!box) return;
    const th = tinhTongHopNhap();
    let slHtml = "—";
    if (th.soSku > 0 && th.duSoLuong) {
      slHtml = th.cungUom
        ? `<b>${num(th.tongSoLuong)} ${esc(th.uomChung)}</b>`
        : '<span class="hint">Khác đơn vị tính giữa các dòng</span>';
    }
    let gtHtml = "—";
    if (th.soSku > 0) {
      gtHtml = th.xacDinhDuGiaTri
        ? `<b>${esc(vnd0(th.tongGiaTri))}</b>${th.dungGiaHeThong ? ' <span class="hint">(gồm dòng theo giá hệ thống)</span>' : ""}`
        : '<span class="hint">Chưa xác định đủ (nhập đơn giá để tính)</span>';
    }
    box.innerHTML = `
      <span>Tổng số SKU: <b>${num(th.soSku)}</b></span>
      <span>Tổng số lượng: ${slHtml}</span>
      <span>Tổng giá trị nhập: ${gtHtml}</span>`;
  }

  function veBangVaTongHop() {
    const khungBang = modalNhapEl?.querySelector("[data-kho-nhap-bang]");
    if (!khungBang) return;
    if (!nhapState.dong.length) {
      khungBang.innerHTML = '<div class="dh-empty"><p class="empty">Chưa có sản phẩm nào trong phiếu. Tìm và chọn sản phẩm ở ô phía trên để thêm dòng nhập kho.</p></div>';
      veThanhTongHop();
      return;
    }

    const rows = nhapState.dong.map((d) => {
      const goiYGia = d.bat_buoc_don_gia
        ? "Bắt buộc nhập (VND)"
        : "Để trống = theo giá hệ thống";
      return `
        <tr data-kho-nhap-row="${esc(d.item_code)}">
          <td>
            <b>${esc(d.item_name)}</b>
            <div class="dh-sub"><code class="sp-code">${esc(d.item_code)}</code> · ĐVT: ${esc(d.stock_uom || "—")}</div>
            ${d.hold_active ? '<div class="dh-sub kho-delta--out">Đang khóa tồn — nhập kho không tự mở khóa</div>' : ""}
            ${d.bat_buoc_don_gia ? '<div class="dh-sub">SKU chưa có đơn giá nhập lịch sử — bắt buộc nhập đơn giá</div>' : ""}
          </td>
          <td class="bang__so mono">${d.co_bin ? num(d.actual_qty) : '<span class="hint">Chưa có Bin</span>'}</td>
          <td>
            <input type="number" min="1" step="1" required
              data-kho-nhap-qty="${esc(d.item_code)}"
              value="${esc(d.qtyRaw)}"
              aria-label="Số lượng nhập ${esc(d.item_code)}"
              ${nhapState.dangGui ? "disabled" : ""}>
          </td>
          <td>
            <input type="number" min="1" step="1"
              data-kho-nhap-cost="${esc(d.item_code)}"
              value="${esc(d.unitCostRaw)}"
              placeholder="${esc(goiYGia)}"
              ${d.bat_buoc_don_gia ? "required" : ""}
              aria-label="Đơn giá nhập VND ${esc(d.item_code)}"
              ${nhapState.dangGui ? "disabled" : ""}>
          </td>
          <td class="bang__so mono"><b data-kho-nhap-dukien="1">—</b></td>
          <td class="bang__so mono" data-kho-nhap-thanhtien="1">—</td>
          <td class="bang__so">
            <button type="button" class="btn btn--sm btn--ghost" data-kho-nhap-xoa="${esc(d.item_code)}"
              aria-label="Xóa dòng ${esc(d.item_code)}"${nhapState.dangGui ? " disabled" : ""}>✕</button>
          </td>
        </tr>`;
    }).join("");

    khungBang.innerHTML = `
      <div class="bang-cuon kho-nhap-bang">
        <table class="bang">
          <thead>
            <tr>
              <th>Sản phẩm</th>
              <th class="bang__so">Tồn hệ thống</th>
              <th>Số lượng nhập *</th>
              <th>Đơn giá nhập (VND)</th>
              <th class="bang__so">Tồn dự kiến</th>
              <th class="bang__so">Thành tiền</th>
              <th class="bang__so">Xóa dòng</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;

    for (const d of nhapState.dong) {
      veMotDongTinhToan(d);
    }
    veThanhTongHop();
  }

  function veModalNhap() {
    const modal = damBaoModalNhap();
    if (!nhapState.mo) return;
    const khoNhap = khoState.mainWarehouse || khoState.warehouse || "WH_MAIN";

    modal.innerHTML = `
      <form class="cong__form">
        <div class="sp-modal__dau">
          <div>
            <h2 class="sp-modal__tieu-de">Tạo phiếu nhập kho</h2>
            <p class="sp-modal__phu">Kho nhập cố định: <b>${esc(khoNhap)}</b> · Thời gian ghi sổ lấy tự động theo máy chủ</p>
          </div>
          <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-kho-nhap-dong="1" aria-label="Đóng hộp thoại">✕</button>
        </div>
        <div class="sp-modal__than">
          ${nhapState.loi ? `<div class="sp-canh-bao sp-canh-bao--do" role="alert">${esc(nhapState.loi)}</div>` : ""}
          <div class="field kho-sku-tim-boc">
            <span>Thêm sản phẩm vào phiếu nhập</span>
            <input type="search" data-kho-nhap-tim="1" data-sp-focus-dau="1"
              value="${esc(nhapState.timText)}"
              placeholder="Tìm theo tên sản phẩm hoặc mã SKU để thêm nhiều mặt hàng…"
              autocomplete="off"${nhapState.dangGui ? " disabled" : ""}>
            <div class="kho-sku-tim-pop" data-kho-nhap-pop="1" hidden></div>
          </div>

          <div data-kho-nhap-bang="1"></div>
          <div class="kho-nhap-tong" data-kho-nhap-tong="1"></div>

          <label class="field">
            <span>Lý do / ghi chú nhập kho *</span>
            <textarea name="ly_do" rows="2" required minlength="3" maxlength="500"
              placeholder="Ví dụ: Nhập lô hàng nhà cung cấp đợt 12/2026 theo biên bản bàn giao…"
              ${nhapState.dangGui ? "disabled" : ""}>${esc(nhapState.lyDo)}</textarea>
          </label>
        </div>
        <div class="sp-modal__chan">
          <button type="button" class="btn btn--sm btn--ghost" data-kho-nhap-dong="1"${nhapState.dangGui ? " disabled" : ""}>Hủy</button>
          <button type="submit" class="btn btn--sm btn--primary"${nhapState.dangGui ? " disabled" : ""}>${nhapState.dangGui ? "Đang lập phiếu nhập…" : "Xác nhận nhập kho"}</button>
        </div>
      </form>`;

    veBangVaTongHop();
  }

  function damBaoModalNhap() {
    if (modalNhapEl) return modalNhapEl;
    const div = document.createElement("div");
    div.id = "khoModalNhapKho";
    div.className = "cong cong--hop sp-modal-hop sp-modal-hop--kho-lon is-off";
    div.setAttribute("role", "dialog");
    div.setAttribute("aria-modal", "true");
    div.setAttribute("aria-label", "Tạo phiếu nhập kho");
    document.body.append(div);
    modalNhapEl = div;

    div.addEventListener("mousedown", (e) => {
      if (nhapState.timDangMo && !e.target.closest(".kho-sku-tim-boc")) {
        dongPopTim();
      }
    });

    div.addEventListener("focusin", (e) => {
      if (e.target.matches("[data-kho-nhap-tim]") && !nhapState.dangGui) {
        nhapState.timDangMo = true;
        timSanPhamChoNhap(e.target.value || "");
      }
    });

    div.addEventListener("input", (e) => {
      if (e.target.matches("[data-kho-nhap-tim]")) {
        nhapState.timText = e.target.value || "";
        nhapState.timDangMo = true;
        clearTimeout(nhapState.timTimer);
        nhapState.timTimer = setTimeout(() => timSanPhamChoNhap(nhapState.timText), 200);
        return;
      }
      if (e.target.matches("[data-kho-nhap-qty]")) {
        const sku = e.target.dataset.khoNhapQty;
        const d = nhapState.dong.find((x) => x.item_code === sku);
        if (d) {
          d.qtyRaw = e.target.value || "";
          veMotDongTinhToan(d);
          veThanhTongHop();
        }
        return;
      }
      if (e.target.matches("[data-kho-nhap-cost]")) {
        const sku = e.target.dataset.khoNhapCost;
        const d = nhapState.dong.find((x) => x.item_code === sku);
        if (d) {
          d.unitCostRaw = e.target.value || "";
          veMotDongTinhToan(d);
          veThanhTongHop();
        }
        return;
      }
      if (e.target.name === "ly_do") {
        nhapState.lyDo = e.target.value || "";
      }
    });

    div.addEventListener("click", (e) => {
      if (e.target === div || e.target.closest("[data-kho-nhap-dong]")) {
        if (!nhapState.dangGui) dongModalNhap(true);
        return;
      }
      const btnChon = e.target.closest("[data-kho-nhap-chon]");
      if (btnChon) {
        const sku = btnChon.dataset.khoNhapChon;
        const sp = nhapState.dsGoiY.find((x) => x.item_code === sku);
        if (sp) themHoacCongDongSku(sp);
        return;
      }
      const btnXoa = e.target.closest("[data-kho-nhap-xoa]");
      if (btnXoa) {
        const sku = btnXoa.dataset.khoNhapXoa;
        nhapState.dong = nhapState.dong.filter((x) => x.item_code !== sku);
        veBangVaTongHop();
      }
    });

    div.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (nhapState.dangGui) return;
      if (!coQuyen("kho.sua")) {
        toast("Tài khoản không có quyền lập phiếu nhập kho (kho.sua).", true);
        return;
      }

      const lenhTreoCu = khoTimLenhTreoTheoLoai("stock_receipt");
      if (lenhTreoCu && lenhTreoCu.indeterminate) {
        nhapState.loi = "Đang có một phiếu nhập kho chưa rõ kết quả từ ERPNext. Vui lòng đối soát giao dịch ở thanh cảnh báo trước khi tạo phiếu mới.";
        veModalNhap();
        return;
      }

      if (!nhapState.dong.length) {
        nhapState.loi = "Vui lòng chọn ít nhất 1 sản phẩm vào phiếu nhập kho.";
        veModalNhap();
        return;
      }

      const lyDoSach = (nhapState.lyDo || "").trim();
      if (lyDoSach.length < 3) {
        nhapState.loi = "Vui lòng nhập lý do / ghi chú nguồn nhập kho (tối thiểu 3 ký tự).";
        veModalNhap();
        return;
      }

      const itemsPayload = [];
      for (const d of nhapState.dong) {
        const qStr = (d.qtyRaw || "").trim();
        if (!/^\d+$/.test(qStr) || parseInt(qStr, 10) < 1) {
          nhapState.loi = `Số lượng nhập của SKU ${d.item_code} phải là số nguyên dương (từ 1 trở lên).`;
          veModalNhap();
          return;
        }
        const qtyInt = parseInt(qStr, 10);
        const cStr = (d.unitCostRaw || "").trim();
        let unitCost = null;
        if (cStr !== "") {
          if (!/^\d+$/.test(cStr) || parseInt(cStr, 10) < 1) {
            nhapState.loi = `Đơn giá nhập của SKU ${d.item_code} phải là số nguyên dương (VND), không gán giá bằng 0.`;
            veModalNhap();
            return;
          }
          unitCost = parseInt(cStr, 10);
        } else if (d.bat_buoc_don_gia) {
          nhapState.loi = `SKU ${d.item_code} chưa có đơn giá nhập lịch sử trên ERPNext — vui lòng nhập Đơn giá nhập (VND).`;
          veModalNhap();
          return;
        }

        const itemRow = { item_code: d.item_code, qty: qtyInt };
        if (unitCost !== null) itemRow.unit_cost_vnd = unitCost;
        itemsPayload.push(itemRow);
      }

      if (!nhapState.idempotencyKey) {
        nhapState.idempotencyKey = khoTaoKhoaChongTrung("nhap");
      }
      const idemKey = nhapState.idempotencyKey;
      nhapState.dangGui = true;
      nhapState.loi = "";
      veModalNhap();

      khoLuuThamChieuLenhTruocKhiGui({
        idempotency_key: idemKey,
        command_type: "stock_receipt",
        item_code: itemsPayload.length === 1 ? itemsPayload[0].item_code : `${itemsPayload.length} SKU`,
        nhan: `Phiếu nhập kho (${itemsPayload.length} SKU)`,
      });

      try {
        const kq = await api("/kho-quan-tri/nhap-kho", {
          method: "POST",
          body: JSON.stringify({
            idempotency_key: idemKey,
            ly_do: lyDoSach,
            items: itemsPayload,
          }),
        });
        khoXoaThamChieuLenh(idemKey);
        const coHold = nhapState.dong.some((x) => x.hold_active);
        await Promise.all([
          loadKho({ imLang: true }),
          typeof window.khoLamMoiChiTietNeuDangMo === "function"
            ? window.khoLamMoiChiTietNeuDangMo()
            : Promise.resolve(),
        ]);
        nhapState.dangGui = false;
        dongModalNhap(false);
        toast(
          `Đã lập phiếu nhập kho${kq?.stock_entry ? " " + kq.stock_entry : ""} (${itemsPayload.length} SKU).` +
          (coHold ? " Lưu ý: SKU đang khóa tồn vẫn giữ khóa cho tới khi kiểm kê lại & mở khóa." : "")
        );
      } catch (err) {
        nhapState.dangGui = false;
        const ct = err?.chi_tiet || {};
        if (err?.ma === 504 || ct.trang_thai_giao_dich === "chua_ro_ket_qua" || !err?.ma) {
          khoDanhDauLenhChuaRoKetQua(idemKey, err.message || "Quá thời gian chờ phản hồi khi lập phiếu nhập kho.");
          nhapState.loi = "Quá thời gian chờ phản hồi từ ERPNext. Giữ nguyên giao dịch hiện tại để đối soát ở thanh cảnh báo, không gửi tạo phiếu mới.";
          veModalNhap();
          return;
        }

        khoXoaThamChieuLenh(idemKey);
        nhapState.idempotencyKey = khoTaoKhoaChongTrung("nhap");
        if (String(ct.ma_loi || "") === "VALUATION_RATE_REQUIRED") {
          const skuThieu = ct.chi_tiet?.item_code || "";
          if (skuThieu) {
            const dongThieu = nhapState.dong.find((x) => x.item_code === skuThieu);
            if (dongThieu) dongThieu.bat_buoc_don_gia = true;
          } else {
            nhapState.dong.forEach((x) => { if (!x.co_gia_von_can_cu) x.bat_buoc_don_gia = true; });
          }
        }
        nhapState.loi = err.message || "Không thể lập phiếu nhập kho.";
        veModalNhap();
      }
    });

    return div;
  }

  function dongModalNhap(traFocus = true) {
    nhapState.mo = false;
    nhapState.timDangMo = false;
    if (modalNhapEl && !modalNhapEl.classList.contains("is-off")) {
      window.spDongModalLop(modalNhapEl, traFocus);
      modalNhapEl.innerHTML = "";
    }
  }

  window.khoMoModalNhapKho = async function khoMoModalNhapKho({ itemCode = "", spGoiY = null, triggerEl = null } = {}) {
    if (!coQuyen("kho.sua")) {
      toast("Tài khoản không có quyền lập phiếu nhập kho (kho.sua).", true);
      return;
    }
    const modal = damBaoModalNhap();
    nhapState.mo = true;
    nhapState.idempotencyKey = khoTaoKhoaChongTrung("nhap");
    nhapState.dangGui = false;
    nhapState.loi = "";
    nhapState.lyDo = "";
    nhapState.dong = [];
    nhapState.timText = "";
    nhapState.timDangMo = false;
    nhapState.dsGoiY = [...(khoState.items || [])].slice(0, 25);

    veModalNhap();
    if (modal.classList.contains("is-off")) {
      window.spMoModalLop(modal, {
        triggerEl,
        onClose: () => {
          nhapState.mo = false;
          nhapState.timDangMo = false;
        },
        truocKhiEscape: () => {
          if (nhapState.timDangMo) {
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
        if (sp && nhapState.mo) {
          themHoacCongDongSku(sp);
        }
      } catch { /* giữ form trống để người dùng tìm chọn */ }
    }
  };

  window.khoDongModalNhap = dongModalNhap;
})();
