/* ---------------- Form Tạo Đơn hàng 5 Nhóm & Chỉnh sửa Đơn tại chỗ ---------------- */

function _donAnhSpHtml(sp) {
  return typeof khoVeAnhSp === "function"
    ? khoVeAnhSp(sp)
    : '<span class="kho__anh kho__anh--trong" aria-hidden="true">—</span>';
}

function _donLocGoiYKhach(tuKhoa) {
  const tk = _boDauTiengViet(tuKhoa || "").trim();
  const ds = donForm.dsKhachTim || [];
  if (!tk) return ds.slice(0, 12);
  return ds
    .filter((c) => _boDauTiengViet(`${c.display_name || ""} ${c.phone || ""}`).includes(tk))
    .slice(0, 15);
}

function _donVe5NhomForm() {
  const laSua = donForm.cheDo === "edit";
  const doiThuongMai = laSua ? _donCoThayDoiThuongMaiKhiSua() : true;
  const qData = donForm.quote?.quote || null;
  const lineQuoteMap = new Map((qData?.items || []).map((it) => [String(it.item_code), it]));

  // 1. Khách hàng (1 ô autocomplete tên/SĐT, không UUID, không dropdown C360/hội thoại riêng)
  let muc1Html = "";
  if (donForm.khoaNguCanh || laSua) {
    const tenKh = donForm.contactInfo?.display_name || donForm.conversationInfo?.customer_name || "Khách hàng";
    const sdtKh = donForm.contactInfo?.phone && !String(donForm.contactInfo.phone).includes("*")
      ? donForm.contactInfo.phone
      : "";
    const kenhTxt = donForm.conversationInfo
      ? dhTenKenhChuan(donForm.conversationInfo.nen_tang || donForm.conversationInfo.channel)
      : "";
    muc1Html = `
      <div class="dh-kh-chon">
        <div class="dh-kh-chon__thong-tin">
          <b>${esc(tenKh)}</b>
          ${sdtKh ? `<span class="dh-sub mono">${esc(sdtKh)}</span>` : ""}
        </div>
        <div class="dh-chan-nhom">
          ${kenhTxt ? `<span class="tag tag--auto">Hội thoại ${esc(kenhTxt)}</span>` : ""}
          <span class="dh-sub">Đã gắn theo ngữ cảnh</span>
        </div>
      </div>`;
  } else {
    const goiYKh = donForm.moGoiYKhach ? _donLocGoiYKhach(donForm.tuKhoaKhach) : [];
    const tenDangChon = donForm.contactInfo?.display_name || "";
    const sdtDangChon = donForm.contactInfo?.phone && !String(donForm.contactInfo.phone).includes("*")
      ? donForm.contactInfo.phone
      : "";
    muc1Html = donForm.contactId ? `
      <div class="dh-kh-chon">
        <div class="dh-kh-chon__thong-tin">
          <b>${esc(tenDangChon || "Khách hàng đã chọn")}</b>
          ${sdtDangChon ? `<span class="dh-sub mono">${esc(sdtDangChon)}</span>` : ""}
        </div>
        <button type="button" class="btn btn--sm btn--ghost" data-don-bo-khach="1">Đổi khách hàng</button>
      </div>` : (coQuyen("khach.doc") ? `
      <div class="kho-sku-tim-boc" data-don-khach-boc="1">
        <input type="search" id="donTaoTimKhach" data-don-tim-khach="1" value="${esc(donForm.tuKhoaKhach)}" placeholder="Tìm khách hàng theo tên hoặc số điện thoại…" autocomplete="off" maxlength="100">
        <div class="kho-sku-tim-pop" ${donForm.moGoiYKhach ? "" : "hidden"}>
          ${donForm.dangTimKhach && !goiYKh.length
            ? '<div class="dh-sub dh-pop-rong">Đang tìm khách hàng…</div>'
            : (goiYKh.length ? goiYKh.map((c) => {
                const sdt = c.phone && !String(c.phone).includes("*") ? c.phone : "";
                return `
                  <button type="button" class="kho-sku-tim-muc" data-don-chon-khach-item="${esc(c.id)}">
                    <b>${esc(c.display_name || "Khách hàng")}</b>
                    <span class="mono dh-sub">${esc(sdt || "Chưa có SĐT")}</span>
                  </button>`;
              }).join("")
              : '<div class="dh-sub dh-pop-rong">Không tìm thấy khách hàng phù hợp.</div>')}
        </div>
      </div>` : '<p class="dh-sub">Tài khoản không có quyền tra cứu danh sách khách hàng.</p>');
  }

  // 3. Sản phẩm đặt mua (autocomplete + bảng 6 cột: hình ảnh, tên & SKU, đơn giá, số lượng, thành tiền, xóa; thu gọn khi trống)
  const goiYSp = donForm.moGoiYSp ? _donLocGoiYSp(donForm.tuKhoaSp) : [];
  const bangSpHtml = donForm.items.length ? `
    <div class="bang-cuon">
      <table class="bang dh-sp-bang">
        <thead>
          <tr>
            <th class="dh-sp-bang__anh-col">Hình ảnh</th>
            <th>Sản phẩm</th>
            <th class="bang__so">Đơn giá</th>
            <th class="bang__so">Số lượng</th>
            <th class="bang__so">Thành tiền</th>
            <th class="bang__so">Xóa</th>
          </tr>
        </thead>
        <tbody>
          ${donForm.items.map((it) => {
            const qLine = lineQuoteMap.get(it.item_code);
            const donGia = qLine ? Number(qLine.price_list_rate_vnd) : Number(it.price_list_rate_vnd || 0);
            const giamDong = qLine ? (Number(qLine.line_promo_discount_vnd || 0) + Number(qLine.allocated_order_discount_vnd || 0)) : 0;
            const thanhTien = qLine ? Number(qLine.net_line_total_vnd) : (donGia * Number(it.qty || 0));
            return `
              <tr>
                <td class="dh-sp-bang__anh-col">${_donAnhSpHtml(it)}</td>
                <td>
                  <b>${esc(it.item_name)}</b>
                  <div class="dh-sub"><code class="sp-code">${esc(it.item_code)}</code></div>
                </td>
                <td class="bang__so mono">${esc(vnd0(donGia))}</td>
                <td class="bang__so">
                  <div class="dh-sl-hop">
                    <button type="button" class="btn btn--sm dh-sl-nut" data-don-sl-giam="${esc(it.item_code)}" aria-label="Giảm số lượng ${esc(it.item_code)}">−</button>
                    <input type="number" min="1" step="1" value="${Number(it.qty || 1)}" data-don-sl-nhap="${esc(it.item_code)}" aria-label="Số lượng ${esc(it.item_code)}">
                    <button type="button" class="btn btn--sm dh-sl-nut" data-don-sl-tang="${esc(it.item_code)}" aria-label="Tăng số lượng ${esc(it.item_code)}">+</button>
                  </div>
                </td>
                <td class="bang__so mono">
                  <b>${esc(vnd0(thanhTien))}</b>
                  ${giamDong > 0 ? `<div class="dh-sub">Giảm −${esc(vnd0(giamDong))}</div>` : ""}
                </td>
                <td class="bang__so">
                  <button type="button" class="btn btn--sm btn--ghost" data-don-xoa-sp="${esc(it.item_code)}" aria-label="Xóa ${esc(it.item_code)}">✕</button>
                </td>
              </tr>`;
          }).join("")}
        </tbody>
      </table>
    </div>` : '<p class="dh-sub dh-sp-trong">Chưa có sản phẩm nào — tìm và bấm chọn ở ô trên.</p>';

  // 4. Vận chuyển (chỉ đọc qua API hãng; chỉ nhập thủ công khi không dùng hãng tích hợp hoặc có ngoại lệ được cấp quyền)
  const coHang = _donCoHangVanChuyenTichHop();
  const nhapTay = _donChoPhepNhapPhiThuCong();
  const coNgoaiLe = _donCoNgoaiLePhiThuCong();
  const daCoPhi = donForm.shippingFeeVnd != null;
  const nutTinhPhiNhan = donForm.dangTinhPhiShip
    ? "Đang tính phí…"
    : ((donForm.phiShipKetQua || donForm.phiShipCanTinhLai || daCoPhi) ? "Tính lại phí vận chuyển" : "Tính phí vận chuyển");

  let phiShipHtml = "";
  if (coHang && !nhapTay) {
    let giaTriPhiHtml = '<span class="dh-sub">Chưa tính</span>';
    if (daCoPhi && donForm.phiShipCanTinhLai) {
      giaTriPhiHtml = `<span class="mono dh-phi-cu">${esc(vnd0(donForm.shippingFeeVnd))}</span> <span class="tag tag--huy">Không còn hợp lệ</span>`;
    } else if (daCoPhi) {
      giaTriPhiHtml = `<b class="mono">${esc(vnd0(donForm.shippingFeeVnd))}</b>`;
    }
    const metaParts = [];
    if (donForm.phiShipKetQua && !donForm.phiShipCanTinhLai) {
      if (donForm.phiShipKetQua.ten_hang || donForm.phiShipKetQua.hang) {
        metaParts.push(donForm.phiShipKetQua.ten_hang || donForm.phiShipKetQua.hang);
      }
      if (donForm.phiShipKetQua.khoi_luong_gram) metaParts.push(`${num(donForm.phiShipKetQua.khoi_luong_gram)} g`);
      if (donForm.phiShipKetQua.ngay_du_kien_giao) metaParts.push(`Dự kiến ${dhFullTime(donForm.phiShipKetQua.ngay_du_kien_giao)}`);
    } else if (donForm.phiShipNguon === "ai_proposal" && daCoPhi && !donForm.phiShipCanTinhLai) {
      metaParts.push("Phí từ đề xuất AI");
    }
    phiShipHtml = `
      <div class="dh-ship-fee-row">
        <div class="dh-ship-fee-row__gt">
          <span class="dh-sub">Phí vận chuyển</span>
          <div class="dh-ship-fee-row__so">${giaTriPhiHtml}</div>
          ${metaParts.length ? `<span class="dh-sub">${esc(metaParts.join(" · "))}</span>` : ""}
        </div>
        <div class="dh-chan-nhom">
          <button type="button" class="btn btn--sm" data-don-tinh-phi-ship="1" ${donForm.dangTinhPhiShip || donForm.dangGui ? "disabled" : ""}>${esc(nutTinhPhiNhan)}</button>
          ${coNgoaiLe ? '<button type="button" class="btn btn--sm btn--ghost" data-don-bat-phi-thu-cong="1">Nhập thủ công</button>' : ""}
        </div>
      </div>`;
  } else {
    phiShipHtml = `
      <div class="dh-ship-manual-row">
        <label class="field">
          <span>Phí vận chuyển (VND)</span>
          <input type="number" min="0" step="1000" value="${donForm.shippingFeeVnd == null ? "" : Number(donForm.shippingFeeVnd)}" data-don-ship-fee="1" placeholder="Nhập phí vận chuyển">
        </label>
        ${coHang ? '<button type="button" class="btn btn--sm btn--ghost" data-don-tat-phi-thu-cong="1">Tính qua hãng</button>' : ""}
      </div>
      ${!coHang && donForm.hangVanChuyen ? '<p class="dh-sub">Chưa kích hoạt hãng vận chuyển tích hợp — nhập phí vận chuyển thủ công.</p>' : ""}`;
  }

  // 5. Thanh toán, khuyến mãi và voucher (giảm thuật ngữ kỹ thuật)
  const tamTinhTam = donForm.items.reduce((s, x) => s + Number(x.price_list_rate_vnd || 0) * Number(x.qty || 0), 0);
  const phiShipTamHien = (!donForm.phiShipCanTinhLai && donForm.shippingFeeVnd != null) ? Number(donForm.shippingFeeVnd) : null;
  let tongHopHtml = "";

  if (laSua && !doiThuongMai) {
    tongHopHtml = `
      <div class="dh-baogia-hop is-valid">
        <b>Chỉ cập nhật thông tin giao nhận / ghi chú</b>
        <div class="dh-sub">Sản phẩm, ưu đãi và phí vận chuyển giữ nguyên. Tổng thanh toán: <b>${esc(vnd0(donForm.banGocSua.payableTotalVnd))}</b>.</div>
      </div>`;
  } else if (donForm.quote && qData) {
    const tamTinhBaoGia = Number(qData.subtotal_vnd ?? qData.goods_subtotal_vnd ?? tamTinhTam);
    const tongMoi = Number(qData.grand_total_vnd ?? qData.payable_total_vnd ?? (Number(qData.goods_net_total_vnd || 0) + Number(qData.shipping_fee_final_vnd || 0)));
    const soSanhHtml = (laSua && donForm.banGocSua) ? `
      <div class="dh-so-sanh-luoi">
        <div>
          <span class="dh-sub">Trước chỉnh sửa</span>
          <div><b>${esc(vnd0(donForm.banGocSua.payableTotalVnd))}</b></div>
        </div>
        <div>
          <span class="dh-sub">Sau chỉnh sửa</span>
          <div><b>${esc(vnd0(tongMoi))}</b></div>
        </div>
        <div>
          <span class="dh-sub">Chênh lệch</span>
          <div><b>${tongMoi - donForm.banGocSua.payableTotalVnd >= 0 ? "+" : ""}${esc(vnd0(tongMoi - donForm.banGocSua.payableTotalVnd))}</b></div>
        </div>
      </div>` : "";

    tongHopHtml = `
      <div class="dh-baogia-hop is-valid">
        <div class="dh-ct-khoi__dau">
          <b>Giá bán, tồn kho và ưu đãi đã được kiểm tra</b>
          <span class="dh-sub">Hiệu lực đến ${esc(dhFullTime(donForm.quote.expires_at))}</span>
        </div>
        <div class="dh-tien-bang dh-tien-bang--kv">
          <div class="dh-tien-dong"><span>Tạm tính hàng hóa</span><b class="mono">${esc(vnd0(tamTinhBaoGia))}</b></div>
          <div class="dh-tien-dong"><span>Ưu đãi khuyến mãi / voucher${qData.applied_policy_code ? ` (${esc(qData.applied_policy_code)})` : ""}</span><b class="mono">${Number(qData.promo_discount_vnd || 0) > 0 ? `-${esc(vnd0(qData.promo_discount_vnd))}` : "0đ"}</b></div>
          <div class="dh-tien-dong"><span>Phí vận chuyển</span><b class="mono">${esc(vnd0(qData.shipping_fee_final_vnd))}</b></div>
          <div class="dh-tien-dong dh-tien-dong--tong"><span>Tổng thanh toán</span><span class="mono">${esc(vnd0(tongMoi))}</span></div>
          <div class="dh-tien-dong"><span>Phương thức thanh toán</span><b>Thanh toán khi nhận hàng (COD)</b></div>
        </div>
        ${soSanhHtml}
      </div>`;
  } else {
    tongHopHtml = `
      <div class="dh-baogia-hop${donForm.quoteBiHuyDoSua ? " is-stale" : ""}">
        <b>${donForm.quoteBiHuyDoSua ? "Thông tin đơn hàng vừa thay đổi — cần tính lại tổng tiền" : "Chưa kiểm tra tổng tiền và ưu đãi"}</b>
        <div class="dh-tien-bang dh-tien-bang--kv">
          <div class="dh-tien-dong"><span>Tạm tính hàng hóa</span><b class="mono">${esc(vnd0(tamTinhTam))}</b></div>
          <div class="dh-tien-dong"><span>Phí vận chuyển</span>${phiShipTamHien != null ? `<b class="mono">${esc(vnd0(phiShipTamHien))}</b>` : '<span class="dh-sub">Chưa tính</span>'}</div>
        </div>
        <div class="dh-sub">Bấm <b>Tính tổng tiền &amp; ưu đãi</b> để kiểm tra giá bán, khuyến mãi và tồn kho khả dụng trước khi xác nhận đơn.</div>
      </div>`;
  }

  // Bằng chứng khách hàng xác nhận (lồng gọn trong Nhóm 5 để giữ đúng 5 nhóm và bảo toàn bằng chứng nghiệp vụ)
  const xacNhanKhachHtml = (!laSua || doiThuongMai) ? `
    <div class="dh-xac-nhan-khach">
      ${donForm.conversationId && coQuyen("hoi_thoai.doc") ? `
        <div class="dh-form-luoi-2">
          <label class="field">
            <span>Hình thức xác nhận của khách</span>
            <select data-don-loai-xacnhan="1">
              <option value="manual" ${donForm.loaiXacNhan === "manual" ? "selected" : ""}>Ghi chú xác nhận của nhân viên</option>
              <option value="message" ${donForm.loaiXacNhan === "message" ? "selected" : ""}>Tin nhắn khách xác nhận trong hội thoại</option>
            </select>
          </label>
          ${donForm.loaiXacNhan === "message" ? `
            <div class="field">
              <span>Tin nhắn khách xác nhận <button type="button" class="nk-tung" data-don-tai-tin="1">${donForm.dangTaiTin ? "Đang tải…" : "Làm mới"}</button></span>
              <select data-don-chon-tin="1">
                <option value="">-- Chọn tin nhắn khách xác nhận --</option>
                ${donForm.dsTinKhach.map((m) => `<option value="${esc(m.id)}" ${m.id === donForm.tinNhanXacNhanId ? "selected" : ""} ${!m.hopThoiDiemQuote ? "disabled" : ""}>${m.hopThoiDiemQuote ? "✓ " : "[Trước lúc tính giá] "}${esc(m.content.slice(0, 72))} (${esc(dhFullTime(m.created_at))})</option>`).join("")}
              </select>
            </div>` : `
            <label class="field">
              <span>Ghi chú xác nhận của khách hàng *</span>
              <input type="text" maxlength="300" data-don-ghichu-xacnhan="1" value="${esc(donForm.ghiChuXacNhan)}" placeholder="VD: Khách đồng ý chốt đơn qua điện thoại / tin nhắn">
            </label>`}
        </div>` : `
        <label class="field">
          <span>Ghi chú xác nhận của khách hàng *</span>
          <input type="text" maxlength="300" data-don-ghichu-xacnhan="1" value="${esc(donForm.ghiChuXacNhan)}" placeholder="VD: Khách đồng ý chốt đơn qua điện thoại / tin nhắn">
        </label>`}
    </div>` : "";

  return `
    ${donForm.deXuatAi ? `
      <div class="dh-baogia-hop is-valid" role="status">
        <b>Tiếp nhận đề xuất đơn hàng từ AI</b>
        <div class="dh-sub">
          ${esc(donForm.deXuatAi.tieu_de || "Đề xuất tạo đơn")}${donForm.deXuatAi.phi_de_xuat_vnd > 0 ? ` · Phí vận chuyển đề xuất: <b>${esc(vnd0(donForm.deXuatAi.phi_de_xuat_vnd))}</b>` : ""}.
          Kiểm tra lại thông tin, tính phí vận chuyển và tổng tiền trước khi xác nhận đơn.
        </div>
      </div>` : ""}
    ${donForm.loi ? `
      <div class="kho-hold-khung" role="alert">
        <div class="kho-hold-khung__tieu-de">Không thể thực hiện thao tác</div>
        <div class="dh-sub">${esc(donForm.loi)}</div>
      </div>` : ""}

    <section class="dh-form-muc">
      <h4 class="dh-form-muc__tieu">1. Khách hàng</h4>
      ${muc1Html}
    </section>

    <section class="dh-form-muc">
      <div class="dh-form-muc__tieu">
        <span>2. Thông tin giao nhận</span>
        ${donForm.contactInfo ? '<button type="button" class="btn btn--sm btn--ghost" data-don-dien-tu-c360="1">Điền từ hồ sơ khách</button>' : ""}
      </div>
      ${donForm.contactInfo?.addresses?.length ? `<label class="field"><span>Địa chỉ đã lưu</span>
        <select data-don-dia-chi><option value="">Nhập địa chỉ mới / giữ thông tin hiện tại</option>
        ${donForm.contactInfo.addresses.map((a) => `<option value="${esc(a.id)}" ${donForm.diaChiDaChon === a.id ? "selected" : ""}>${esc(a.label)}${a.is_default ? " · Mặc định" : ""} · ${esc(a.receiver_name)} · ${esc(a.full_address)}</option>`).join("")}</select></label>` : ""}
      ${donForm.loiDiaChi ? `<p class="kh-err">Không tải được sổ địa chỉ: ${esc(donForm.loiDiaChi)}</p>` : ""}
      <div class="dh-form-luoi-2">
        <label class="field"><span>Họ tên người nhận *</span>
          <input type="text" name="khach_ten" maxlength="120" value="${esc(donForm.khachTen)}" data-don-truong="khachTen" placeholder="Nguyễn Minh Anh"></label>
        <label class="field"><span>Số điện thoại *</span>
          <input type="tel" name="khach_sdt" maxlength="20" value="${esc(donForm.khachSdt)}" data-don-truong="khachSdt" placeholder="0901234567"></label>
      </div>
      <label class="field"><span>Địa chỉ giao hàng *</span>
        <input type="text" name="khach_dia_chi" maxlength="300" value="${esc(donForm.khachDiaChi)}" data-don-truong="khachDiaChi" placeholder="Số nhà, đường, phường/xã, quận/huyện, tỉnh/thành phố"></label>
      ${donForm.contactInfo?.luuDiaChiDuoc ? '<button type="button" class="btn btn--sm btn--ghost" data-don-luu-dia-chi>Lưu thành địa chỉ mới trong hồ sơ…</button>' : ""}
      <p class="panel__note">Chỉnh sửa thông tin giao nhận ở đây chỉ áp dụng cho đơn hàng này.</p>
    </section>

    <section class="dh-form-muc">
      <div class="dh-form-muc__tieu">
        <span>3. Sản phẩm đặt mua</span>
        <span class="dh-sub">${donForm.dangTaiSp ? "Đang tải sản phẩm…" : (donForm.items.length ? `${num(donForm.items.reduce((s, x) => s + Number(x.qty || 0), 0))} sản phẩm` : "")}</span>
      </div>
      <div class="kho-sku-tim-boc" data-don-sp-boc="1">
        <input type="search" id="donTaoTimSp" data-don-tim-sp="1" value="${esc(donForm.tuKhoaSp)}" placeholder="Tìm sản phẩm theo tên hoặc mã SKU…" autocomplete="off">
        <div class="kho-sku-tim-pop" ${donForm.moGoiYSp && goiYSp.length ? "" : "hidden"}>
          ${goiYSp.map((sp) => {
            const giaTxt = sp.co_gia && sp.gia_ban_vnd != null ? vnd0(sp.gia_ban_vnd) : "Chưa có giá";
            const tonTxt = sp.hold_active ? "Đang khóa tồn" : (!sp.co_bin ? "Chưa có tồn kho" : `Khả dụng: ${num(sp.available_for_sale)}`);
            return `
              <button type="button" class="kho-sku-tim-muc" data-don-chon-sp="${esc(sp.item_code)}">
                <span class="dh-sp-goi-y__trai">
                  ${_donAnhSpHtml(sp)}
                  <span>
                    <b>${esc(sp.item_name || sp.item_code)}</b>
                    <div class="dh-sub"><code class="sp-code">${esc(sp.item_code)}</code></div>
                  </span>
                </span>
                <span class="mono dh-sp-goi-y__phai">
                  <b>${esc(giaTxt)}</b>
                  <span class="dh-sub">${esc(tonTxt)}</span>
                </span>
              </button>`;
          }).join("")}
        </div>
      </div>
      ${bangSpHtml}
    </section>

    <section class="dh-form-muc">
      <div class="dh-form-muc__tieu">
        <span>4. Vận chuyển và ghi chú giao hàng</span>
        <span class="dh-sub">Hãng vận chuyển: <b>${esc(donForm.hangVanChuyen?.ten_hang || "Đang kiểm tra…")}</b></span>
      </div>
      ${phiShipHtml}
      ${donForm.phiShipCanTinhLai ? '<p class="kh-err" role="status">Địa chỉ giao hàng hoặc sản phẩm vừa thay đổi — phí vận chuyển cũ không còn hợp lệ, vui lòng bấm <b>Tính lại phí vận chuyển</b>.</p>' : ""}
      ${donForm.phiShipLoi ? `<p class="kh-err" role="alert">${esc(donForm.phiShipLoi)}</p>` : ""}
      <div class="${laSua ? "dh-form-luoi-2" : ""}">
        <label class="field">
          <span>Ghi chú giao hàng</span>
          <textarea name="ghi_chu" rows="2" maxlength="500" data-don-truong="ghiChu" placeholder="Ghi chú cho bộ phận đóng gói / giao nhận…">${esc(donForm.ghiChu)}</textarea>
        </label>
        ${laSua ? `
          <label class="field">
            <span>Lý do chỉnh sửa đơn *</span>
            <textarea rows="2" maxlength="500" data-don-truong="amendReason" placeholder="VD: Khách đổi số lượng / cập nhật địa chỉ nhận hàng…">${esc(donForm.amendReason)}</textarea>
          </label>` : ""}
      </div>
    </section>

    <section class="dh-form-muc">
      <div class="dh-form-muc__tieu">
        <span>5. Thanh toán, khuyến mãi và voucher</span>
        ${(!laSua || doiThuongMai) ? `
          <button type="button" class="btn btn--sm btn--primary" data-don-tinh-baogia="1" ${donForm.dangTinhQuote || donForm.dangGui ? "disabled" : ""}>
            ${donForm.dangTinhQuote ? "Đang kiểm tra giá…" : (donForm.quote ? "Tính lại tổng tiền" : "Tính tổng tiền & ưu đãi")}
          </button>` : ""}
      </div>
      <label class="field">
        <span>Mã voucher <em class="hint">để trống để tự áp ưu đãi tốt nhất</em></span>
        <input type="text" maxlength="64" value="${esc(donForm.voucherCode)}" data-don-voucher="1" placeholder="VD: BLANICA20">
      </label>
      ${tongHopHtml}
      ${xacNhanKhachHtml}
    </section>`;
}

function _donGanSuKienVungForm(rootEl) {
  if (!rootEl || rootEl._daGanDonForm) return;
  rootEl._daGanDonForm = true;

  rootEl.addEventListener("input", (e) => {
    const t = e.target;
    if (t.dataset.donTruong) {
      donForm[t.dataset.donTruong] = t.value;
      if (["khachTen","khachSdt","khachDiaChi"].includes(t.dataset.donTruong)) {
        donForm.daSuaTruong = donForm.daSuaTruong || {};
        donForm.daSuaTruong[t.dataset.donTruong] = true;
        donForm.nguoiNhanDaSua = true; donForm.diaChiDaChon = "";
        const chon = rootEl.querySelector("[data-don-dia-chi]"); if (chon) chon.value = "";
        if (t.dataset.donTruong === "khachDiaChi") {
          const truoc = donForm.phiShipCanTinhLai;
          _donDanhDauDoiThongTinAnhHuongPhi();
          if (donForm.phiShipCanTinhLai !== truoc) _donVeGiaoDienHienHanh(true);
        }
      }
      return;
    }
    if (t.dataset.donGhiChuXacnhan || t.hasAttribute("data-don-ghichu-xacnhan")) {
      donForm.ghiChuXacNhan = t.value;
      donForm.quoteDaXacNhan = false;
      return;
    }
    if (t.hasAttribute("data-don-tim-khach")) {
      donForm.tuKhoaKhach = t.value;
      donForm.moGoiYKhach = true;
      _donVeGiaoDienHienHanh(true);
      _donDatHenTimKhach(t.value);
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
      if (!_donChoPhepNhapPhiThuCong()) return;
      donForm.shippingFeeVnd = t.value === "" ? null : Number(t.value);
      donForm.phiShipNguon = "manual";
      donForm.phiShipCanTinhLai = false;
      donForm.phiShipLoi = "";
      _donHuyHieuLucQuote(true);
      _donVeGiaoDienHienHanh(true);
    }
  });

  rootEl.addEventListener("focusin", (e) => {
    if (e.target.hasAttribute("data-don-tim-khach")) {
      if (!donForm.moGoiYKhach) {
        donForm.moGoiYKhach = true;
        _donVeGiaoDienHienHanh(true);
      }
      if (!donForm.dsKhachTim.length && !donForm.dangTimKhach) {
        _donTimKhachAutocomplete(donForm.tuKhoaKhach, true);
      }
      return;
    }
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
    if (t.dataset.donSlNhap) {
      const it = donForm.items.find((x) => x.item_code === t.dataset.donSlNhap);
      if (it) {
        const sl = Math.max(1, Math.round(Number(t.value || 1)));
        it.qty = sl;
        _donDanhDauDoiThongTinAnhHuongPhi();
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

  rootEl.addEventListener("click", (e) => {
    if (e.target.closest("[data-don-luu-dia-chi]")) {
      _donLuuDiaChiMoi();
      return;
    }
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
    const chonKh = e.target.closest("[data-don-chon-khach-item]");
    if (chonKh) {
      _donChonKhachTuGoiY(chonKh.dataset.donChonKhachItem);
      return;
    }
    if (e.target.closest("[data-don-bo-khach]")) {
      _donBoChonKhach();
      return;
    }
    if (e.target.closest("[data-don-dien-tu-c360]") && donForm.contactInfo) {
      if (donForm.contactInfo.display_name) donForm.khachTen = donForm.contactInfo.display_name;
      if (donForm.contactInfo.phone && !String(donForm.contactInfo.phone).includes("*")) {
        donForm.khachSdt = donForm.contactInfo.phone;
      }
      if (donForm.contactInfo.address) {
        donForm.khachDiaChi = donForm.contactInfo.address;
        _donDanhDauDoiThongTinAnhHuongPhi();
      }
      _donVeGiaoDienHienHanh();
      return;
    }
    if (e.target.closest("[data-don-tinh-phi-ship]")) {
      _donTinhPhiVanChuyen();
      return;
    }
    if (e.target.closest("[data-don-bat-phi-thu-cong]")) {
      if (_donCoNgoaiLePhiThuCong()) {
        donForm.nhapPhiThuCong = true;
        donForm.phiShipNguon = "manual";
        donForm.phiShipCanTinhLai = false;
        donForm.phiShipLoi = "";
        _donVeGiaoDienHienHanh();
      }
      return;
    }
    if (e.target.closest("[data-don-tat-phi-thu-cong]")) {
      donForm.nhapPhiThuCong = false;
      donForm.phiShipNguon = donForm.phiShipKetQua ? "api" : "none";
      if (donForm.phiShipKetQua) {
        donForm.shippingFeeVnd = donForm.phiShipKetQua.phi_van_chuyen_vnd;
        _donDanhDauDoiThongTinAnhHuongPhi();
      } else {
        donForm.shippingFeeVnd = null;
      }
      _donHuyHieuLucQuote(true);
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
        _donDanhDauDoiThongTinAnhHuongPhi();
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
      _donDanhDauDoiThongTinAnhHuongPhi();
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
    if (donForm.moGoiYKhach && !e.target.closest("[data-don-khach-boc]")) {
      donForm.moGoiYKhach = false;
      const popKh = rootEl.querySelector("[data-don-khach-boc] .kho-sku-tim-pop");
      if (popKh) popKh.hidden = true;
    }
    if (donForm.moGoiYSp && !e.target.closest("[data-don-sp-boc]")) {
      donForm.moGoiYSp = false;
      const popSp = rootEl.querySelector("[data-don-sp-boc] .kho-sku-tim-pop");
      if (popSp) popSp.hidden = true;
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
  div.setAttribute("aria-label", "Tạo đơn hàng");
  div.hidden = true;
  document.body.append(div);
  donTaoModalEl = div;
  _donGanSuKienVungForm(div);
  return div;
}

function _donVeGiuFocusVaScroll(container, giuFocus, html) {
  const ae = document.activeElement;
  let focusSel = "";
  let selStart = null;
  if (giuFocus && ae && container.contains(ae)) {
    if (ae.id) focusSel = `#${ae.id}`;
    else if (ae.dataset && ae.dataset.donTruong) focusSel = `[data-don-truong="${ae.dataset.donTruong}"]`;
    else if (ae.hasAttribute("data-don-voucher")) focusSel = "[data-don-voucher]";
    else if (ae.hasAttribute("data-don-ship-fee")) focusSel = "[data-don-ship-fee]";
    else if (ae.hasAttribute("data-don-ghichu-xacnhan")) focusSel = "[data-don-ghichu-xacnhan]";
    if (typeof ae.selectionStart === "number") selStart = ae.selectionStart;
  }
  const thanCu = container.querySelector(".sp-modal__than");
  const scrollCu = thanCu ? thanCu.scrollTop : 0;
  container.innerHTML = html;
  const thanMoi = container.querySelector(".sp-modal__than");
  if (thanMoi) thanMoi.scrollTop = scrollCu;
  if (focusSel) {
    const el = container.querySelector(focusSel);
    if (el) {
      el.focus({ preventScroll: true });
      if (typeof el.setSelectionRange === "function" && el.type !== "number") {
        const pos = selStart != null ? Math.min(selStart, (el.value || "").length) : (el.value || "").length;
        el.setSelectionRange(pos, pos);
      }
    }
  }
}

function _donVeGiaoDienHienHanh(giuFocus = false) {
  if (!donForm.mo) return;
  if (donForm.cheDo === "edit") {
    const modalCt = $("#orderDetail");
    if (modalCt && dhState.detail) window.donTaoVeTrongChiTiet(modalCt, dhState.detail, giuFocus);
    return;
  }
  const modal = _donDamBaoModalTao();
  _donVeGiuFocusVaScroll(modal, giuFocus, `
    <div class="cong__form" id="donTaoForm">
      <div class="sp-modal__dau">
        <div>
          <h2 class="sp-modal__tieu-de">Tạo đơn hàng</h2>
          <p class="sp-modal__phu">Giá bán, khuyến mãi và tồn kho được kiểm tra trực tiếp trước khi xác nhận đơn.</p>
        </div>
        <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-don-tao-dong="1" aria-label="Đóng">✕</button>
      </div>
      <div class="sp-modal__than">${_donVe5NhomForm()}</div>
      <div class="sp-modal__chan">
        <div class="dh-chan-trai-phai">
          <span class="dh-sub">${donForm.quote ? "Đã kiểm tra giá và tồn kho — sẵn sàng xác nhận đơn hàng." : "Chọn khách hàng, sản phẩm và tính tổng tiền trước khi xác nhận."}</span>
          <div class="dh-chan-nhom">
            <button type="button" class="btn btn--sm btn--ghost" data-don-tao-dong="1" ${donForm.dangGui ? "disabled" : ""}>Hủy</button>
            <button type="button" class="btn btn--sm btn--primary" id="donTaoGui" data-don-luu="truc_tiep" ${donForm.dangGui || donForm.dangTinhQuote ? "disabled" : ""}>${donForm.dangGui ? "Đang xác nhận…" : "Xác nhận đơn hàng"}</button>
          </div>
        </div>
      </div>
    </div>`);
}

window.donTaoVeTrongChiTiet = function (modalCt, ct, giuFocus = false) {
  if (!modalCt || !ct) return;
  _donGanSuKienVungForm(modalCt);
  const doiThuongMai = _donCoThayDoiThuongMaiKhiSua();
  _donVeGiuFocusVaScroll(modalCt, giuFocus, `
    <div class="cong__form dh-form-lon">
      <div class="sp-modal__dau">
        <div>
          <div class="dh-chan-nhom">
            <h2 class="sp-modal__tieu-de" id="orderDetailTitle" tabindex="-1">Chỉnh sửa đơn hàng · <span class="mono">${esc(donForm.maDon)}</span></h2>
          </div>
          <p class="sp-modal__phu">Khách hàng và mã đơn được giữ cố định · Lưu hoặc Hủy để quay lại chi tiết đơn hàng.</p>
        </div>
        <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-don-huy-sua="1" aria-label="Quay lại chi tiết đơn">✕</button>
      </div>
      <div class="sp-modal__than">${_donVe5NhomForm()}</div>
      <div class="sp-modal__chan">
        <div class="dh-chan-trai-phai">
          <span class="dh-sub">${doiThuongMai ? "Đã thay đổi sản phẩm, voucher hoặc phí vận chuyển — cần tính lại tổng tiền trước khi lưu." : "Chỉ thay đổi thông tin giao nhận / ghi chú."}</span>
          <div class="dh-chan-nhom">
            <button type="button" class="btn btn--sm btn--ghost" data-don-huy-sua="1" ${donForm.dangGui ? "disabled" : ""}>Hủy sửa</button>
            ${doiThuongMai
              ? `<button type="button" class="btn btn--sm btn--primary" data-don-luu="sua_san_pham" ${donForm.dangGui || donForm.dangTinhQuote ? "disabled" : ""}>${donForm.dangGui ? "Đang lưu…" : "Lưu chỉnh sửa đơn hàng"}</button>`
              : `<button type="button" class="btn btn--sm btn--primary" data-don-luu="sua_giao_hang" ${donForm.dangGui ? "disabled" : ""}>${donForm.dangGui ? "Đang lưu…" : "Lưu thông tin giao hàng"}</button>`}
          </div>
        </div>
      </div>
    </div>`);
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
  donForm.phiShipNguon = "api";
  donForm.phiShipKetQua = {
    hang: "",
    ten_hang: "",
    phi_van_chuyen_vnd: donForm.shippingFeeVnd,
    khoi_luong_gram: 0,
    ngay_du_kien_giao: null,
    van_tay: "",
  };

  const soLuongTheoSku = {};
  donForm.items = (ct.items || []).map((it) => {
    const qty = Number(it.qty || 1);
    soLuongTheoSku[it.item_code] = qty;
    return {
      item_code: it.item_code,
      item_name: it.item_name || it.item_code,
      image: it.image || "",
      stock_uom: "Cái",
      price_list_rate_vnd: Number(it.price_list_rate_vnd || 0),
      available_for_sale: qty,
      hold_active: false,
      co_bin: true,
      qty,
    };
  });
  donForm.phiShipKetQua.van_tay = _donVanTayPhiShip();

  donForm.banGocSua = {
    chuoiThuongMai: _donChuoiThuongMaiHienTai(),
    payableTotalVnd: Number(fin.payable_total_vnd || 0),
    goodsNetVnd: Number(fin.goods_net_total_vnd || 0),
    shipFinalVnd: Number(fin.shipping_fee_final_vnd || 0),
    soLuongTheoSku,
  };

  if (donForm.contactId) _donTaiChiTietKhach(donForm.contactId, false);
  _donTaiCauHinhVanChuyen();
  _donDamBaoDanhMucSp(true).then(() => {
    const mapSp = new Map((donForm.danhMucSp || []).map((s) => [s.item_code, s]));
    for (const row of donForm.items) {
      const live = mapSp.get(row.item_code);
      if (live) {
        row.image = live.image || row.image;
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
  _donTaiCauHinhVanChuyen();
  _donDamBaoDanhMucSp(false);
  _donTimKhachAutocomplete("", false);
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
  if (conv.customer_phone && !String(conv.customer_phone).includes("*")) {
    donForm.khachSdt = String(conv.customer_phone);
  }

  const modal = _donDamBaoModalTao();
  modal.hidden = false;
  if (typeof window.spMoModalLop === "function") {
    window.spMoModalLop(modal, { triggerEl: document.activeElement instanceof HTMLElement ? document.activeElement : null });
  } else modal.classList.remove("is-off");

  _donVeGiaoDienHienHanh();
  _donTaiCauHinhVanChuyen();
  _donDamBaoDanhMucSp(false);
  if (donForm.contactId) _donTaiChiTietKhach(donForm.contactId, true);
  _donTaiTinNhanKhach();
}

window.donTaoMoTuDeXuatAI = function (deXuat, conv = null) {
  if (!coQuyen("don.tao") || !coQuyen("kho.doc")) {
    toast("Tài khoản không có quyền tiếp nhận đề xuất tạo đơn (don.tao + kho.doc).", true);
    return;
  }
  const ts = deXuat?.tham_so || {};
  const sau = deXuat?.de_xuat?.sau || {};
  const phiDeXuat = Number(
    ts.phi_van_chuyen ?? ts.shipping_fee_vnd ?? sau.phi_van_chuyen ?? sau.shipping_fee_vnd ?? 0
  );
  _donDatLaiState();
  donForm.mo = true;
  donForm.cheDo = "create";
  donForm.khoaNguCanh = Boolean(conv?.id || deXuat?.conversation_id);
  donForm.conversationId = String(conv?.id || deXuat?.conversation_id || "");
  donForm.contactId = String(conv?.contact_id || ts.contact_id || "");
  if (donForm.conversationId) {
    donForm.conversationInfo = {
      id: donForm.conversationId,
      channel: conv?.channel || "webchat",
      nen_tang: conv?.nen_tang || conv?.channel || "webchat",
      customer_name: conv?.customer_name || ts.khach_ten || sau.nguoi_nhan || "Khách hàng",
    };
  }
  donForm.khachTen = String(ts.khach_ten || sau.nguoi_nhan || conv?.customer_name || "");
  donForm.khachSdt = String(ts.khach_sdt || sau.sdt || "");
  donForm.khachDiaChi = String(ts.khach_dia_chi || sau.dia_chi || "");
  donForm.ghiChu = String(ts.ghi_chu || sau.ghi_chu || "");
  donForm.voucherCode = String(ts.voucher_code || ts.ma_voucher || "");
  const coPhiDeXuat = Number.isFinite(phiDeXuat) && phiDeXuat > 0;
  donForm.shippingFeeVnd = coPhiDeXuat ? Math.round(phiDeXuat) : null;
  donForm.phiShipNguon = coPhiDeXuat ? "ai_proposal" : "none";
  donForm.deXuatAi = {
    id: String(deXuat?.id || ""),
    tieu_de: deXuat?.de_xuat?.tieu_de || "Đề xuất tạo đơn hàng từ AI",
    phi_de_xuat_vnd: coPhiDeXuat ? Math.round(phiDeXuat) : 0,
  };
  donForm.daSuaTruong = {
    khachTen: Boolean(donForm.khachTen),
    khachSdt: Boolean(donForm.khachSdt),
    khachDiaChi: Boolean(donForm.khachDiaChi),
  };
  const rawItems = Array.isArray(ts.items) && ts.items.length ? ts.items : (Array.isArray(sau.items) ? sau.items : []);
  if (rawItems.length) {
    donForm.deXuatItemsChoNap = rawItems;
    if (donForm.daTaiSp) _donNapItemsTuDeXuatAi();
  }

  const modal = _donDamBaoModalTao();
  modal.hidden = false;
  if (typeof window.spMoModalLop === "function") {
    window.spMoModalLop(modal, { triggerEl: document.activeElement instanceof HTMLElement ? document.activeElement : null });
  } else modal.classList.remove("is-off");

  _donVeGiaoDienHienHanh();
  _donTaiCauHinhVanChuyen();
  _donDamBaoDanhMucSp(false);
  if (donForm.contactId) _donTaiChiTietKhach(donForm.contactId, true);
  if (donForm.conversationId) _donTaiTinNhanKhach();
};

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
