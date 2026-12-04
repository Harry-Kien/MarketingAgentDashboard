/* ---------------- Cấu hình AI cơ bản: nhà cung cấp, khoá, model, thông báo AI ----------------
 *
 * Gắn qua `GAN_TAB['ai-co-ban-nha-cung-cap']`. Dùng chung bộ Lưu / Kiểm tra
 * / Bỏ-về-.env của 22-ket-noi-tich-hop.js (`knttGanSuKien`): thẻ AI chỉ là
 * một dịch vụ nữa (`ai`) với cách vẽ ô riêng.
 *
 * Công tắc bật/tắt AI và chế độ Gợi ý/Tự động KHÔNG ở đây — chúng thuộc
 * khung "Cấu hình cơ bản" của màn AI Agent.
 */

const AI_NHAN_TRUONG = {
  LLM_PROVIDER: "Nhà cung cấp AI",
  MODEL_CHAT: "Model AI Agent",
  MODEL_CHEAP: "Model kiểm tra sức khỏe",
  OPENAI_BASE_URL: "Base URL",
};

function aiTruong(d, khoa) {
  return d.the.truong.find((m) => m.khoa === khoa) || { khoa, nhan: khoa, hien: "", nguon: "trong" };
}

function aiNhanTruong(id, nhan, tipHtml) {
  const tieu = id ? `<label for="${esc(id)}">${esc(nhan)}</label>` : `<span>${esc(nhan)}</span>`;
  return `<div class="kntt-o__nhan">${tieu}${knttTip(`Giải thích ${nhan}`, tipHtml)}</div>`;
}

function aiChonModel(d, m, lop = "") {
  const id = `ai-truong-${m.khoa}`;
  const nhan = AI_NHAN_TRUONG[m.khoa] || m.nhan;
  const co = Object.values(d.model_theo_ho).some((ds) => ds.includes(m.hien));
  const nhom = Object.entries(d.model_theo_ho).map(([ho, ds]) =>
    `<optgroup label="${esc({ gemini: "Gemini", claude: "Claude", gpt: "OpenAI GPT" }[ho] || ho)}">${
      ds.map((x) => `<option value="${esc(x)}"${x === m.hien ? " selected" : ""}>${esc(x)}</option>`).join("")}</optgroup>`).join("");
  const moTa = d.model_dung_cho[m.khoa] || "";
  const tip = (moTa ? `<span class="sla-tip__y">${esc(moTa)}</span>` : "") + knttTipSua(m);
  return `<div class="field kntt-o${lop ? ` ${lop}` : ""}">
    ${aiNhanTruong(id, nhan, tip)}
    <select id="${esc(id)}" data-kntt-khoa="${esc(m.khoa)}">${co ? "" : `<option value="${esc(m.hien)}" selected>${esc(m.hien || "—")}</option>`}${nhom}</select>
    <div class="kntt-nguon">${knttDongNguon(m, d.vault_san_sang)}</div>
  </div>`;
}

function aiOBiMat(d, m) {
  const id = `ai-truong-${m.khoa}`;
  const tipParts = [];
  if (m.y_nghia) tipParts.push(`<span class="sla-tip__y">${esc(m.y_nghia)}</span>`);
  if (m.loi_csdl) tipParts.push(`<span class="sla-tip__y">${esc(m.loi_csdl)}</span>`);
  tipParts.push(`<span class="sla-tip__y">${d.vault_san_sang
    ? "Khóa được mã hóa trong CSDL và không hiển thị lại đầy đủ sau khi lưu."
    : "Vault chưa cấu hình — chỉ xem được trạng thái khóa hiện có."}</span>`);
  const sua = knttTipSua(m);
  if (sua) tipParts.push(sua);
  const tagBiMat = m.nguon === "csdl"
    ? '<span class="tag tag--auto">Đã lưu cấu hình</span>'
    : '<span class="tag tag--plain">Cấu hình dự phòng</span>';
  return `<div class="field kntt-o field--wide" data-ai-khoa-cua="${esc(m.khoa)}">
    ${aiNhanTruong(m.da_dat ? "" : id, m.nhan, tipParts.join(""))}
    <span class="kntt-bimat" data-kntt-bi-mat>
      ${m.da_dat ? `<span class="kntt-bimat-luu" data-kntt-da-luu><span aria-hidden="true">••••••••</span>
        ${tagBiMat}
        <button type="button" class="btn btn--sm btn--ghost" data-kntt-sua-bi-mat
          aria-label="Chỉnh sửa ${esc(m.nhan)}">Chỉnh sửa</button></span>` : ""}
      <span class="kntt-bimat-nhap" data-kntt-nhap-bi-mat${m.da_dat ? " hidden" : ""}>
        <input id="${esc(id)}" type="password" autocomplete="off" data-kntt-khoa="${esc(m.khoa)}"
          aria-label="${esc(m.nhan)} mới"${m.da_dat ? " disabled" : ""}
          placeholder="${m.da_dat ? "Nhập giá trị mới; để trống để giữ nguyên" : "Chưa cấu hình — nhập giá trị"}">
        ${m.da_dat ? '<button type="button" class="btn btn--sm btn--ghost" data-kntt-huy-bi-mat>Hủy chỉnh sửa</button>' : ""}
      </span>
    </span>
    <div class="kntt-nguon">${knttDongNguon(m, d.vault_san_sang)}</div>
  </div>`;
}

function aiOXacThucGcloud(d) {
  return `<div class="field kntt-o field--wide" data-ai-xac-thuc-gcloud hidden>
    ${aiNhanTruong("", "Xác thực máy chủ (gcloud)", '<span class="sla-tip__y" data-ai-gcloud-tip></span>')}
    <div class="ai-ncc__gcloud">
      <span>Dùng <code>gcloud</code> trên máy chủ và biến môi trường <code>.env</code> — không nhập API Key tại đây.</span>
      <span class="tag ${d.gcp_san_sang ? "tag--auto" : "tag--halt"}">${d.gcp_san_sang ? "Đã cấu hình GCP" : "Chưa cấu hình GCP_PROJECT_ID"}</span>
    </div>
  </div>`;
}

function aiOBaseUrl(m, vaultSanSang = true) {
  const id = "ai-truong-OPENAI_BASE_URL";
  const tip = `<span class="sla-tip__y">${esc(m.y_nghia || "Mặc định https://api.openai.com/v1.")} Dùng khi kết nối proxy hoặc dịch vụ tương thích OpenAI (chỉ chấp nhận HTTPS công khai).</span>${knttTipSua(m)}`;
  return `<div class="field kntt-o ai-ncc__o--phai" data-ai-khoa-cua="OPENAI_BASE_URL">
    ${aiNhanTruong(id, AI_NHAN_TRUONG.OPENAI_BASE_URL, tip)}
    <input id="${id}" type="text" autocomplete="off" data-kntt-khoa="OPENAI_BASE_URL"
      value="${esc(m.hien || "")}" placeholder="https://api.openai.com/v1">
    <div class="kntt-nguon">${knttDongNguon(m, vaultSanSang)}</div>
  </div>`;
}

/* Chỉ hiện ô khoá/endpoint của nhà cung cấp ĐANG CHỌN. Hiện cả ba là mời
 * người ta dán khoá Anthropic khi đang chạy Gemini: lưu đúng, kiểm đúng,
 * agent vẫn im — không có gì nổ để mà biết nhìn đâu. Ô bị ẩn được xoá chữ
 * để khoá cũ không lén đi theo lần Lưu sau. */
function aiHienTheoNhaCungCap(the, d) {
  const sel = the.querySelector('[data-kntt-khoa="LLM_PROVIDER"]');
  if (!sel) return;
  const ncc = d.nha_cung_cap.find((n) => n.ma === sel.value) || {};
  $$("[data-ai-khoa-cua]", the).forEach((dong) => {
    const an = dong.dataset.aiKhoaCua !== ncc.khoa && !(dong.dataset.aiKhoaCua === "OPENAI_BASE_URL" && ncc.endpoint);
    dong.hidden = an;
    if (an) $$("input[type=password]", dong).forEach((o) => { o.value = ""; });
  });
  const gcloud = the.querySelector("[data-ai-xac-thuc-gcloud]");
  if (gcloud) gcloud.hidden = Boolean(ncc.khoa);
  const note = the.querySelector("[data-ai-ghichu]");
  if (note) {
    note.textContent = ncc.ghi_chu || "";
    note.hidden = !ncc.ghi_chu;
  }
  const gtip = the.querySelector("[data-ai-gcloud-tip]");
  if (gtip) gtip.textContent = ncc.ghi_chu || "Xác thực bằng gcloud trên máy chủ và GCP_PROJECT_ID trong .env.";
}

function aiTheNhaCungCap(d, nangCaoMo = false) {
  const p = aiTruong(d, "LLM_PROVIDER");
  const the = d.the;
  const chon = `<div class="field kntt-o">
    ${aiNhanTruong(
      "ai-truong-LLM_PROVIDER",
      AI_NHAN_TRUONG.LLM_PROVIDER,
      `<span class="sla-tip__y">Hãng AI xử lý hội thoại. Đổi nhà cung cấp, khóa API hay model tự đồng bộ và áp dụng từ lượt xử lý tiếp theo, không cần khởi động lại.</span>
       <span class="sla-tip__y" data-ai-ghichu></span>${knttTipSua(p)}`,
    )}
    <select id="ai-truong-LLM_PROVIDER" data-kntt-khoa="LLM_PROVIDER">${
      d.nha_cung_cap.map((n) => `<option value="${esc(n.ma)}"${n.ma === p.hien ? " selected" : ""}${
        n.ho_tro ? "" : " disabled"}>${esc(n.ten)}${n.ho_tro ? "" : " (chưa hỗ trợ)"}</option>`).join("")}</select>
    <div class="kntt-nguon">${knttDongNguon(p, d.vault_san_sang)}</div>
  </div>`;
  const xacThuc = ["GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"]
    .map((k) => aiOBiMat(d, aiTruong(d, k))).join("") + aiOXacThucGcloud(d);
  const knAi = the.ket_noi || { ma: the.trang_thai, nhan: the.nhan_trang_thai };
  const canh = d.canh_bao.length
    ? `<div class="kntt-canhbao">${d.canh_bao.map((c) => `<p class="row__sub"><b>⚠ ${esc(c)}</b></p>`).join("")}</div>` : "";
  /* MODEL_HARD hiện chưa có tác vụ nghiệp vụ nào gọi nên bỏ khỏi giao diện;
   * không render ô đó giúp knttGom() không bao giờ gửi hay ghi đè MODEL_HARD. */
  return `<section class="kntt-the" data-kntt-dv="ai">
    <h3 class="kntt-the__dau">${knttCham(knAi.ma, knAi.nhan)} <b>Nhà cung cấp AI</b>
      <span class="tag tag--${{ thanh_cong: "auto", loi: "halt", chua_kiem_tra: "assist", can_kiem_tra_lai: "assist" }[knAi.ma] || "plain"}">${
        esc(knAi.nhan)}</span></h3>
    ${knttKetQuaKiemKhoi(the.kiem)}
    ${the.thieu.length ? `<div class="kntt-canhbao"><p class="row__sub"><b>Còn thiếu:</b> ${the.thieu.map(esc).join(", ")}</p></div>` : ""}
    ${canh}
    <div class="kntt-truong kntt-truong--luoi">${chon}${aiChonModel(d, aiTruong(d, "MODEL_CHAT"), "ai-ncc__o--phai")}${xacThuc}</div>
    <details class="knh-nangcao ai-ncc__nangcao" data-ai-nang-cao${nangCaoMo ? " open" : ""}>
      <summary>Cấu hình nâng cao</summary>
      <div class="kntt-truong kntt-truong--luoi ai-ncc__nangcao-than">
        ${aiChonModel(d, aiTruong(d, "MODEL_CHEAP"))}
        ${aiOBaseUrl(aiTruong(d, "OPENAI_BASE_URL"), d.vault_san_sang)}
      </div>
    </details>
    <div class="kntt-cuoi">
      <div class="rowbtns">
        <button type="button" class="btn btn--sm" data-kntt-kiem="ai">Kiểm tra kết nối</button>
        <button type="button" class="btn btn--sm btn--go" data-kntt-luu="ai">Lưu thay đổi</button>
      </div>
      <span class="row__sub kntt-kq" data-kntt-kq="ai" aria-live="polite"></span>
    </div>
  </section>`;
}

function aiTheThongBao(d) {
  const tb = d.thong_bao_ai;
  const bat = tb.the.truong.find((m) => m.khoa === "THONG_BAO_AI") || { hien: "bat" };
  const nd = tb.the.truong.find((m) => m.khoa === "TIN_THONG_BAO_AI") || { hien: tb.mac_dinh, nguon: "env" };
  const dangTat = bat.hien === "tat";
  return `<section class="kntt-the" data-kntt-dv="thong_bao_ai">
    <h3 class="kntt-the__dau"><b>Thông báo minh bạch AI</b>
      ${knttTip("Giải thích Thông báo minh bạch AI",
        `<span class="sla-tip__y">Báo khách đang nói với trợ lý AI và cách gặp nhân viên theo Nghị định 356/2025.</span>`
        + (tb.chong_lap ? `<span class="sla-tip__y">${esc(tb.chong_lap)}</span>` : ""))}
      <span class="tag ${dangTat ? "tag--halt" : "tag--auto"}">${dangTat ? "Đang tắt" : "Đang bật"}</span></h3>
    ${dangTat ? '<div class="kntt-canhbao"><p class="row__sub"><b>⚠ Đang tắt thông báo minh bạch AI — bảng kiểm sẵn sàng sẽ cảnh báo (NĐ 356/2025).</b></p></div>' : ""}
    <div class="kntt-truong">
      <div class="field kntt-o">
        ${aiNhanTruong("ai-truong-THONG_BAO_AI", "Gửi thông báo",
          `<span class="sla-tip__y">Bật để gửi câu thông báo minh bạch AI ở tin đầu mỗi hội thoại.</span>${knttTipSua(bat)}`)}
        <select id="ai-truong-THONG_BAO_AI" data-kntt-khoa="THONG_BAO_AI">
          <option value="bat"${!dangTat ? " selected" : ""}>Bật</option>
          <option value="tat"${dangTat ? " selected" : ""}>Tắt (bảng kiểm sẵn sàng sẽ cảnh báo)</option></select>
      </div>
      <div class="field kntt-o">
        ${aiNhanTruong("ai-truong-TIN_THONG_BAO_AI", "Nội dung",
          `<span class="sla-tip__y"><code>{ten}</code> tự thay bằng tên thương hiệu. Phải có chữ "AI", một cụm gọi người trong ngoặc kép mà hệ thống nhận ra (vd "gặp nhân viên"), và nhắc dữ liệu da là nhạy cảm.</span>${knttTipSua(nd)}`)}
        <textarea id="ai-truong-TIN_THONG_BAO_AI" rows="4" maxlength="600" data-kntt-khoa="TIN_THONG_BAO_AI">${esc(nd.hien)}</textarea>
      </div>
    </div>
    <p class="row__sub kntt-xemtruoc"><b>Khách sẽ đọc:</b> “${esc(tb.xem_truoc)}”</p>
    <div class="kntt-cuoi">
      <div class="rowbtns">
        <button type="button" class="btn btn--sm btn--go" data-kntt-luu="thong_bao_ai">Lưu thay đổi</button>
        ${nd.nguon === "csdl" ? '<button type="button" class="btn btn--sm btn--ghost" data-kntt-xoa="TIN_THONG_BAO_AI">Về câu mặc định</button>' : ""}
      </div>
      <span class="row__sub kntt-kq" data-kntt-kq="thong_bao_ai" aria-live="polite"></span>
    </div>
  </section>`;
}

async function ganAiCoBan(goc) {
  if (!goc) return;
  let duLieu = null;
  const napLai = async () => {
    const nangCaoMo = Boolean(goc.querySelector("[data-ai-nang-cao]")?.open);
    try {
      duLieu = await api("/ket-noi/ai");
    } catch (e) {
      goc.innerHTML = `<p class="empty">Không tải được cấu hình AI: ${esc(e.message)}</p>`;
      return;
    }
    /* Bọc trong `.panel` như mọi khối khác của màn (UX-17-04): trước đây
       tiêu đề và hai thẻ nằm trơ trên nền trang, trông như một màn khác. */
    goc.innerHTML = `<section class="panel ai-ncc">
      <h2 class="panel__head kntt-dau-panel"><span class="kntt-dau-panel__trai">Nhà cung cấp và model
        ${knttTip("Giải thích Nhà cung cấp và model",
          '<span class="sla-tip__y">Khóa API được mã hóa trong CSDL và không hiển thị lại đầy đủ sau khi lưu. Đổi cấu hình tự đồng bộ và áp dụng từ lượt xử lý tiếp theo.</span>')}
        ${duLieu.vault_san_sang ? "" : '<span class="tag tag--halt">Vault chưa cấu hình — chỉ xem được</span>'}</span></h2>
      ${aiTheNhaCungCap(duLieu, nangCaoMo)}
      ${aiTheThongBao(duLieu)}
    </section>`;
    aiHienTheoNhaCungCap(goc.querySelector('[data-kntt-dv="ai"]'), duLieu);
  };
  knttGanSuKien(goc, napLai);
  goc.addEventListener("change", (e) => {
    if (e.target.closest('[data-kntt-khoa="LLM_PROVIDER"]') && duLieu) {
      aiHienTheoNhaCungCap(goc.querySelector('[data-kntt-dv="ai"]'), duLieu);
    }
  });
  await napLai();
}

window.GAN_TAB["ai-co-ban-nha-cung-cap"] = (el) => ganAiCoBan(el);
