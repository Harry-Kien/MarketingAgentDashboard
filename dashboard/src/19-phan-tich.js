/* ==================== Phân tích 4 tab (BA-PT-01) ====================
 *
 * Định nghĩa từng chỉ số ở agent/api/phan_tich.py.
 * Bốn nhóm báo cáo dùng chung khoảng thời gian (giờ Việt Nam), Popover Bộ lọc
 * và ba cơ chế vẽ biểu đồ SVG tại chỗ (_ptVeDuong, _ptVeCot, _ptVeDonut). */

const UU_TIEN_NHAN = { low: "thấp", normal: "thường", high: "cao", urgent: "gấp" };
const VAI_NHAN = { customer: "Khách hàng", agent: "AI Agent", staff: "Nhân viên", system: "Hệ thống" };
const PT_LOC_TRUONG = [
  ["kenh", "Nền tảng"],
  ["account_id", "Tài khoản kênh"],
  ["nhan_vien", "Nhân viên"],
  ["ho_so", "Hồ sơ AI"],
];

const ptState = { tab: "khach", moLoc: false, duLieu: null, reqSeq: 0 };

function _ptTenKenh(k) {
  if (!k || String(k).trim().toLowerCase() === "khong_ro") return "Chưa xác định";
  if (typeof tenKenhTiepNhan === "function") return tenKenhTiepNhan(k);
  const s = String(k).toLowerCase();
  return (typeof CHANNEL_LABEL !== "undefined" && CHANNEL_LABEL[s])
    || NEN_TANG_LABEL[s] || KENH_TEN[k] || k;
}

function _ptTiLe(x) {
  if (x == null || x === "") return "—";
  const n = Number(x);
  return Number.isFinite(n) ? `${Math.round(n * 100)}%` : "—";
}
function _ptNgayNgan(iso) { return iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}` : ""; }
function _ptNgayDayDu(iso) { return iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}` : ""; }

function _ptKpi(nhan, giaTri, phu, tyLe, mau, meo = "") {
  const html = cell(nhan, giaTri, phu, tyLe, mau);
  if (!meo) return html;
  const tip = `<span class="sla-tip-boc"><button type="button" class="sla-goi-y" data-sla-tip `
    + `aria-expanded="false" aria-label="Giải thích ${esc(nhan)}">?</button>`
    + `<span class="sla-tip" role="tooltip"><span class="sla-tip__y">${esc(meo)}</span></span></span>`;
  return html.replace(
    `<span class="readout__label">${esc(nhan)}</span>`,
    `<span class="readout__label"><span>${esc(nhan)}</span>${tip}</span>`,
  );
}

function _ptQuery(f) {
  const q = new URLSearchParams({ tu: f.tu.value, den: f.den.value });
  for (const [k] of PT_LOC_TRUONG) {
    if (f[k] && f[k].value) q.set(k, f[k].value);
  }
  return q.toString();
}

function _ptDongMoLoc(mo) {
  ptState.moLoc = Boolean(mo);
  const pop = $("#ptLocPop"), nut = $("#ptBtnLoc");
  if (pop) pop.hidden = !ptState.moLoc;
  if (nut) {
    nut.setAttribute("aria-expanded", ptState.moLoc ? "true" : "false");
    nut.classList.toggle("is-on", ptState.moLoc || _ptDemLoc($("#ptForm")) > 0);
  }
}

function _ptDemLoc(f) {
  if (!f) return 0;
  return PT_LOC_TRUONG.filter(([k]) => f[k] && f[k].value).length;
}

function _ptCapNhatChipLoc(f) {
  if (!f) return;
  const ds = PT_LOC_TRUONG.filter(([k]) => f[k] && f[k].value).map(([k, nhan]) => {
    const sel = f[k];
    const opt = sel.options[sel.selectedIndex];
    return { k, chu: `${nhan}: ${opt ? opt.textContent : sel.value}` };
  });
  const dem = $("#ptLocDem"), nut = $("#ptBtnLoc"), khung = $("#ptChips");
  if (dem) { dem.hidden = ds.length === 0; dem.textContent = String(ds.length); }
  if (nut) nut.classList.toggle("is-on", ptState.moLoc || ds.length > 0);
  if (khung) {
    khung.hidden = ds.length === 0;
    khung.innerHTML = ds.length
      ? ds.map((c) => `<span class="nhan-loc__chip"><span>${esc(c.chu)}</span>
          <button type="button" class="btn btn--sm btn--ghost nhan-loc__bo" data-pt-bo-chip="${esc(c.k)}"
            aria-label="Bỏ lọc ${esc(c.chu)}">✕</button></span>`).join("")
      + '<button type="button" class="btn btn--sm btn--ghost" data-pt-xoa-het>Xóa lọc</button>'
      : "";
  }
}

async function _ptBoLoc(f) {
  if (state.ptBoLoc) return;
  const b = await api("/phan-tich/bo-loc");
  const tat = '<option value="">Tất cả</option>';
  ganLuaChon(f.kenh, tat + b.kenh.map((k) =>
    `<option value="${esc(k)}">${esc(_ptTenKenh(k))}</option>`).join(""));
  ganLuaChon(f.account_id, tat + b.tai_khoan.map((t) =>
    `<option value="${esc(t.id)}">${esc(t.ten)} (${esc(_ptTenKenh(t.kenh))})</option>`).join(""));
  ganLuaChon(f.nhan_vien, tat + b.nhan_vien.map((n) =>
    `<option value="${esc(n.id)}">${esc(n.ten)}${n.khoa ? " (đã khóa)" : ""}</option>`).join(""));
  ganLuaChon(f.ho_so, tat + b.ho_so.map((h) =>
    `<option value="${esc(h.id)}">${esc(h.ten)}${h.bat === false ? " (đang tắt)" : ""}</option>`).join(""));
  state.ptBoLoc = true;
}

function _ptChonTab(ma) {
  ptState.tab = ma;
  $$("[data-pt-tab]").forEach((b) => {
    const on = b.dataset.ptTab === ma;
    b.classList.toggle("is-on", on);
    b.setAttribute("aria-selected", on ? "true" : "false");
  });
  $$("[data-pt-panel]").forEach((p) => {
    p.hidden = p.dataset.ptPanel !== ma;
  });
  _ptVeBieuDoDangMo();
}

function _ptVeBieuDoDangMo() {
  const p = $(`[data-pt-panel="${ptState.tab}"]`);
  if (!p || p.hidden) return;
  $$(".pt-xu-huong", p).forEach((o) => {
    if (typeof o._veLai === "function") o._veLai();
  });
}

function _ptHienTrangThai(loai, thongDiep = "") {
  const tt = $("#ptTrangThai"), nd = $("#ptNoiDung");
  if (!tt || !nd) return;
  if (loai === "dang_tai") {
    if (!ptState.duLieu) {
      tt.hidden = false;
      tt.innerHTML = '<p class="empty">Đang tải dữ liệu phân tích…</p>';
      nd.hidden = true;
    } else {
      tt.hidden = true;
      nd.hidden = false;
      nd.classList.add("is-loading");
    }
    return;
  }
  nd.classList.remove("is-loading");
  if (loai === "loi") {
    tt.hidden = false;
    tt.innerHTML = `<div class="nk-error"><p class="empty">${esc(thongDiep || "Không tải được dữ liệu báo cáo.")}</p>
      <button type="button" class="btn btn--sm" data-pt-thu-lai>Thử lại</button></div>`;
    nd.hidden = true;
    return;
  }
  tt.hidden = true;
  nd.hidden = false;
}

/* ---------------- Cơ chế biểu đồ SVG dùng chung ---------------- */

function _ptRongKhung(o) {
  const kc = getComputedStyle(o);
  const rong = o.clientWidth - parseFloat(kc.paddingLeft || 0) - parseFloat(kc.paddingRight || 0);
  return Math.max(260, Math.round(rong || 520));
}

function _ptTranDep(v, soNguyen = true) {
  if (soNguyen && v <= 4) return 4;
  if (!(v > 0)) return 1;
  const mu = Math.pow(10, Math.floor(Math.log10(v)));
  const chuan = v / mu;
  const bac = chuan <= 1.5 ? 1.5 : chuan <= 2 ? 2 : chuan <= 3 ? 3 : chuan <= 5 ? 5 : chuan <= 8 ? 8 : 10;
  return Number((bac * mu).toPrecision(10));
}

function _ptGanMeoSvg(o, xFn, n, noiDungFn) {
  const svg = $(".pt-xh", o), doc = $(".pt-xh__doc", o), meo = $(".pt-xh__meo", o);
  if (!svg || !meo) return;
  const W = Number(svg.getAttribute("width")) || 520;
  const L = Number(svg.dataset.left || 42), R = Number(svg.dataset.right || 16);
  svg.addEventListener("pointermove", (ev) => {
    const rect = svg.getBoundingClientRect();
    const i = n <= 1 ? 0 : Math.max(0, Math.min(n - 1,
      Math.round(((ev.clientX - rect.left - L) * (n - 1)) / Math.max(1, W - L - R))));
    const html = noiDungFn(i);
    if (!html) { meo.hidden = true; if (doc) doc.setAttribute("visibility", "hidden"); return; }
    const xi = xFn(i, W);
    if (doc) { doc.setAttribute("x1", xi); doc.setAttribute("x2", xi); doc.setAttribute("visibility", "visible"); }
    meo.innerHTML = html;
    meo.hidden = false;
    const sangTrai = xi > W / 2;
    meo.style.left = sangTrai ? "" : `${Math.min(W - 80, xi + 10)}px`;
    meo.style.right = sangTrai ? `${Math.max(4, W - xi + 10)}px` : "";
  });
  svg.addEventListener("pointerleave", () => {
    meo.hidden = true;
    if (doc) doc.setAttribute("visibility", "hidden");
  });
}

function _ptVeDuong(o, ngay, cfg) {
  if (!o) return;
  o._veLai = () => _ptVeDuong(o, ngay, cfg);
  if (!ngay || !ngay.length || ngay.every((r) => cfg.chuoi.every((c) => !(Number(r[c.k]) > 0)))) {
    o.innerHTML = `<p class="empty">${esc(cfg.trong || "Chưa có dữ liệu phát sinh trong khoảng thời gian này.")}</p>`;
    return;
  }
  const W = _ptRongKhung(o), H = 210, L = 44, R = 16, T = 14, B = 26;
  const n = ngay.length;
  const maxRaw = Math.max(1, ...ngay.flatMap((r) => cfg.chuoi.map((c) => Number(r[c.k] || 0))));
  const dinh = _ptTranDep(maxRaw);
  const x = (i) => (n === 1 ? (L + W - R) / 2 : L + (i * (W - L - R)) / (n - 1));
  const y = (v) => T + (1 - v / dinh) * (H - T - B);
  const fmtY = cfg.dinhDangY || ((v) => num(Math.round(v)));
  const luoi = [0, dinh / 2, dinh].map((v) => `<line class="pt-xh__luoi" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/>
    <text class="pt-xh__truc" x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${esc(fmtY(v))}</text>`).join("");
  const buoc = Math.max(1, Math.ceil(n / Math.max(1, Math.floor((W - L - R) / 58))));
  const nhanX = ngay.map((r, i) => i === n - 1 || (i % buoc === 0 && n - 1 - i >= buoc)
    ? `<text class="pt-xh__truc" x="${x(i)}" y="${H - 8}" text-anchor="${n > 1 && i === n - 1 ? "end" : n > 1 && i === 0 ? "start" : "middle"}">${esc(_ptNgayNgan(r.ngay))}</text>` : "").join("");
  const duong = cfg.chuoi.map((c, ci) => {
    let d = "", dangVe = false;
    const dau = [];
    ngay.forEach((r, i) => {
      const v = r[c.k];
      if (v == null) { dangVe = false; return; }
      const px = x(i), py = y(Number(v));
      d += `${dangVe ? "L" : "M"}${px.toFixed(1)},${py.toFixed(1)}`;
      dangVe = true;
      dau.push(ci === 0
        ? `<circle class="pt-xh__dau ${c.lop}" cx="${px}" cy="${py}" r="3.8"/>`
        : `<rect class="pt-xh__dau ${c.lop}" x="${px - 3.3}" y="${py - 3.3}" width="6.6" height="6.6" rx="1"/>`);
    });
    return `<path class="pt-xh__duong ${c.lop}" d="${d}"/>${dau.join("")}`;
  }).join("");
  const chuThich = cfg.chuoi.map((c, ci) => `<span class="pt-xh__ct"><svg width="22" height="10" aria-hidden="true">
      <line class="pt-xh__duong ${c.lop}" x1="0" x2="22" y1="5" y2="5"/>${ci === 0
      ? `<circle class="pt-xh__dau ${c.lop}" cx="11" cy="5" r="3.5"/>`
      : `<rect class="pt-xh__dau ${c.lop}" x="8" y="2" width="6" height="6" rx="1"/>`}</svg>${esc(c.ten)}</span>`).join("");
  o.innerHTML = `<div class="pt-xh__chu-thich">${chuThich}</div>
    <div class="pt-xh__khung">
      <svg class="pt-xh" width="${W}" height="${H}" data-left="${L}" data-right="${R}" role="img" aria-label="${esc(cfg.nhanAria || "Biểu đồ xu hướng")}">
        ${luoi}${nhanX}<line class="pt-xh__doc" x1="0" x2="0" y1="${T}" y2="${H - B}" visibility="hidden"/>${duong}
      </svg>
      <div class="pt-xh__meo" hidden></div>
    </div>`;
  _ptGanMeoSvg(o, (i) => x(i), n, (i) => cfg.meo(ngay[i]));
}

function _ptVeCot(o, muc, cfg) {
  if (!o) return;
  o._veLai = () => _ptVeCot(o, muc, cfg);
  if (!muc || !muc.length || cfg.kiemRong(muc)) {
    o.innerHTML = `<p class="empty">${esc(cfg.trong || "Chưa có dữ liệu trong khoảng thời gian này.")}</p>`;
    return;
  }
  const W = _ptRongKhung(o), H = 210, L = cfg.left || 48, R = 14, T = 18, B = 28;
  const n = muc.length, soChuoi = cfg.chuoi.length;
  const dinh = cfg.laPhanTram
    ? 1
    : _ptTranDep(Math.max(1e-6, ...muc.flatMap((m) => cfg.chuoi.map((c) => Number(m[c.k] || 0)))), cfg.soNguyen !== false);
  const y = (v) => T + (1 - Math.max(0, Math.min(dinh, v)) / dinh) * (H - T - B);
  const oRong = (W - L - R) / n;
  const tamX = (i) => L + oRong * (i + 0.5);
  const fmtY = cfg.dinhDangY || (cfg.laPhanTram ? (v) => `${Math.round(v * 100)}%` : (v) => num(Math.round(v)));
  const cacMoc = cfg.laPhanTram ? [0, 0.5, 1] : [0, dinh / 2, dinh];
  const luoi = cacMoc.map((v) => `<line class="pt-xh__luoi" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/>
    <text class="pt-xh__truc" x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${esc(fmtY(v))}</text>`).join("");
  const buoc = Math.max(1, Math.ceil(n / Math.max(1, Math.floor((W - L - R) / 62))));
  const nhanX = muc.map((m, i) => (n <= 6 || i === n - 1 || (i % buoc === 0 && n - 1 - i >= buoc))
    ? `<text class="pt-xh__truc" x="${tamX(i)}" y="${H - 8}" text-anchor="middle">${esc(cfg.nhanX(m))}</text>` : "").join("");
  const nhomRong = Math.min(soChuoi === 1 ? 42 : 56, oRong * 0.72);
  const cotRong = Math.max(4, (nhomRong - (soChuoi - 1) * 3) / soChuoi);
  const cot = muc.map((m, i) => {
    const x0 = tamX(i) - nhomRong / 2;
    return cfg.chuoi.map((c, ci) => {
      const v = m[c.k];
      const cx = x0 + ci * (cotRong + 3);
      if (v == null) {
        return cfg.hienGiaTri
          ? `<text class="pt-xh__truc" x="${cx + cotRong / 2}" y="${H - B - 6}" text-anchor="middle">—</text>` : "";
      }
      const py = y(Number(v));
      const chieuCao = Math.max(Number(v) > 0 ? 2 : 0, H - B - py);
      return `<rect class="pt-cot ${c.lop}" x="${cx.toFixed(1)}" y="${(H - B - chieuCao).toFixed(1)}" width="${cotRong.toFixed(1)}" height="${chieuCao.toFixed(1)}" rx="3"/>`
        + (cfg.hienGiaTri ? `<text class="pt-xh__truc" x="${cx + cotRong / 2}" y="${Math.max(11, H - B - chieuCao - 5)}" text-anchor="middle">${esc(cfg.hienGiaTri(Number(v)))}</text>` : "");
    }).join("");
  }).join("");
  const chuThich = cfg.chuoi.map((c) => `<span class="pt-xh__ct"><span class="pt-donut__mau ${c.lop}" style="background:${c.mau || "var(--pt-xh-1)"}"></span>${esc(c.ten)}</span>`).join("");
  o.innerHTML = `<div class="pt-xh__chu-thich">${chuThich}</div>
    <div class="pt-xh__khung">
      <svg class="pt-xh" width="${W}" height="${H}" data-left="${L}" data-right="${R}" role="img" aria-label="${esc(cfg.nhanAria || "Biểu đồ cột")}">
        ${luoi}${nhanX}<line class="pt-xh__doc" x1="0" x2="0" y1="${T}" y2="${H - B}" visibility="hidden"/>${cot}
      </svg>
      <div class="pt-xh__meo" hidden></div>
    </div>`;
  const svg = $(".pt-xh", o), meo = $(".pt-xh__meo", o), doc = $(".pt-xh__doc", o);
  svg.addEventListener("pointermove", (ev) => {
    const rect = svg.getBoundingClientRect();
    const idx = Math.max(0, Math.min(n - 1, Math.floor((ev.clientX - rect.left - L) / Math.max(1, oRong))));
    const xi = tamX(idx);
    doc.setAttribute("x1", xi); doc.setAttribute("x2", xi); doc.setAttribute("visibility", "visible");
    meo.innerHTML = cfg.meo(muc[idx]);
    meo.hidden = false;
    const sangTrai = xi > W / 2;
    meo.style.left = sangTrai ? "" : `${Math.min(W - 80, xi + 10)}px`;
    meo.style.right = sangTrai ? `${Math.max(4, W - xi + 10)}px` : "";
  });
  svg.addEventListener("pointerleave", () => { meo.hidden = true; doc.setAttribute("visibility", "hidden"); });
}

function _ptVeDonut(o, phan, cfg) {
  if (!o) return;
  o._veLai = () => _ptVeDonut(o, phan, cfg);
  const tong = (phan || []).reduce((s, x) => s + Number(x.so || 0), 0);
  if (!tong) {
    o.innerHTML = `<p class="empty">${esc(cfg.trong || "Chưa có dữ liệu trong khoảng thời gian này.")}</p>`;
    return;
  }
  const R = 52, C = 2 * Math.PI * R;
  let daQua = 0;
  const cung = phan.filter((x) => x.so > 0).map((x) => {
    const dai = (x.so / tong) * C;
    const el = `<circle cx="72" cy="72" r="${R}" fill="none" stroke="${x.mau}" stroke-width="18"
      stroke-dasharray="${dai.toFixed(2)} ${(C - dai).toFixed(2)}" stroke-dashoffset="${(-daQua).toFixed(2)}"
      transform="rotate(-90 72 72)"><title>${esc(x.ten)}: ${num(x.so)} (${pct(x.so / tong)})</title></circle>`;
    daQua += dai;
    return el;
  }).join("");
  const ds = phan.map((x) => `<div class="pt-donut__muc">
      <span class="pt-donut__nhan"><span class="pt-donut__mau" style="background:${x.mau}"></span><span>${esc(x.ten)}</span></span>
      <span class="pt-donut__so"><b>${num(x.so)}</b> (${_ptTiLe(x.so / tong)})</span>
    </div>`).join("");
  o.innerHTML = `<div class="pt-donut">
    <svg class="pt-donut__vong" width="144" height="144" viewBox="0 0 144 144" role="img" aria-label="${esc(cfg.nhanAria || "Biểu đồ cơ cấu")}">
      <circle cx="72" cy="72" r="${R}" fill="none" stroke="hsl(var(--muted))" stroke-width="18"/>
      ${cung}
      <text class="pt-donut__tong-so" x="72" y="70" text-anchor="middle">${esc(num(tong))}</text>
      <text class="pt-donut__tong-nhan" x="72" y="87" text-anchor="middle">${esc(cfg.tongNhan || "tổng")}</text>
    </svg>
    <div class="pt-donut__ds">${ds}</div>
  </div>`;
}

/* Giữ tên hàm cho biểu đồ xu hướng vận hành theo ngày (kiểm thử hồi quy). */
function _ptVeXuHuong(ngay) {
  _ptVeDuong($("#ptChartVhXuHuong"), ngay, {
    nhanAria: "Xu hướng hội thoại hoạt động và giải quyết theo ngày",
    trong: "Chưa có hội thoại hoạt động hoặc giải quyết trong khoảng này.",
    chuoi: [
      { k: "hoat_dong", ten: "Hội thoại có hoạt động", lop: "pt-xh--dau" },
      { k: "hoi_thoai_giai_quyet", ten: "Hội thoại giải quyết", lop: "pt-xh--xong" },
    ],
    meo: (r) => `<b>${esc(_ptNgayDayDu(r.ngay))}</b>`
      + `<span>Có hoạt động: ${num(r.hoat_dong)} hội thoại (${num(r.moi)} tạo mới)</span>`
      + `<span>Giải quyết: ${num(r.hoi_thoai_giai_quyet)} hội thoại (${num(r.giai_quyet)} lượt)</span>`,
  });
}

/* ---------------- Nạp & vẽ dữ liệu 4 tab ---------------- */

async function loadPhanTich() {
  const f = $("#ptForm");
  if (!f) return;
  if (!f.tu.value) _ptDatKhoang(f, "6");
  const seq = ++ptState.reqSeq;
  _ptCapNhatChipLoc(f);
  const qs = _ptQuery(f);
  const nutExcel = $("#ptExcel");
  if (nutExcel) nutExcel.href = `/api/bao-cao/nhan-vien.xlsx?${qs}`;
  _ptHienTrangThai("dang_tai");

  let d;
  try {
    await _ptBoLoc(f);
    _ptCapNhatChipLoc(f);
    d = await api(`/phan-tich?${qs}`);
  } catch (e) {
    if (seq !== ptState.reqSeq) return;
    _ptHienTrangThai("loi", e.message);
    toast(e.message, true);
    return;
  }
  if (seq !== ptState.reqSeq) return;
  state.ptDaTai = true;
  ptState.duLieu = d;
  _ptHienTrangThai("xong");

  _ptVeTabKhach(d);
  _ptVeTabVanHanh(d);
  _ptVeTabBanHang(d, f);
  _ptVeTabAi(d);
  _ptVeBieuDoDangMo();
}

function _ptVeTabKhach(d) {
  const h = d.hoi_thoai, k = d.khach;
  const tongNhan = d.tin_nhan.reduce((s, r) => s + r.nhan, 0);
  const tongGui = d.tin_nhan.reduce((s, r) => s + r.gui, 0);
  const tongLoi = d.tin_nhan.reduce((s, r) => s + r.loi, 0);
  const ngoaiLeKhach = [];
  if (h.hoat_dong_nhom > 0) ngoaiLeKhach.push(`${num(h.hoat_dong_nhom)} nhóm`);
  if (h.hoat_dong_chua_gan_khach > 0) ngoaiLeKhach.push(`${num(h.hoat_dong_chua_gan_khach)} chưa gắn hồ sơ`);
  const phuKhach = `${num(k.moi)} mới · ${num(k.quay_lai)} quay lại`
    + (ngoaiLeKhach.length ? ` · không tính ${ngoaiLeKhach.join(", ")}` : "");

  $("#ptCskh").innerHTML = [
    _ptKpi("Hội thoại có hoạt động", num(h.hoat_dong), `${num(h.moi)} tạo mới trong kỳ`, null, "plain",
      "Hội thoại có ít nhất một tin nhắn trong kỳ (gồm cả hội thoại nhóm Zalo và hội thoại chưa gắn hồ sơ khách)."),
    _ptKpi("Khách hàng có nhắn", num(k.tong), phuKhach, null, "plain",
      "Hồ sơ khách hàng cá nhân có gửi tin trong kỳ. Không đếm hội thoại nhóm Zalo và hội thoại chưa gắn hồ sơ khách."),
    _ptKpi("Tin nhắn tiếp nhận", num(tongNhan), "chiều khách gửi vào", null, "plain"),
    _ptKpi("Tin nhắn đã gửi", num(tongGui), tongLoi ? `${num(tongLoi)} tin gửi lỗi` : "AI, nhân viên và hệ thống", null, tongLoi ? "halt" : "plain"),
  ].join("");

  $("#ptKhachHienTai").innerHTML = `<span class="pt-tuc-thoi__nhan">Trạng thái hiện tại (tại thời điểm xem)</span>
    <span class="pt-tuc-thoi__muc">Hội thoại đang mở: <b>${num(h.dang_mo)}</b></span>`;

  _ptVeDuong($("#ptChartKhach"), d.theo_ngay, {
    nhanAria: "Xu hướng hội thoại và khách hàng theo ngày",
    trong: "Chưa có hội thoại hoặc khách hàng nhắn tin trong khoảng thời gian này.",
    chuoi: [
      { k: "hoat_dong", ten: "Hội thoại có hoạt động", lop: "pt-xh--dau" },
      { k: "khach", ten: "Khách có nhắn", lop: "pt-xh--xong" },
    ],
    meo: (r) => `<b>${esc(_ptNgayDayDu(r.ngay))}</b>`
      + `<span>Hội thoại hoạt động: ${num(r.hoat_dong)} (${num(r.moi)} tạo mới)</span>`
      + `<span>Khách có nhắn: ${num(r.khach)}</span>`,
  });

  const gomKenh = new Map();
  for (const t of d.tin_nhan) {
    const ma = t.kenh || "khong_ro";
    const cur = gomKenh.get(ma) || { kenh: ma, nhan: 0, gui: 0, loi: 0, chua_gui: 0 };
    cur.nhan += t.nhan; cur.gui += t.gui; cur.loi += t.loi; cur.chua_gui += t.chua_gui;
    gomKenh.set(ma, cur);
  }
  const dsTinKenh = [...gomKenh.values()];
  _ptVeCot($("#ptChartTin"), dsTinKenh, {
    nhanAria: "Lưu lượng tin nhắn gửi và nhận theo nền tảng",
    trong: "Chưa có lưu lượng tin nhắn trong khoảng thời gian này.",
    kiemRong: (ds) => ds.every((x) => !x.nhan && !x.gui),
    chuoi: [
      { k: "nhan", ten: "Tin nhận", lop: "pt-cot--1", mau: "var(--pt-xh-1)" },
      { k: "gui", ten: "Đã gửi", lop: "pt-cot--2", mau: "var(--pt-xh-2)" },
    ],
    nhanX: (x) => _ptTenKenh(x.kenh),
    meo: (x) => `<b>${esc(_ptTenKenh(x.kenh))}</b>`
      + `<span>Tin nhận: ${num(x.nhan)} · Đã gửi: ${num(x.gui)}</span>`
      + (x.loi || x.chua_gui ? `<span>Gửi lỗi: ${num(x.loi)} · Chờ/nháp: ${num(x.chua_gui)}</span>` : ""),
  });

  const tkRows = d.theo_kenh || [];
  $("#ptTheoKenh").innerHTML = `<thead><tr>
    <th>Nền tảng</th><th>Tài khoản kênh</th><th>Hội thoại hoạt động</th>
    <th>Hội thoại mới</th><th>Khách có nhắn</th><th>Tin nhận</th><th>Đã gửi</th><th>Gửi lỗi</th>
    </tr></thead><tbody>${tkRows.length
      ? tkRows.map((r) => `<tr>
        <td>${esc(_ptTenKenh(r.kenh))}</td>
        <td style="text-align:left">${esc(r.tai_khoan)}</td>
        <td>${num(r.hoi_thoai_hoat_dong)}</td>
        <td>${num(r.hoi_thoai_moi)}</td>
        <td>${num(r.khach)}</td>
        <td>${num(r.tin_nhan)}</td>
        <td>${num(r.tin_gui)}</td>
        <td class="${r.tin_loi ? "so--xau" : ""}">${num(r.tin_loi)}</td></tr>`).join("")
      : '<tr><td colspan="8" class="empty">Không có dữ liệu kênh trong khoảng thời gian này.</td></tr>'}</tbody>`;

  $("#ptTin").innerHTML = `<thead><tr><th>Nền tảng</th><th>Vai trò</th><th>Tin nhận</th>
    <th>Đã gửi</th><th>Gửi lỗi</th><th>Chưa gửi / Nháp</th></tr></thead><tbody>${d.tin_nhan.length
      ? d.tin_nhan.map((t) => `<tr><td>${esc(_ptTenKenh(t.kenh))}</td>
        <td style="text-align:left">${esc(VAI_NHAN[t.vai] || t.vai)}</td><td>${num(t.nhan)}</td><td>${num(t.gui)}</td>
        <td class="${t.loi ? "so--xau" : ""}">${num(t.loi)}</td><td>${num(t.chua_gui)}</td></tr>`).join("")
      : '<tr><td colspan="6" class="empty">Không có tin nhắn nào trong khoảng thời gian này.</td></tr>'}</tbody>`;
}

function _ptVeTabVanHanh(d) {
  const h = d.hoi_thoai, s = d.sla;
  const phDau = s.phan_hoi_dau;
  const mcg = s.chuyen_giao || {
    dung_han: 0, tre_han: 0, ty_le_dung_han: null, canh_bao: 0,
    qua_han: 0, dang_cho: 0, khong_han: 0, thoi_gian: { so: 0 }, nhan_vien: []
  };
  const tongViPham = s.vi_pham_tat_ca ?? s.vi_pham;
  const tongCanhBao = s.dau_canh_bao + s.xong_canh_bao + mcg.canh_bao;

  const gqPhu = `${num(h.hoi_thoai_giai_quyet_hoat_dong)}/${num(h.hoat_dong)} hội thoại hoạt động`;
  const gqMeo = `Tỷ lệ hội thoại có hoạt động và được giải quyết trong kỳ. Tổng hội thoại giải quyết (kể cả hội thoại cũ tự đóng): ${num(h.hoi_thoai_giai_quyet)} hội thoại (${num(h.giai_quyet)} lượt).`;

  $("#ptVhKpi").innerHTML = [
    _ptKpi("Tỷ lệ xử lý", _ptTiLe(h.ty_le_xu_ly), gqPhu, h.ty_le_xu_ly, "auto", gqMeo),
    _ptKpi("Phản hồi đầu (trung vị)", _giay(phDau.tat_ca.trung_vi_giay),
      `${num(phDau.tat_ca.so)} lượt · đúng hạn ${_ptTiLe(s.ty_le_dung_han_dau)}`, null, "plain"),
    _ptKpi("Thời gian giải quyết (trung vị)", _giay(s.thoi_gian_giai_quyet.trung_vi_giay),
      `${num(s.thoi_gian_giai_quyet.so)} lượt · đúng hạn ${_ptTiLe(s.ty_le_dung_han_xong)}`, null, "plain"),
    _ptKpi("Hội thoại mở lại", num(h.hoi_thoai_mo_lai ?? h.mo_lai),
      `${num(h.mo_lai)} lượt · dữ liệu từ 20/11/2026`, null, "plain"),
    _ptKpi("Tổng vi phạm SLA trong kỳ", num(tongViPham),
      `${num(tongCanhBao)} cảnh báo sớm`, null, tongViPham ? "halt" : "plain"),
  ].join("");

  $("#ptVhHienTai").innerHTML = `<span class="pt-tuc-thoi__nhan">Trạng thái hiện tại (tại thời điểm xem)</span>
    <span class="pt-tuc-thoi__muc">Đang quá hạn SLA: <b class="${s.qua_han || mcg.qua_han ? "so--xau" : ""}">${num(s.qua_han)}</b> hội thoại (${num(s.qua_han_dau)} chưa phản hồi đầu · ${num(s.qua_han_xong)} chưa giải quyết)</span>
    <span class="pt-tuc-thoi__muc">Chờ nhân viên sau chuyển giao: <b class="${mcg.qua_han ? "so--xau" : ""}">${num(mcg.dang_cho)}</b> lượt (${num(mcg.qua_han)} quá hạn)</span>`;

  const cdm = d.che_do_muc_tieu || {};
  const cd = (m) => (cdm[m] === "gio_lam_viec" ? "giờ làm việc" : "24/7");
  $("#ptSlaNote").textContent = "chỉ tính mục tiêu có hạn";
  const slaTip = $("#ptSlaTip");
  if (slaTip) {
    slaTip.textContent = `Chỉ tính các lượt có đặt thời hạn SLA. Chế độ đo hiện tại: phản hồi đầu (${cd("phan_hoi_dau")}), sau chuyển giao (${cd("phan_hoi_sau_chuyen_giao")}), giải quyết (${cd("giai_quyet")}).`;
  }

  _ptVeXuHuong(d.theo_ngay);

  const dsMucTieuSla = [
    { ten: "Phản hồi đầu", ty_le: s.ty_le_dung_han_dau, dat: s.dau_dat, tre: s.dau_tre },
    { ten: "Sau chuyển giao", ty_le: mcg.ty_le_dung_han, dat: mcg.dung_han, tre: mcg.tre_han },
    { ten: "Giải quyết", ty_le: s.ty_le_dung_han_xong, dat: s.xong_dat, tre: s.xong_tre },
  ];
  _ptVeCot($("#ptSlaXuHuong"), dsMucTieuSla, {
    nhanAria: "Mức độ đáp ứng SLA theo từng mục tiêu",
    trong: "Chưa có mục tiêu SLA nào đến hạn hoặc hoàn tất trong khoảng thời gian này.",
    laPhanTram: true,
    hienGiaTri: (v) => _ptTiLe(v),
    kiemRong: (ds) => ds.every((x) => x.ty_le == null),
    chuoi: [{ k: "ty_le", ten: "Tỷ lệ đúng hạn", lop: "pt-cot--ok", mau: "var(--pt-xh-3)" }],
    nhanX: (x) => x.ten,
    meo: (x) => `<b>${esc(x.ten)}</b>`
      + `<span>${x.ty_le == null ? "Chưa phát sinh mục tiêu có hạn" : `Đúng hạn: ${_ptTiLe(x.ty_le)} (${num(x.dat)} đạt · ${num(x.tre)} trễ)`}</span>`,
  });

  $("#ptNhanVien").innerHTML = `<thead><tr>
    <th>Nhân viên</th><th>HT được giao</th><th>Tin đã gửi</th>
    <th>Phản hồi đầu (trung vị)</th><th>Phản hồi đầu (p90)</th><th>Chưa phản hồi</th>
    <th>Đơn từ HT được giao</th><th>Trễ SLA</th></tr></thead><tbody>${d.nhan_vien.length
      ? d.nhan_vien.map((n) => `<tr>
        <td>${esc(n.ho_ten)}</td><td>${num(n.hoi_thoai)}</td><td>${num(n.tin_gui)}</td>
        <td>${_giay(n.phan_hoi_trung_vi_giay)}</td><td>${_giay(n.phan_hoi_p90_giay)}</td>
        <td class="${n.chua_phan_hoi ? "so--xau" : ""}">${num(n.chua_phan_hoi)}</td>
        <td>${num(n.don)}</td><td class="${n.tre_sla ? "so--xau" : ""}">${num(n.tre_sla)}</td></tr>`).join("")
      : '<tr><td colspan="8" class="empty">Không có nhân viên nào trong phạm vi bộ lọc.</td></tr>'}</tbody>`;

  const dongTg = (ten, r, them = "") => `<tr><td>${esc(ten)}</td><td>${num(r.so)}</td><td>${_giay(r.tb_giay)}</td>
    <td>${_giay(r.trung_vi_giay)}</td><td>${r.ty_le_dung_han !== undefined ? _ptTiLe(r.ty_le_dung_han) : "—"}</td>
    <td style="text-align:left">${esc(them)}</td></tr>`;
  const cg = s.phan_hoi_sau_chuyen_giao;
  const tgVai = s.thoi_gian_giai_quyet.theo_vai || {};
  $("#ptThoiGian").innerHTML = `<thead><tr><th>Thước đo</th><th>Số lượt</th><th>Trung bình</th>
    <th>Trung vị</th><th>Đúng hạn</th><th style="text-align:left">Ghi chú</th></tr></thead><tbody>
    ${dongTg("Phản hồi đầu — AI Agent", phDau.theo_vai.agent, `${phDau.theo_vai.agent.tre_han} trễ`)}
    ${phDau.ho_so.map((r) => dongTg("   AI · " + r.ten, r, `${r.tre_han} trễ`)).join("")}
    ${dongTg("Phản hồi đầu — Nhân viên", phDau.theo_vai.staff, `${phDau.theo_vai.staff.tre_han} trễ`)}
    ${phDau.nhan_vien.map((r) => dongTg("   " + r.ten, r, `${r.tre_han} trễ`)).join("")}
    ${phDau.theo_vai.khong_ro.so ? dongTg("Phản hồi đầu — Chưa ghi vai trò (trước 20/11/2026)", phDau.theo_vai.khong_ro) : ""}
    ${dongTg("Phản hồi sau chuyển giao", cg, cg.chua_phan_hoi ? `${cg.chua_phan_hoi} chưa ai nhắn` : "")}
    ${cg.nhan_vien.map((r) => dongTg("   " + r.ten, r)).join("")}
    ${dongTg("Mục tiêu SLA sau chuyển giao (theo lượt)", { ...mcg.thoi_gian, ty_le_dung_han: mcg.ty_le_dung_han },
    `${mcg.tre_han} trễ · ${mcg.khong_han} không đặt hạn`)}
    ${mcg.nhan_vien.map((r) => dongTg("   " + r.ten, r, `${r.tre_han} trễ`)).join("")}
    ${dongTg("Thời gian giải quyết", { ...s.thoi_gian_giai_quyet, ty_le_dung_han: s.ty_le_dung_han_xong }, `${s.xong_tre} trễ`)}
    ${tgVai.agent ? dongTg("   AI tự giải quyết", tgVai.agent, `${tgVai.agent.tre_han} trễ`) : ""}
    ${tgVai.staff ? dongTg("   Có nhân viên tham gia", tgVai.staff, `${tgVai.staff.tre_han} trễ`) : ""}
    </tbody>`;

  $("#ptNgay").innerHTML = `<thead><tr><th>Ngày</th><th>Hội thoại hoạt động</th><th>Tạo mới</th>
    <th>Hội thoại giải quyết</th><th>Đúng hạn phản hồi đầu</th><th>Đúng hạn giải quyết</th>
    <th>Vi phạm SLA</th><th>Chi phí AI</th></tr></thead><tbody>${d.theo_ngay.map((r) => `<tr><td>${esc(_ptNgayDayDu(r.ngay))}</td><td>${num(r.hoat_dong)}</td><td>${num(r.moi)}</td>
      <td>${num(r.hoi_thoai_giai_quyet)} (${num(r.giai_quyet)} lượt)</td>
      <td>${_ptTiLe(r.ty_le_dung_han_dau)}</td><td>${_ptTiLe(r.ty_le_dung_han_xong)}</td>
      <td class="${r.vi_pham ? "so--xau" : ""}">${num(r.vi_pham)}</td><td>${usd(r.chi_phi_ai_usd)}</td></tr>`).join("")}</tbody>`;
}

function _ptVeTabBanHang(d, f) {
  const ghiChuEl = $("#ptBhGhiChu");
  if (!d.ban_hang || typeof d.ban_hang !== "object") {
    const tb = "Máy chủ chưa cung cấp dữ liệu bán hàng cho phản hồi này.";
    if (ghiChuEl) {
      ghiChuEl.hidden = false;
      ghiChuEl.innerHTML = `<span class="pt-tuc-thoi__nhan">Chưa có dữ liệu bán hàng</span>
        <span>${esc(tb)} Số liệu hiển thị “—”, không giả định bằng 0.</span>`;
    }
    $("#ptBhKpi").innerHTML = [
      _ptKpi("Đơn hàng phát sinh", "—", "dữ liệu chưa được cung cấp", null, "plain"),
      _ptKpi("Đơn giao thành công", "—", "dữ liệu chưa được cung cấp", null, "plain"),
      _ptKpi("Tổng giá trị đơn không hủy", "—", "dữ liệu chưa được cung cấp", null, "plain"),
      _ptKpi("Số tiền đã thu ghi nhận", "—", "dữ liệu chưa được cung cấp", null, "plain"),
      _ptKpi("Tỷ lệ chuyển đổi hội thoại", "—", "dữ liệu chưa được cung cấp", null, "plain"),
    ].join("");
    _ptVeDuong($("#ptChartDonXuHuong"), [], { trong: tb, chuoi: [] });
    _ptVeDonut($("#ptChartDonTrangThai"), [], { trong: tb });
    $("#ptBhSanPham").innerHTML = `<thead><tr>
      <th>Sản phẩm</th><th style="text-align:left">Mã SKU</th><th>Số đơn có đặt</th>
      <th>Tổng số lượng đặt</th><th>Giá trị đặt hàng</th></tr></thead><tbody>
      <tr><td colspan="5" class="empty">${esc(tb)}</td></tr></tbody>`;
    $("#ptBhKenh").innerHTML = `<thead><tr>
      <th>Nền tảng</th><th style="text-align:left">Tài khoản kênh</th><th>Đơn phát sinh</th>
      <th>Giao thành công (hiện tại)</th><th>Đã hủy (hiện tại)</th><th>Tổng giá trị đơn không hủy</th>
      </tr></thead><tbody><tr><td colspan="6" class="empty">${esc(tb)}</td></tr></tbody>`;
    return;
  }

  const bh = d.ban_hang;
  const hoatDong = d.hoi_thoai.hoat_dong;
  const tyLeCd = bh.ty_le_chuyen_doi !== undefined
    ? bh.ty_le_chuyen_doi
    : (hoatDong > 0 && bh.hoi_thoai_co_don != null ? bh.hoi_thoai_co_don / hoatDong : null);
  const coLocHoiThoai = Boolean(f && (f.account_id.value || f.nhan_vien.value || f.ho_so.value));
  if (ghiChuEl) {
    if (coLocHoiThoai && bh.don_ngoai_hoi_thoai_bi_loc > 0) {
      ghiChuEl.hidden = false;
      ghiChuEl.innerHTML = `<span class="pt-tuc-thoi__nhan">Lưu ý phạm vi lọc</span>
        <span>Đang lọc theo thuộc tính hội thoại; có <b>${num(bh.don_ngoai_hoi_thoai_bi_loc)}</b> đơn tạo ngoài hội thoại trong kỳ không được gán vào kết quả này.</span>`;
    } else {
      ghiChuEl.hidden = true;
      ghiChuEl.innerHTML = "";
    }
  }

  $("#ptBhKpi").innerHTML = [
    _ptKpi("Đơn hàng phát sinh", num(bh.tong_don), `${num(bh.khong_huy)} đơn không hủy tạo trong kỳ`, null, "plain"),
    _ptKpi("Đơn giao thành công", num(bh.da_giao),
      `trạng thái hiện tại · ${num(bh.da_huy)} đã hủy`, null, "plain",
      "Phân loại theo trạng thái hiện tại của tập đơn hàng được tạo trong kỳ báo cáo."),
    _ptKpi("Tổng giá trị đơn không hủy", vnd0(bh.gia_tri_khong_huy),
      "đơn tạo trong kỳ (chưa trừ hoàn/phí)", null, "plain",
      "Tổng giá trị đặt hàng của các đơn chưa hủy tạo trong kỳ; không đồng nghĩa doanh thu thuần thực tế."),
    _ptKpi("Số tiền đã thu ghi nhận", vnd0(bh.so_tien_da_thu_ghi_nhan),
      `${num(bh.so_don_ghi_nhan_thu)} đơn · ghi nhận gần nhất trên đơn`, null, "plain",
      "Tổng số tiền đã thu đang ghi nhận gần nhất trên các đơn không hủy có mốc thu tiền trong kỳ; không phải sổ giao dịch thu tiền từng lần."),
    _ptKpi("Tỷ lệ chuyển đổi hội thoại", _ptTiLe(tyLeCd),
      `${num(bh.hoi_thoai_co_don)}/${num(hoatDong)} hội thoại hoạt động có đơn`, tyLeCd, "auto"),
  ].join("");

  _ptVeDuong($("#ptChartDonXuHuong"), bh.theo_ngay, {
    nhanAria: "Xu hướng đơn hàng phát sinh theo ngày",
    trong: "Chưa có đơn hàng nào được tạo trong khoảng thời gian này.",
    chuoi: [
      { k: "tong_don", ten: "Đơn phát sinh", lop: "pt-xh--dau" },
      { k: "khong_huy", ten: "Đơn không hủy", lop: "pt-xh--xong" },
    ],
    meo: (r) => `<b>${esc(_ptNgayDayDu(r.ngay))}</b>`
      + `<span>Đơn phát sinh: ${num(r.tong_don)} (${num(r.khong_huy)} không hủy · ${num(r.da_huy)} đã hủy)</span>`
      + `<span>Giá trị đơn không hủy: ${vnd0(r.gia_tri_khong_huy)}</span>`,
  });

  const mauTrangThai = {
    cho_duyet: "var(--pt-xh-4)",
    da_chot: "var(--pt-xh-1)",
    cho_dong_bo: "var(--pt-xh-muted)",
    da_giao: "var(--pt-xh-3)",
    da_huy: "var(--pt-xh-5)",
  };
  const dsTrangThai = (bh.theo_trang_thai || []).map((x) => ({
    ten: ORDER_LABEL[x.trang_thai] || x.trang_thai,
    so: x.so_don,
    mau: mauTrangThai[x.trang_thai] || "var(--pt-xh-1)",
  }));
  _ptVeDonut($("#ptChartDonTrangThai"), dsTrangThai, {
    nhanAria: "Cơ cấu trạng thái hiện tại của các đơn được tạo trong kỳ",
    tongNhan: "đơn trong kỳ",
    trong: "Chưa có đơn hàng phát sinh trong khoảng thời gian này.",
  });

  const sp = bh.san_pham_dat_nhieu || [];
  $("#ptBhSanPham").innerHTML = `<thead><tr>
    <th>Sản phẩm</th><th style="text-align:left">Mã SKU</th><th>Số đơn có đặt</th>
    <th>Tổng số lượng đặt</th><th>Giá trị đặt hàng</th></tr></thead><tbody>${sp.length
      ? sp.map((r) => `<tr>
        <td>${esc(r.ten)}</td>
        <td style="text-align:left" class="mono">${esc(r.ma)}</td>
        <td>${num(r.so_don)}</td>
        <td>${num(r.so_luong)}</td>
        <td>${vnd0(r.gia_tri)}</td></tr>`).join("")
      : '<tr><td colspan="5" class="empty">Chưa có sản phẩm nào trong các đơn không hủy của kỳ này.</td></tr>'}</tbody>`;

  const kenhRows = bh.theo_kenh || [];
  $("#ptBhKenh").innerHTML = `<thead><tr>
    <th>Nền tảng</th><th style="text-align:left">Tài khoản kênh</th><th>Đơn phát sinh</th>
    <th>Giao thành công (hiện tại)</th><th>Đã hủy (hiện tại)</th><th>Tổng giá trị đơn không hủy</th>
    </tr></thead><tbody>${kenhRows.length
      ? kenhRows.map((r) => `<tr>
        <td>${esc(_ptTenKenh(r.kenh))}</td>
        <td style="text-align:left">${esc(r.tai_khoan)}</td>
        <td>${num(r.tong_don)}</td>
        <td>${num(r.da_giao)}</td>
        <td class="${r.da_huy ? "so--xau" : ""}">${num(r.da_huy)}</td>
        <td>${vnd0(r.gia_tri_khong_huy)}</td></tr>`).join("")
      : '<tr><td colspan="6" class="empty">Chưa có đơn hàng theo kênh trong khoảng thời gian này.</td></tr>'}</tbody>`;
}

function _ptVeTabAi(d) {
  const at = d.ai_tong;
  const cp = d.chi_phi_ai || { tong: {}, theo_ngay: [], theo_model: [], hoi_thoai_chi_phi_cao: [] };
  const cpt = cp.tong || {};

  $("#ptAiTong").innerHTML = [
    _ptKpi("Hội thoại AI tham gia", num(at.hoi_thoai),
      `${num(at.tu_giai_quyet)} tự giải quyết · ${num(at.dang_do || 0)} chưa kết cục`, null, "plain"),
    _ptKpi("Hiệu quả tự động hóa", _ptTiLe(at.tu_dong_hoa),
      `${num(at.tu_giai_quyet)}/${num(d.hoi_thoai.hoat_dong)} hội thoại hoạt động`, at.tu_dong_hoa, "auto",
      "Tỷ lệ hội thoại được AI tự giải quyết trọn vẹn (không cần người can thiệp) trên tổng số hội thoại có hoạt động trong kỳ."),
    _ptKpi("Tỷ lệ chuyển giao thực tế", _ptTiLe(at.ty_le_chuyen_giao_thuc_te),
      `${num(at.ai_tu_chuyen || 0)}/${num(at.hoi_thoai)} hội thoại AI chuyển người`, at.ty_le_chuyen_giao_thuc_te, "assist",
      "Đếm theo hội thoại duy nhất có sự kiện AI chủ động chuyển cho nhân viên trong kỳ (nhiều lần chuyển trên cùng hội thoại chỉ tính 1)."),
    _ptKpi("Tỷ lệ cần người can thiệp", _ptTiLe(at.ty_le_can_nguoi ?? at.ty_le_chuyen_giao),
      `${num(at.can_nguoi)}/${num(at.hoi_thoai)} hội thoại AI tham gia`, null, "plain",
      "Bao gồm hội thoại có sự kiện chuyển người, nhân viên tiếp quản, nhắn tin trực tiếp hoặc duyệt bản nháp của AI trong kỳ."),
    _ptKpi("Chi phí AI trong kỳ", usd(cpt.chi_phi_usd ?? at.chi_phi_usd),
      `≈ ${vnd0(cpt.chi_phi_vnd || 0)} · TB ${usd(cpt.trung_binh_moi_tin_usd)}/tin`, null, "spend"),
    _ptKpi("Tỷ lệ đọc bộ nhớ đệm", _ptTiLe(cpt.ty_le_cache),
      `${num(cpt.token_vao || 0)} token mới · ${num(cpt.token_ra || 0)} đầu ra`, null, "plain",
      "Tỷ lệ token đọc từ bộ nhớ đệm trên tổng token đầu vào gửi lên mô hình (token mới + token bộ nhớ đệm)."),
  ].join("");

  _ptVeDonut($("#ptChartAiKetQua"), [
    { ten: "AI tự giải quyết", so: at.tu_giai_quyet, mau: "var(--pt-xh-3)" },
    { ten: "Cần người can thiệp", so: at.can_nguoi, mau: "var(--pt-xh-4)" },
    { ten: "Chưa kết cục", so: at.dang_do || 0, mau: "var(--pt-xh-muted)" },
  ], {
    nhanAria: "Kết quả xử lý hội thoại của AI trong kỳ",
    tongNhan: "hội thoại AI",
    trong: "Chưa có hội thoại nào có AI tham gia trong khoảng thời gian này.",
  });

  const cpNgay = cp.theo_ngay || [];
  _ptVeCot($("#ptChartAiChiPhi"), cpNgay, {
    nhanAria: "Chi phí AI theo ngày trong kỳ",
    left: 58,
    soNguyen: false,
    trong: cpt.so_tin
      ? `Đã ghi nhận ${num(cpt.so_tin)} tin AI với chi phí $0.0000 trong khoảng này.`
      : "Chưa phát sinh chi phí AI trong khoảng thời gian này.",
    kiemRong: (ds) => ds.every((x) => !(x.chi_phi_usd > 0)),
    dinhDangY: (v) => (v === 0 ? "$0" : "$" + Number(v).toFixed(v >= 0.1 ? 2 : v >= 0.01 ? 3 : 4)),
    chuoi: [{ k: "chi_phi_usd", ten: "Chi phí (USD)", lop: "pt-cot--1", mau: "var(--pt-xh-1)" }],
    nhanX: (x) => _ptNgayNgan(x.ngay),
    meo: (x) => `<b>${esc(_ptNgayDayDu(x.ngay))}</b>`
      + `<span>Chi phí: ${usd(x.chi_phi_usd)} (≈ ${vnd0(x.chi_phi_vnd)}) · ${num(x.so_tin)} tin</span>`
      + `<span>Token: ${num(x.token_vao)} mới · ${num(x.token_cache)} bộ nhớ đệm · ${num(x.token_ra)} đầu ra</span>`,
  });

  $("#ptAi").innerHTML = `<thead><tr><th>Hồ sơ AI</th><th>Hội thoại</th><th>Tự giải quyết</th>
    <th>Cần người</th><th>Chưa kết cục</th><th>Thành công</th><th>Chuyển giao</th>
    <th>Cần can thiệp</th><th>Có căn cứ</th><th>Không căn cứ</th><th>Chưa đánh giá</th><th>Chi phí</th></tr></thead><tbody>${d.ai.length ? d.ai.map((a) => `<tr><td>${esc(a.ten)}</td><td>${num(a.hoi_thoai)}</td>
      <td>${num(a.tu_giai_quyet)}</td><td>${num(a.can_nguoi)}</td><td>${num(a.dang_do)}</td>
      <td>${_ptTiLe(a.ty_le_thanh_cong)}</td><td>${_ptTiLe(a.ty_le_chuyen_giao_thuc_te)}</td>
      <td>${_ptTiLe(a.ty_le_can_nguoi)}</td><td>${_ptTiLe(a.ty_le_co_can_cu)}</td>
      <td class="${a.ty_le_khong_can_cu ? "so--xau" : ""}">${_ptTiLe(a.ty_le_khong_can_cu)}</td>
      <td>${_ptTiLe(a.ty_le_chua_danh_gia)}</td>
      <td>${usd(a.chi_phi_usd)}</td></tr>`).join("")
      : '<tr><td colspan="12" class="empty">Không có tin AI nào trong khoảng thời gian này.</td></tr>'}</tbody>`;

  const dsModel = cp.theo_model || [];
  $("#ptAiModel").innerHTML = `<thead><tr><th>Mô hình</th><th>Số tin</th><th>Độ trễ TB</th>
    <th>Token vào / ra</th><th>Chi phí</th></tr></thead><tbody>${dsModel.length
      ? dsModel.map((m) => `<tr>
        <td class="pt-wrap">${esc(m.model)}</td>
        <td>${num(m.so_tin)}</td>
        <td>${m.tre_tb_ms == null ? "—" : (m.tre_tb_ms / 1000).toFixed(1) + "s"}</td>
        <td>${num(m.token_vao)} / ${num(m.token_ra)}</td>
        <td>${usd(m.chi_phi_usd)}</td></tr>`).join("")
      : '<tr><td colspan="5" class="empty">Chưa có dữ liệu mô hình trong kỳ.</td></tr>'}</tbody>`;

  const dsTop = cp.hoi_thoai_chi_phi_cao || [];
  $("#ptAiTop").innerHTML = `<thead><tr><th>Khách hàng</th><th style="text-align:left">Kênh</th>
    <th>Tin AI</th><th>Chi phí trong kỳ</th></tr></thead><tbody>${dsTop.length
      ? dsTop.map((h) => `<tr>
        <td class="pt-wrap">${esc(h.khach_ten)} <span class="hint mono">#${esc(h.id.slice(0, 8))}</span></td>
        <td style="text-align:left" class="pt-wrap">${esc(_ptTenKenh(h.kenh))} · ${esc(h.tai_khoan)}</td>
        <td>${num(h.so_tin_ai)}</td>
        <td>${usd(h.chi_phi_usd)} <span class="hint">(${vnd0(h.chi_phi_vnd)})</span></td></tr>`).join("")
      : '<tr><td colspan="4" class="empty">Chưa có hội thoại phát sinh chi phí AI trong kỳ.</td></tr>'}</tbody>`;
}

/* ---------------- Sự kiện thanh điều hướng, khoảng nhanh & Popover Bộ lọc ---------------- */

function _ptDatKhoang(f, k) {
  const nay = new Date();
  f.den.value = _ngayVN(nay);
  f.tu.value = k === "thang" ? f.den.value.slice(0, 8) + "01"
    : _ngayVN(new Date(nay.getTime() - Number(k) * 86400000));
  $$("[data-pt-khoang]", f).forEach((b) => b.classList.toggle("is-on", b.dataset.ptKhoang === k));
}

$$("[data-pt-tab]").forEach((b) => {
  b.id = `pt-nut-${b.dataset.ptTab}`;
  document.getElementById(`pt-tab-${b.dataset.ptTab}`)?.setAttribute("aria-labelledby", b.id);
});

$("#ptTabbar")?.addEventListener("click", (ev) => {
  const nut = ev.target.closest("[data-pt-tab]");
  if (nut) _ptChonTab(nut.dataset.ptTab);
});

$("#ptForm")?.addEventListener("submit", (ev) => {
  ev.preventDefault();
  _ptDongMoLoc(false);
  loadPhanTich();
});

$("#ptForm")?.addEventListener("click", (ev) => {
  const khoang = ev.target.closest("[data-pt-khoang]");
  if (khoang) {
    _ptDatKhoang($("#ptForm"), khoang.dataset.ptKhoang);
    loadPhanTich();
    return;
  }
  if (ev.target.closest("#ptBtnLoc")) {
    _ptDongMoLoc(!ptState.moLoc);
    return;
  }
  if (ev.target.closest("#ptXoaLoc")) {
    const f = $("#ptForm");
    for (const [k] of PT_LOC_TRUONG) if (f[k]) f[k].value = "";
    _ptDongMoLoc(false);
    loadPhanTich();
  }
});

$("#ptForm")?.addEventListener("change", (ev) => {
  if (ev.target.type === "date") {
    $$("[data-pt-khoang]", $("#ptForm")).forEach((b) => b.classList.remove("is-on"));
  }
});

$("#ptChips")?.addEventListener("click", (ev) => {
  const f = $("#ptForm");
  if (!f) return;
  const bo = ev.target.closest("[data-pt-bo-chip]");
  if (bo) {
    const k = bo.dataset.ptBoChip;
    if (f[k]) f[k].value = "";
    loadPhanTich();
    return;
  }
  if (ev.target.closest("[data-pt-xoa-het]")) {
    for (const [k] of PT_LOC_TRUONG) if (f[k]) f[k].value = "";
    loadPhanTich();
  }
});

$("#ptTrangThai")?.addEventListener("click", (ev) => {
  if (ev.target.closest("[data-pt-thu-lai]")) loadPhanTich();
});

document.addEventListener("click", (ev) => {
  if (ptState.moLoc && !ev.target.closest(".pt-loc-wrap")) _ptDongMoLoc(false);
});

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && ptState.moLoc) _ptDongMoLoc(false);
});

if (!window._slaTipDocBound) {
  window._slaTipDocBound = true;
  const dongHetTip = (tru = null) => {
    $$(".sla-tip-boc.is-open").forEach((b) => {
      if (b !== tru) {
        b.classList.remove("is-open");
        const nut = b.querySelector("[data-sla-tip]");
        nut?.setAttribute("aria-expanded", "false");
        if (document.activeElement === nut) nut.blur();
      }
    });
  };
  document.addEventListener("click", (ev) => {
    const nut = ev.target.closest?.("[data-sla-tip]");
    if (nut) {
      ev.preventDefault();
      const boc = nut.closest(".sla-tip-boc");
      const dangMo = boc.classList.contains("is-open");
      dongHetTip(boc);
      boc.classList.toggle("is-open", !dangMo);
      nut.setAttribute("aria-expanded", dangMo ? "false" : "true");
      if (dangMo) nut.blur();
      return;
    }
    if (!ev.target.closest?.(".sla-tip-boc")) dongHetTip();
  });
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") dongHetTip(); });
}

let _ptXhCho = null;
window.addEventListener("resize", () => {
  clearTimeout(_ptXhCho);
  _ptXhCho = setTimeout(() => {
    if (state.view === "sohieu") _ptVeBieuDoDangMo();
  }, 180);
});

/* ---------------- Đổi ưu tiên hội thoại ---------------- */
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-doi-uu-tien]");
  if (!b) return;
  const cid = b.dataset.doiUuTien;
  const d = await hoiHop({
    tieu_de: "Đổi mức ưu tiên",
    phu: "Nâng ưu tiên rút hạn SLA đang chạy (tính từ bây giờ, không trễ hơn hạn cũ). "
      + "Hạ ưu tiên KHÔNG kéo dài hạn của lượt này — mức mới áp dụng khi hội thoại mở lại.",
    truong: [
      {
        name: "uu_tien", label: "Mức mới", type: "select", value: b.dataset.uuTien,
        options: Object.entries(UU_TIEN_NHAN).map(([value, label]) => ({ value, label }))
      },
      {
        name: "ly_do", label: "Lý do", type: "textarea", required: true, maxlength: 500,
        placeholder: "vd khách khiếu nại, khách sỉ cần gấp…"
      },
    ],
    nut: "Đổi",
  });
  if (!d) return;
  try {
    const r = await api(`/conversations/${cid}/uu-tien`, {
      method: "PUT",
      body: JSON.stringify({
        uu_tien: d.uu_tien, ly_do: d.ly_do,
        version: b.dataset.version ? Number(b.dataset.version) : null
      }),
    });
    const rut = r.han_dau_moi !== r.han_dau_cu || r.han_xong_moi !== r.han_xong_cu;
    toast(`Đã đổi sang mức ${UU_TIEN_NHAN[r.uu_tien]}.${rut ? " Hạn SLA đã được rút ngắn." : " Hạn SLA của lượt này giữ nguyên."}`);
    if (state.openConv === cid) await loadThread(cid);
  } catch (e) { toast(e.message, true); }
});
