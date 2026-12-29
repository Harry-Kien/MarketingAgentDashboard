/* ---------------- Sản phẩm của cửa hàng KHÔNG dùng ERPNext ----------------
 *
 * Chỉ nằm trong gói mặc định (dashboard/nguon.json) và đứng SAU 29a: nó thay
 * tab "Sản phẩm" vốn chỉ gọi được ERPNext, nên trước đây cửa hàng thường mở ra
 * thấy nút "+ Thêm sản phẩm" bị khoá.
 *
 * Bốn ô trước mắt: tên, giá, số lượng, ảnh. Mã, quy cách, thành phần… nằm
 * trong phần mở thêm — bắt nhập hết ngay từ đầu là người ta bỏ dở. */
(function () {
  /* "120.000", "120,000đ", "120k" → 120000. Không chắc thì trả null để hỏi lại:
     đoán sai một số 0 là AI báo sai giá cho khách. */
  window.snDocGia = function snDocGia(chu) {
    const s = String(chu ?? "").trim().toLowerCase().replace(/\s|đ|vnd/g, "");
    let n = null;
    if (/^\d+k$/.test(s)) n = Number(s.slice(0, -1)) * 1000;
    else if (/^\d+$/.test(s)) n = Number(s);
    else if (/^\d{1,3}([.,]\d{3})+$/.test(s)) n = Number(s.replace(/[.,]/g, ""));
    return n && Number.isSafeInteger(n) ? n : null;
  };

  /* Vì sao AI chưa chủ động bán một món đang bán. Trống = không thiếu gì. */
  window.snTrangThaiBan = function snTrangThaiBan(x) {
    if (x.gia == null) return "AI chưa chào món này, cần nhập giá";
    return x.du_tu_van ? "" : "AI chỉ báo giá, cần thêm chi tiết";
  };

  /* Trả { ô: câu báo }. Rỗng là lưu được. */
  window.snKiemForm = function snKiemForm(o) {
    const loi = {};
    if (!String(o.ten || "").trim()) loi.ten = "Nhập tên sản phẩm.";
    const gia = window.snDocGia(o.gia);
    if (!gia) loi.gia = "Nhập giá bằng số, ví dụ 120.000";
    else if (gia < 1000) loi.gia_thap = `Giá chỉ có ${gia}đ. Nếu đúng, bấm Lưu lần nữa.`;
    if (!/^\d*$/.test(String(o.so_luong ?? "").trim())) loi.so_luong = "Nhập số nguyên, ví dụ 20. Chưa có hàng thì để trống.";
    return loi;
  };

  const DS = ["da_phu_hop", "van_de_ho_tro", "thanh_phan_chinh"];
  const tachDs = (chu) => String(chu || "").split(/[,;\n]/).map((x) => x.trim()).filter(Boolean);
  const giaDep = (n) => Number(n).toLocaleString("vi-VN");

  /* Ảnh điện thoại nặng 5–10 MB; máy chủ chỉ nhận JPEG. Thu nhỏ ngay ở trình
     duyệt để người nhập không phải biết hai điều đó. */
  async function thanhJpeg(tep) {
    let anh;
    try {
      anh = await createImageBitmap(tep);
    } catch {
      throw new Error("Không mở được ảnh này. Hãy chọn ảnh JPG hoặc PNG.");
    }
    const tiLe = Math.min(1, 1600 / Math.max(anh.width, anh.height));
    const c = document.createElement("canvas");
    c.width = Math.max(1, Math.round(anh.width * tiLe));
    c.height = Math.max(1, Math.round(anh.height * tiLe));
    const ve = c.getContext("2d");
    // PNG nền trong suốt sang JPEG thành nền đen nếu không tô trước.
    ve.fillStyle = "#fff";
    ve.fillRect(0, 0, c.width, c.height);
    ve.drawImage(anh, 0, 0, c.width, c.height);
    const blob = await new Promise((xong) => c.toBlob(xong, "image/jpeg", 0.88));
    if (!blob) throw new Error("Không đổi được ảnh này sang JPG.");
    return blob;
  }

  let dongForm = null;
  window.spDongNganSanPham = () => { if (dongForm) dongForm(); };

  window.GAN_TAB["sp-danh-sach"] = function ganTabSanPhamNha(cho) {
    let du = null;
    let q = "";
    let lanAnh = 0;

    cho.innerHTML = `
      <div class="dh-bo"><section class="panel dh-khung">
        <h2 class="panel__head">Danh sách sản phẩm</h2>
        <div class="dh-toolbar sp-toolbar">
          <div class="sp-toolbar__trai">
            <input type="search" class="cvx__tim dh-search" maxlength="120" placeholder="Tìm theo tên hoặc mã…"
              aria-label="Tìm theo tên hoặc mã sản phẩm">
          </div>
          <div class="sp-toolbar__phai">
            <button type="button" class="btn btn--sm btn--primary" data-sn-them="1" hidden>+ Thêm sản phẩm</button>
          </div>
        </div>
        <div class="dh-ds"><p class="empty">Đang tải danh sách sản phẩm…</p></div>
      </section></div>`;
    const dsEl = cho.querySelector(".dh-ds");
    const suaDuoc = () => coQuyen("san_pham.sua");
    const themDuoc = () => suaDuoc() && coQuyen("gia_ban.sua");

    function ve() {
      cho.querySelector("[data-sn-them]").hidden = !themDuoc();
      if (!du) return;
      const tim = khongDau(q.trim());
      const ds = du.san_pham.filter((x) => !tim || khongDau(`${x.ten} ${x.ma}`).includes(tim));
      const bao = du.la_hang_mau
        ? `<div class="sp-canh-bao sp-canh-bao--vang"><b>Đây là hàng mẫu đi kèm phần mềm.</b>
            <span>Bấm «+ Thêm sản phẩm» để nhập món thật đầu tiên. Hàng mẫu sẽ tự biến mất.</span></div>` : "";
      if (!ds.length) {
        dsEl.innerHTML = `${bao}<p class="empty">${q ? "Không có sản phẩm nào khớp." : "Chưa có sản phẩm nào."}</p>`;
        return;
      }
      const nut = (x) => (du.la_hang_mau || !suaDuoc() ? "" : `
        <button type="button" class="btn btn--sm btn--ghost" data-sn-sua="${esc(x.ma)}">Sửa</button>
        <button type="button" class="btn btn--sm btn--ghost" data-sn-doi="${esc(x.ma)}">${x.ngung_ban ? "Bán lại" : "Ngừng bán"}</button>`);
      const giaBan = (x) => (x.gia == null ? "Chưa có giá" : vnd0(x.gia));
      const ton = (x) => (x.ton == null ? "—" : x.ton > 0 ? num(x.ton) : '<span class="tag tag--huy">Hết hàng</span>');
      // Nói rõ vì sao AI không gợi ý món này, kẻo chủ shop tưởng AI hỏng.
      const tt = (x) => (x.ngung_ban ? '<span class="tag tag--plain">Ngừng bán</span>'
        : `<span class="dh-stack"><span class="tag tag--auto">Đang bán</span>${window.snTrangThaiBan(x) ? `<span class="dh-sub">${window.snTrangThaiBan(x)}</span>` : ""}</span>`);
      const anh = (x) => (x.co_anh
        ? `<img class="kho__anh" src="/api/san-pham/${encodeURIComponent(x.ma)}/anh?v=${lanAnh}" alt="" loading="lazy">`
        : '<span class="kho__anh kho__anh--trong" aria-hidden="true">—</span>');
      const phu = (x) => [x.ma, x.dung_tich, x.loai].filter(Boolean).map(esc).join(" · ");
      dsEl.innerHTML = `${bao}
        <div class="bang-cuon"><table class="bang">
          <thead><tr><th>Sản phẩm</th><th class="bang__so">Giá bán</th><th class="bang__so">Tồn kho</th><th>Trạng thái</th><th>Thao tác</th></tr></thead>
          <tbody>${ds.map((x) => `<tr>
            <td><div class="kho-sp">${anh(x)}<div><b>${esc(x.ten)}</b><div class="dh-sub">${phu(x)}</div></div></div></td>
            <td class="bang__so"><b>${esc(giaBan(x))}</b></td><td class="bang__so">${ton(x)}</td>
            <td>${tt(x)}</td><td>${nut(x)}</td></tr>`).join("")}</tbody>
        </table></div>
        <div class="dh-cards">${ds.map((x) => `<article class="dh-card">
          <div class="dh-card__top"><div><b>${esc(x.ten)}</b><div class="dh-sub">${phu(x)}</div></div>${tt(x)}</div>
          <div class="dh-card__mid"><div><span class="hint">Giá bán:</span> <b>${esc(giaBan(x))}</b></div>
            <div><span class="hint">Tồn kho:</span> ${ton(x)}</div></div>
          <div class="dh-card__acts">${nut(x)}</div></article>`).join("")}</div>`;
    }

    async function tai() {
      try {
        du = await api("/san-pham-nha");
        ve();
      } catch (e) {
        dsEl.innerHTML = `<div class="sp-canh-bao sp-canh-bao--do" role="alert">${esc(e.message)}
          <div><button type="button" class="btn btn--sm" data-sn-tai="1">Tải lại</button></div></div>`;
      }
    }

    function moForm(sp, nutMo) {
      let el = document.getElementById("snModal");
      if (!el) {
        el = document.createElement("div");
        el.id = "snModal";
        el.className = "cong cong--hop sp-modal-hop is-off";
        el.setAttribute("role", "dialog");
        el.setAttribute("aria-modal", "true");
        el.setAttribute("aria-label", "Sản phẩm");
        document.body.append(el);
      }
      let tepAnh = null, urlAnh = "", dangLuu = false, giaDaXacNhan = null, them = false;
      const hoiTenShop = !sp && (du?.la_hang_mau || !du?.ten_cua_hang);
      const o = (ten, nhan, giaTri = "", them = "") => `<label class="field"><span>${nhan}</span>
        <input name="${ten}" value="${esc(giaTri)}" ${them}><small class="sn-loi" data-loi="${ten}" role="alert"></small></label>`;
      const v = sp || {};
      el.innerHTML = `
        <form class="cong__form" novalidate>
          <div class="sp-modal__dau"><div>
            <h2 class="sp-modal__tieu-de">${sp ? "Sửa sản phẩm" : "Thêm sản phẩm"}</h2>
            <p class="sp-modal__phu">${sp ? `Mã ${esc(sp.ma)}` : "Chỉ cần tên và giá là lưu được."}</p></div>
            <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-sn-dong="1" aria-label="Đóng">✕</button></div>
          <div class="sp-modal__than">
            <div class="sp-canh-bao sp-canh-bao--do" data-sn-bao="1" role="alert" hidden></div>
            ${hoiTenShop ? o("ten_cua_hang", "Tên cửa hàng (AI dùng để xưng với khách)", "", 'maxlength="60" placeholder="Ví dụ: Tiệm Mây"') : ""}
            ${o("ten", "Tên sản phẩm *", v.ten, 'maxlength="200" data-sp-focus-dau="1" placeholder="Ví dụ: Son dưỡng Mật Ong"')}
            <div class="sp-luoi-2">
              ${o("gia", "Giá bán (đồng) *", sp && sp.gia != null ? giaDep(sp.gia) : "", `inputmode="numeric" autocomplete="off" placeholder="Ví dụ: 120.000" ${coQuyen("gia_ban.sua") ? "" : "disabled"}`)}
              ${!sp && coQuyen("kho.sua") ? o("so_luong", "Số lượng đang có", "", 'inputmode="numeric" maxlength="6" autocomplete="off" placeholder="Chưa có hàng thì để trống"') : ""}
            </div>
            ${sp ? '<p class="hint" style="margin:0">Số lượng tồn sửa ở màn Kho.</p>' : ""}
            <div class="sp-anh-tai"><div class="sp-anh-xem${v.co_anh ? " co-anh" : ""}" data-sn-xem="1">${v.co_anh
              ? `<img src="/api/san-pham/${encodeURIComponent(sp.ma)}/anh?v=${lanAnh}" alt="">` : "Chưa có ảnh"}</div>
              <div class="sp-anh-tai__noi">
                <button type="button" class="btn btn--sm" data-sn-chon="1">${v.co_anh ? "Đổi ảnh" : "Chọn ảnh"}</button>
                <input type="file" accept="image/jpeg,image/png,image/webp" hidden>
                <label data-sn-that hidden><input type="checkbox" name="la_anh_that"> Đây là ảnh chụp thật, cho phép AI gửi khách</label>
                <span class="sp-anh-tai__ten">${v.co_anh && !v.anh_gui_duoc ? "AI chưa gửi ảnh này cho khách vì chưa xác nhận là ảnh thật." : "Không bắt buộc."}</span>
              </div></div>
            <details class="sn-them"${sp ? " open" : ""}><summary>Thêm chi tiết để AI tư vấn tốt hơn</summary>
              <div class="sp-luoi-2">
                ${o("dung_tich", "Quy cách", v.dung_tich, 'maxlength="80" placeholder="Ví dụ: 30ml, hộp 10 miếng"')}
                ${o("loai", "Nhóm hàng", v.loai, 'maxlength="80" list="snNhom" placeholder="Ví dụ: Kem dưỡng"')}
                ${o("da_phu_hop", "Hợp với", (v.da_phu_hop || []).join(", "), 'placeholder="Ví dụ: da dầu, da nhạy cảm"')}
                ${o("van_de_ho_tro", "Giúp cải thiện", (v.van_de_ho_tro || []).join(", "), 'placeholder="Ví dụ: khô môi, nứt nẻ"')}
              </div>
              <datalist id="snNhom">${(du?.nhom || []).map((x) => `<option value="${esc(x)}">`).join("")}</datalist>
              ${o("thanh_phan_chinh", "Thành phần chính, cách nhau bằng dấu phẩy", (v.thanh_phan_chinh || []).join(", "))}
              <label class="field"><span>Cách dùng</span><textarea name="cach_dung" rows="2" maxlength="1000">${esc(v.cach_dung || "")}</textarea></label>
              <label class="field"><span>Lưu ý</span><textarea name="luu_y" rows="2" maxlength="1000">${esc(v.luu_y || "")}</textarea></label>
              ${sp ? "" : o("ma", "Mã sản phẩm (để trống, hệ thống tự đặt)", "", 'maxlength="60" autocomplete="off"')}
            </details>
          </div>
          <div class="sp-modal__chan">
            ${sp ? "" : '<button type="button" class="btn btn--sm" data-sn-tiep="1">Lưu và thêm tiếp</button>'}
            <button type="submit" class="btn btn--sm btn--primary">Lưu</button>
          </div>
        </form>`;
      const f = el.querySelector("form");
      const tep = f.querySelector('input[type="file"]');
      const bao = (chu) => { const b = f.querySelector("[data-sn-bao]"); b.hidden = !chu; b.textContent = chu || ""; if (chu) b.scrollIntoView({ block: "nearest" }); };
      const baoO = (ten, chu) => {
        const n = f.querySelector(`[data-loi="${ten}"]`);
        if (n) n.textContent = chu || "";
        f.elements[ten]?.setAttribute("aria-invalid", chu ? "true" : "false");
      };
      const boUrl = () => { if (urlAnh) URL.revokeObjectURL(urlAnh); urlAnh = ""; };
      const dong = () => { if (dangLuu) return; window.spDongModalLop(el, true); };
      dongForm = dong;

      f.addEventListener("click", (e) => {
        if (e.target.closest("[data-sn-dong]")) dong();
        else if (e.target.closest("[data-sn-chon]")) tep.click();
        // Không để nút này là "submit": phím Enter luôn chạy nút submit đầu tiên,
        // mà người gõ Enter muốn LƯU, không muốn thấy một form trống nữa.
        else if (e.target.closest("[data-sn-tiep]")) { them = true; f.requestSubmit(); them = false; }
      });
      tep.addEventListener("change", async () => {
        if (!tep.files[0]) return;
        try {
          tepAnh = await thanhJpeg(tep.files[0]);
          boUrl();
          urlAnh = URL.createObjectURL(tepAnh);
          const xem = f.querySelector("[data-sn-xem]");
          xem.classList.add("co-anh");
          xem.innerHTML = `<img src="${urlAnh}" alt="">`;
          f.querySelector("[data-sn-that]").hidden = false;
          bao("");
        } catch (e) { bao(e.message); }
        tep.value = "";
      });
      // Tự chấm hàng nghìn khi rời ô: nhìn "1.200.000" biết ngay có thừa số 0 không.
      f.elements.gia.addEventListener("change", () => {
        const n = window.snDocGia(f.elements.gia.value);
        if (n) f.elements.gia.value = giaDep(n);
      });
      f.addEventListener("input", (e) => { if (e.target.name) baoO(e.target.name, ""); });

      f.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (dangLuu) return;
        const themTiep = them;
        const lay = (ten) => f.elements[ten]?.value.trim() || "";
        const loi = window.snKiemForm({ ten: lay("ten"), gia: lay("gia"), so_luong: lay("so_luong") });
        if (loi.gia_thap && giaDaXacNhan !== lay("gia")) { giaDaXacNhan = lay("gia"); loi.gia = loi.gia_thap; }
        delete loi.gia_thap;
        for (const k of ["ten", "gia", "so_luong"]) baoO(k, loi[k]);
        const dau = Object.keys(loi)[0];
        if (dau) { f.elements[dau]?.focus(); return; }

        const than = { ten: lay("ten"), gia: window.snDocGia(lay("gia")) };
        for (const k of ["dung_tich", "loai", "cach_dung", "luu_y"]) than[k] = lay(k);
        for (const k of DS) than[k] = tachDs(lay(k));
        if (sp) than.phien_ban = sp.phien_ban;
        else Object.assign(than, { so_luong: Number(lay("so_luong") || 0), ma: lay("ma").toUpperCase(), ten_cua_hang: lay("ten_cua_hang") });

        const nut = [...f.querySelectorAll('button[type="submit"], [data-sn-tiep]')];
        dangLuu = true;
        nut.forEach((b) => { b.disabled = true; });
        // Khoá cả form: chữ gõ trong lúc đang lưu sẽ mất khi form trống lại.
        f.inert = true;
        bao("");
        let luu = null;
        try {
          luu = (await api(sp ? `/san-pham-nha/${encodeURIComponent(sp.ma)}` : "/san-pham-nha",
            { method: sp ? "PUT" : "POST", body: JSON.stringify(than) })).san_pham;
          if (tepAnh) {
            const goi = new FormData();
            goi.append("file", tepAnh, "anh.jpg");
            goi.append("la_anh_that", f.elements.la_anh_that.checked ? "true" : "false");
            // `headers: {}` để trình duyệt tự đặt boundary của multipart.
            await api(`/san-pham-nha/${encodeURIComponent(luu.ma)}/anh`, { method: "POST", headers: {}, body: goi });
            lanAnh = Date.now();
          }
          dangLuu = false;
          toast(`Đã lưu: ${luu.ten}`);
          boUrl();
          await tai();
          if (themTiep) moForm(null, nutMo);
          else dong();
        } catch (err) {
          dangLuu = false;
          f.inert = false;
          nut.forEach((b) => { b.disabled = false; });
          if (luu) {
            // Sản phẩm ĐÃ lưu, chỉ ảnh hỏng. Để nguyên form thêm mới thì bấm Lưu
            // lần nữa bị báo trùng tên, người nhập tưởng chưa lưu được gì.
            await tai();
            moForm(du?.san_pham.find((x) => x.ma === luu.ma) || luu, nutMo);
            const b = el.querySelector("[data-sn-bao]");
            b.hidden = false;
            b.textContent = `Đã lưu sản phẩm, nhưng ảnh chưa tải lên được: ${err.message} Hãy chọn lại ảnh.`;
          } else bao(Array.isArray(err.chi_tiet) ? "Có ô nhập chưa đúng. Mã sản phẩm chỉ gồm chữ không dấu, số và dấu gạch ngang." : err.message);
        }
      });
      window.spMoModalLop(el, { triggerEl: nutMo, onClose: () => { boUrl(); dongForm = null; } });
    }

    cho.querySelector(".dh-search").addEventListener("input", (e) => { q = e.target.value; ve(); });
    cho.addEventListener("click", async (e) => {
      const nut = e.target.closest("button");
      if (!nut) return;
      const tim = (ma) => du?.san_pham.find((x) => x.ma === ma);
      if (nut.dataset.snThem) moForm(null, nut);
      else if (nut.dataset.snTai) tai();
      else if (nut.dataset.snSua) moForm(tim(nut.dataset.snSua), nut);
      else if (nut.dataset.snDoi) {
        const x = tim(nut.dataset.snDoi);
        nut.disabled = true;
        try {
          await api(`/san-pham-nha/${encodeURIComponent(x.ma)}/trang-thai`, { method: "POST", body: JSON.stringify({ ngung_ban: !x.ngung_ban }) });
          toast(x.ngung_ban ? `Đang bán lại: ${x.ten}` : `Đã ngừng bán: ${x.ten}. AI không giới thiệu món này nữa.`);
        } catch (err) { toast(err.message, true); }
        await tai();
      }
    });
    cho.addEventListener("tab:hien", tai);
    tai();
  };
})();
