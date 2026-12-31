/* ---------------- Quản lý thẻ phân loại (Cấu hình chung → tab "Thẻ phân loại") ---------------- */
/* Giao diện đơn giản hóa: một trang hai khu vực song song (Thẻ hội thoại bên trái,
 * Thẻ khách hàng bên phải), nút "+ Thêm thẻ" ngang hàng tiêu đề, form thêm/sửa 3
 * trường (Loại thẻ, Tên thẻ, Màu thẻ) kèm xem trước trực tiếp. Không hiển thị tab
 * chuyển loại, bộ gợi ý, sắp xếp hay công tắc bật/tắt; các cột/API nền ở Backend
 * (`thu_tu`, `dang_dung`) vẫn được giữ nguyên cho lọc dữ liệu và tương thích ngược.
 *
 * Đăng ký như một mô-đun gắn được: khung tab (01b-dieu-huong.js `ganKhe`)
 * gọi `GAN_TAB['cc-nhan'](khung)` một lần, lần đầu tab hiện ra. */
window.GAN_TAB = window.GAN_TAB || {};
GAN_TAB["cc-nhan"] = (el) => moQuanLyNhan(el);

const _NHAN_LOAI_LUA_CHON = [
  { value: "hoi_thoai", label: "Hội thoại" },
  { value: "khach", label: "Khách hàng" },
];

async function moQuanLyNhan(el) {
  if (!el) return;
  if (!el.dataset.nhanGan) {
    el.dataset.nhanGan = "1";
    el.addEventListener("click", (ev) => _bamQuanLyNhan(el, ev));
    // Tab hiện lại thì tải lại: thẻ có thể vừa được gắn hoặc gỡ từ màn khác.
    el.closest(".tabpanel")?.addEventListener("tab:hien", () => _veQuanLyNhan(el));
  }
  await _veQuanLyNhan(el);
}

function _tongDangDung(n) {
  return Number(n.so_khach || 0) + Number(n.so_hoi_thoai || 0);
}

function _moTaDangDung(n) {
  const phan = [];
  if (Number(n.so_hoi_thoai || 0) > 0) phan.push(`${n.so_hoi_thoai} hội thoại`);
  if (Number(n.so_khach || 0) > 0) phan.push(`${n.so_khach} khách hàng`);
  return phan.join(", ");
}

function _chuanTenClient(ten) {
  return String(ten || "").normalize("NFC").trim().replace(/\s+/g, " ");
}

async function _veQuanLyNhan(el, chiVe = false) {
  if (typeof coQuyen === "function" && !coQuyen("cau_hinh.doc")) {
    el.innerHTML = '<p class="empty">Bạn không có quyền xem danh mục thẻ (cần quyền <code>cau_hinh.doc</code>).</p>';
    return;
  }
  if (!chiVe) {
    try { el._nhan = await api("/nhan"); }
    catch (e) { el.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
  }
  const d = el._nhan || { nhan: [], bang_mau_chon: [] };
  const sua = _coQ("cau_hinh.sua");
  const sapXep = (loai) => (d.nhan || [])
    .filter((n) => n.loai === loai)
    .sort((a, b) => a.thu_tu - b.thu_tu || a.ten.localeCompare(b.ten, "vi"));
  const dsHoiThoai = sapXep("hoi_thoai");
  const dsKhach = sapXep("khach");

  const veCot = (loai, ds) => {
    const L = LOAI_NHAN[loai];
    const dong = ds.map((n) => {
      const dung = _tongDangDung(n);
      const dem = loai === "khach"
        ? `${Number(n.so_khach || 0)} khách hàng`
        : `${Number(n.so_hoi_thoai_mo || 0)} đang mở · ${Number(n.so_hoi_thoai || 0)} tổng`;
      const tomTatDung = dung ? _moTaDangDung(n) : "";
      return `<div class="the-ql__dong${n.dang_dung === false ? " is-ngung" : ""}">
      <span class="the-ql__than">
        <span class="the-ql__ten">${chipNhan(n)}</span>
        <span class="the-ql__dem">${esc(dem)}</span>
      </span>
      ${sua ? `<span class="the-ql__nut">
        <button type="button" class="btn btn--sm btn--ghost" data-ql-sua="${esc(n.id)}"
          aria-label="Chỉnh sửa thẻ ${esc(n.ten)}">Chỉnh sửa</button>
        <button type="button" class="btn btn--sm btn--ghost btn--halt" data-ql-xoa="${esc(n.id)}"
          aria-label="Xóa thẻ ${esc(n.ten)}"
          title="${dung ? esc(`Đang được sử dụng (${tomTatDung}) — gỡ hết trước khi xóa`) : "Xóa thẻ"}">Xóa</button>
      </span>` : ""}
    </div>`;
    }).join("");

    return `<section class="the-ql__cot" id="the-ql-${esc(loai)}" aria-label="${esc(L.ten)}">
    <div class="the-ql__cot-dau">
      <h3 class="the-ql__cot-tieu">${esc(L.ten)} <span class="chip__dem">${ds.length}</span></h3>
      <span class="thongtin" tabindex="0" title="${esc(L.goi_y)}" aria-label="${esc(L.goi_y)}">ⓘ</span>
    </div>
    <div class="the-ql__ds">${dong || `<p class="empty">Chưa có ${esc(L.ten.toLowerCase())} nào.</p>`}</div>
  </section>`;
  };

  const html = `<section class="panel the-ql">
    <div class="panel__head the-ql__head">
      <h2 class="the-ql__tieu">Thẻ phân loại</h2>
      ${sua ? `<button type="button" class="btn btn--sm btn--primary" data-ql-them>+ Thêm thẻ</button>` : ""}
    </div>
    <div class="the-ql__luoi">
      ${veCot("hoi_thoai", dsHoiThoai)}
      ${veCot("khach", dsKhach)}
    </div>
  </section>`;
  // Chỉ thay khi đổi: tránh làm nhấp nháy nút đang rê chuột hoặc mất focus.
  if (el.innerHTML !== html) el.innerHTML = html;
}

/* Form thêm / chỉnh sửa thẻ dùng chung trên `hoiHop` — đúng 3 trường:
 * Loại thẻ (Hội thoại / Khách hàng), Tên thẻ, Màu thẻ + xem trước trực tiếp. */
async function _moFormThe(el, the) {
  const d = el._nhan || { nhan: [], bang_mau_chon: [] };
  const bangMau = Array.isArray(d.bang_mau_chon) && d.bang_mau_chon.length
    ? d.bang_mau_chon
    : [{ ten: "Xanh dương", mau: "#1d4ed8" }];
  const laSua = Boolean(the);
  const dung = laSua ? _tongDangDung(the) : 0;
  const khoaLoai = laSua && dung > 0;
  const loaiBanDau = laSua ? the.loai : "hoi_thoai";
  const mauBanDau = laSua
    ? _mauNhan(the.mau)
    : _mauNhan((bangMau[(d.nhan || []).length % bangMau.length] || {}).mau || "#1d4ed8");

  const ketQua = await hoiHop({
    tieu_de: laSua ? "Chỉnh sửa thẻ phân loại" : "Thêm thẻ phân loại",
    nut: laSua ? "Lưu thay đổi" : "Tạo thẻ",
    modal_kho: true,
    truong: [
      {
        name: "loai",
        label: "Loại thẻ",
        type: "select",
        required: true,
        value: loaiBanDau,
        options: _NHAN_LOAI_LUA_CHON,
        hint: khoaLoai ? `đang sử dụng (${_moTaDangDung(the)}) — không thể đổi loại` : "",
      },
      {
        name: "ten",
        label: "Tên thẻ",
        required: true,
        maxlength: 80,
        placeholder: "Ví dụ: Chờ hàng về, VIP...",
        value: laSua ? the.ten : "",
      },
    ],
    onRender(form, { truongBox, nutGui, loiEl }) {
      if (!form || !truongBox) return null;
      const selLoai = form.querySelector('select[name="loai"]');
      const inpTen = form.querySelector('input[name="ten"]');
      let mauHienTai = mauBanDau;

      // Khoá chọn loại ở giao diện khi thẻ đang được dùng; giữ hidden input để FormData luôn mang loại gốc.
      if (khoaLoai && selLoai) {
        selLoai.disabled = true;
        const anLoai = document.createElement("input");
        anLoai.type = "hidden";
        anLoai.name = "loai";
        anLoai.value = loaiBanDau;
        truongBox.appendChild(anLoai);
      }

      const nhomMau = document.createElement("div");
      nhomMau.className = "field the-ql-form__mau";
      nhomMau.innerHTML = `<span>Màu thẻ</span>
        <input type="hidden" name="mau" value="${esc(mauHienTai)}">
        <div class="the-ql-form__mau-hang">
          <div class="the-ql-form__bang">${bangMauHtml(bangMau, mauHienTai, "ql-form-mau")}</div>
          <label class="the-ql-form__tuy-mau" title="Chọn màu khác">
            <input type="color" class="the-ql-form__picker" value="${esc(mauHienTai)}" aria-label="Chọn màu tùy chỉnh">
            <span class="the-ql-form__ma" data-ql-ma-mau>${esc(mauHienTai)}</span>
          </label>
        </div>`;

      const khungXem = document.createElement("div");
      khungXem.className = "the-ql-form__xem-truoc";
      khungXem.innerHTML = `<span class="the-ql-form__xem-nhan">Xem trước</span>
        <div class="the-ql-form__xem-chip" data-ql-xem-chip></div>`;

      truongBox.appendChild(nhomMau);
      truongBox.appendChild(khungXem);

      const anMau = nhomMau.querySelector('input[name="mau"]');
      const picker = nhomMau.querySelector(".the-ql-form__picker");
      const maMauEl = nhomMau.querySelector("[data-ql-ma-mau]");
      const xemChipEl = khungXem.querySelector("[data-ql-xem-chip]");

      const capNhat = () => {
        const loaiChon = khoaLoai ? loaiBanDau : (selLoai ? selLoai.value : loaiBanDau);
        const tenChuan = _chuanTenClient(inpTen ? inpTen.value : "");
        const tenHien = tenChuan || "Tên thẻ xem trước";
        const tenLoai = loaiChon === "khach" ? "Thẻ khách hàng" : "Thẻ hội thoại";
        if (anMau) anMau.value = mauHienTai;
        if (picker && picker.value.toLowerCase() !== mauHienTai) picker.value = mauHienTai;
        if (maMauEl) maMauEl.textContent = mauHienTai;
        nhomMau.querySelectorAll("[data-ql-form-mau]").forEach((nut) => {
          nut.setAttribute("aria-checked", nut.dataset.qlFormMau === mauHienTai ? "true" : "false");
        });
        if (xemChipEl) {
          xemChipEl.innerHTML = `${chipNhan({ ten: tenHien, mau: mauHienTai, dang_dung: true })}
            <span class="the-ql-form__xem-loai">${esc(tenLoai)}</span>`;
        }
        // Kiểm tra trùng tên tức thời trong cùng loại thẻ (Backend vẫn là chốt cuối 409).
        const trung = tenChuan
          ? (d.nhan || []).find((x) => x.loai === loaiChon
            && x.ten.toLowerCase() === tenChuan.toLowerCase()
            && (!laSua || String(x.id) !== String(the.id)))
          : null;
        if (trung) {
          if (loiEl) {
            loiEl.textContent = `Tên thẻ «${trung.ten}» đã tồn tại trong ${tenLoai}.`;
          }
          if (nutGui) nutGui.disabled = true;
        } else {
          if (loiEl) loiEl.textContent = "";
          if (nutGui) nutGui.disabled = false;
        }
      };

      const onChonMau = (ev) => {
        const o = ev.target.closest("[data-ql-form-mau]");
        if (!o) return;
        mauHienTai = _mauNhan(o.dataset.qlFormMau);
        capNhat();
      };
      const onPicker = () => {
        mauHienTai = _mauNhan(picker.value);
        capNhat();
      };

      nhomMau.addEventListener("click", onChonMau);
      picker?.addEventListener("input", onPicker);
      inpTen?.addEventListener("input", capNhat);
      selLoai?.addEventListener("change", capNhat);
      capNhat();

      return () => {
        nhomMau.removeEventListener("click", onChonMau);
        picker?.removeEventListener("input", onPicker);
        inpTen?.removeEventListener("input", capNhat);
        selLoai?.removeEventListener("change", capNhat);
      };
    },
  });

  if (!ketQua) return;
  const loai = khoaLoai ? loaiBanDau : (ketQua.loai || loaiBanDau);
  const ten = _chuanTenClient(ketQua.ten);
  const mau = _mauNhan(ketQua.mau || mauBanDau);
  if (!ten) {
    toast("Vui lòng nhập tên thẻ.", true);
    return;
  }
  if (laSua) {
    await api(`/nhan/${the.id}`, { method: "PUT", body: JSON.stringify({ loai, ten, mau }) });
    toast("Đã cập nhật thẻ.");
  } else {
    await api("/nhan", { method: "POST", body: JSON.stringify({ loai, ten, mau }) });
    toast("Đã tạo thẻ.");
  }
  await _veQuanLyNhan(el);
}

async function _xoaThe(el, id) {
  // Kiểm tra trạng thái sử dụng mới nhất trước khi xác nhận xóa để tránh thao tác theo dữ liệu cũ.
  try { el._nhan = await api("/nhan"); }
  catch (e) { toast(e.message, true); return; }
  await _veQuanLyNhan(el, true);
  const n = (el._nhan.nhan || []).find((x) => String(x.id) === String(id));
  if (!n) {
    toast("Thẻ không còn tồn tại.", true);
    return;
  }
  const dung = _tongDangDung(n);
  if (dung > 0) {
    toast(`Không thể xóa thẻ «${n.ten}» vì đang được sử dụng (${_moTaDangDung(n)}). Hãy gỡ thẻ trước khi xóa.`, true);
    return;
  }
  const ok = await hoiHop({
    tieu_de: `Xóa thẻ «${n.ten}»?`,
    phu: "Thẻ chưa được gắn ở đâu. Thao tác này không thể hoàn tác.",
    nut: "Xóa",
    nguy_hiem: true,
    modal_kho: true,
  });
  if (!ok) return;
  await api(`/nhan/${n.id}`, { method: "DELETE" });
  toast("Đã xóa thẻ.");
  await _veQuanLyNhan(el);
}

async function _bamQuanLyNhan(el, ev) {
  const b = ev.target.closest("[data-ql-them], [data-ql-sua], [data-ql-xoa]");
  if (!b) return;
  const d = el._nhan || { nhan: [], bang_mau_chon: [] };
  const tim = (id) => (d.nhan || []).find((n) => String(n.id) === String(id));
  try {
    if (b.hasAttribute("data-ql-them")) {
      await _moFormThe(el, null);
    } else if (b.dataset.qlSua) {
      const n = tim(b.dataset.qlSua);
      if (!n) return;
      await _moFormThe(el, n);
    } else if (b.dataset.qlXoa) {
      await _xoaThe(el, b.dataset.qlXoa);
    }
  } catch (e) {
    toast(e.message, true);
    await _veQuanLyNhan(el);
  }
}
