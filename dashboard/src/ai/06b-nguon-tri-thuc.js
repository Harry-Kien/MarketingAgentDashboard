/* ---------------- nguồn tri thức Google (BA-AI-01 / BA-AI-02) ----------------
 *
 * Tài liệu GỐC nằm ở Google; kho chỉ giữ bản đã xử lý. Màn này thêm/sửa
 * nguồn, chọn chế độ xuất bản và đối tượng, bấm đồng bộ ngay, và HIỆN lỗi
 * đồng bộ của từng nguồn — lỗi chỉ nằm trong nhật ký là lỗi không ai đọc.
 */

const NGG_LOAI = { google_docs: "Google Docs", google_sheets: "Google Sheets", google_drive: "Thư mục Drive" };
const NGG_TRANG_THAI = {
  chua_dong_bo: ["plain", "Chưa đồng bộ"], dang_dong_bo: ["assist", "Đang đồng bộ"],
  ok: ["auto", "Đồng bộ tốt"], canh_bao: ["assist", "Có cảnh báo"], loi: ["halt", "Lỗi đồng bộ"],
};
const NGUON_TAI_LIEU = {
  nhap_tay: "Nhập tay", goi_ky_nang: "Gói kỹ năng", google_docs: "Google Docs",
  google_sheets: "Google Sheets", google_drive: "Google Drive", erpnext: "ERPNext",
};

/* ISO -> "YYYY-MM-DD" theo giờ Việt Nam, cho ô <input type="date">. */
function ngayVn(iso) {
  if (!iso) return "";
  const t = new Date(new Date(iso).getTime() + 7 * 3600 * 1000);
  return t.toISOString().slice(0, 10);
}

/* Dòng nguồn gốc của một tài liệu: loại nguồn, link tài liệu gốc, phiên bản
 * nguồn, hiệu lực. Link chỉ nhận https — giá trị đến từ Google, không tin. */
function nguonGocTaiLieu(d) {
  const phan = [`Nguồn: ${esc(NGUON_TAI_LIEU[d.source_type] || d.source_type || "?")}`];
  if (d.nguon_ten) phan.push(esc(d.nguon_ten));
  if (d.external_source_uri && /^https:\/\//.test(d.external_source_uri)) {
    phan.push(`<a href="${esc(d.external_source_uri)}" target="_blank" rel="noopener noreferrer">mở tài liệu gốc</a>`);
  }
  if (d.source_version) phan.push(`bản gốc #${esc(d.source_version)}`);
  if (d.effective_from || d.effective_to) {
    phan.push(`hiệu lực ${d.effective_from ? esc(ngayVn(d.effective_from)) : "…"} → ${d.effective_to ? esc(ngayVn(d.effective_to)) : "…"}`);
  }
  if ((d.item_codes || []).length) phan.push(`mã: ${esc(d.item_codes.slice(0, 6).join(", "))}${d.item_codes.length > 6 ? "…" : ""}`);
  if (d.dong_bo_tu_google) phan.push("sửa ở tài liệu gốc");
  return phan.join(" · ");
}

function ketQuaNguon(n) {
  const k = n.ket_qua_cuoi || {};
  if (!n.dong_bo_luc) return "chưa đồng bộ lần nào";
  const so = [];
  if (k.tao_moi) so.push(`${k.tao_moi} mới`);
  if (k.cap_nhat) so.push(`${k.cap_nhat} cập nhật`);
  if (k.khong_doi) so.push(`${k.khong_doi} không đổi`);
  if (k.cho_duyet) so.push(`${k.cho_duyet} chờ duyệt`);
  if ((k.luu_tru || []).length) so.push(`${k.luu_tru.length} đã ngừng dùng`);
  return `lần cuối ${clock(n.dong_bo_luc)}${so.length ? ` · ${so.join(", ")}` : ""}`;
}

async function loadNguonGoogle() {
  const hop = $("#ngg-ds");
  if (!hop || !state.knowledgeAccount) return;
  const d = await api(`/nguon-tri-thuc?account_id=${encodeURIComponent(state.knowledgeAccount)}`);
  const canEdit = coQuyen("cau_hinh.sua");
  const g = d.google || {};
  $("#ngg-trang-thai").textContent = g.san_sang
    ? `· chia sẻ tài liệu (quyền Xem) cho ${g.email}`
    : "· CHƯA CẤU HÌNH — đồng bộ đang tắt";
  $("#ngg-them").hidden = !canEdit;
  state.nguonGoogle = d.nguon;
  hop.innerHTML = (g.san_sang ? "" : `<p class="empty">${esc(g.ly_do || "Chưa cấu hình service account Google.")}</p>`)
    + (d.nguon.length ? d.nguon.map((n) => {
      const [tone, nhan] = NGG_TRANG_THAI[n.trang_thai] || ["plain", n.trang_thai];
      const kd01 = ((n.ket_qua_cuoi || {}).kd01 || []).length;
      return `<div class="row">
      <span class="row__flag row__flag--${tone}"></span>
      <span class="row__body">
        <span class="row__title">${esc(n.ten)}
          <span class="tag tag--${tone}">${esc(nhan)}</span>
          <span class="tag">${esc(NGG_LOAI[n.loai] || n.loai)}</span>
          <span class="tag tag--${n.che_do_xuat_ban === "tu_dong" ? "auto" : "assist"}">${n.che_do_xuat_ban === "tu_dong" ? "Tự xuất bản" : "Cần duyệt"}</span>
          ${n.audience_scope === "internal_only" ? '<span class="tag tag--halt">Chỉ nội bộ</span>' : ""}
          ${n.bat ? "" : '<span class="tag">Đã tắt</span>'}
        </span>
        <span class="row__sub">${n.so_tai_lieu} tài liệu · mỗi ${n.chu_ky_phut} phút · ${esc(ketQuaNguon(n))}
          ${n.url_goc && /^https:\/\//.test(n.url_goc) ? ` · <a href="${esc(n.url_goc)}" target="_blank" rel="noopener noreferrer">mở trên Google</a>` : ""}</span>
        ${n.loi_cuoi ? `<span class="row__sub">${n.trang_thai === "loi" ? "Lỗi" : "Lưu ý"}: ${esc(n.loi_cuoi)}</span>` : ""}
        ${kd01 ? `<span class="row__sub">KD-01: đã bỏ giá/tồn/khuyến mãi khỏi ${kd01} tài liệu — nên gỡ chúng khỏi tài liệu gốc.</span>` : ""}
      </span>
      <span class="row__side"><span class="row__nut">
        ${canEdit ? `<button type="button" class="btn btn--sm btn--go" data-ngg-dong-bo="${esc(n.id)}"${g.san_sang ? "" : " disabled"}>Đồng bộ ngay</button>
        <button type="button" class="btn btn--sm" data-ngg-sua="${esc(n.id)}">Sửa</button>
        <button type="button" class="btn btn--sm btn--halt" data-ngg-xoa="${esc(n.id)}">Gỡ</button>` : ""}
      </span></span>
    </div>`;
    }).join("") : '<p class="empty">Chưa có nguồn Google nào.</p>');
}

function truongNguon(n = {}) {
  return [
    { name: "ten", label: "Tên nguồn", required: true, maxlength: 200, value: n.ten || "", placeholder: "Sổ tay tư vấn sản phẩm" },
    { name: "lien_ket", label: "Liên kết Google Docs / Sheets / thư mục Drive", required: true, maxlength: 500,
      value: n.url_goc || n.ma_ngoai || "", placeholder: "https://docs.google.com/document/d/…/edit" },
    { name: "loai", label: "Loại (bỏ trống = nhận từ liên kết)", type: "select", value: n.loai || "",
      options: [{ value: "", label: "Tự nhận từ liên kết" }, ...Object.entries(NGG_LOAI).map(([value, label]) => ({ value, label }))] },
    { name: "che_do_xuat_ban", label: "Khi tài liệu gốc thay đổi", type: "select", value: n.che_do_xuat_ban || "can_duyet",
      options: [{ value: "can_duyet", label: "Tạo Draft, chờ người duyệt" }, { value: "tu_dong", label: "Tự xuất bản ngay (dữ liệu đổi thường xuyên)" }] },
    { name: "audience_scope", label: "Ai được dùng", type: "select", value: n.audience_scope || "customer_public",
      options: [{ value: "customer_public", label: "Trả lời khách" }, { value: "internal_only", label: "Chỉ nội bộ" }] },
    { name: "chu_ky_phut", label: "Đồng bộ mỗi (phút)", type: "number", min: 5, max: 10080, value: n.chu_ky_phut || 60, required: true },
    { name: "pham_vi_sheet", label: "Vùng ô (chỉ Sheets, trống = mọi trang tính)", maxlength: 200, value: n.pham_vi_sheet || "", placeholder: "Tư vấn!A1:H500" },
    { name: "item_codes", label: "Mã sản phẩm liên quan (cách nhau dấu phẩy)", maxlength: 2000, value: (n.item_codes || []).join(", ") },
    { name: "effective_from", label: "Hiệu lực từ ngày", type: "date", value: ngayVn(n.effective_from) },
    { name: "effective_to", label: "Hết hiệu lực từ ngày", type: "date", value: ngayVn(n.effective_to) },
    { name: "bat", label: "Trạng thái", type: "select", value: n.bat === false ? "0" : "1",
      options: [{ value: "1", label: "Bật đồng bộ" }, { value: "0", label: "Tắt đồng bộ" }] },
  ];
}

function thanNguon(v) {
  return JSON.stringify({
    account_id: state.knowledgeAccount, ten: v.ten, lien_ket: v.lien_ket, loai: v.loai || null,
    che_do_xuat_ban: v.che_do_xuat_ban, audience_scope: v.audience_scope,
    chu_ky_phut: Number(v.chu_ky_phut || 60), pham_vi_sheet: v.pham_vi_sheet || null,
    item_codes: String(v.item_codes || "").split(",").map((x) => x.trim()).filter(Boolean),
    effective_from: v.effective_from ? `${v.effective_from}T00:00:00` : null,
    effective_to: v.effective_to ? `${v.effective_to}T00:00:00` : null,
    bat: v.bat !== "0",
  });
}

$("#ngg-them")?.addEventListener("click", async () => {
  const v = await hoiHop({
    tieu_de: "Thêm nguồn Google",
    phu: "Chia sẻ tài liệu hoặc thư mục (quyền Xem) cho email service account trước, rồi dán liên kết.",
    truong: truongNguon(), nut: "Thêm nguồn",
  });
  if (!v) return;
  try {
    await api("/nguon-tri-thuc", { method: "POST", body: thanNguon(v) });
    toast("Đã thêm nguồn. Bấm Đồng bộ ngay, hoặc đợi vòng đồng bộ (≤ 1 phút).");
    await loadNguonGoogle();
  } catch (e) { toast(e.message, true); }
});

document.addEventListener("click", async (e) => {
  const nutDb = e.target.closest("[data-ngg-dong-bo]");
  const nutSua = e.target.closest("[data-ngg-sua]");
  const nutXoa = e.target.closest("[data-ngg-xoa]");
  if (!nutDb && !nutSua && !nutXoa) return;
  if (nutDb) {
    nutDb.disabled = true;
    toast("Đang đồng bộ từ Google…");
    try {
      const r = await api(`/nguon-tri-thuc/${nutDb.dataset.nggDongBo}/dong-bo`, {
        method: "POST", body: JSON.stringify({ account_id: state.knowledgeAccount }),
      });
      toast(r.trang_thai === "loi" ? `Đồng bộ lỗi: ${r.loi_cuoi}` : `Đồng bộ xong: ${r.tao_moi} mới, ${r.cap_nhat} cập nhật, ${r.khong_doi} không đổi.`, r.trang_thai === "loi");
      await loadNguonGoogle(); await loadDocs();
    } catch (err) { toast(err.message, true); }
    finally { nutDb.disabled = false; }
    return;
  }
  const id = (nutSua || nutXoa).dataset.nggSua || (nutSua || nutXoa).dataset.nggXoa;
  const n = (state.nguonGoogle || []).find((x) => x.id === id);
  if (!n) return;
  if (nutSua) {
    const v = await hoiHop({ tieu_de: `Sửa nguồn: ${n.ten}`, truong: truongNguon(n), nut: "Lưu" });
    if (!v) return;
    try {
      await api(`/nguon-tri-thuc/${id}`, { method: "PUT", body: thanNguon(v) });
      toast("Đã lưu. Đối tượng và hiệu lực áp ngay cho tài liệu của nguồn.");
      await loadNguonGoogle(); await loadDocs();
    } catch (err) { toast(err.message, true); }
    return;
  }
  const ok = await hoiHop({
    tieu_de: `Gỡ nguồn "${n.ten}"?`, nut: "Gỡ nguồn", nguy_hiem: true,
    anh_huong: [`${n.so_tai_lieu} tài liệu của nguồn này thôi làm căn cứ trả lời ngay`,
      "Lịch sử phiên bản vẫn được giữ", "Tài liệu gốc trên Google không bị đụng tới"],
  });
  if (!ok) return;
  try {
    await api(`/nguon-tri-thuc/${id}?account_id=${encodeURIComponent(state.knowledgeAccount)}`, { method: "DELETE" });
    toast("Đã gỡ nguồn.");
    await loadNguonGoogle(); await loadDocs();
  } catch (err) { toast(err.message, true); }
});
