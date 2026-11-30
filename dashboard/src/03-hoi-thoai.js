/* ---------------- hội thoại ---------------- */

/* Nút "Duyệt và gửi" chỉ hiện cho người có `ai.duyet` (tách khỏi
   `hoi_thoai.tra_loi` từ 0058). Máy chủ vẫn chặn — đây là để màn hình không
   mời một 403 mỗi lần bấm. */
function nutDuyetDuoc() {
  return !!(state.toiQuyen && state.toiQuyen.has("ai.duyet"));
}

const CHANNEL_LABEL = {
  zalo_personal: "Zalo cá nhân", zalo_oa: "Zalo OA",
  facebook: "Facebook", messenger: "Facebook", instagram: "Instagram",
  whatsapp: "WhatsApp", webchat: "Web chat", web: "Web chat",
};

/* Một connector tương thích có thể là HỘP THƯ GỘP: Facebook Messenger, Instagram DM, WhatsApp,
   chat website, email, Telegram đều đổ về cùng một kênh. Hiện huy hiệu
   tên connector là mất đúng thông tin người trực cần — khách này đến từ đâu.
   Tên lớp connector có dạng "Channel::FacebookPage"; bộ đọc đã cắt phần
   "Channel::" nên ở đây chỉ còn phần đuôi. */
const NEN_TANG_LABEL = {
  facebookpage: "Facebook", facebook: "Facebook", facebook_comment: "Bình luận FB",
  instagram: "Instagram", whatsapp: "WhatsApp",
  webwidget: "Web chat", email: "Email", telegram: "Telegram",
  twiliosms: "SMS", line: "LINE", api: "API",
};

/* Nền tảng nào chưa có màu riêng thì dùng màu connector tương thích. */
const NEN_TANG_MAU = {
  facebook: "facebook", "bình luận fb": "facebook", instagram: "instagram", whatsapp: "whatsapp",
  "web chat": "web", email: "chatwoot", telegram: "chatwoot",
  sms: "chatwoot", line: "chatwoot", api: "chatwoot",
};

function srcBadge(ch, nenTang) {
  const goc = String(nenTang || "").toLowerCase();
  const ten = NEN_TANG_LABEL[goc];
  if (ten) {
    const mau = NEN_TANG_MAU[ten.toLowerCase()] || "chatwoot";
    // Ghi rõ đường đi khi rê chuột: người trực biết trả lời qua đâu.
    const qua = CHANNEL_LABEL[ch] || ch;
    return `<span class="src src--${esc(mau)}" title="${esc(ten)} qua ${esc(qua)}">${esc(ten)}</span>`;
  }
  const key = ch || "web";
  return `<span class="src src--${esc(key)}">${esc(CHANNEL_LABEL[key] || key)}</span>`;
}

/* Ngưỡng để một ô chờ chuyển sang màu cảnh báo. Khớp với
   `cho_nguoi_toi_da_phut` trong config — cùng một con số thì thứ người
   trực nhìn thấy trên màn hình và thứ canh gác nhắn cho họ là một. */
const CHO_LAU_PHUT = 30;

function choBadge(phut) {
  if (phut === undefined || phut === null) return "";
  const nhan = phut < 60 ? `chờ ${phut}p`
             : `chờ ${Math.floor(phut / 60)}h${String(phut % 60).padStart(2, "0")}`;
  const lop = phut >= CHO_LAU_PHUT ? " row__wait--lau" : "";
  return `<span class="row__wait${lop}">${nhan}</span>`;
}

function slaBadge(c) {
  if (c.sla_breached) {
    return `<span class="tag tag--halt" title="Đã quá hạn SLA phản hồi đầu tiên">Quá hạn SLA</span>`;
  }
  if (c.sla_warning) {
    const luc = c.first_response_warning_at ? ` (${clock(c.first_response_warning_at)})` : "";
    return `<span class="tag tag--assist" title="Đã tiêu thụ 50% thời hạn SLA phản hồi đầu tiên${esc(luc)}">Sắp hết SLA</span>`;
  }
  return "";
}

/* Hội thoại NHÓM Zalo (thread_type 1). Người trực phải thấy ngay từ danh
 * sách: gõ vào đây là gửi cho CẢ NHÓM, và AI không bao giờ trả lời ở đây —
 * hội thoại nằm trong hàng chờ người là vì vậy, không phải vì AI hỏng. */
function laNhom(c) {
  return Number(c && c.thread_type) === 1;
}

/* Dấu NHÓM hiện MỘT chỗ mỗi ngữ cảnh (UX-09-01): ở DANH SÁCH, nơi người
 * trực quét mắt chọn hội thoại. Đầu khung chi tiết không lặp lại — trên máy
 * tính danh sách nằm ngay bên trái, trên điện thoại người trực vừa bấm vào
 * từ chính dòng có dấu ấy. Điều duy nhất phải nói ĐÚNG lúc trong khung chi
 * tiết là "gõ vào đây là gửi cho cả nhóm" — nên nó nằm ở ô soạn tin (xem
 * placeholder trong `loadThread`), chỗ rủi ro thật sự xảy ra, cùng tên người
 * gửi trên từng tin. */
function nhomBadge(c) {
  return laNhom(c)
    ? `<span class="tag tag--plain tag--nhom" title="Nhóm Zalo — chỉ nhân viên trả lời, AI không nói trong nhóm"><svg
        width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
        stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9" cy="8" r="3.5"/><path
        d="M2.5 20a6.5 6.5 0 0 1 13 0"/><circle cx="17" cy="9" r="2.5"/><path d="M16 14.6a5 5 0 0 1 5.5 5.4"/></svg>Nhóm</span>`
    : "";
}

/* Ai nói câu cuối trong NHÓM (mục 9.5). "còn size M không" mà không kèm
 * tên thì người trực không biết thành viên nào đang chờ — trong khi tên
 * nhóm ở dòng trên là tên CẢ NHÓM. Tin riêng thì không cần: chỉ có khách. */
function nguoiTinCuoi(c) {
  if (!laNhom(c) || !c.last_role) return "";
  if (c.last_role === "customer") return c.last_sender_name || "Thành viên nhóm";
  return { staff: "Nhân viên", agent: "AI", system: "Hệ thống" }[c.last_role] || "";
}

function convRow(c, hangDoi) {
  const sig = SIGNAL[c.status] || "plain";
  const ai = nguoiTinCuoi(c);
  const sub = c.typing
    ? `<span class="row__typing"><i></i><i></i><i></i> đang soạn tin…</span>`
    : `<span class="row__sub">${ai ? `<b class="row__ai">${esc(ai)}:</b> ` : ""}${esc(c.last_message || "—")}</span>`;
  const customer = c.customer_name || c.customer || "Khách";
  const unread = Number(c.unread_count || 0);
  /* Hạn SLA KHÔNG hiện thường trực trên dòng (mục 15.7): giờ hạn trên mọi
   * dòng là con số người ta thôi nhìn sau ngày đầu. Chỉ còn huy hiệu khi
   * SẮP hoặc ĐÃ quá hạn (`slaBadge`), và chuông báo người trực. */
  return `<button type="button" class="row ${state.openConv === c.id ? "is-on" : ""}" data-conv="${c.id}">
    <span class="row__flag row__flag--${sig}"></span>
    <span class="row__body">
      <span class="row__title">${esc(customer)} ${nhomBadge(c)}${srcBadge(c.channel || c.account_channel, c.nen_tang)}</span>
      <span class="row__sub">${esc(c.account_name || "")}</span>
      ${sub}
      ${chipNhanDong(c)}
    </span>
    <span class="row__side">
      ${slaBadge(c)}
      ${hangDoi ? choBadge(c.cho_bao_lau_phut) : unread ? `<span class="unread">${unread}</span>` : ""}
      <span class="row__time">${clock(c.updated_at)}</span>
    </span>
  </button>`;
}

function wireConvRows(scope) {
  $$(`${scope} [data-conv]`).forEach((el) =>
    el.addEventListener("click", () => {
      state.openConv = el.dataset.conv;
      state.mobileViewingChat = true;
      $(".convo")?.classList.add("is-chat-active");
      // Đánh dấu do NGƯỜI bấm, không phải do vòng làm mới vẽ lại: chỉ cú
      // bấm mới được kéo màn hình xuống khung chi tiết (xem loadThread).
      state.cuonToiChiTiet = true;
      doiMan("hoithoai");
    })
  );
}

/* Khổ ≤1180px (`app.css`: `.split, .convo` thành MỘT cột) khung chi tiết
 * nằm DƯỚI cả danh sách hội thoại. Bấm một dòng thì nội dung thay đổi ở
 * tận cuối trang, ngoài tầm nhìn — người trực thấy "bấm mà không có gì" và
 * tưởng nút hỏng. Chỉ cuộn khi bố cục đúng là một cột: ở khổ rộng hai khung
 * nằm cạnh nhau, cuộn là giật màn hình vô cớ. */
const KHO_HEP_HOI_THOAI = "(max-width: 1180px)";

function cuonToiChiTietNeuHep() {
  if (!state.cuonToiChiTiet) return;
  state.cuonToiChiTiet = false;
  if (!window.matchMedia || !window.matchMedia(KHO_HEP_HOI_THOAI).matches) return;
  $("#convdetail")?.scrollIntoView({ behavior: "smooth", block: "start" });
}

/* Báo máy chủ "người này đã đọc tới đây".
 *
 * Số "chưa đọc" trên mỗi dòng tính từ `conversation_reads`, và bảng ấy chỉ
 * được ghi qua `POST /inbox/conversations/{id}/read`. Trước đây dashboard
 * KHÔNG gọi route này ở đâu cả: con số chỉ tăng, không bao giờ giảm, và một
 * huy hiệu luôn đỏ là huy hiệu người ta thôi nhìn — đúng lúc nó có ý nghĩa.
 *
 * Gọi lại khi tin KHÁCH mới nhất đổi (khách nhắn thêm trong hội thoại đang
 * mở), không gọi mỗi 6 giây. Chỉ gọi khi tab đang hiện: tab nằm nền thì
 * người trực chưa đọc gì cả, đánh dấu "đã đọc" lúc ấy là nói dối. Hỏng thì
 * KHÔNG toast (vòng 6 giây sẽ bắn toast mãi) nhưng ghi console và không nhớ
 * mốc, để lần vẽ sau thử lại. */
function danhDauDaDoc(id, messages) {
  const tinKhach = (messages || []).filter((m) => m.role === "customer");
  if (!tinKhach.length) return;
  const moc = String(tinKhach[tinKhach.length - 1].id);
  state.docDenTin = state.docDenTin || {};
  if (state.docDenTin[id] === moc) return;
  if (document.visibilityState && document.visibilityState !== "visible") return;
  state.docDenTin[id] = moc;
  api(`/inbox/conversations/${id}/read`, { method: "POST" })
    .then(() => {
      $(`#convlist [data-conv="${id}"] .unread`)?.remove();
      if (state.view === "hoithoai" && state.convLoc && state.convLoc.doc) {
        loadConversations();
      }
    })
    .catch((e) => {
      delete state.docDenTin[id];
      console.warn("Không đánh dấu đã đọc được hội thoại", id, e);
    });
}

$$("#convfilter .chip").forEach((chip) =>
  chip.addEventListener("click", () => {
    state.convFilter = chip.dataset.status;
    $$("#convfilter .chip").forEach((c) => c.classList.toggle("is-on", c === chip));
    loadConversations();
  })
);

function _veDanhSachHoiThoai(list, nextCursor) {
  const nutThem = nextCursor
    ? `<div class="convo__them"><button type="button" class="btn btn--sm btn--ghost" data-conv-them="1">Tải thêm hội thoại</button></div>`
    : "";
  $("#convlist").innerHTML = list.length
    ? list.map(convRow).join("") + nutThem
    : `<p class="empty">${state.convTim || state.convNhan || dangLocHopThu()
        ? "Không có hội thoại nào khớp." : "Chưa có hội thoại nào."}</p>`;
  wireConvRows("#convlist");
}

async function loadConversations(tuyChon = {}) {
  const taiThem = !!(tuyChon && tuyChon.taiThem);
  if (taiThem && !state.convNextCursor) return;
  const listSeq = (state.convListSeq = (state.convListSeq || 0) + 1);
  if (state.convAbort) {
    try { state.convAbort.abort(); } catch { /* ignore */ }
  }
  const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
  state.convAbort = ctrl;
  const reqOpt = ctrl ? { signal: ctrl.signal } : {};

  let query = state.convFilter === "all" ? "" : `&status=${encodeURIComponent(state.convFilter)}`;
  if (state.convTim) query += `&q=${encodeURIComponent(state.convTim)}`;
  if (state.convNhan) query += `&nhan_id=${encodeURIComponent(state.convNhan)}`;
  query += chuoiLocHopThu();
  if (!taiThem) {
    state.convItems = null;
    state.convNextCursor = null;
  } else if (state.convNextCursor) {
    query += `&cursor=${encodeURIComponent(state.convNextCursor)}`;
  }
  napBoLocHopThu();

  const xemKhach = typeof coQuyen === "function" ? coQuyen("khach.doc") : true;
  if (!xemKhach && state.convLoc && Array.isArray(state.convLoc.nhanKhach) && state.convLoc.nhanKhach.length) {
    state.convLoc.nhanKhach = [];
    query = (state.convFilter === "all" ? "" : `&status=${encodeURIComponent(state.convFilter)}`)
      + (state.convTim ? `&q=${encodeURIComponent(state.convTim)}` : "")
      + (state.convNhan ? `&nhan_id=${encodeURIComponent(state.convNhan)}` : "")
      + chuoiLocHopThu()
      + (taiThem && state.convNextCursor ? `&cursor=${encodeURIComponent(state.convNextCursor)}` : "");
  }

  let result;
  let htDs;
  let khDs;
  try {
    [result, htDs, khDs] = await Promise.all([
      api("/inbox/conversations?limit=100" + query, reqOpt),
      api("/nhan/hoi-thoai", reqOpt).catch((e) => {
        if (e && e.name === "AbortError") throw e;
        return null;
      }),
      xemKhach
        ? api("/nhan/khach", reqOpt).catch((e) => {
            if (e && e.name === "AbortError") throw e;
            return null;
          })
        : Promise.resolve({ nhan: [], khoa: true }),
    ]);
  } catch (e) {
    if (e && e.name === "AbortError") return;
    throw e;
  }
  if (listSeq !== state.convListSeq || state.view !== "hoithoai") return;

  if (typeof dongBoDanhMucLocNhan === "function") {
    const daGo = dongBoDanhMucLocNhan(
      htDs ? (htDs.nhan || []) : null,
      khDs ? (khDs.nhan || []) : null,
      !xemKhach,
    );
    if (daGo) {
      return loadConversations();
    }
  } else {
    veLocNhan((htDs && htDs.nhan) || []);
  }

  const moi = result.items || [];
  let gop = moi;
  if (taiThem && Array.isArray(state.convItems)) {
    const daCo = new Set(state.convItems.map((x) => String(x.id)));
    gop = [...state.convItems, ...moi.filter((x) => !daCo.has(String(x.id)))];
  }
  state.convItems = gop;
  state.convNextCursor = result.next_cursor || null;
  _veDanhSachHoiThoai(gop, state.convNextCursor);
  if (state.openConv && !taiThem) await loadThread(state.openConv);
}

$("#convlist")?.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-conv-them]");
  if (!b || b.disabled) return;
  b.disabled = true;
  loadConversations({ taiThem: true }).finally(() => { b.disabled = false; });
});

async function loadThread(id) {
  const threadSeq = (state.convThreadSeq = (state.convThreadSeq || 0) + 1);
  let c;
  let ghiChu = [];
  let deXuat = [];
  try {
    /* Thẻ đề xuất hành động của AI (mục 17) xen trong luồng như ghi chú —
     * hỏng thì luồng tin vẫn hiện, chỉ thiếu thẻ. */
    [c, ghiChu, deXuat] = await Promise.all([
      api("/inbox/conversations/" + id),
      api(`/inbox/conversations/${id}/ghi-chu`).then((r) => r.ghi_chu).catch(() => []),
      api(`/ai-de-xuat?hoi_thoai=${encodeURIComponent(id)}`).then((r) => r.de_xuat).catch(() => []),
    ]);
  }
  catch (e) {
    if (threadSeq !== state.convThreadSeq || state.view !== "hoithoai") return;
    $("#convdetail").innerHTML = '<p class="empty">Không tìm thấy hội thoại.</p>';
    if (state.openConv === id && (!e || e.ma === 404 || e.ma === 403 || e.ma === 422)) {
      state.openConv = null;
      state.mobileViewingChat = false;
      $(".convo")?.classList.remove("is-chat-active");
      $$("#convlist .row.is-on").forEach((r) => r.classList.remove("is-on"));
      if (e && e.message) toast(e.message, true);
      if (typeof _dongBoUrl === "function") _dongBoUrl("replace");
    }
    return;
  }
  if (threadSeq !== state.convThreadSeq || state.openConv !== id || state.view !== "hoithoai") return;

  const nhom = laNhom(c);
  /* Ghi chú nội bộ nằm XEN trong luồng theo thời gian — xem `xenGhiChu`. */
  const msgs = xenGhiChu(c.messages, ghiChu, deXuat).map((muc) => {
    if (muc.loai === "ghichu") return veGhiChuTrongLuong(muc.g);
    if (muc.loai === "dexuat") return veTheDeXuat(muc.d);
    const m = muc.m;
    const draft = m.role === "agent" && m.delivery_status === "draft";
    /* Trong nhóm, "Khách" không nói được ai gõ câu nào: tên trên đầu hội
     * thoại là tên NHÓM. Lấy tên người gửi của chính tin này. */
    const nguoiGui = nhom && m.role === "customer" ? (m.sender_name || "Thành viên nhóm") : "";
    const who = tenTacGia(m, nguoiGui, c.customer_name)
      || { customer: "Khách hàng", agent: "AI Agent", staff: "Nhân viên", system: "Hệ thống" }[m.role] || m.role;
    /* MỘT dòng chuẩn dưới mỗi tin: Thời gian · Người gửi · Trạng thái.
     * Thông tin kỹ thuật (độ tin cậy, nguồn, thời gian xử lý, model, chi phí)
     * KHÔNG hiện mặc định — người trực đọc hội thoại, không đọc nhật ký máy;
     * chúng nằm trong "Chi tiết" / "Xem căn cứ" của từng tin. */
    const meta = [gioTin(m.created_at), who, trangThaiTin(m)].filter(Boolean).join(" · ");

    /* Ảnh khách gửi. Đường dẫn đã trỏ qua proxy từ lúc đọc webhook, nên
       hiện được bằng chính phiên dashboard — người trực không phải đăng
       nhập hệ thống trung gian lần nữa chỉ để xem một tấm ảnh.

       Ảnh nằm TRÊN bong bóng chữ: khách gửi ảnh trước rồi mới gõ chú
       thích, và đảo thứ tự làm người đọc hiểu ngược ý họ. */
    /* Nguồn ảnh: URL của nhà cung cấp nếu có, còn không thì đường phục vụ
     * tệp của chính hệ thống.
     *
     * Tin NHÂN VIÊN gửi không có `url` — `queue_file` chỉ lưu `storage_key`,
     * tức đường dẫn trên máy chủ. Vẽ thẳng `url` cho ra ảnh vỡ: người trực
     * gửi ảnh cho khách xong, nhìn lại khung chat thì thấy biểu tượng hỏng.
     */
    const nguonAnh = (a) => a.url || (a.id ? `/api/attachments/${a.id}/file` : "");

    const anh = (m.attachments || []).length
      ? `<div class="msg__anh">${m.attachments.map((a) => {
          const src = nguonAnh(a);
          const ten = (a.metadata && a.metadata.caption) || "";
          if (!src) return "";
          return (a.kind || a.loai) === "image"
            ? `<a href="${esc(src)}" target="_blank" rel="noopener" title="${esc(ten)}">
                 <img src="${esc(src)}" alt="${esc(ten || "ảnh")}" loading="lazy"></a>`
            : `<a class="msg__file" href="${esc(src)}" target="_blank" rel="noopener">
                 📎 ${esc(ten || a.kind || "tệp đính kèm")}</a>`;
        }).join("")}</div>`
      : "";

    /* Không lặp lại tên tệp dưới ảnh.
     *
     * `queue_file` đặt nội dung tin BẰNG chú thích, và chú thích mặc định là
     * tên tệp. Vẽ cả hai thì khung chat hiện ảnh rồi ngay dưới là một bong
     * bóng xanh ghi "WIN_20241105_22_45_28_Pro.jpg" — Messenger và Zalo đều
     * không làm vậy: ảnh tự nói lên nó là gì. */
    const tenTep = (m.attachments || [])
      .map((a) => (a.metadata && a.metadata.caption) || "").filter(Boolean);
    const chuTrung = m.content && tenTep.includes(m.content.trim());

    /* Sửa NGAY TẠI bong bóng, không mở hộp thoại đè lên.
     *
     * Người sửa cần đọc lại câu khách vừa hỏi ngay phía trên trong lúc gõ —
     * một hộp thoại che mất đúng thứ họ cần nhìn, và họ sẽ đóng/mở nó vài
     * lần cho mỗi lần sửa. */
    const dangSua = draft && state.dangSua === m.id;
    const than = dangSua
      ? `<div class="msg__sua">
           <textarea class="msg__sua-o" data-sua-o rows="1"
             aria-label="Sửa nội dung bản nháp">${esc(m.content || "")}</textarea>
           <div class="msg__sua-chan">
             <span class="msg__sua-dem" data-sua-dem></span>
             <span class="msg__sua-nut">
               <button type="button" class="btn btn--sm" data-edit-cancel>Huỷ</button>
               ${nutDuyetDuoc() ? `<button type="button" class="btn btn--sm btn--go" data-approve="${m.id}">Duyệt và gửi</button>` : ""}
             </span>
           </div>
         </div>`
      : (m.content && !chuTrung ? `<div class="msg__bubble">${esc(m.content)}</div>` : "");

    /* Bản AI để đối chiếu, mặc định GẤP LẠI. Bung sẵn thì mỗi tin đã sửa
     * chiếm hai lần chỗ trong luồng, và người trực cuộn nhiều gấp đôi để
     * đọc một hội thoại — cái giá ấy trả mỗi ngày, còn nhu cầu đối chiếu
     * thì thỉnh thoảng. */
    const banGoc = m.noi_dung_goc
      ? `<button type="button" class="msg__goc-nut" data-xem-goc="${m.id}">
           ${state.xemGoc === m.id ? "ẩn bản AI" : "xem bản AI"}
         </button>`
      : "";

    return `<div class="msg msg--${m.role} ${draft ? "msg--draft" : ""} ${dangSua ? "msg--dangsua" : ""}">
      ${nguoiGui ? `<div class="msg__nguoi">${esc(nguoiGui)}</div>` : ""}
      ${anh}
      ${than}
      ${m.noi_dung_goc && state.xemGoc === m.id
        ? `<div class="msg__goc"><span class="msg__goc-nhan">Bản AI đã viết</span>${esc(m.noi_dung_goc)}</div>`
        : ""}
      <div class="msg__meta">
        <span>${esc(meta)}</span>
        ${ghiChuNguoiXuLy(m)}
        ${banGoc}
        ${nutChiTietTin(m, draft)}
        ${draft && !dangSua && nutDuyetDuoc() ? `<button type="button" class="btn btn--sm" data-edit="${m.id}">Sửa</button>
          <button type="button" class="btn btn--sm btn--go" data-approve="${m.id}">Duyệt và gửi</button>
          <button type="button" class="btn btn--sm btn--ghost" data-tu-choi-nhap="${m.id}">Từ chối</button>` : ""}
      </div>
      ${veChiTietTin(m, draft)}
    </div>`;
  }).join("");

  /* AI giữ hay NGƯỜI giữ — và người nào. Luật nút (trạng thái × quyền) nằm
   * ở `hanhDongXuLy` (03b-thanh-hoi-thoai.js), một hàm thuần test chạy thật.
   * `assigned_to` so với `state.toiId` (nạp từ /toi lúc kiểm phiên). */
  const nguoiGiu = c.mode === "human" ? (c.assigned_to ? String(c.assigned_to) : "") : "";
  const laCuaToi = !!nguoiGiu && nguoiGiu === String(state.toiId || "");
  /* "Chuyển nhân viên…" chỉ hiện khi máy chủ nói người này giao được cho người khác
   * (quản trị, hoặc quản lý của KÊNH này). Hỏi MỘT lần mỗi kênh rồi nhớ —
   * không hỏi mỗi 6 giây. */
  state.convDangMo = c;
  // Đề xuất AI của hội thoại đang mở — "Lịch sử xử lý" trong panel Chi tiết
  // (19-trach-nhiem.js) gộp chúng vào cùng dòng thời gian, không tải lại.
  state.deXuatDangMo = { id: String(c.id), ds: deXuat || [] };
  state.giaoDuoc = state.giaoDuoc || {};
  const giaoDuoc = state.giaoDuoc[c.account_id];
  if (giaoDuoc === undefined && state.toiQuyen && state.toiQuyen.has("hoi_thoai.nhan")) {
    state.giaoDuoc[c.account_id] = null;
    api(`/inbox/conversations/${id}/nguoi-nhan-duoc`)
      .then((r) => { state.giaoDuoc[c.account_id] = !!r.co_the_giao_khac;
        if (r.co_the_giao_khac && state.openConv === id) loadThread(id); })
      .catch(() => { state.giaoDuoc[c.account_id] = false; });
  }
  /* Nhãn và ghi chú nội bộ có quyền riêng từ 0058 (`hoi_thoai.ghi_chu`).
   * Vẽ nút cho người không có quyền là mời một 403 mỗi lần bấm. */
  const traLoiDuoc = !!(state.toiQuyen && state.toiQuyen.has("hoi_thoai.tra_loi"));
  const ghiChuDuoc = !!(state.toiQuyen && state.toiQuyen.has("hoi_thoai.ghi_chu"));
  const ghi = ghiChuDuoc && dangGhiChu(id);
  const hd = hanhDongXuLy(c, { toiId: state.toiId, quyen: state.toiQuyen, giaoDuoc: !!giaoDuoc });

  /* Nhớ những gì NGƯỜI DÙNG đang giữ, TRƯỚC khi đập panel đi dựng lại.
   *
   * Panel này dựng lại bằng `innerHTML` mỗi lần refresh — SSE báo tin mới,
   * hoặc nhịp 6 giây. Thẻ <textarea> cũ bị vứt cùng cả khối, nên chữ đang
   * gõ dở biến mất. Nghịch lý: KHÁCH CÀNG NHẮN NHIỀU thì nhân viên càng
   * hay mất chữ — đúng lúc hội thoại đang nóng.
   *
   * Ba thứ phải giữ, mỗi thứ chặn một kiểu khó chịu khác nhau:
   *   bản nháp   -> không mất chữ
   *   con trỏ    -> không nhảy về đầu dòng, đang gõ giữa câu vẫn gõ tiếp được
   *   vị trí cuộn-> đang đọc lại đoạn cũ thì không bị giật xuống đáy
   */
  const o_cu = $("#replyform") ? $('#replyform [name="text"]') : null;
  const dang_focus = o_cu && document.activeElement === o_cu;
  const con_tro = o_cu ? o_cu.selectionStart : null;
  /* Ô SỬA BẢN NHÁP cũng phải giữ, và giữ vì đúng lý do ở trên — mạnh hơn
   * nữa: chữ trong ô này là câu sắp gửi cho khách, không phải bản nháp riêng
   * của người trực. Mất nó giữa chừng là mất một câu đã cân nhắc từng chữ. */
  const o_sua_cu = $("[data-sua-o]");
  const sua_dang_focus = o_sua_cu && document.activeElement === o_sua_cu;
  const sua_con_tro = o_sua_cu ? o_sua_cu.selectionStart : null;
  const thread_cu = $("#thread");
  // Cách đáy dưới 40px thì coi như đang theo dõi tin mới -> cuộn tiếp.
  // Ở xa hơn nghĩa là đang đọc đoạn cũ -> giữ nguyên chỗ họ đang đọc.
  const dang_o_day = !thread_cu
    || thread_cu.scrollHeight - thread_cu.scrollTop - thread_cu.clientHeight < 40;
  const cuon_cu = thread_cu ? thread_cu.scrollTop : 0;
  const drawer_cu = $("#convo-drawer");
  const backdrop_cu = $("#convo-drawer-backdrop");
  const giuDrawer = !!(drawer_cu && backdrop_cu && state.moChiTietHT === String(c.id));
  const drawer_cuon_cu = giuDrawer ? ($(".convo-drawer__content")?.scrollTop || 0) : 0;
  if (giuDrawer) {
    drawer_cu.remove();
    backdrop_cu.remove();
  }

  /* Thanh thông tin: Tên | Nhãn | Customer 360 | Hành động | Chi tiết
   * (03b). Trạng thái, kênh, Mode, ưu tiên, Version, SLA KHÔNG ở đây —
   * ưu tiên/Version/chế độ AI vào panel "Chi tiết" khi người trực mở. */
  const formSoan = (traLoiDuoc || ghiChuDuoc) ? `
    <form class="convo__bar${ghi ? " convo__bar--ghichu" : ""}" id="replyform">
      ${veCheDoSoan(id, ghiChuDuoc)}
      <div class="convo__soan">
        <textarea name="text" required aria-label="${ghi ? "Ghi chú nội bộ" : "Trả lời khách"}"
          placeholder="${ghi ? "Ghi chú nội bộ — chỉ nhân viên thấy, KHÔNG gửi cho khách…"
          : nhom ? "Nhắn cho CẢ NHÓM — mọi thành viên đều thấy…" : "Nhắn trực tiếp cho khách…"}"></textarea>
        ${ghi ? "" : `<span class="convo__dinhkem">
          <button type="button" class="btn btn--sm" data-dinhkem title="Gửi ảnh hoặc tài liệu">📎</button>
          <input type="file" id="tep-dinhkem" accept="image/jpeg,image/png,image/webp,image/gif,application/pdf" hidden>
        </span>`}
        <button type="submit" class="btn ${ghi ? "btn--ghichu" : "btn--primary"}">${ghi ? "Lưu ghi chú" : "Gửi"}</button>
      </div>
    </form>` : "";

  $("#convdetail").innerHTML = `
    ${veThanhThongTin(c, hd)}
    ${giuDrawer ? "" : veChiTietHoiThoai(c, laCuaToi)}
    <div class="thread" id="thread">${msgs || '<p class="empty">Chưa có tin nhắn.</p>'}
      ${c.typing ? '<div class="msg msg--agent"><div class="typing"><i></i><i></i><i></i></div></div>' : ""}
    </div>
    ${formSoan}`;

  if (giuDrawer) {
    $("#convdetail").appendChild(backdrop_cu);
    $("#convdetail").appendChild(drawer_cu);
    if (typeof capNhatChiTietHoiThoai === "function") capNhatChiTietHoiThoai(drawer_cu, c, laCuaToi);
    const content = $(".convo-drawer__content");
    if (content && drawer_cuon_cu > 0) content.scrollTop = drawer_cuon_cu;
  } else {
    const d = $("#convo-drawer");
    if (d && d.classList.contains("is-animating")) {
      d.addEventListener("animationend", () => d.classList.remove("is-animating"), { once: true });
    }
  }

  state.vuaMoChiTietHT = null;

  const thread = $("#thread");
  if (thread) thread.scrollTop = dang_o_day ? thread.scrollHeight : cuon_cu;
  danhDauDaDoc(id, c.messages);
  cuonToiChiTietNeuHep();
  if (state.mobileViewingChat) {
    $(".convo")?.classList.add("is-chat-active");
  } else if (!state.openConv) {
    $(".convo")?.classList.remove("is-chat-active");
  }

  /* Trả lại bản nháp.
   *
   * Gắn theo TỪNG hội thoại: giữ chung một biến là dán chữ soạn cho khách A
   * sang khung của khách B — tệ hơn mất chữ nhiều, vì nó gửi nhầm nội dung
   * cho nhầm người. Và theo từng KIỂU SOẠN (`khoaNhap`): ghi chú nội bộ
   * không bao giờ được nằm sẵn trong khung trả lời khách.
   */
  const o_moi = $('#replyform [name="text"]');
  const nhap = state.nhapTheoHoiThoai && state.nhapTheoHoiThoai[khoaNhap(id)];
  if (o_moi && nhap) {
    o_moi.value = nhap;
    if (dang_focus) {
      o_moi.focus();
      const vt = con_tro == null ? nhap.length : Math.min(con_tro, nhap.length);
      o_moi.setSelectionRange(vt, vt);
    }
  }
  if (o_moi && state.soanVuaDoi) {
    // Vừa đổi kiểu soạn: đưa con trỏ về ô, người bấm thẻ là để gõ ngay.
    state.soanVuaDoi = false;
    o_moi.focus();
  }
  if (o_moi) {
    // Gắn TRƯỚC phím Enter-gửi bên dưới: khi khung mẫu đang mở, Enter là
    // "chọn mẫu", và trình nghe này chặn không cho nó tới trình gửi tin.
    ganMauNhanh(o_moi);
    o_moi.addEventListener("input", () => {
      state.nhapTheoHoiThoai = state.nhapTheoHoiThoai || {};
      state.nhapTheoHoiThoai[khoaNhap(id)] = o_moi.value;
    });

    /* Enter gửi, Shift+Enter xuống dòng.
     *
     * Mặc định của trình duyệt với <textarea> là Enter xuống dòng và không
     * submit. Không phải lỗi trình duyệt — nhưng người trực gõ theo phản xạ
     * từ Zalo và Messenger, nơi Enter luôn gửi. Giữ mặc định ở đây là bắt
     * họ với chuột sang nút Gửi sau mỗi câu.
     *
     * `isComposing` là bắt buộc với tiếng Việt: bộ gõ dấu dùng Enter để
     * chốt từ đang gõ. Không kiểm cờ này thì gõ "phường" bị gửi mất nửa
     * chừng thành "phươn".
     */
    o_moi.addEventListener("keydown", (ev) => {
      if (ev.key !== "Enter" || ev.shiftKey || ev.isComposing || ev.keyCode === 229) return;
      ev.preventDefault();
      $("#replyform").requestSubmit();
    });
  }

  /* Ô sửa bản nháp: trả lại chữ đang gõ, tự giãn theo nội dung, đếm ký tự.
   *
   * `state.suaText` là nguồn sự thật giữa hai lần vẽ — thẻ <textarea> cũ đã
   * bị vứt cùng cả panel, nên không đọc lại được từ DOM. */
  const o_sua = $("[data-sua-o]");
  if (o_sua) {
    if (state.suaText != null) o_sua.value = state.suaText;
    else state.suaText = o_sua.value;

    const dem = $("[data-sua-dem]");
    const gian = () => {
      // Tự giãn theo nội dung: một câu tư vấn dài 1.200 ký tự nằm trong ô
      // ba dòng thì người sửa phải cuộn trong lúc gõ, và không bao giờ nhìn
      // được cả câu sắp gửi — đúng thứ họ cần nhìn nhất.
      o_sua.style.height = "auto";
      o_sua.style.height = Math.min(o_sua.scrollHeight, 420) + "px";
      if (dem) dem.textContent = o_sua.value.trim().length + " / 4000 ký tự";
    };
    gian();

    o_sua.addEventListener("input", () => { state.suaText = o_sua.value; gian(); });
    o_sua.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        state.dangSua = null; state.suaText = null; loadThread(id); return;
      }
      /* Ctrl+Enter gửi, KHÔNG phải Enter trần như ô trả lời bên dưới.
       * Ô kia soạn tin ngắn, ô này sửa một đoạn nhiều dòng có đánh số —
       * Enter ở đây phải xuống dòng, không thì không sửa nổi đoạn dài. */
      if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey) && !ev.isComposing) {
        ev.preventDefault();
        $(`[data-approve="${state.dangSua}"]`)?.click();
      }
    });

    if (sua_dang_focus) {
      o_sua.focus();
      const vt = sua_con_tro == null ? o_sua.value.length : Math.min(sua_con_tro, o_sua.value.length);
      o_sua.setSelectionRange(vt, vt);
    } else if (state.suaVuaMo) {
      o_sua.focus();
      o_sua.setSelectionRange(o_sua.value.length, o_sua.value.length);
      state.suaVuaMo = false;
    }
  }

  $$("[data-edit]").forEach((b) => b.addEventListener("click", () => {
    state.dangSua = b.dataset.edit;
    state.suaText = null;      // lấy lại từ nội dung tin ở lần vẽ ngay sau đây
    state.suaVuaMo = true;
    loadThread(id);
  }));

  $$("[data-edit-cancel]").forEach((b) => b.addEventListener("click", () => {
    state.dangSua = null; state.suaText = null; loadThread(id);
  }));

  $$("[data-xem-goc]").forEach((b) => b.addEventListener("click", () => {
    state.xemGoc = state.xemGoc === b.dataset.xemGoc ? null : b.dataset.xemGoc;
    loadThread(id);
  }));

  $$("[data-approve]").forEach((b) =>
    b.addEventListener("click", async () => {
      const mid = b.dataset.approve;
      const coSua = state.dangSua === mid;
      const gui = (xac_nhan) => api("/messages/" + mid + "/approve", {
        method: "POST",
        // Không sửa thì KHÔNG gửi body — đó đúng là đường cũ, và giữ nó
        // nguyên vẹn nghĩa là nút "Duyệt và gửi" quen thuộc không đổi hành vi.
        body: coSua ? JSON.stringify({ noi_dung: state.suaText || "", xac_nhan }) : undefined,
      });
      try {
        let r;
        try {
          r = await gui(false);
        } catch (e) {
          /* 409 = có cụm cấm quảng cáo. Hỏi lại chứ không chặn: người bấm
           * là người chịu trách nhiệm. Nhưng phải THẤY trước khi tin đi. */
          const ct = e.chi_tiet;
          if (!ct || !ct.can_xac_nhan) throw e;
          const dong_y = confirm(
            "Nội dung có cụm bị cấm trong quảng cáo mỹ phẩm:\n\n    "
            + (ct.cum || []).join(", ")
            + "\n\nAgent bị chặn không được nói những cụm này với khách.\n"
            + "Vẫn gửi? Lần bỏ qua này sẽ vào nhật ký."
          );
          if (!dong_y) return;
          r = await gui(true);
        }
        state.dangSua = null; state.suaText = null;
        toast(r && r.ok ? (coSua ? "Đã gửi bản đã sửa." : "Đã gửi cho khách.")
                        : "Không gửi được: " + (r && r.detail), !(r && r.ok));
        refresh();
      } catch (e) { toast(e.message, true); }
    })
  );

  const openContact = $("#open-contact");
  if (openContact) openContact.addEventListener("click", () => {
    if (state.toiQuyen && !state.toiQuyen.has("khach.doc")) return;
    openCustomer(openContact.dataset.contact);
  });

  // Tiếp quản / Kết thúc / Đổi chế độ / Mở lại: trình nghe ủy quyền ở
  // 03b-thanh-hoi-thoai.js — nút nằm trong menu "⋯" dựng lại liên tục.

  /* Đính kèm ảnh hoặc tài liệu — như mọi công cụ chat thật.
   *
   * Trước đây agent gửi được ảnh sản phẩm còn NGƯỜI TRỰC thì không. Khách
   * hỏi "cho xem ảnh thật cái đã mở nắp" thì họ phải mở Zalo riêng ra gửi,
   * và tin đó nằm ngoài hội thoại — không ai truy được về sau.
   *
   * Gửi ngay khi chọn tệp, không đợi bấm Gửi: người dùng quen với Messenger
   * và Zalo, cả hai đều gửi ngay. Bắt bấm thêm một nút là bước thừa mà
   * không ai nhớ.
   */
  const nutKem = $("[data-dinhkem]");
  const oTep = $("#tep-dinhkem");
  if (nutKem && oTep) {
    nutKem.addEventListener("click", () => oTep.click());
    oTep.addEventListener("change", async () => {
      const f = oTep.files && oTep.files[0];
      // Kiểu ghi chú không vẽ nút đính kèm; chặn thêm ở đây vì tệp đi thẳng
      // tới KHÁCH — ghi chú nội bộ không bao giờ được đi đường này.
      if (!f || dangGhiChu(id)) return;
      if (state.toiQuyen && !state.toiQuyen.has("hoi_thoai.tra_loi")) {
        toast("Bạn không có quyền gửi tệp cho khách.", true);
        return;
      }
      nutKem.disabled = true;
      const chu = nutKem.textContent;
      nutKem.textContent = "⏳";
      try {
        const fd = new FormData();
        fd.append("tep", f);
        // Chú thích lấy từ ô soạn tin nếu người trực đã gõ sẵn — họ thường
        // viết "ảnh thật bên em nè" rồi mới chọn ảnh.
        const oChu = $('#replyform [name="text"]');
        if (oChu && oChu.value.trim()) fd.append("chu_thich", oChu.value.trim());

        // KHÔNG đặt Content-Type: trình duyệt phải tự sinh boundary cho
        // multipart. Đặt tay là máy chủ không tách được phần tệp.
        const r = await fetch(`/api/conversations/${id}/send-file`, {
          method: "POST", body: fd, credentials: "same-origin",
        });
        if (!r.ok) {
          const loi = await r.json().catch(() => ({}));
          throw new Error(loi.detail || `Không gửi được (HTTP ${r.status})`);
        }
        toast("Đã gửi tệp cho khách.");
        if (oChu) {
          oChu.value = "";
          if (state.nhapTheoHoiThoai) delete state.nhapTheoHoiThoai[khoaNhap(id)];
        }
        refresh();
      } catch (e) {
        toast(e.message, true);
      } finally {
        oTep.value = "";
        nutKem.disabled = false;
        nutKem.textContent = chu;
      }
    });
  }

  if ($("#replyform")) {
    $("#replyform").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const text = new FormData(ev.target).get("text").trim();
      if (!text) return;
      // Đọc kiểu soạn MỘT lần, trước mọi await: người bấm đổi thẻ trong lúc
      // chờ mạng không được làm ghi chú đổi đường thành tin gửi khách.
      const laGhiChu = dangGhiChu(id);
      try {
        const r = await guiTuKhungSoan(id, text, laGhiChu);
        if (laGhiChu) toast("Đã lưu ghi chú nội bộ — khách không thấy.");
        else toast(r.ok ? "Đã gửi." : "Không gửi được: " + r.detail, !r.ok);
        ev.target.reset();
        // Xoá bản nháp đã lưu, nếu không lần dựng lại kế tiếp sẽ chép nó
        // trở vào khung và người trực tưởng tin chưa gửi đi.
        if (state.nhapTheoHoiThoai) {
          delete state.nhapTheoHoiThoai[laGhiChu ? `${id}:ghichu` : String(id)];
        }
        refresh();
      } catch (e) { toast(e.message, true); }
    });
  }
}

document.addEventListener("click", (ev) => {
  if (ev.target.closest("#btn-convo-back")) {
    const daMo = Boolean(state.openConv || state.mobileViewingChat);
    state.openConv = null;
    state.mobileViewingChat = false;
    state.moChiTietHT = null;
    $(".convo")?.classList.remove("is-chat-active");
    $$("#convlist .row.is-on").forEach((r) => r.classList.remove("is-on"));
    const cd = $("#convdetail");
    if (cd) cd.innerHTML = '<p class="empty">Chọn một hội thoại ở cột bên trái để xem chi tiết.</p>';
    if (daMo && typeof _dongNganHoacQuayLai === "function") _dongNganHoacQuayLai("#/hoithoai");
  }
});

