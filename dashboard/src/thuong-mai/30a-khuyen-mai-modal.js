/* ---------------- WP-CM-07: Modal Khuyến mãi tinh gọn & Accordion Điều kiện nâng cao (Mục 4) ---------------- */

(function () {
  window.kmKhoiTaoModalKhuyenMai = function kmKhoiTaoModalKhuyenMai({
    kmState,
    damBaoBoChon,
    veBang,
    taiDanhSachKhuyenMai,
  }) {
    let modalEl = document.getElementById("kmModalKhuyenMai");
    if (!modalEl) {
      modalEl = document.createElement("div");
      modalEl.id = "kmModalKhuyenMai";
      modalEl.className = "cong cong--hop sp-modal-hop is-off";
      modalEl.setAttribute("role", "dialog");
      modalEl.setAttribute("aria-modal", "true");
      modalEl.setAttribute("aria-label", "Chương trình khuyến mãi");
      document.body.append(modalEl);
    }

    function dongModal(traFocus = true) {
      if (!kmState.modal.mo && modalEl.classList.contains("is-off")) return;
      kmState.modal.mo = false;
      kmState.modal.maDangMo = "";
      kmState.modal.canhBao = null;
      kmState.modal.ketQuaBaoGia = null;
      window.spDongModalLop(modalEl, traFocus);
      modalEl.innerHTML = "";
      veBang();
    }

    function veCanhBaoModal() {
      const cb = kmState.modal.canhBao;
      if (!cb || !cb.chu) return "";
      const lop = cb.muc === "do" ? "sp-canh-bao--do" : cb.muc === "xanh" ? "sp-canh-bao--xanh" : "sp-canh-bao--vang";
      const nutDoiSoat = cb.canDoiSoat && kmState.modal.idemKeyHienTai
        ? `<div><button type="button" class="btn btn--sm btn--primary" data-km-doi-soat="${esc(kmState.modal.idemKeyHienTai)}">Kiểm tra lại kết quả lưu</button></div>`
        : "";
      return `<div class="sp-canh-bao ${lop}" role="alert"><span>${esc(cb.chu)}</span>${nutDoiSoat}</div>`;
    }

    function veBoChonDoiTuong(scope) {
      if (scope !== "item" && scope !== "category") return "";
      const laItem = scope === "item";
      const tapChon = laItem ? kmState.modal.chonItems : kmState.modal.chonGroups;
      const tk = (kmState.modal.tuKhoaDoiTuong || "").trim().toLowerCase();
      const nguon = laItem
        ? (kmState.boChon.items || []).map((it) => ({ val: String(it.item_code), nhan: `${it.item_code} — ${it.item_name || it.item_code}` }))
        : (kmState.boChon.item_groups || []).map((g) => ({ val: String(g.name), nhan: `${g.item_group_name || g.name}${Number(g.is_group || 0) === 1 ? " (nhóm)" : ""}` }));

      const dsLoc = nguon.filter((m) => !tk || m.nhan.toLowerCase().includes(tk)).slice(0, 80);
      const tags = [...tapChon].map((v) => `
        <span class="tag tag--plain">
          <span>${esc(v)}</span>
          <button type="button" class="btn btn--sm btn--ghost" data-km-go-muc="${esc(v)}" aria-label="Bỏ chọn ${esc(v)}">✕</button>
        </span>`).join("");

      const dsHtml = dsLoc.map((m) => `
        <label class="sp-da-chon__muc">
          <input type="checkbox" data-km-chon-muc="${esc(m.val)}"${tapChon.has(m.val) ? " checked" : ""}>
          <span>${esc(m.nhan)}</span>
        </label>`).join("");

      return `
        <div class="field">
          <span>${laItem ? "Chọn sản phẩm áp dụng *" : "Chọn danh mục áp dụng *"} (${tapChon.size} đã chọn)</span>
          <div class="sp-da-chon">
            ${tags ? `<div class="sp-da-chon__tags">${tags}</div>` : '<span class="hint" style="margin:0">Chưa chọn đối tượng nào</span>'}
            <input type="search" class="sp-da-chon__tim" value="${esc(kmState.modal.tuKhoaDoiTuong || "")}"
              placeholder="${laItem ? "Tìm nhanh theo mã SKU hoặc tên sản phẩm…" : "Tìm nhanh theo tên danh mục…"}">
            <div class="sp-da-chon__ds">${dsHtml || '<span class="hint" style="margin:0">Không có mục nào khớp từ khóa</span>'}</div>
          </div>
        </div>`;
    }

    function demSoDieuKienNangCao(form) {
      if (!form) return 0;
      const discountType = form.querySelector('select[name="discount_type"]')?.value || "percent";
      let dem = 0;
      for (const cb of form.querySelectorAll("[data-km-dk-check]")) {
        if (!cb.checked) continue;
        if (cb.dataset.kmDkCheck === "max_discount" && discountType !== "percent") continue;
        dem += 1;
      }
      return dem;
    }

    function capNhatHuyHieuNangCao(form) {
      if (!form) return;
      const dem = demSoDieuKienNangCao(form);
      const badgeEl = form.querySelector("[data-km-dem-nang-cao]");
      if (!badgeEl) return;
      if (dem > 0) {
        badgeEl.className = "tag tag--auto";
        badgeEl.textContent = `${dem} điều kiện đang áp dụng`;
      } else {
        badgeEl.className = "tag tag--plain";
        badgeEl.textContent = "Tùy chọn";
      }
    }

    function datTrangThaiMoNangCao(form, mo) {
      kmState.modal.moNangCao = Boolean(mo);
      const hop = form?.querySelector(".km-nang-cao");
      const nut = form?.querySelector("[data-km-toggle-nang-cao]");
      const than = form?.querySelector(".km-nang-cao__than");
      if (!hop || !nut || !than) return;
      hop.classList.toggle("is-open", kmState.modal.moNangCao);
      nut.setAttribute("aria-expanded", String(kmState.modal.moNangCao));
      than.hidden = !kmState.modal.moNangCao;
    }

    function capNhatTruongPhuThuocTrongForm(form) {
      if (!form) return;
      const policyType = form.querySelector('select[name="policy_type"]')?.value || "voucher";
      const discountType = form.querySelector('select[name="discount_type"]')?.value || "percent";
      const scope = form.querySelector('select[name="discount_scope"]')?.value || "order";

      const oVoucherWrap = form.querySelector(".km-wrap-voucher");
      if (oVoucherWrap) {
        oVoucherWrap.hidden = policyType !== "voucher";
        const inp = oVoucherWrap.querySelector("input");
        if (inp) inp.required = policyType === "voucher";
      }

      const nhanGiaTri = form.querySelector("[data-km-nhan-gia-tri]");
      const oGiaTri = form.querySelector('input[name="discount_value"]');
      if (nhanGiaTri) nhanGiaTri.textContent = discountType === "percent" ? "Giá trị giảm (%) *" : "Giá trị giảm (VND) *";
      if (oGiaTri) {
        oGiaTri.placeholder = discountType === "percent" ? "Ví dụ: 10" : "Ví dụ: 50000";
        oGiaTri.max = discountType === "percent" ? "100" : "";
      }

      const dongMax = form.querySelector(".km-dk-dong--max");
      if (dongMax) dongMax.hidden = discountType !== "percent";

      const doiTuongWrap = form.querySelector(".km-wrap-doi-tuong");
      if (doiTuongWrap) {
        const coDoiTuong = scope === "item" || scope === "category";
        doiTuongWrap.hidden = !coDoiTuong;
        doiTuongWrap.innerHTML = coDoiTuong ? veBoChonDoiTuong(scope) : "";
      }

      capNhatHuyHieuNangCao(form);
    }

    function veDongDieuKien({ ma, nhan, tenInput, giaTri, buoc = "1", goiY = "", an = false }) {
      const soVal = Number(giaTri || 0);
      const daBat = soVal > 0;
      return `
        <div class="km-dk-dong${ma === "max_discount" ? " km-dk-dong--max" : ""}"${an ? " hidden" : ""}>
          <label class="km-dk-check">
            <input type="checkbox" data-km-dk-check="${esc(ma)}"${daBat ? " checked" : ""}>
            <span>${esc(nhan)}</span>
          </label>
          <div class="km-dk-nhap" data-km-dk-wrap="${esc(ma)}"${daBat ? "" : " hidden"}>
            <input type="number" name="${esc(tenInput)}" min="1" step="${esc(buoc)}"
              value="${daBat ? esc(String(soVal)) : ""}" placeholder="${esc(goiY)}">
          </div>
        </div>`;
    }

    function veModal(triggerEl = null) {
      if (!kmState.modal.mo) {
        dongModal(false);
        return;
      }
      const cheDo = kmState.modal.cheDo;
      const p = kmState.modal.duLieu || {};
      const coSua = coQuyen("khuyen_mai.sua") && kmState.sanSangGhi;

      if (cheDo === "xem") {
        const dangBat = Boolean(p.dang_bat);
        const doiTuongText = p.discount_scope === "item"
          ? ((p.applicable_items || []).join(", ") || "—")
          : p.discount_scope === "category"
            ? ((p.applicable_categories || []).join(", ") || "—")
            : "Tất cả sản phẩm hợp lệ trong đơn hàng";

        const kqBg = kmState.modal.ketQuaBaoGia;
        let htmlBg = "";
        if (kqBg) {
          const q = kqBg.quote || kqBg;
          const promo = q.promotion_applied || q.applied_promotion || null;
          htmlBg = `<div class="sp-canh-bao sp-canh-bao--xanh">
            <b>Kết quả tính thử đơn hàng:</b>
            <span>Tạm tính: <b>${esc(vnd0(q.subtotal_vnd ?? q.items_subtotal_vnd ?? 0))}</b> · Giảm giá: <b>${esc(vnd0(q.discount_vnd ?? q.total_discount_vnd ?? 0))}</b> · Khách thanh toán: <b>${esc(vnd0(q.grand_total_vnd ?? 0))}</b></span>
            ${promo ? `<span class="dh-sub">Chương trình được áp dụng: <code class="sp-code">${esc(promo.policy_code || promo)}</code></span>` : `<span class="dh-sub">${esc(q.voucher_rejection_reason || "Giỏ hàng thử chưa thỏa điều kiện nhận ưu đãi này")}</span>`}
          </div>`;
        }

        const dsSpThu = (kmState.boChon.items || []).slice(0, 60).map((it) =>
          `<option value="${esc(it.item_code)}">${esc(it.item_code)} — ${esc(it.item_name || "")}</option>`
        ).join("");

        modalEl.innerHTML = `
          <div class="cong__form">
            <div class="sp-modal__dau">
              <div>
                <h2 class="sp-modal__tieu-de">${esc(p.title || p.policy_code)}</h2>
                <p class="sp-modal__phu">Mã chương trình: <code class="sp-code">${esc(p.policy_code)}</code> · Đã dùng ${esc(num(p.used_count || 0))} lượt</p>
              </div>
              <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-km-dong-modal="1" aria-label="Đóng hộp thoại">✕</button>
            </div>
            <div class="sp-modal__than">
              ${veCanhBaoModal()}
              <dl class="sp-dl">
                <dt>Trạng thái</dt><dd>${window.kmVeTrangThai(p)}</dd>
                <dt>Hình thức áp dụng</dt><dd>${window.kmVeHinhThuc(p)}</dd>
                <dt>Mức giảm</dt><dd>${window.kmVeMucGiam(p)}</dd>
                <dt>Phạm vi áp dụng</dt><dd>${esc(window.KM_NHAN_PHAM_VI[p.discount_scope] || p.discount_scope)}<div class="dh-sub">${esc(doiTuongText)}</div></dd>
                <dt>Thời gian hiệu lực</dt><dd>Từ ${esc(window.kmHienThiMocVn(p.valid_from))} · Đến ${esc(window.kmHienThiMocVn(p.valid_upto))}</dd>
                <dt>Đơn hàng tối thiểu</dt><dd>${Number(p.min_order_amount_vnd || 0) > 0 ? esc(vnd0(p.min_order_amount_vnd)) : "Không giới hạn"}</dd>
                <dt>Số lượng tối thiểu</dt><dd>${Number(p.min_item_qty || 0) > 0 ? esc(num(p.min_item_qty)) : "Không giới hạn"}</dd>
                <dt>Giới hạn lượt dùng</dt><dd>${window.kmVeLuotDung(p)}</dd>
                <dt>Thứ tự ưu tiên</dt><dd>${esc(String(p.priority ?? 100))}</dd>
              </dl>

              <div class="sp-phan-nhom">
                <h3 class="sp-phan-nhom__tieu-de">Thử tính mức giảm trên đơn hàng</h3>
                <div class="sp-luoi-2">
                  <label class="field">
                    <span>Sản phẩm thử</span>
                    <select class="km-thu-sku">${dsSpThu || '<option value="">Chưa có sản phẩm</option>'}</select>
                  </label>
                  <label class="field">
                    <span>Số lượng mua</span>
                    <input type="number" class="km-thu-qty" min="1" step="1" value="1">
                  </label>
                </div>
                <div class="sp-toolbar__phai">
                  <button type="button" class="btn btn--sm" data-km-thu-bao-gia="1">Tính thử mức giảm</button>
                </div>
                ${htmlBg}
              </div>
            </div>
            <div class="sp-modal__chan">
              ${coSua ? `<button type="button" class="btn btn--sm ${dangBat ? "btn--halt" : "btn--go"}" data-km-doi-tt="${dangBat ? "paused" : "active"}">${dangBat ? "Tạm dừng" : "Kích hoạt"}</button>` : ""}
              ${coSua ? `<button type="button" class="btn btn--sm btn--primary" data-km-sua="1">Chỉnh sửa</button>` : ""}
            </div>
          </div>`;
      } else {
        const laTao = cheDo === "tao";
        const daCoLuotDung = !laTao && Number(p.used_count || 0) > 0;
        const loaiCs = p.policy_type || "voucher";
        const loaiGiam = p.discount_type || "percent";
        const phamVi = p.discount_scope || "order";
        const ttQuanTri = p.trang_thai_quan_tri || p.status || "active";
        const phuTrangThaiSua = !laTao && ttQuanTri !== "active"
          ? ` · Đang ở trạng thái ${ttQuanTri === "draft" ? "Bản nháp" : "Tạm dừng"} (lưu thay đổi sẽ giữ nguyên trạng thái này)`
          : "";

        modalEl.innerHTML = `
          <form class="cong__form km-form-chinh">
            <div class="sp-modal__dau">
              <div>
                <h2 class="sp-modal__tieu-de">${laTao ? "Tạo chương trình khuyến mãi" : "Chỉnh sửa chương trình khuyến mãi"}</h2>
                ${!laTao ? `<p class="sp-modal__phu">Mã chương trình: <code class="sp-code">${esc(p.policy_code)}</code>${esc(phuTrangThaiSua)}</p>` : ""}
              </div>
              <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-km-dong-modal="1" aria-label="Đóng hộp thoại">✕</button>
            </div>
            <div class="sp-modal__than">
              ${veCanhBaoModal()}

              <label class="field">
                <span>Tên chương trình *</span>
                <input name="title" data-sp-focus-dau="1" value="${esc(p.title || "")}" required maxlength="255" placeholder="Ví dụ: Ưu đãi chăm sóc da mùa hè">
              </label>

              <div class="sp-luoi-2">
                <label class="field">
                  <span>Hình thức áp dụng *</span>
                  <select name="policy_type" ${daCoLuotDung && loaiCs === "voucher" ? "disabled" : ""}>
                    <option value="voucher"${loaiCs === "voucher" ? " selected" : ""}>Mã giảm giá</option>
                    <option value="auto"${loaiCs === "auto" ? " selected" : ""}>Tự động áp dụng</option>
                  </select>
                </label>
                <label class="field km-wrap-voucher"${loaiCs !== "voucher" ? " hidden" : ""}>
                  <span>Mã giảm giá *</span>
                  <input name="voucher_code" value="${esc(p.voucher_code || "")}" ${loaiCs === "voucher" ? "required" : ""} ${daCoLuotDung && p.voucher_code ? "disabled" : ""} maxlength="41" placeholder="Ví dụ: BLANICA50K">
                </label>
              </div>

              <div class="sp-luoi-2">
                <label class="field">
                  <span>Loại giảm giá *</span>
                  <select name="discount_type">
                    <option value="percent"${loaiGiam === "percent" ? " selected" : ""}>Phần trăm</option>
                    <option value="fixed"${loaiGiam === "fixed" ? " selected" : ""}>Số tiền cố định</option>
                  </select>
                </label>
                <label class="field">
                  <span data-km-nhan-gia-tri="1">${loaiGiam === "percent" ? "Giá trị giảm (%) *" : "Giá trị giảm (VND) *"}</span>
                  <input type="number" name="discount_value" min="1" ${loaiGiam === "percent" ? 'max="100"' : ""} step="any" required
                    value="${p.discount_value != null ? esc(String(p.discount_value)) : ""}"
                    placeholder="${loaiGiam === "percent" ? "Ví dụ: 10" : "Ví dụ: 50000"}">
                </label>
              </div>

              <label class="field">
                <span>Phạm vi áp dụng *</span>
                <select name="discount_scope">
                  <option value="order"${phamVi === "order" ? " selected" : ""}>Toàn đơn hàng</option>
                  <option value="item"${phamVi === "item" ? " selected" : ""}>Sản phẩm được chọn</option>
                  <option value="category"${phamVi === "category" ? " selected" : ""}>Danh mục được chọn</option>
                </select>
              </label>

              <div class="km-wrap-doi-tuong"${phamVi === "item" || phamVi === "category" ? "" : " hidden"}>
                ${veBoChonDoiTuong(phamVi)}
              </div>

              <div class="sp-luoi-2">
                <label class="field">
                  <span>Thời điểm bắt đầu</span>
                  <input type="datetime-local" name="valid_from" value="${esc(window.kmSangDatetimeLocal(p.valid_from))}">
                </label>
                <label class="field">
                  <span>Thời điểm kết thúc</span>
                  <input type="datetime-local" name="valid_upto" value="${esc(window.kmSangDatetimeLocal(p.valid_upto))}">
                </label>
              </div>

              <div class="km-nang-cao${kmState.modal.moNangCao ? " is-open" : ""}">
                <button type="button" class="km-nang-cao__nut" data-km-toggle-nang-cao="1" aria-expanded="${String(kmState.modal.moNangCao)}">
                  <span class="km-nang-cao__trai">
                    <svg class="km-nang-cao__mui" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="9 18 15 12 9 6"/></svg>
                    <span>Điều kiện nâng cao</span>
                  </span>
                  <span class="tag tag--plain" data-km-dem-nang-cao="1">Tùy chọn</span>
                </button>
                <div class="km-nang-cao__than"${kmState.modal.moNangCao ? "" : " hidden"}>
                  ${veDongDieuKien({ ma: "min_order", nhan: "Giá trị đơn hàng tối thiểu (VND)", tenInput: "min_order_amount_vnd", giaTri: p.min_order_amount_vnd, goiY: "Ví dụ: 300000" })}
                  ${veDongDieuKien({ ma: "min_qty", nhan: "Số lượng mua tối thiểu", tenInput: "min_item_qty", giaTri: p.min_item_qty, buoc: "any", goiY: "Ví dụ: 2" })}
                  ${veDongDieuKien({ ma: "max_discount", nhan: "Mức giảm tối đa (VND)", tenInput: "max_discount_vnd", giaTri: p.max_discount_vnd, goiY: "Ví dụ: 50000", an: loaiGiam !== "percent" })}
                  ${veDongDieuKien({ ma: "max_total", nhan: "Giới hạn tổng lượt sử dụng", tenInput: "max_total_uses", giaTri: p.max_total_uses, goiY: "Ví dụ: 100" })}
                  ${veDongDieuKien({ ma: "max_cust", nhan: "Giới hạn lượt sử dụng mỗi khách hàng", tenInput: "max_per_customer", giaTri: p.max_per_customer, goiY: "Ví dụ: 1" })}

                  <div class="km-ky-thuat sp-luoi-2">
                    <label class="field">
                      <span>Thứ tự ưu tiên <em class="hint">(số nhỏ ưu tiên trước)</em></span>
                      <input type="number" name="priority" min="0" step="1" value="${esc(String(p.priority ?? 100))}">
                    </label>
                    <label class="field">
                      <span>Mã chương trình <em class="hint">${laTao ? "(tự tạo nếu để trống)" : "(cố định)"}</em></span>
                      <input name="policy_code" value="${esc(p.policy_code || "")}" ${laTao ? "" : "disabled"} maxlength="81" placeholder="Tự động tạo mã duy nhất">
                    </label>
                  </div>
                </div>
              </div>
            </div>
            <div class="sp-modal__chan">
              ${!laTao ? `<button type="button" class="btn btn--sm btn--ghost" data-km-quay-xem="${esc(p.policy_code)}">Hủy</button>` : `<button type="button" class="btn btn--sm btn--ghost" data-km-dong-modal="1">Hủy</button>`}
              <button type="submit" class="btn btn--sm btn--primary">${laTao ? "Tạo khuyến mãi" : "Lưu thay đổi"}</button>
            </div>
          </form>`;

        capNhatHuyHieuNangCao(modalEl.querySelector(".km-form-chinh"));
      }

      if (modalEl.classList.contains("is-off")) {
        window.spMoModalLop(modalEl, {
          triggerEl,
          onClose: () => {
            kmState.modal.mo = false;
            kmState.modal.maDangMo = "";
            kmState.modal.ketQuaBaoGia = null;
            veBang();
          },
        });
      }
    }

    async function moXemKhuyenMai(policyCode, canhBao = null, triggerEl = null) {
      kmState.modal.mo = true;
      kmState.modal.cheDo = "xem";
      kmState.modal.maDangMo = policyCode;
      kmState.modal.canhBao = canhBao;
      kmState.modal.ketQuaBaoGia = null;
      modalEl.innerHTML = `<div class="cong__form"><div class="sp-modal__than"><p class="empty">Đang tải thông tin ${esc(policyCode)}…</p></div></div>`;
      if (modalEl.classList.contains("is-off")) {
        window.spMoModalLop(modalEl, { triggerEl, onClose: () => { kmState.modal.mo = false; kmState.modal.maDangMo = ""; veBang(); } });
      }
      veBang();
      try {
        await damBaoBoChon(false);
        const kq = await api(`/khuyen-mai-quan-tri/${encodeURIComponent(policyCode)}`);
        const pol = kq.policy;
        kmState.modal.duLieu = pol;
        kmState.modal.chonItems = new Set(pol.applicable_items || []);
        kmState.modal.chonGroups = new Set(pol.applicable_categories || []);
        veModal();
      } catch (err) {
        const pt = window.spPhanTichLoiERP(err);
        modalEl.innerHTML = `
          <div class="cong__form">
            <div class="sp-modal__dau">
              <h2 class="sp-modal__tieu-de">${esc(pt.tieuDe)}</h2>
              <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-km-dong-modal="1" aria-label="Đóng">✕</button>
            </div>
            <div class="sp-modal__than">
              <div class="sp-canh-bao ${pt.muc === "vang" ? "sp-canh-bao--vang" : "sp-canh-bao--do"}" role="alert"><span>${esc(pt.thongDiep)}</span></div>
            </div>
          </div>`;
      }
    }

    async function moTaoMoi(triggerEl = null) {
      try {
        await damBaoBoChon(false);
      } catch (err) {
        const pt = window.spPhanTichLoiERP(err);
        toast(pt.thongDiep, true);
        return;
      }
      kmState.modal = {
        mo: true,
        cheDo: "tao",
        maDangMo: "",
        duLieu: {
          policy_type: "voucher",
          discount_type: "percent",
          discount_scope: "order",
          max_discount_vnd: 0,
          min_order_amount_vnd: 0,
          min_item_qty: 0,
          max_total_uses: 0,
          max_per_customer: 0,
          priority: 100,
          status: "active",
        },
        idemKeyHienTai: window.kmSinhIdemKey("km-create"),
        canhBao: null,
        chonItems: new Set(),
        chonGroups: new Set(),
        tuKhoaDoiTuong: "",
        moNangCao: false,
        ketQuaBaoGia: null,
      };
      veBang();
      veModal(triggerEl);
    }

    function polCoDieuKienNangCao(pol) {
      return Boolean(
        Number(pol?.min_order_amount_vnd || 0) > 0
        || Number(pol?.min_item_qty || 0) > 0
        || (pol?.discount_type === "percent" && Number(pol?.max_discount_vnd || 0) > 0)
        || Number(pol?.max_total_uses || 0) > 0
        || Number(pol?.max_per_customer || 0) > 0
      );
    }

    if (!modalEl._daGanSuKienKm) {
      modalEl._daGanSuKienKm = true;

      modalEl.addEventListener("change", (e) => {
        const form = e.target.closest(".km-form-chinh");
        if (!form) return;
        if (["policy_type", "discount_type", "discount_scope"].includes(e.target.name)) {
          kmState.modal.idemKeyHienTai = window.kmSinhIdemKey("km-form");
          capNhatTruongPhuThuocTrongForm(form);
          return;
        }
        const cbDk = e.target.closest("[data-km-dk-check]");
        if (cbDk) {
          const ma = cbDk.dataset.kmDkCheck;
          const wrap = form.querySelector(`[data-km-dk-wrap="${CSS.escape(ma)}"]`);
          if (wrap) {
            wrap.hidden = !cbDk.checked;
            const inp = wrap.querySelector("input");
            if (cbDk.checked && inp) setTimeout(() => inp.focus(), 0);
          }
          kmState.modal.idemKeyHienTai = window.kmSinhIdemKey("km-form");
          capNhatHuyHieuNangCao(form);
          return;
        }
        const oChon = e.target.closest("[data-km-chon-muc]");
        if (oChon) {
          const scope = form.querySelector('select[name="discount_scope"]')?.value || "order";
          const tap = scope === "item" ? kmState.modal.chonItems : kmState.modal.chonGroups;
          const val = oChon.dataset.kmChonMuc;
          if (oChon.checked) tap.add(val);
          else tap.delete(val);
          kmState.modal.idemKeyHienTai = window.kmSinhIdemKey("km-form");
          const wrap = form.querySelector(".km-wrap-doi-tuong");
          if (wrap) wrap.innerHTML = veBoChonDoiTuong(scope);
          return;
        }
        kmState.modal.idemKeyHienTai = window.kmSinhIdemKey("km-form");
      });

      modalEl.addEventListener("input", (e) => {
        if (e.target.classList.contains("sp-da-chon__tim")) {
          kmState.modal.tuKhoaDoiTuong = e.target.value || "";
          const form = e.target.closest(".km-form-chinh");
          const scope = form?.querySelector('select[name="discount_scope"]')?.value || "order";
          const wrap = form?.querySelector(".km-wrap-doi-tuong");
          if (wrap) {
            const viTri = e.target.selectionStart || kmState.modal.tuKhoaDoiTuong.length;
            wrap.innerHTML = veBoChonDoiTuong(scope);
            const oMoi = wrap.querySelector(".sp-da-chon__tim");
            if (oMoi) {
              oMoi.focus();
              oMoi.setSelectionRange(viTri, viTri);
            }
          }
          return;
        }
        if (e.target.closest(".km-form-chinh")) kmState.modal.idemKeyHienTai = window.kmSinhIdemKey("km-form");
      });

      modalEl.addEventListener("click", async (e) => {
        if (e.target === modalEl || e.target.closest("[data-km-dong-modal]")) {
          dongModal(true);
          return;
        }
        const btnAcc = e.target.closest("[data-km-toggle-nang-cao]");
        if (btnAcc) {
          datTrangThaiMoNangCao(btnAcc.closest(".km-form-chinh"), !kmState.modal.moNangCao);
          return;
        }
        const btnQuayXem = e.target.closest("[data-km-quay-xem]");
        if (btnQuayXem) {
          await moXemKhuyenMai(btnQuayXem.dataset.kmQuayXem);
          return;
        }
        if (e.target.closest("[data-km-sua]")) {
          const pol = kmState.modal.duLieu || {};
          kmState.modal.cheDo = "sua";
          kmState.modal.canhBao = null;
          kmState.modal.idemKeyHienTai = window.kmSinhIdemKey("km-update");
          kmState.modal.chonItems = new Set(pol.applicable_items || []);
          kmState.modal.chonGroups = new Set(pol.applicable_categories || []);
          kmState.modal.tuKhoaDoiTuong = "";
          kmState.modal.moNangCao = polCoDieuKienNangCao(pol);
          veModal();
          return;
        }
        const btnGoMuc = e.target.closest("[data-km-go-muc]");
        if (btnGoMuc) {
          const form = btnGoMuc.closest(".km-form-chinh");
          const scope = form?.querySelector('select[name="discount_scope"]')?.value || "order";
          const tap = scope === "item" ? kmState.modal.chonItems : kmState.modal.chonGroups;
          tap.delete(btnGoMuc.dataset.kmGoMuc);
          kmState.modal.idemKeyHienTai = window.kmSinhIdemKey("km-form");
          const wrap = form?.querySelector(".km-wrap-doi-tuong");
          if (wrap) wrap.innerHTML = veBoChonDoiTuong(scope);
          return;
        }
        const btnThuBg = e.target.closest("[data-km-thu-bao-gia]");
        if (btnThuBg && kmState.modal.duLieu) {
          const p = kmState.modal.duLieu;
          const sku = modalEl.querySelector(".km-thu-sku")?.value || "";
          const qty = Number(modalEl.querySelector(".km-thu-qty")?.value || 1);
          if (!sku || qty <= 0) {
            toast("Vui lòng chọn sản phẩm và số lượng hợp lệ.", true);
            return;
          }
          btnThuBg.disabled = true;
          try {
            const payload = { items: [{ item_code: sku, qty }] };
            if (p.policy_type === "voucher" && p.voucher_code) payload.voucher_code = p.voucher_code;
            const kq = await api("/khuyen-mai-quan-tri/kiem-thu-bao-gia", { method: "POST", body: JSON.stringify(payload) });
            kmState.modal.ketQuaBaoGia = kq.quote_result;
            veModal();
          } catch (err) {
            toast(err.message || "Không tính thử được mức giảm.", true);
          } finally {
            if (btnThuBg.isConnected) btnThuBg.disabled = false;
          }
          return;
        }
        const btnDoiSoat = e.target.closest("[data-km-doi-soat]");
        if (btnDoiSoat) {
          const idemKey = btnDoiSoat.dataset.kmDoiSoat;
          try {
            const kq = await api("/khuyen-mai-quan-tri/doi-soat-idempotency", { method: "POST", body: JSON.stringify({ idempotency_key: idemKey }) });
            const rec = kq.reconciliation || {};
            const ma = rec.response_payload?.policy?.policy_code || kmState.modal.maDangMo;
            if (rec.outcome_certain && ma) {
              await moXemKhuyenMai(ma, { muc: "xanh", chu: "Đã xác nhận chương trình khuyến mãi được lưu thành công." });
              await taiDanhSachKhuyenMai();
            } else {
              kmState.modal.canhBao = {
                muc: "vang",
                chu: "Hệ thống chưa ghi nhận thao tác trước hoàn tất. Bạn có thể bấm Lưu lại để gửi lại an toàn mà không tạo trùng chương trình.",
                canDoiSoat: false,
              };
              veModal();
            }
          } catch (err) {
            toast(err.message || "Không kiểm tra được trạng thái giao dịch.", true);
          }
          return;
        }
        const btnDoiTt = e.target.closest("[data-km-doi-tt]");
        if (btnDoiTt && kmState.modal.duLieu) {
          const p = kmState.modal.duLieu;
          const mucTieu = btnDoiTt.dataset.kmDoiTt;
          const tamDung = mucTieu === "paused";
          const xn = await hoiHop({
            tieu_de: tamDung ? "Tạm dừng chương trình?" : "Kích hoạt chương trình?",
            phu: p.title || p.policy_code || "",
            anh_huong: tamDung
              ? ["Chương trình sẽ ngừng áp dụng ngay cho các đơn hàng mới.", "Số lượt đã sử dụng trước đó vẫn được bảo toàn."]
              : ["Chương trình chuyển sang trạng thái bật áp dụng.", "Hiệu lực thực tế vẫn dựa trên khung thời gian và giới hạn lượt dùng."],
            nut: tamDung ? "Xác nhận tạm dừng" : "Xác nhận kích hoạt",
            nguy_hiem: tamDung,
          });
          if (!xn) return;
          const idemKey = window.kmSinhIdemKey("km-status");
          try {
            const kq = await api(`/khuyen-mai-quan-tri/${encodeURIComponent(p.policy_code)}/trang-thai`, {
              method: "POST",
              body: JSON.stringify({ idempotency_key: idemKey, status: mucTieu, expected_version: Number(p.version || 1) }),
            });
            kmState.modal.duLieu = kq.policy;
            kmState.modal.canhBao = null;
            toast(tamDung ? `Đã tạm dừng ${p.policy_code}.` : `Đã kích hoạt ${p.policy_code}.`);
            veModal();
            await taiDanhSachKhuyenMai();
          } catch (err) {
            const ct = err.chi_tiet || {};
            kmState.modal.idemKeyHienTai = idemKey;
            kmState.modal.canhBao = {
              muc: ct.ket_qua_chua_xac_dinh ? "vang" : "do",
              chu: err.message || "Không đổi được trạng thái chương trình.",
              canDoiSoat: Boolean(ct.ket_qua_chua_xac_dinh),
            };
            veModal();
          }
        }
      });

      modalEl.addEventListener("submit", async (e) => {
        e.preventDefault();
        const form = e.target;
        if (!form.classList.contains("km-form-chinh")) return;

        const laTao = kmState.modal.cheDo === "tao";
        const polCu = kmState.modal.duLieu || {};
        const nutSub = form.querySelector('button[type="submit"]');

        const maNhapTay = (form.querySelector('input[name="policy_code"]')?.value || "").trim();
        const policyCode = laTao ? maNhapTay : String(polCu.policy_code || "");
        const title = (form.querySelector('input[name="title"]')?.value || "").trim();
        const policyType = form.querySelector('select[name="policy_type"]')?.value || polCu.policy_type || "voucher";
        const voucherInput = form.querySelector('input[name="voucher_code"]');
        const voucherCode = policyType === "voucher"
          ? ((voucherInput?.disabled ? polCu.voucher_code : voucherInput?.value) || "").trim().toUpperCase()
          : null;
        const discountType = form.querySelector('select[name="discount_type"]')?.value || "percent";
        const discountValue = (form.querySelector('input[name="discount_value"]')?.value || "").trim();
        const discountScope = form.querySelector('select[name="discount_scope"]')?.value || "order";
        const validFrom = (form.querySelector('input[name="valid_from"]')?.value || "").trim();
        const validUpto = (form.querySelector('input[name="valid_upto"]')?.value || "").trim();
        const priorityRaw = (form.querySelector('input[name="priority"]')?.value || "").trim();

        function hienLoi(thongDiep, moNangCao = false, muc = "do") {
          if (moNangCao) datTrangThaiMoNangCao(form, true);
          let hop = form.querySelector(".sp-canh-bao");
          if (!hop) {
            hop = document.createElement("div");
            form.querySelector(".sp-modal__than")?.prepend(hop);
          }
          hop.className = `sp-canh-bao ${muc === "vang" ? "sp-canh-bao--vang" : "sp-canh-bao--do"}`;
          hop.setAttribute("role", "alert");
          hop.textContent = thongDiep;
          hop.scrollIntoView({ block: "nearest" });
        }

        function docGiaTriCheckbox(maCheck, tenInput, nhanTruong, nguyen = true) {
          const cb = form.querySelector(`[data-km-dk-check="${CSS.escape(maCheck)}"]`);
          if (!cb || !cb.checked) return { ok: true, val: 0 };
          const raw = (form.querySelector(`input[name="${CSS.escape(tenInput)}"]`)?.value || "").trim();
          const so = Number(raw);
          if (!raw || Number.isNaN(so) || so <= 0 || (nguyen && !Number.isInteger(so))) {
            return { ok: false, loi: `Vui lòng nhập ${nhanTruong} lớn hơn 0${nguyen ? " (số nguyên)" : ""}.` };
          }
          return { ok: true, val: so };
        }

        if (!title) { hienLoi("Vui lòng nhập Tên chương trình."); return; }
        if (laTao && policyCode && policyCode.length < 3) { hienLoi("Mã chương trình tùy chọn phải có ít nhất 3 ký tự.", true); return; }
        if (policyType === "voucher" && !voucherCode) { hienLoi("Vui lòng nhập Mã giảm giá cho chương trình."); return; }

        const soGiam = Number(discountValue);
        if (!discountValue || Number.isNaN(soGiam) || soGiam <= 0) { hienLoi("Giá trị giảm phải lớn hơn 0."); return; }
        if (discountType === "percent" && soGiam > 100) { hienLoi("Mức giảm phần trăm không được vượt quá 100%."); return; }
        if (discountType === "fixed" && !Number.isInteger(soGiam)) { hienLoi("Mức giảm số tiền cố định VND phải là số nguyên."); return; }
        if (discountScope === "item" && kmState.modal.chonItems.size === 0) { hienLoi("Vui lòng chọn ít nhất 1 sản phẩm áp dụng."); return; }
        if (discountScope === "category" && kmState.modal.chonGroups.size === 0) { hienLoi("Vui lòng chọn ít nhất 1 danh mục áp dụng."); return; }
        if (validFrom && validUpto && validUpto <= validFrom) { hienLoi("Thời điểm kết thúc phải sau thời điểm bắt đầu."); return; }

        const dkMinOrder = docGiaTriCheckbox("min_order", "min_order_amount_vnd", "giá trị đơn hàng tối thiểu", true);
        if (!dkMinOrder.ok) { hienLoi(dkMinOrder.loi, true); return; }
        const dkMinQty = docGiaTriCheckbox("min_qty", "min_item_qty", "số lượng mua tối thiểu", false);
        if (!dkMinQty.ok) { hienLoi(dkMinQty.loi, true); return; }
        const dkMaxDiscount = discountType === "percent"
          ? docGiaTriCheckbox("max_discount", "max_discount_vnd", "mức giảm tối đa", true)
          : { ok: true, val: 0 };
        if (!dkMaxDiscount.ok) { hienLoi(dkMaxDiscount.loi, true); return; }
        const dkMaxTotal = docGiaTriCheckbox("max_total", "max_total_uses", "giới hạn tổng lượt sử dụng", true);
        if (!dkMaxTotal.ok) { hienLoi(dkMaxTotal.loi, true); return; }
        const dkMaxCust = docGiaTriCheckbox("max_cust", "max_per_customer", "giới hạn lượt sử dụng mỗi khách hàng", true);
        if (!dkMaxCust.ok) { hienLoi(dkMaxCust.loi, true); return; }

        if (dkMaxTotal.val > 0 && dkMaxCust.val > dkMaxTotal.val) {
          hienLoi("Giới hạn mỗi khách hàng không được lớn hơn tổng lượt sử dụng của chương trình.", true);
          return;
        }

        const priorityVal = priorityRaw === "" ? Number(polCu.priority ?? 100) : Number(priorityRaw);
        if (Number.isNaN(priorityVal) || priorityVal < 0 || !Number.isInteger(priorityVal)) {
          hienLoi("Thứ tự ưu tiên phải là số nguyên không âm.", true);
          return;
        }

        if (!kmState.modal.idemKeyHienTai) kmState.modal.idemKeyHienTai = window.kmSinhIdemKey(laTao ? "km-create" : "km-update");
        const idemKey = kmState.modal.idemKeyHienTai;

        const payload = {
          idempotency_key: idemKey,
          title,
          policy_type: policyType,
          voucher_code: voucherCode,
          discount_scope: discountScope,
          discount_type: discountType,
          discount_value: soGiam,
          max_discount_vnd: discountType === "percent" ? dkMaxDiscount.val : 0,
          min_order_amount_vnd: dkMinOrder.val,
          min_item_qty: dkMinQty.val,
          applicable_items: discountScope === "item" ? [...kmState.modal.chonItems] : [],
          applicable_categories: discountScope === "category" ? [...kmState.modal.chonGroups] : [],
          valid_from: validFrom ? validFrom.replace("T", " ") + ":00" : null,
          valid_upto: validUpto ? validUpto.replace("T", " ") + ":00" : null,
          max_total_uses: dkMaxTotal.val,
          max_per_customer: dkMaxCust.val,
          priority: priorityVal,
        };

        if (nutSub) nutSub.disabled = true;
        try {
          let kq;
          if (laTao) {
            const bodyTao = { ...payload, status: "active" };
            if (policyCode) bodyTao.policy_code = policyCode;
            kq = await api("/khuyen-mai-quan-tri", { method: "POST", body: JSON.stringify(bodyTao) });
          } else {
            kq = await api(`/khuyen-mai-quan-tri/${encodeURIComponent(policyCode)}`, {
              method: "PUT",
              body: JSON.stringify({ ...payload, expected_version: Number(polCu.version || 1) }),
            });
          }
          const polMoi = kq.policy || {};
          const maDaLuu = String(polMoi.policy_code || policyCode || "");
          kmState.modal.maDangMo = maDaLuu;
          kmState.modal.duLieu = polMoi;
          kmState.modal.cheDo = "xem";
          kmState.modal.canhBao = null;
          kmState.modal.idemKeyHienTai = "";
          toast(laTao ? `Đã tạo chương trình "${polMoi.title || maDaLuu}".` : `Đã cập nhật chương trình "${polMoi.title || maDaLuu}".`);
          veModal();
          await taiDanhSachKhuyenMai();
        } catch (err) {
          const ct = err.chi_tiet || {};
          if (ct.ket_qua_chua_xac_dinh) {
            kmState.modal.maDangMo = policyCode;
            kmState.modal.canhBao = { muc: "vang", chu: err.message, canDoiSoat: true };
            hienLoi(err.message, false, "vang");
            return;
          }
          kmState.modal.idemKeyHienTai = window.kmSinhIdemKey(laTao ? "km-create" : "km-update");
          hienLoi(err.message || "Không lưu được chương trình khuyến mãi.");
        } finally {
          if (nutSub && form.isConnected) nutSub.disabled = false;
        }
      });
    }

    return { dongModal, moXemKhuyenMai, moTaoMoi };
  };
})();
