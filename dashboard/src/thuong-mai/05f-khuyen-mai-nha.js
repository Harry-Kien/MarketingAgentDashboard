/* ---------------- Khuyến mãi của cửa hàng KHÔNG dùng ERPNext ----------------
 *
 * Chỉ nằm trong gói mặc định và đứng SAU 30-khuyen-mai.js: nó thay tab "Khuyến
 * mãi" vốn chỉ gọi được ERPNext. Chủ shop chỉ cần đặt tên, thời gian, và các
 * dòng "mua từ mấy món, giảm bao nhiêu". Máy chủ tính tiền; ở đây chỉ hiện. */
(function () {
  const GIO_VN = 7 * 3600 * 1000;
  const TT = {
    dang_chay: ["Đang chạy", "tag--auto"], chua_bat_dau: ["Chưa bắt đầu", "tag--duyet"],
    dang_tat: ["Đang tắt", "tag--plain"], da_het: ["Đã hết hạn", "tag--plain"],
  };

  /* Ô chọn giờ luôn là giờ Việt Nam, kể cả khi máy đặt múi giờ khác: lệch múi
     giờ là chương trình chạy sai cả buổi mà không ai thấy. */
  window.knSangO = (ms) => new Date(ms + GIO_VN).toISOString().slice(0, 16);
  window.knTuO = (chu) => (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(chu || "") ? `${chu}:00+07:00` : "");

  /* Trả { ô: câu báo }. Rỗng là lưu được. */
  window.knKiemForm = function knKiemForm(o) {
    const loi = {};
    if (!String(o.ten || "").trim()) loi.ten = "Nhập tên chương trình.";
    if (!o.bat_dau) loi.bat_dau = "Chọn giờ bắt đầu.";
    if (!o.ket_thuc) loi.ket_thuc = "Chọn giờ kết thúc.";
    else if (o.bat_dau && Date.parse(o.ket_thuc) <= Date.parse(o.bat_dau)) loi.ket_thuc = "Giờ kết thúc phải sau giờ bắt đầu.";
    else if (Date.parse(o.ket_thuc) <= Date.now()) loi.ket_thuc = "Giờ kết thúc đã qua rồi.";
    const so = (x) => (/^\d+$/.test(String(x).trim()) ? Number(x) : 0);
    const bac = o.bac.map((b) => ({ mua_tu: so(b.mua_tu), giam: so(b.giam) })).sort((a, b) => a.mua_tu - b.mua_tu);
    if (!bac.length || bac.some((b) => !b.mua_tu || !b.giam)) loi.bac = "Mỗi dòng cần số món và mức giảm, đều là số nguyên từ 1.";
    else if (bac.some((b) => b.giam > 90)) loi.bac = "Mức giảm tối đa là 90%.";
    else if (bac.some((b, i) => i && (b.mua_tu === bac[i - 1].mua_tu || b.giam <= bac[i - 1].giam))) loi.bac = "Mua nhiều món hơn thì phải giảm nhiều hơn.";
    else if (bac.some((b) => b.giam >= 50)) loi.giam_sau = `Có mức giảm ${Math.max(...bac.map((b) => b.giam))}%. Nếu đúng, bấm Lưu lần nữa.`;
    if (o.chon_mon && !o.san_pham.length) loi.san_pham = "Chọn ít nhất một sản phẩm.";
    return { loi, bac };
  };

  const moTaBac = (bac) => bac.map((b) => `Mua từ ${b.mua_tu} món giảm ${b.giam}%`).join(" · ");
  const gio = (iso) => { const [n, g] = window.knSangO(Date.parse(iso)).split("T"); return `${g} ${n.split("-").reverse().join("/")}`; };

  window.GAN_TAB["sp-khuyen-mai"] = function ganTabKhuyenMaiNha(cho) {
    let ds = null;
    let sanPham = [];
    const suaDuoc = () => coQuyen("khuyen_mai.sua");
    cho.innerHTML = `
      <div class="dh-bo"><section class="panel dh-khung">
        <h2 class="panel__head">Chương trình khuyến mãi</h2>
        <div class="dh-toolbar sp-toolbar">
          <div class="sp-toolbar__trai"><span class="hint">Khách hỏi sản phẩm thì AI tự báo chương trình đang chạy, và đơn tự trừ đúng mức đó.</span></div>
          <div class="sp-toolbar__phai"><button type="button" class="btn btn--sm btn--primary" data-kn-them="1" hidden>+ Tạo khuyến mãi</button></div>
        </div>
        <div class="dh-ds kn-ds"><p class="empty">Đang tải chương trình khuyến mãi…</p></div>
      </section></div>`;
    const dsEl = cho.querySelector(".dh-ds");

    function ve() {
      cho.querySelector("[data-kn-them]").hidden = !suaDuoc();
      if (!ds.length) { dsEl.innerHTML = '<p class="empty">Chưa có chương trình nào. AI đang báo giá thường.</p>'; return; }
      const ten = (ma) => sanPham.find((x) => x.ma === ma)?.ten || ma;
      const mon = (x) => (x.san_pham.length ? x.san_pham.map(ten).join(", ") : "Tất cả sản phẩm");
      const tag = (x) => `<span class="tag ${TT[x.trang_thai][1]}">${TT[x.trang_thai][0]}</span>`;
      const nut = (x) => (!suaDuoc() ? "" : `
        <button type="button" class="btn btn--sm btn--ghost" data-kn-sua="${esc(x.id)}">Sửa</button>
        ${x.trang_thai === "da_het" ? "" : `<button type="button" class="btn btn--sm btn--ghost" data-kn-doi="${esc(x.id)}">${x.bat ? "Tắt" : "Bật"}</button>`}
        <button type="button" class="btn btn--sm btn--ghost" data-kn-xoa="${esc(x.id)}">Xoá</button>`);
      dsEl.innerHTML = `
        <div class="bang-cuon"><table class="bang">
          <thead><tr><th>Chương trình</th><th>Mức giảm</th><th>Thời gian</th><th>Trạng thái</th><th>Thao tác</th></tr></thead>
          <tbody>${ds.map((x) => `<tr>
            <td><b>${esc(x.ten)}</b><div class="dh-sub">${esc(mon(x))}</div></td>
            <td>${x.bac.map((b) => `<div>${esc(moTaBac([b]))}</div>`).join("")}</td>
            <td>${esc(gio(x.bat_dau))}<div class="dh-sub">đến ${esc(gio(x.ket_thuc))}</div></td>
            <td>${tag(x)}</td><td>${nut(x)}</td></tr>`).join("")}</tbody></table></div>
        <div class="dh-cards">${ds.map((x) => `<article class="dh-card">
          <div class="dh-card__top"><div><b>${esc(x.ten)}</b><div class="dh-sub">${esc(mon(x))}</div></div>${tag(x)}</div>
          <div class="dh-card__mid"><div>${esc(moTaBac(x.bac))}</div>
            <div class="dh-sub">${esc(gio(x.bat_dau))} đến ${esc(gio(x.ket_thuc))}</div></div>
          <div class="dh-card__acts">${nut(x)}</div></article>`).join("")}</div>`;
    }

    async function tai() {
      try {
        ds = (await api("/khuyen-mai-nha")).chuong_trinh;
        // Thiếu quyền xem kho thì vẫn dùng được, chỉ hiện mã thay cho tên.
        sanPham = await api("/san-pham-nha").then((r) => r.san_pham.filter((x) => !x.ngung_ban), () => []);
        ve();
      } catch (e) {
        dsEl.innerHTML = `<div class="sp-canh-bao sp-canh-bao--do" role="alert">${esc(e.message)}
          <div><button type="button" class="btn btn--sm" data-kn-tai="1">Tải lại</button></div></div>`;
      }
    }

    function moForm(ct, nutMo) {
      let el = document.getElementById("knModal");
      if (!el) {
        el = document.createElement("div");
        el.id = "knModal";
        el.className = "cong cong--hop sp-modal-hop is-off";
        el.setAttribute("role", "dialog");
        el.setAttribute("aria-modal", "true");
        el.setAttribute("aria-label", "Khuyến mãi");
        document.body.append(el);
      }
      const v = ct || { ten: "", bac: [{ mua_tu: 1, giam: "" }, { mua_tu: 2, giam: "" }], san_pham: [], bat: true };
      const bd = window.knSangO(ct ? Date.parse(ct.bat_dau) : Date.now());
      const kt = ct ? window.knSangO(Date.parse(ct.ket_thuc)) : `${window.knSangO(Date.now() + 7 * 864e5).slice(0, 10)}T23:59`;
      const o = (ten, nhan, giaTri, them) => `<label class="field"><span>${nhan}</span>
        <input name="${ten}" value="${esc(giaTri)}" ${them}><small class="sn-loi" data-loi="${ten}" role="alert"></small></label>`;
      const dong = (b) => `<div class="kn-bac" data-kn-bac="1"><span>Mua từ</span>
        <input data-o="mua_tu" inputmode="numeric" maxlength="3" value="${esc(b.mua_tu)}" aria-label="Mua từ mấy món"><span>món, giảm</span>
        <input data-o="giam" inputmode="numeric" maxlength="2" value="${esc(b.giam)}" aria-label="Giảm bao nhiêu phần trăm"><span>%</span>
        <button type="button" class="btn btn--sm btn--ghost" data-kn-bo="1" aria-label="Bỏ dòng này">✕</button></div>`;
      const chonMon = v.san_pham.length > 0;
      el.innerHTML = `
        <form class="cong__form" novalidate>
          <div class="sp-modal__dau"><div>
            <h2 class="sp-modal__tieu-de">${ct ? "Sửa khuyến mãi" : "Tạo khuyến mãi"}</h2>
            <p class="sp-modal__phu">Hết giờ kết thúc, AI tự thôi báo và đơn tự về giá thường.</p></div>
            <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-kn-dong="1" aria-label="Đóng">✕</button></div>
          <div class="sp-modal__than">
            <div class="sp-canh-bao sp-canh-bao--do" data-kn-bao="1" role="alert" hidden></div>
            ${o("ten", "Tên chương trình *", v.ten, 'maxlength="80" data-sp-focus-dau="1" placeholder="Ví dụ: Ưu đãi Tết"')}
            <div class="sp-luoi-2">
              ${o("bat_dau", "Bắt đầu (giờ Việt Nam) *", bd, 'type="datetime-local"')}
              ${o("ket_thuc", "Kết thúc (giờ Việt Nam) *", kt, 'type="datetime-local"')}
            </div>
            <div class="field"><span>Mức giảm *</span><div data-kn-cac-bac="1">${v.bac.map(dong).join("")}</div>
              <div><button type="button" class="btn btn--sm" data-kn-dong-moi="1">+ Thêm mức</button></div>
              <small class="sn-loi" data-loi="bac" role="alert"></small></div>
            <div class="field"><span>Áp dụng cho</span>
              <label class="kn-chon"><input type="radio" name="pham_vi" value="het" ${chonMon ? "" : "checked"}> Tất cả sản phẩm</label>
              <label class="kn-chon"><input type="radio" name="pham_vi" value="chon" ${chonMon ? "checked" : ""}> Chỉ sản phẩm tôi chọn</label>
              <div class="kn-mon" data-kn-mon="1" ${chonMon ? "" : "hidden"}>${sanPham.map((x) => `<label class="kn-chon">
                <input type="checkbox" name="mon" value="${esc(x.ma)}" ${v.san_pham.includes(x.ma) ? "checked" : ""}> ${esc(x.ten)}</label>`).join("") || '<span class="hint">Chưa có sản phẩm nào.</span>'}</div>
              <small class="sn-loi" data-loi="san_pham" role="alert"></small></div>
            <p class="hint">Hệ thống đếm tổng số món được giảm trong một đơn. Nhiều chương trình trùng nhau thì lấy mức cao nhất, không cộng dồn.</p>
          </div>
          <div class="sp-modal__chan"><button type="submit" class="btn btn--sm btn--primary">Lưu</button></div>
        </form>`;
      const f = el.querySelector("form");
      const cacBac = f.querySelector("[data-kn-cac-bac]");
      let dangLuu = false, daXacNhan = "";
      const baoO = (ten, chu) => { f.querySelector(`[data-loi="${ten}"]`).textContent = chu || ""; };
      const dongLai = () => { if (!dangLuu) window.spDongModalLop(el, true); };
      f.addEventListener("click", (e) => {
        if (e.target.closest("[data-kn-dong]")) dongLai();
        else if (e.target.closest("[data-kn-dong-moi]")) {
          cacBac.insertAdjacentHTML("beforeend", dong({ mua_tu: "", giam: "" }));
          cacBac.lastElementChild.querySelector("input").focus();
        } else if (e.target.closest("[data-kn-bo]") && cacBac.children.length > 1) e.target.closest("[data-kn-bac]").remove();
      });
      f.addEventListener("change", (e) => {
        if (e.target.name === "pham_vi") f.querySelector("[data-kn-mon]").hidden = f.elements.pham_vi.value !== "chon";
      });
      f.addEventListener("input", (e) => {
        const o = e.target.closest("[data-kn-cac-bac]") ? "bac" : e.target.name;
        if (f.querySelector(`[data-loi="${o}"]`)) baoO(o, "");
      });
      f.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (dangLuu) return;
        const chon = f.elements.pham_vi.value === "chon";
        const than = {
          ten: f.elements.ten.value.trim(), bat: v.bat,
          bat_dau: window.knTuO(f.elements.bat_dau.value), ket_thuc: window.knTuO(f.elements.ket_thuc.value),
          san_pham: chon ? [...f.querySelectorAll('[name="mon"]:checked')].map((x) => x.value) : [],
        };
        const dongBac = [...cacBac.children].map((d) => ({
          mua_tu: d.querySelector('[data-o="mua_tu"]').value, giam: d.querySelector('[data-o="giam"]').value }));
        // Dòng để trống mức giảm là dòng chưa dùng tới, không phải lỗi.
        const { loi, bac } = window.knKiemForm({ ...than, chon_mon: chon, bac: dongBac.filter((b, i) => !i || b.giam.trim()) });
        const van = JSON.stringify(bac);
        if (loi.giam_sau && daXacNhan !== van) { daXacNhan = van; loi.bac = loi.giam_sau; }
        delete loi.giam_sau;
        for (const k of ["ten", "bat_dau", "ket_thuc", "bac", "san_pham"]) baoO(k, loi[k]);
        if (Object.keys(loi).length) return;
        than.bac = bac;
        if (ct) than.sua_luc = ct.sua_luc; // ai đó vừa sửa thì máy chủ từ chối, không ghi đè
        dangLuu = true;
        f.inert = true;
        try {
          await api(ct ? `/khuyen-mai-nha/${ct.id}` : "/khuyen-mai-nha", { method: ct ? "PUT" : "POST", body: JSON.stringify(than) });
          dangLuu = false;
          toast(`Đã lưu: ${than.ten}`);
          dongLai();
          await tai();
        } catch (err) {
          dangLuu = false;
          f.inert = false;
          const b = f.querySelector("[data-kn-bao]");
          b.hidden = false;
          b.textContent = Array.isArray(err.chi_tiet) ? "Có ô nhập chưa đúng. Hãy kiểm lại thời gian và mức giảm." : err.message;
        }
      });
      window.spMoModalLop(el, { triggerEl: nutMo });
    }

    cho.addEventListener("click", async (e) => {
      const nut = e.target.closest("button");
      if (!nut) return;
      const d = nut.dataset;
      const x = ds?.find((c) => c.id === (nut.dataset.knSua || nut.dataset.knDoi || nut.dataset.knXoa));
      if (d.knThem) moForm(null, nut);
      else if (d.knTai) tai();
      else if (d.knSua) moForm(x, nut);
      else if (d.knDoi || d.knXoa) {
        if (d.knXoa && !(await hoiHop({ tieu_de: `Xoá khuyến mãi «${x.ten}»?`, nut: "Xoá", nguy_hiem: true,
          anh_huong: ["AI thôi báo chương trình này ngay.", "Đơn đã lên vẫn giữ giá đã giảm."] }))) return;
        nut.disabled = true;
        try {
          const { ten, bat_dau, ket_thuc, bac, san_pham, sua_luc } = x;
          await (d.knXoa ? api(`/khuyen-mai-nha/${x.id}`, { method: "DELETE" })
            : api(`/khuyen-mai-nha/${x.id}`, { method: "PUT", body: JSON.stringify({ ten, bat_dau, ket_thuc, bac, san_pham, sua_luc, bat: !x.bat }) }));
          toast(d.knXoa ? `Đã xoá: ${ten}` : `${x.bat ? "Đã tắt" : "Đã bật"}: ${ten}`);
        } catch (err) { toast(err.message, true); }
        await tai();
      }
    });
    cho.addEventListener("tab:hien", tai);
    tai();
  };
})();
