/* ---------------- WP-CM-08 GĐ3: Khung Vẽ 8 Phân đoạn Dọc & Vòng đời Modal Tạo/Sửa Đơn (Mục 3.3 & 3.4) ---------------- */

function _donVe8PhanDoan() {
  const laSua = donForm.cheDo === "edit";
  const doiThuongMai = laSua ? _donCoThayDoiThuongMaiKhiSua() : true;
  const qData = donForm.quote?.quote || null;
  const lineQuoteMap = new Map((qData?.items || []).map((it) => [String(it.item_code), it]));

  // 1. Khách hàng & Hội thoại
  let muc1Html = "";
  if (donForm.khoaNguCanh || laSua) {
    const kenhTxt = donForm.conversationInfo
      ? dhTenKenhChuan(donForm.conversationInfo.nen_tang || donForm.conversationInfo.channel)
      : "Đơn không gắn hội thoại";
    muc1Html = `
      <div class="kho-kk-doc">
        <div>
          <span>Hồ sơ khách hàng (Customer 360 — Đã khóa)</span>
          <b>${esc(donForm.contactInfo?.display_name || donForm.conversationInfo?.customer_name || "Khách hàng đã liên kết")}</b>
          <span class="dh-sub mono">${esc(donForm.contactInfo?.phone || donForm.contactId || "—")}</span>
        </div>
        <div>
          <span>Hội thoại &amp; Kênh nguồn (Đã khóa)</span>
          <b>${esc(kenhTxt)}</b>
          <span class="dh-sub mono">${esc(donForm.conversationId || "Không đổi định danh khi tạo từ hội thoại / sửa đơn")}</span>
        </div>
      </div>`;
  } else {
    const dsConvCuaKhach = donForm.contactInfo?.conversations || [];
    muc1Html = `
      <div class="dh-form-luoi-2">
        <label class="field">
          <span>Tìm khách hàng hiện có hoặc hội thoại hợp lệ <em class="hint">không tạo nhanh khách mới</em></span>
          <div class="dh-chan-nhom">
            <input type="search" data-don-tim-ngucanh="1" placeholder="Nhập tên khách, SĐT hoặc từ khóa hội thoại…" maxlength="100">
            <button type="button" class="btn btn--sm" data-don-nut-tim-ngucanh="1" ${donForm.dangTimNguCanh ? "disabled" : ""}>Tìm</button>
          </div>
        </label>
        <div class="field">
          <span>Khách hàng &amp; Hội thoại đang chọn</span>
          <div class="dh-sub">
            ${donForm.contactId || donForm.conversationId
              ? `<b>${esc(donForm.contactInfo?.display_name || donForm.conversationInfo?.customer_name || "Đã chọn")}</b>${donForm.conversationId ? ` · Hội thoại <code class="sp-code">${esc(donForm.conversationId.slice(0, 8))}…</code>` : " · Không gắn hội thoại"}`
              : "Chưa chọn khách hàng / hội thoại."}
          </div>
        </div>
      </div>
      ${(donForm.dsKhachTim.length || donForm.dsConvTim.length) ? `
        <div class="dh-form-luoi-2">
          ${coQuyen("khach.doc") ? `
            <label class="field">
              <span>Chọn hồ sơ Customer 360 (${num(donForm.dsKhachTim.length)})</span>
              <select data-don-chon-khach="1">
                <option value="">-- Chọn khách hàng hiện có --</option>
                ${donForm.dsKhachTim.map((c) => `<option value="${esc(c.id)}" ${String(c.id) === donForm.contactId ? "selected" : ""}>${esc(c.display_name || "Khách")} · ${esc(c.phone || "Chưa có SĐT")}</option>`).join("")}
              </select>
            </label>` : ""}
          ${coQuyen("hoi_thoai.doc") ? `
            <label class="field">
              <span>Chọn hội thoại cá nhân hợp lệ</span>
              <select data-don-chon-conv="1">
                <option value="">-- Không gắn hội thoại / Chọn hội thoại --</option>
                ${(dsConvCuaKhach.length ? dsConvCuaKhach : donForm.dsConvTim).map((cv) => `<option value="${esc(cv.id)}" ${String(cv.id) === donForm.conversationId ? "selected" : ""}>${esc(cv.customer_name || "Khách")} · ${esc(dhTenKenhChuan(cv.nen_tang || cv.channel))}</option>`).join("")}
              </select>
            </label>` : ""}
        </div>` : ""}`;
  }

  // 3. Bảng 7 cột Sản phẩm
  const goiYSp = donForm.moGoiYSp ? _donLocGoiYSp(donForm.tuKhoaSp) : [];
  const bang7CotHtml = donForm.items.length ? `
    <div class="bang-cuon">
      <table class="bang">
        <thead>
          <tr>
            <th>1. Sản phẩm</th>
            <th class="bang__so">2. Đơn giá</th>
            <th class="bang__so">3. Khả dụng</th>
            <th class="bang__so">4. Số lượng</th>
            <th class="bang__so">5. Giảm giá</th>
            <th class="bang__so">6. Thành tiền</th>
            <th class="bang__so">7. Xóa</th>
          </tr>
        </thead>
        <tbody>
          ${donForm.items.map((it) => {
            const qLine = lineQuoteMap.get(it.item_code);
            const donGia = qLine ? Number(qLine.price_list_rate_vnd) : Number(it.price_list_rate_vnd || 0);
            const giamDong = qLine ? (Number(qLine.line_promo_discount_vnd || 0) + Number(qLine.allocated_order_discount_vnd || 0)) : null;
            const thanhTien = qLine ? Number(qLine.net_line_total_vnd) : (donGia * Number(it.qty || 0));
            return `
              <tr>
                <td>
                  <b>${esc(it.item_name)}</b>
                  <div class="dh-sub"><code class="sp-code">${esc(it.item_code)}</code> · ${esc(it.stock_uom || "Cái")}</div>
                </td>
                <td class="bang__so mono">${esc(vnd0(donGia))}</td>
                <td class="bang__so mono">${it.hold_active ? '<span class="tag tag--huy">Khóa tồn</span>' : num(it.available_for_sale)}</td>
                <td class="bang__so">
                  <div class="dh-sl-hop">
                    <button type="button" class="btn btn--sm dh-sl-nut" data-don-sl-giam="${esc(it.item_code)}" aria-label="Giảm số lượng ${esc(it.item_code)}">−</button>
                    <input type="number" min="1" step="1" value="${num(it.qty)}" data-don-sl-nhap="${esc(it.item_code)}" aria-label="Số lượng ${esc(it.item_code)}">
                    <button type="button" class="btn btn--sm dh-sl-nut" data-don-sl-tang="${esc(it.item_code)}" aria-label="Tăng số lượng ${esc(it.item_code)}">+</button>
                  </div>
                </td>
                <td class="bang__so mono">${giamDong == null ? '<span class="dh-sub">Chờ báo giá</span>' : (giamDong > 0 ? `-${esc(vnd0(giamDong))}` : "0đ")}</td>
                <td class="bang__so mono"><b>${esc(vnd0(thanhTien))}</b></td>
                <td class="bang__so">
                  <button type="button" class="btn btn--sm btn--ghost" data-don-xoa-sp="${esc(it.item_code)}" aria-label="Xóa dòng ${esc(it.item_code)}">✕</button>
                </td>
              </tr>`;
          }).join("")}
        </tbody>
      </table>
    </div>` : '<p class="empty">Chưa có sản phẩm nào trong đơn. Tìm và chọn sản phẩm từ ô phía trên.</p>';

  // 7. Báo giá & So sánh Trước / Sau
  const tamTinhTam = donForm.items.reduce((s, x) => s + Number(x.price_list_rate_vnd || 0) * Number(x.qty || 0), 0);
  const phiShipRongTam = Math.max(0, Number(donForm.shippingFeeVnd || 0) - Number(donForm.shippingDiscountVnd || 0));
  let muc7Html = "";

  if (laSua && !doiThuongMai) {
    muc7Html = `
      <div class="dh-baogia-hop is-valid">
        <b>Chỉnh sửa thông tin người nhận / ghi chú (không thay đổi thương mại)</b>
        <div class="dh-sub">Sản phẩm, số lượng, voucher và phí vận chuyển giữ nguyên — không cần tính lại báo giá mới, giữ nguyên chứng từ Sales Order và tồn đang giữ (SRE). Tổng phải thanh toán: <b>${esc(vnd0(donForm.banGocSua.payableTotalVnd))}</b>.</div>
      </div>`;
  } else if (donForm.quote && qData) {
    const tamTinhBaoGia = Number(qData.subtotal_vnd ?? qData.goods_subtotal_vnd ?? tamTinhTam);
    const tongMoi = Number(qData.grand_total_vnd ?? qData.payable_total_vnd ?? (Number(qData.goods_net_total_vnd || 0) + Number(qData.shipping_fee_final_vnd || 0)));
    const soSanhHtml = (laSua && donForm.banGocSua) ? `
      <div class="dh-so-sanh-luoi">
        <div>
          <span class="dh-sub">Trước chỉnh sửa (rev ${num(donForm.expectedRevision)})</span>
          <div><b>${esc(vnd0(donForm.banGocSua.payableTotalVnd))}</b></div>
          <div class="dh-sub">Hàng: ${esc(vnd0(donForm.banGocSua.goodsNetVnd))} · Ship: ${esc(vnd0(donForm.banGocSua.shipFinalVnd))}</div>
        </div>
        <div>
          <span class="dh-sub">Sau báo giá mới</span>
          <div><b>${esc(vnd0(tongMoi))}</b></div>
          <div class="dh-sub">Hàng: ${esc(vnd0(qData.goods_net_total_vnd))} · Ship: ${esc(vnd0(qData.shipping_fee_final_vnd))}</div>
        </div>
        <div>
          <span class="dh-sub">Chênh lệch tổng thanh toán</span>
          <div><b>${tongMoi - donForm.banGocSua.payableTotalVnd >= 0 ? "+" : ""}${esc(vnd0(tongMoi - donForm.banGocSua.payableTotalVnd))}</b></div>
          <div class="dh-sub">Backend tự động chọn nhánh cập nhật nguyên tử ERPNext</div>
        </div>
      </div>` : "";

    muc7Html = `
      <div class="dh-baogia-hop is-valid">
        <div class="dh-ct-khoi__dau">
          <b>Báo giá sống hợp lệ · <code>${esc(donForm.quote.quote_token)}</code></b>
          <span class="dh-sub">Hết hạn lúc ${esc(dhFullTime(donForm.quote.expires_at))} · Chưa giữ tồn kho</span>
        </div>
        <div class="dh-tien-bang">
          <div class="dh-tien-dong"><span>Tạm tính hàng hóa</span><b class="mono">${esc(vnd0(tamTinhBaoGia))}</b></div>
          <div class="dh-tien-dong"><span>Ưu đãi khuyến mãi / voucher ${qData.applied_policy_code ? `(${esc(qData.applied_policy_code)})` : ""}</span><b class="mono">${Number(qData.promo_discount_vnd || 0) > 0 ? `-${esc(vnd0(qData.promo_discount_vnd))}` : "0đ"}</b></div>
          <div class="dh-tien-dong"><span>Phí vận chuyển (${esc(vnd0(qData.shipping_fee_vnd))}) − Giảm phí ship (${esc(vnd0(qData.shipping_discount_vnd))})</span><b class="mono">${esc(vnd0(qData.shipping_fee_final_vnd))}</b></div>
          <div class="dh-tien-dong dh-tien-dong--tong"><span>Tổng khách phải thanh toán (payable_total_vnd)</span><span class="mono">${esc(vnd0(tongMoi))}</span></div>
          <div class="dh-tien-dong"><span>Phương thức thanh toán trên đơn</span><b>COD (Thanh toán khi nhận hàng / Đối soát sổ thu)</b></div>
        </div>
        ${soSanhHtml}
      </div>`;
  } else {
    muc7Html = `
      <div class="dh-baogia-hop${donForm.quoteBiHuyDoSua ? " is-stale" : ""}">
        <b>${donForm.quoteBiHuyDoSua ? "Báo giá trước đã hết hiệu lực do thay đổi dữ liệu thương mại" : "Chưa có báo giá sống từ ERPNext"}</b>
        <div class="dh-sub">Tạm tính tham khảo trước khuyến mãi: <b>${esc(vnd0(tamTinhTam + phiShipRongTam))}</b> (Hàng: ${esc(vnd0(tamTinhTam))} + Ship: ${esc(vnd0(phiShipRongTam))}). Bắt buộc bấm <b>Tính báo giá</b> để ERPNext xác thực giá bán, khuyến mãi và tồn khả dụng.</div>
      </div>`;
  }

  // 8. Xác nhận báo giá của khách
  const muc8Html = (!laSua || doiThuongMai) ? `
    <section class="dh-form-muc">
      <h4 class="dh-form-muc__tieu">8. Bằng chứng khách hàng xác nhận báo giá</h4>
      <div class="dh-form-luoi-2">
        <label class="field">
          <span>Nguồn bằng chứng xác nhận</span>
          <select data-don-loai-xacnhan="1">
            <option value="manual" ${donForm.loaiXacNhan === "manual" ? "selected" : ""}>Ghi chú xác nhận thủ công của nhân viên (≥ 5 ký tự)</option>
            ${donForm.conversationId && coQuyen("hoi_thoai.doc") ? `<option value="message" ${donForm.loaiXacNhan === "message" ? "selected" : ""}>Tin nhắn khách hàng gửi trong hội thoại sau báo giá</option>` : ""}
          </select>
        </label>
        ${donForm.loaiXacNhan === "message" ? `
          <div class="field">
            <span>Chọn tin nhắn khách xác nhận <button type="button" class="nk-tung" data-don-tai-tin="1">${donForm.dangTaiTin ? "Đang tải…" : "Làm mới tin nhắn"}</button></span>
            <select data-don-chon-tin="1">
              <option value="">-- Chọn tin nhắn xác nhận sau báo giá --</option>
              ${donForm.dsTinKhach.map((m) => `<option value="${esc(m.id)}" ${m.id === donForm.tinNhanXacNhanId ? "selected" : ""} ${!m.hopThoiDiemQuote ? "disabled" : ""}>${m.hopThoiDiemQuote ? "✓ " : "[Trước báo giá] "}${esc(m.content.slice(0, 72))} (${esc(dhFullTime(m.created_at))})</option>`).join("")}
            </select>
          </div>` : `
          <label class="field">
            <span>Nội dung ghi chú xác nhận kiểm toán</span>
            <input type="text" maxlength="300" data-don-ghichu-xacnhan="1" value="${esc(donForm.ghiChuXacNhan)}" placeholder="VD: Khách đồng ý chốt đơn theo báo giá qua hội thoại / điện thoại">
          </label>`}
      </div>
    </section>` : "";

  return `
    ${donForm.loi ? `
      <div class="kho-hold-khung" role="alert">
        <div class="kho-hold-khung__tieu-de">Không thể thực hiện thao tác</div>
        <div class="dh-sub">${esc(donForm.loi)}</div>
        ${donForm.canChuyenChoDuyet ? `
          <div class="kho-hold-khung__nut">
            <button type="button" class="btn btn--sm btn--primary" data-don-luu="cho_duyet">Gửi thành Yêu cầu chờ duyệt (0 giữ hàng)</button>
          </div>` : ""}
      </div>` : ""}

    <section class="dh-form-muc">
      <h4 class="dh-form-muc__tieu">1. Khách hàng và hội thoại</h4>
      ${muc1Html}
    </section>

    <section class="dh-form-muc">
      <div class="dh-form-muc__tieu">
        <span>2. Thông tin người nhận trên đơn <em class="hint">độc lập với hồ sơ gốc Customer 360</em></span>
        ${donForm.contactInfo ? `<button type="button" class="btn btn--sm btn--ghost" data-don-dien-tu-c360="1">Điền từ hồ sơ khách</button>` : ""}
      </div>
      ${donForm.contactInfo?.addresses?.length ? `<label class="field"><span>Địa chỉ đã lưu</span>
        <select data-don-dia-chi><option value="">Nhập địa chỉ mới / giữ thông tin trên đơn</option>
        ${donForm.contactInfo.addresses.map(a => `<option value="${esc(a.id)}" ${donForm.diaChiDaChon === a.id ? "selected" : ""}>${esc(a.label)}${a.is_default ? " · Mặc định" : ""} · ${esc(a.receiver_name)} · ${esc(a.full_address)}</option>`).join("")}</select></label>` : ""}
      ${donForm.loiDiaChi ? `<p class="kh-err">Không tải được sổ địa chỉ: ${esc(donForm.loiDiaChi)}</p>` : ""}
      <div class="dh-form-luoi-2">
        <label class="field"><span>Họ tên người nhận *</span>
          <input type="text" name="khach_ten" maxlength="120" value="${esc(donForm.khachTen)}" data-don-truong="khachTen" placeholder="Nguyễn Minh Anh"></label>
        <label class="field"><span>Số điện thoại người nhận *</span>
          <input type="tel" name="khach_sdt" maxlength="20" value="${esc(donForm.khachSdt)}" data-don-truong="khachSdt" placeholder="0901234567"></label>
      </div>
      <label class="field"><span>Địa chỉ giao hàng chi tiết *</span>
        <input type="text" name="khach_dia_chi" maxlength="300" value="${esc(donForm.khachDiaChi)}" data-don-truong="khachDiaChi" placeholder="Số nhà, đường, phường/xã, quận/huyện, tỉnh/thành phố"></label>
      ${donForm.contactInfo?.luuDiaChiDuoc ? '<button type="button" class="btn btn--sm btn--ghost" data-don-luu-dia-chi>Lưu thành địa chỉ mới trong hồ sơ…</button>' : ""}
      <p class="panel__note">Sửa thông tin giao hàng chỉ thay đổi đơn này. Sổ địa chỉ chỉ được lưu khi bạn xác nhận riêng.</p>
    </section>

    <section class="dh-form-muc">
      <div class="dh-form-muc__tieu">
        <span>3. Sản phẩm đặt mua <em class="hint">giá bán &amp; khả dụng lấy trực tiếp từ ERPNext</em></span>
        <span class="dh-sub">${donForm.dangTaiSp ? "Đang đồng bộ tồn kho…" : `${num(donForm.items.reduce((s, x) => s + Number(x.qty || 0), 0))} sản phẩm`}</span>
      </div>
      <div class="kho-sku-tim-boc">
        <input type="search" id="donTaoTimSp" data-don-tim-sp="1" value="${esc(donForm.tuKhoaSp)}" placeholder="Tìm theo tên sản phẩm hoặc mã SKU để thêm vào đơn…" autocomplete="off">
        <div class="kho-sku-tim-pop" ${donForm.moGoiYSp && goiYSp.length ? "" : "hidden"}>
          ${goiYSp.map((sp) => {
            const giaTxt = sp.co_gia && sp.gia_ban_vnd != null ? vnd0(sp.gia_ban_vnd) : "Chưa có giá";
            const tonTxt = sp.hold_active ? "Đang khóa tồn" : (!sp.co_bin ? "Chưa có Bin" : `Khả dụng: ${num(sp.available_for_sale)}`);
            return `
              <button type="button" class="kho-sku-tim-muc" data-don-chon-sp="${esc(sp.item_code)}">
                <span><b>${esc(sp.item_name || sp.item_code)}</b> · <code class="sp-code">${esc(sp.item_code)}</code></span>
                <span class="mono">${esc(giaTxt)} · ${esc(tonTxt)}</span>
              </button>`;
          }).join("")}
        </div>
      </div>
      ${bang7CotHtml}
    </section>

    <div class="dh-form-luoi-2">
      <section class="dh-form-muc">
        <h4 class="dh-form-muc__tieu">4. Khuyến mãi / Voucher</h4>
        <label class="field">
          <span>Mã voucher <em class="hint">để trống để tự áp khuyến mãi tốt nhất</em></span>
          <input type="text" maxlength="64" value="${esc(donForm.voucherCode)}" data-don-voucher="1" placeholder="VD: BLANICA20">
        </label>
      </section>

      <section class="dh-form-muc">
        <h4 class="dh-form-muc__tieu">5. Phí vận chuyển (VND)</h4>
        <div class="dh-form-luoi-2">
          <label class="field">
            <span>Phí vận chuyển</span>
            <input type="number" min="0" step="1000" value="${num(donForm.shippingFeeVnd)}" data-don-ship-fee="1">
          </label>
          <label class="field">
            <span>Giảm phí vận chuyển</span>
            <input type="number" min="0" step="1000" value="${num(donForm.shippingDiscountVnd)}" data-don-ship-disc="1">
          </label>
        </div>
      </section>
    </div>

    <section class="dh-form-muc">
      <h4 class="dh-form-muc__tieu">6. Ghi chú ${laSua ? "&amp; Lý do chỉnh sửa đơn" : "giao hàng"}</h4>
      <div class="${laSua ? "dh-form-luoi-2" : ""}">
        <label class="field">
          <span>Ghi chú giao hàng</span>
          <textarea name="ghi_chu" rows="2" maxlength="500" data-don-truong="ghiChu" placeholder="Ghi chú cho bộ phận đóng gói / giao nhận…">${esc(donForm.ghiChu)}</textarea>
        </label>
        ${laSua ? `
          <label class="field">
            <span>Lý do chỉnh sửa đơn * <em class="hint">bắt buộc ≥ 3 ký tự lưu kiểm toán</em></span>
            <textarea rows="2" maxlength="500" data-don-truong="amendReason" placeholder="VD: Khách đổi số lượng / cập nhật lại địa chỉ nhận hàng…">${esc(donForm.amendReason)}</textarea>
          </label>` : ""}
      </div>
    </section>

    <section class="dh-form-muc">
      <div class="dh-form-muc__tieu">
        <span>7. Tổng tiền &amp; Báo giá sống</span>
        ${(!laSua || doiThuongMai) ? `
          <button type="button" class="btn btn--sm btn--primary" data-don-tinh-baogia="1" ${donForm.dangTinhQuote || donForm.dangGui ? "disabled" : ""}>
            ${donForm.dangTinhQuote ? "Đang tính báo giá…" : "Tính báo giá"}
          </button>` : ""}
      </div>
      ${muc7Html}
    </section>

    ${muc8Html}`;
}

function _donGanSuKienVungForm(rootEl) {
  if (!rootEl || rootEl._daGanDonForm) return;
  rootEl._daGanDonForm = true;

  rootEl.addEventListener("input", (e) => {
    const t = e.target;
    if (t.dataset.donTruong) {
      donForm[t.dataset.donTruong] = t.value;
      if (["khachTen","khachSdt","khachDiaChi"].includes(t.dataset.donTruong)) {
        donForm.nguoiNhanDaSua = true; donForm.diaChiDaChon = "";
        const chon = rootEl.querySelector("[data-don-dia-chi]"); if (chon) chon.value = "";
      }
      return;
    }
    if (t.dataset.donGhiChuXacnhan || t.hasAttribute("data-don-ghichu-xacnhan")) {
      donForm.ghiChuXacNhan = t.value;
      donForm.quoteDaXacNhan = false;
      return;
    }
    if (t.hasAttribute("data-don-tim-sp")) {
      donForm.tuKhoaSp = t.value;
      donForm.moGoiYSp = true;
      _donVeGiaoDienHienHanh(true);
      if (typeof _donDatHenTimSanPhamServer === "function") {
        _donDatHenTimSanPhamServer(t.value);
      }
      return;
    }
    if (t.hasAttribute("data-don-voucher")) {
      donForm.voucherCode = t.value;
      _donHuyHieuLucQuote(true);
      _donVeGiaoDienHienHanh(true);
      return;
    }
    if (t.hasAttribute("data-don-ship-fee")) {
      donForm.shippingFeeVnd = t.value === "" ? 0 : Number(t.value);
      _donHuyHieuLucQuote(true);
      _donVeGiaoDienHienHanh(true);
      return;
    }
    if (t.hasAttribute("data-don-ship-disc")) {
      donForm.shippingDiscountVnd = t.value === "" ? 0 : Number(t.value);
      _donHuyHieuLucQuote(true);
      _donVeGiaoDienHienHanh(true);
    }
  });

  rootEl.addEventListener("focusin", (e) => {
    if (e.target.hasAttribute("data-don-tim-sp")) {
      if (!donForm.daTaiSp && !donForm.dangTaiSp) _donDamBaoDanhMucSp(false);
      if (!donForm.moGoiYSp) {
        donForm.moGoiYSp = true;
        _donVeGiaoDienHienHanh(true);
      }
    }
  });

  rootEl.addEventListener("change", (e) => {
    const t = e.target;
    if (t.hasAttribute("data-don-dia-chi")) {
      _donDienDiaChi(t.value); donForm.nguoiNhanDaSua = true; _donVeGiaoDienHienHanh(); return;
    }
    if (t.hasAttribute("data-don-chon-khach")) {
      donForm.phienDiaChi = (donForm.phienDiaChi || 0) + 1;
      donForm.nguoiNhanDaSua = false; donForm.diaChiDaChon = "";
      donForm.khachTen = ""; donForm.khachSdt = ""; donForm.khachDiaChi = "";
      donForm.conversationId = ""; donForm.conversationInfo = null;
      donForm.contactId = t.value || "";
      donForm.contactInfo = null;
      _donHuyHieuLucQuote(true);
      if (donForm.contactId) _donTaiChiTietKhach(donForm.contactId, true);
      else _donVeGiaoDienHienHanh();
      return;
    }
    if (t.hasAttribute("data-don-chon-conv")) {
      donForm.conversationId = t.value || "";
      _donHuyHieuLucQuote(true);
      if (donForm.conversationId) _donTaiTinNhanKhach();
      else {
        donForm.conversationInfo = null;
        donForm.dsTinKhach = [];
        donForm.loaiXacNhan = "manual";
        _donVeGiaoDienHienHanh();
      }
      return;
    }
    if (t.dataset.donSlNhap) {
      const it = donForm.items.find((x) => x.item_code === t.dataset.donSlNhap);
      if (it) {
        const sl = Math.max(1, Math.round(Number(t.value || 1)));
        it.qty = sl;
        _donHuyHieuLucQuote(true);
        _donVeGiaoDienHienHanh();
      }
      return;
    }
    if (t.hasAttribute("data-don-loai-xacnhan")) {
      donForm.loaiXacNhan = t.value === "message" ? "message" : "manual";
      donForm.quoteDaXacNhan = false;
      if (donForm.loaiXacNhan === "message" && donForm.conversationId && !donForm.dsTinKhach.length) {
        _donTaiTinNhanKhach();
      } else {
        _donVeGiaoDienHienHanh();
      }
      return;
    }
    if (t.hasAttribute("data-don-chon-tin")) {
      donForm.tinNhanXacNhanId = t.value || "";
      donForm.quoteDaXacNhan = false;
    }
  });

  rootEl.addEventListener("click", e => {
    if (e.target.closest("[data-don-luu-dia-chi]")) _donLuuDiaChiMoi();
  });
  rootEl.addEventListener("click", (e) => {
    if (e.target === rootEl && rootEl.id === "donTao") {
      donTaoYeuCauDong();
      return;
    }
    if (e.target.closest("[data-don-tao-dong]")) {
      donTaoYeuCauDong();
      return;
    }
    if (e.target.closest("[data-don-huy-sua]")) {
      window.donTaoHuySuaTaiCho();
      return;
    }
    if (e.target.closest("[data-don-nut-tim-ngucanh]")) {
      const inp = rootEl.querySelector("[data-don-tim-ngucanh]");
      _donTimNguCanhKhachVaHoiThoai(inp ? inp.value : "");
      return;
    }
    if (e.target.closest("[data-don-dien-tu-c360]") && donForm.contactInfo) {
      if (donForm.contactInfo.display_name) donForm.khachTen = donForm.contactInfo.display_name;
      if (donForm.contactInfo.phone && !String(donForm.contactInfo.phone).includes("*")) {
        donForm.khachSdt = donForm.contactInfo.phone;
      }
      if (donForm.contactInfo.address) donForm.khachDiaChi = donForm.contactInfo.address;
      _donVeGiaoDienHienHanh();
      return;
    }
    const chonSp = e.target.closest("[data-don-chon-sp]");
    if (chonSp) {
      _donThemHoacTangSp(chonSp.dataset.donChonSp);
      return;
    }
    const giamBtn = e.target.closest("[data-don-sl-giam]");
    if (giamBtn) {
      const it = donForm.items.find((x) => x.item_code === giamBtn.dataset.donSlGiam);
      if (it && it.qty > 1) {
        it.qty -= 1;
        _donHuyHieuLucQuote(true);
        _donVeGiaoDienHienHanh();
      }
      return;
    }
    const tangBtn = e.target.closest("[data-don-sl-tang]");
    if (tangBtn) {
      _donThemHoacTangSp(tangBtn.dataset.donSlTang);
      return;
    }
    const xoaBtn = e.target.closest("[data-don-xoa-sp]");
    if (xoaBtn) {
      donForm.items = donForm.items.filter((x) => x.item_code !== xoaBtn.dataset.donXoaSp);
      _donHuyHieuLucQuote(true);
      _donVeGiaoDienHienHanh();
      return;
    }
    if (e.target.closest("[data-don-tinh-baogia]")) {
      _donTinhBaoGia();
      return;
    }
    if (e.target.closest("[data-don-tai-tin]")) {
      _donTaiTinNhanKhach();
      return;
    }
    const luuBtn = e.target.closest("[data-don-luu]");
    if (luuBtn) {
      _donGuiLuu(luuBtn.dataset.donLuu);
      return;
    }
    if (donForm.moGoiYSp && !e.target.closest(".kho-sku-tim-boc")) {
      donForm.moGoiYSp = false;
      const pop = rootEl.querySelector(".kho-sku-tim-pop");
      if (pop) pop.hidden = true;
    }
  });
}

function _donDamBaoModalTao() {
  if (donTaoModalEl) return donTaoModalEl;
  const div = document.createElement("div");
  div.id = "donTao";
  div.className = "cong cong--hop sp-modal-hop sp-modal-hop--kho-lon dh-modal-lon dh-form-lon is-off";
  div.setAttribute("role", "dialog");
  div.setAttribute("aria-modal", "true");
  div.setAttribute("aria-label", "Tạo đơn hàng thương mại");
  div.hidden = true;
  document.body.append(div);
  donTaoModalEl = div;
  _donGanSuKienVungForm(div);
  return div;
}

function _donVeGiaoDienHienHanh(giuFocus = false) {
  if (!donForm.mo) return;
  if (donForm.cheDo === "edit") {
    const modalCt = $("#orderDetail");
    if (modalCt && dhState.detail) window.donTaoVeTrongChiTiet(modalCt, dhState.detail, giuFocus);
    return;
  }

  const modal = _donDamBaoModalTao();
  const focusSel = giuFocus && document.activeElement
    ? (document.activeElement.id ? `#${document.activeElement.id}` : (
      document.activeElement.hasAttribute("data-don-voucher") ? "[data-don-voucher]"
        : (document.activeElement.hasAttribute("data-don-ship-fee") ? "[data-don-ship-fee]"
          : (document.activeElement.hasAttribute("data-don-ship-disc") ? "[data-don-ship-disc]" : ""))
    ))
    : "";

  const thanBody = modal.querySelector(".sp-modal__than");
  const scrollCu = thanBody ? thanBody.scrollTop : 0;

  modal.innerHTML = `
    <div class="cong__form" id="donTaoForm">
      <div class="sp-modal__dau">
        <div>
          <h2 class="sp-modal__tieu-de">Tạo đơn hàng thương mại</h2>
          <p class="sp-modal__phu">Báo giá sống từ ERPNext · Yêu cầu chờ duyệt chưa giữ tồn · Xác nhận trực tiếp lập Sales Order &amp; giữ 100% tồn</p>
        </div>
        <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-don-tao-dong="1" aria-label="Đóng">✕</button>
      </div>
      <div class="sp-modal__than">${_donVe8PhanDoan()}</div>
      <div class="sp-modal__chan">
        <div class="dh-chan-trai-phai">
          <span class="dh-sub">${donForm.quote ? `Quote: <code>${esc(donForm.quote.quote_token)}</code>` : "Bước 1: Chọn khách & sản phẩm → Bước 2: Tính báo giá → Bước 3: Lưu đơn"}</span>
          <div class="dh-chan-nhom">
            <button type="button" class="btn btn--sm btn--ghost" data-don-tao-dong="1" ${donForm.dangGui ? "disabled" : ""}>Hủy</button>
            <button type="button" class="btn btn--sm" data-don-luu="cho_duyet" ${donForm.dangGui || donForm.dangTinhQuote ? "disabled" : ""}>Tạo yêu cầu chờ duyệt</button>
            <button type="button" class="btn btn--sm btn--primary" id="donTaoGui" data-don-luu="truc_tiep" ${donForm.dangGui || donForm.dangTinhQuote ? "disabled" : ""}>${donForm.dangGui ? "Đang xử lý…" : "Xác nhận đơn trực tiếp"}</button>
          </div>
        </div>
      </div>
    </div>`;

  const thanMoi = modal.querySelector(".sp-modal__than");
  if (thanMoi) thanMoi.scrollTop = scrollCu;
  if (focusSel) {
    const el = modal.querySelector(focusSel);
    if (el) {
      el.focus({ preventScroll: true });
      if (typeof el.setSelectionRange === "function" && el.type !== "number") {
        const len = (el.value || "").length;
        el.setSelectionRange(len, len);
      }
    }
  }
}

window.donTaoVeTrongChiTiet = function (modalCt, ct, giuFocus = false) {
  if (!modalCt || !ct) return;
  _donGanSuKienVungForm(modalCt);
  const doiThuongMai = _donCoThayDoiThuongMaiKhiSua();
  const focusSel = giuFocus && document.activeElement
    ? (document.activeElement.id ? `#${document.activeElement.id}` : (
      document.activeElement.hasAttribute("data-don-voucher") ? "[data-don-voucher]"
        : (document.activeElement.hasAttribute("data-don-ship-fee") ? "[data-don-ship-fee]"
          : (document.activeElement.hasAttribute("data-don-ship-disc") ? "[data-don-ship-disc]" : ""))
    ))
    : "";
  const thanCu = modalCt.querySelector(".sp-modal__than");
  const scrollCu = thanCu ? thanCu.scrollTop : 0;

  modalCt.innerHTML = `
    <div class="cong__form dh-form-lon">
      <div class="sp-modal__dau">
        <div>
          <div class="dh-chan-nhom">
            <h2 class="sp-modal__tieu-de" id="orderDetailTitle" tabindex="-1">Chỉnh sửa đơn hàng · <span class="mono">${esc(donForm.maDon)}</span></h2>
            <span class="tag tag--duyet">Phiên bản hiện tại: rev ${num(donForm.expectedRevision)}</span>
          </div>
          <p class="sp-modal__phu">Định danh khách hàng, hội thoại và mã đơn được khóa cố định · Lưu hoặc Hủy để quay lại màn Chi tiết đơn</p>
        </div>
        <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-don-huy-sua="1" aria-label="Quay lại chi tiết đơn">✕</button>
      </div>
      <div class="sp-modal__than">${_donVe8PhanDoan()}</div>
      <div class="sp-modal__chan">
        <div class="dh-chan-trai-phai">
          <span class="dh-sub">${doiThuongMai ? "Đã thay đổi sản phẩm / voucher / phí ship → bắt buộc Tính báo giá mới & xác nhận lại" : "Chỉ thay đổi thông tin người nhận / ghi chú → cập nhật trực tiếp không đổi giữ hàng"}</span>
          <div class="dh-chan-nhom">
            <button type="button" class="btn btn--sm btn--ghost" data-don-huy-sua="1" ${donForm.dangGui ? "disabled" : ""}>Hủy sửa</button>
            ${doiThuongMai
              ? `<button type="button" class="btn btn--sm btn--primary" data-don-luu="sua_san_pham" ${donForm.dangGui || donForm.dangTinhQuote ? "disabled" : ""}>${donForm.dangGui ? "Đang lưu…" : "Lưu chỉnh sửa đơn hàng"}</button>`
              : `<button type="button" class="btn btn--sm btn--primary" data-don-luu="sua_giao_hang" ${donForm.dangGui ? "disabled" : ""}>${donForm.dangGui ? "Đang lưu…" : "Lưu thông tin giao hàng"}</button>`}
          </div>
        </div>
      </div>
    </div>`;

  const thanMoi = modalCt.querySelector(".sp-modal__than");
  if (thanMoi) thanMoi.scrollTop = scrollCu;
  if (focusSel) modalCt.querySelector(focusSel)?.focus({ preventScroll: true });
};

window.donTaoKhoiTaoSuaTuChiTiet = function (ct) {
  _donDatLaiState();
  const ord = ct.order || {};
  const rec = ct.receiver_info || {};
  const fin = ct.financial || {};
  const c360 = ct.customer_360 || null;
  const conv = ct.conversation || null;

  donForm.mo = true;
  donForm.cheDo = "edit";
  donForm.khoaNguCanh = true;
  donForm.orderId = String(ord.id || "");
  donForm.maDon = String(ord.ma_don || "");
  donForm.expectedRevision = Number(ord.erp_order_revision || 1);
  donForm.contactId = c360 ? String(c360.contact_id || "") : "";
  donForm.contactInfo = c360 ? {
    id: String(c360.contact_id),
    display_name: c360.display_name || "Khách hàng",
    phone: c360.phone || "",
    address: c360.default_address || "",
    conversations: [],
  } : null;
  donForm.conversationId = conv ? String(conv.id || "") : "";
  donForm.conversationInfo = conv || null;
  donForm.khachTen = String(rec.receiver_name || "");
  donForm.khachSdt = String(rec.receiver_phone || "");
  donForm.khachDiaChi = String(rec.shipping_address || "");
  donForm.ghiChu = String(rec.shipping_note || "");
  donForm.voucherCode = String(ord.applied_voucher_code || "");
  donForm.shippingFeeVnd = Number(fin.shipping_fee_vnd || 0);
  donForm.shippingDiscountVnd = Number(fin.shipping_discount_vnd || 0);

  const soLuongTheoSku = {};
  donForm.items = (ct.items || []).map((it) => {
    const qty = Number(it.qty || 1);
    soLuongTheoSku[it.item_code] = qty;
    return {
      item_code: it.item_code,
      item_name: it.item_name || it.item_code,
      image: "",
      stock_uom: "Cái",
      price_list_rate_vnd: Number(it.price_list_rate_vnd || 0),
      available_for_sale: qty,
      hold_active: false,
      co_bin: true,
      qty,
    };
  });

  donForm.banGocSua = {
    chuoiThuongMai: _donChuoiThuongMaiHienTai(),
    payableTotalVnd: Number(fin.payable_total_vnd || 0),
    goodsNetVnd: Number(fin.goods_net_total_vnd || 0),
    shipFinalVnd: Number(fin.shipping_fee_final_vnd || 0),
    soLuongTheoSku,
  };

  if (donForm.contactId) _donTaiChiTietKhach(donForm.contactId, false);
  _donDamBaoDanhMucSp(true).then(() => {
    const mapSp = new Map((donForm.danhMucSp || []).map((s) => [s.item_code, s]));
    for (const row of donForm.items) {
      const live = mapSp.get(row.item_code);
      if (live) {
        row.available_for_sale = Number(live.available_for_sale || 0);
        row.hold_active = Boolean(live.hold_active);
        row.stock_uom = live.stock_uom || row.stock_uom;
      }
    }
    _donVeGiaoDienHienHanh();
  });
};

window.donTaoHuySuaTaiCho = function () {
  dhState.cheDoSua = false;
  _donDatLaiState();
  if (dhState.detail && typeof dhVeChiTiet === "function") {
    dhVeChiTiet(dhState.detail);
  }
};

window.donTaoMoTuDanhSach = function (triggerEl = null) {
  if (!coQuyen("don.tao") || !coQuyen("kho.doc")) {
    toast("Tài khoản không có quyền tạo đơn hàng mới (don.tao + kho.doc).", true);
    return;
  }
  _donDatLaiState();
  donForm.mo = true;
  donForm.cheDo = "create";
  donForm.khoaNguCanh = false;
  donForm.quayVeEl = triggerEl;

  const modal = _donDamBaoModalTao();
  modal.hidden = false;
  if (typeof window.spMoModalLop === "function") window.spMoModalLop(modal, { triggerEl: triggerEl || null });
  else modal.classList.remove("is-off");

  _donVeGiaoDienHienHanh();
  _donDamBaoDanhMucSp(false);
  _donTimNguCanhKhachVaHoiThoai("");
};

function donTaoMo(conv) {
  if (!hienNutTaoDonHT(conv)) return;
  _donDatLaiState();
  donForm.mo = true;
  donForm.cheDo = "create";
  donForm.khoaNguCanh = true;
  donForm.conversationId = String(conv.id);
  donForm.contactId = conv.contact_id ? String(conv.contact_id) : "";
  donForm.conversationInfo = {
    id: String(conv.id),
    channel: conv.channel,
    nen_tang: conv.nen_tang || conv.channel,
    customer_name: conv.customer_name || "Khách hàng",
  };
  donForm.khachTen = String(conv.customer_name || "");

  const modal = _donDamBaoModalTao();
  modal.hidden = false;
  if (typeof window.spMoModalLop === "function") {
    window.spMoModalLop(modal, { triggerEl: document.activeElement instanceof HTMLElement ? document.activeElement : null });
  } else modal.classList.remove("is-off");

  _donVeGiaoDienHienHanh();
  _donDamBaoDanhMucSp(false);
  if (donForm.contactId) _donTaiChiTietKhach(donForm.contactId, true);
  _donTaiTinNhanKhach();
}

function donTaoDangMo() {
  return Boolean(donForm.mo && donForm.cheDo === "create" && donTaoModalEl && !donTaoModalEl.hidden);
}

window.donTaoDongNgay = function (traFocus = true) {
  const quayVe = donForm.quayVeEl;
  _donDatLaiState();
  if (donTaoModalEl) {
    if (typeof window.spDongModalLop === "function") window.spDongModalLop(donTaoModalEl, traFocus);
    else donTaoModalEl.classList.add("is-off");
    donTaoModalEl.hidden = true;
    donTaoModalEl.innerHTML = "";
  }
  if (traFocus && quayVe && typeof quayVe.focus === "function") {
    quayVe.focus({ preventScroll: true });
  }
};

async function donTaoYeuCauDong() {
  if (!donTaoDangMo() || donForm.dangGui) return;
  if (_donCoDuLieuDangNhap()) {
    const xacNhan = await hoiHop({
      tieu_de: "Đóng biểu mẫu tạo đơn?",
      phu: "Các sản phẩm và thông tin báo giá đang nhập sẽ bị hủy (chưa tạo đơn và chưa giữ hàng).",
      nut: "Đóng biểu mẫu",
      nguy_hiem: true,
    });
    if (!xacNhan) return;
  }
  window.donTaoDongNgay(true);
}

function donTaoKiemTraChuyenHoiThoai(convId) {
  if (!donTaoDangMo()) return;
  if (!convId || (donForm.conversationId && String(convId) !== String(donForm.conversationId))) {
    window.donTaoDongNgay(false);
  }
}

async function donTaoXacNhanChuyenHT(nextConvId) {
  if (!donTaoDangMo()) return true;
  if (nextConvId && String(nextConvId) === String(donForm.conversationId)) return true;
  if (_donCoDuLieuDangNhap()) {
    const dongY = await hoiHop({
      tieu_de: "Chuyển hội thoại và bỏ đơn đang soạn?",
      phu: "Biểu mẫu tạo đơn của hội thoại hiện tại chưa được lưu.",
      nut: "Bỏ đơn đang soạn",
      nguy_hiem: true,
    });
    if (!dongY) return false;
  }
  window.donTaoDongNgay(false);
  return true;
}

document.addEventListener("click", (e) => {
  const nutHt = e.target.closest("[data-tao-don-ht]");
  if (nutHt && state.convDangMo) {
    donTaoMo(state.convDangMo);
  }
});

document.addEventListener("keydown", (ev) => {
  if (ev.key !== "Escape" || (typeof hoiDangMo !== "undefined" && hoiDangMo) || !donTaoDangMo()) return;
  ev.preventDefault();
  ev.stopImmediatePropagation();
  donTaoYeuCauDong();
});
