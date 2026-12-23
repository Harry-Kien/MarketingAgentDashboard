/* ---------------- hội thoại ---------------- */

/* Nút "Duyệt và gửi" chỉ hiện cho người có `ai.duyet` (tách khỏi
   `hoi_thoai.tra_loi` từ 0058). Máy chủ vẫn chặn — đây là để màn hình không
   mời một 403 mỗi lần bấm. */
function nutDuyetDuoc() {
  return !!(state.toiQuyen && state.toiQuyen.has("ai.duyet"));
}

/* Nhãn nền tảng giao tiếp thống nhất (BA-KENH-01.1):
 * phân biệt nền tảng khách hàng (`Zalo`, `Zalo OA`, `Facebook`, `Instagram`,
 * `WhatsApp`, `Web chat`) với adapter kỹ thuật cũ (`zalocrm`, `chatwoot`)
 * và nguồn chưa xác định (`khong_ro` -> `Chưa xác định`). */
const CHANNEL_LABEL = {
  zalo_personal: "Zalo", zalo_oa: "Zalo OA",
  facebook: "Facebook", messenger: "Facebook", instagram: "Instagram",
  whatsapp: "WhatsApp", webchat: "Web chat", web: "Web chat",
  telegram: "Telegram",
  khong_ro: "Chưa xác định",
};

const ADAPTER_KENH_CU = new Set(["zalocrm", "chatwoot"]);

const KENH_TIEP_NHAN_LABEL = {
  ...CHANNEL_LABEL,
  facebookpage: "Facebook", facebook_comment: "Facebook",
  webwidget: "Web chat",
};

const NEN_TANG_LABEL = {
  facebookpage: "Facebook", facebook: "Facebook", facebook_comment: "Facebook",
  instagram: "Instagram", whatsapp: "WhatsApp",
  webwidget: "Web chat", webchat: "Web chat", web: "Web chat",
  email: "Email", telegram: "Telegram",
  twiliosms: "SMS", line: "LINE", api: "API",
  khong_ro: "Chưa xác định",
};

function _maNenTangThucTe(ch, nenTang, ...phu) {
  const ds = [nenTang, ...phu, ch];
  for (const raw of ds) {
    const k = String(raw || "").trim().toLowerCase();
    if (!k || k === "khong_ro" || ADAPTER_KENH_CU.has(k)) continue;
    return k;
  }
  return "khong_ro";
}

function tenKenhTiepNhan(ch, nenTang, ...phu) {
  const k = _maNenTangThucTe(ch, nenTang, ...phu);
  return KENH_TIEP_NHAN_LABEL[k] || NEN_TANG_LABEL[k] || CHANNEL_LABEL[k] || (k === "khong_ro" ? "Chưa xác định" : k);
}

/* Nền tảng nào chưa có màu riêng thì dùng màu trung tính. */
const NEN_TANG_MAU = {
  zalo: "zalo_personal", "zalo oa": "zalo_oa",
  facebook: "facebook", instagram: "instagram", whatsapp: "whatsapp",
  "web chat": "web", "chưa xác định": "plain",
  email: "chatwoot", telegram: "telegram", sms: "chatwoot", line: "chatwoot", api: "chatwoot",
};

function srcBadge(ch, nenTang, ...phu) {
  const k = _maNenTangThucTe(ch, nenTang, ...phu);
  const ten = tenKenhTiepNhan(ch, nenTang, ...phu);
  const mau = NEN_TANG_MAU[ten.toLowerCase()] || (k === "khong_ro" ? "plain" : k);
  const goc = String(ch || "").trim().toLowerCase();
  const title = ADAPTER_KENH_CU.has(goc) && k !== "khong_ro"
    ? `${ten} (dữ liệu lịch sử)`
    : ten;
  return `<span class="src src--${esc(mau)}" title="${esc(title)}">${esc(ten)}</span>`;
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

/* Badge Cá nhân / Nhóm cạnh tên trên Compact Inbox (BA-UX-01): màu trung tính,
 * có biểu tượng phân biệt. Đầu khung chi tiết không lặp lại dấu Nhóm (UX-09-01). */
function nhomBadge(c) {
  if (laNhom(c)) {
    return `<span class="tag tag--plain tag--nhom conv-loai" title="Hội thoại nhóm — chỉ nhân viên trả lời, AI không nói trong nhóm"><svg
        width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
        stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9" cy="8" r="3.5"/><path
        d="M2.5 20a6.5 6.5 0 0 1 13 0"/><circle cx="17" cy="9" r="2.5"/><path d="M16 14.6a5 5 0 0 1 5.5 5.4"/></svg>Nhóm</span>`;
  }
  return `<span class="tag tag--plain tag--nhom conv-loai" title="Hội thoại cá nhân"><svg
      width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
      stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="8" r="3.5"/><path
      d="M5 20a7 7 0 0 1 14 0"/></svg>Cá nhân</span>`;
}

/* Chấm màu và nhãn trạng thái xử lý hội thoại — nguồn duy nhất dùng chung
 * cho Compact Inbox (BA-UX-01) và thanh thông tin hội thoại (BA-HT-01),
 * đọc thẳng từ state/mode/status/assigned_to hiện có, không tạo trạng thái mới. */
function trangThaiChamHT(c, toiId) {
  if (c.state === "resolved" || c.state === "closed" || c.status === "closed") {
    return { lop: "resolved", ten: c.state === "resolved" ? "Đã giải quyết" : "Đã đóng" };
  }
  if (c.mode === "human" && c.assigned_to) {
    const laToi = !!toiId && String(c.assigned_to) === String(toiId);
    const ten = laToi
      ? "Bạn tiếp quản"
      : (c.assigned_to_ten ? `${c.assigned_to_ten} tiếp quản` : "Nhân viên tiếp quản");
    return { lop: "human", ten };
  }
  if (c.status === "escalated" || c.mode === "human") {
    return { lop: "wait", ten: "Chờ tiếp quản" };
  }
  if (c.mode === "assist" || c.status === "assist") {
    const coBanNhap = Array.isArray(c.messages)
      ? c.messages.some((m) => m && m.role === "agent" && m.delivery_status === "draft")
      : (c.last_role === "agent" && c.last_delivery_status === "draft");
    return { lop: "assist", ten: coBanNhap ? "Chờ duyệt" : "AI gợi ý" };
  }
  return { lop: "ai", ten: "AI xử lý" };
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
  const tt = trangThaiChamHT(c, state && state.toiId);
  const ai = nguoiTinCuoi(c);
  const kenhTen = tenKenhTiepNhan(c.channel, c.nen_tang, c.account_channel, c.conv_channel);
  const customer = c.customer_name || c.customer || "Khách";
  const unread = Number(c.unread_count || 0);
  const tinHtml = c.typing
    ? `<span class="row__typing"><i></i><i></i><i></i> đang soạn tin…</span>`
    : `<span class="conv-row__msg">${ai ? `<b class="row__ai">${esc(ai)}:</b> ` : ""}${esc(c.last_message || "—")}</span>`;
  const phuPhai = `${slaBadge(c)}${hangDoi === true ? choBadge(c.cho_bao_lau_phut) : unread ? `<span class="unread">${unread}</span>` : ""}`;
  /* Hạn SLA KHÔNG hiện thường trực trên dòng (mục 15.7): chỉ còn huy hiệu khi
   * SẮP hoặc ĐÃ quá hạn (`slaBadge`), và chuông báo người trực.
   * Dòng bọc trong `.row-boc` để nút "Phân loại" đứng CẠNH nút dòng, không
   * lồng bên trong (21-nhan.js `nutPhanLoaiDong`). */
  return `<div class="row-boc"><button type="button" class="row conv-row ${state.openConv === c.id ? "is-on" : ""}${unread ? " is-unread" : ""}" data-conv="${c.id}">
    <span class="conv-row__top">
      <span class="conv-row__id">
        <span class="conv-dot conv-dot--${tt.lop}" title="${esc(tt.ten)}" aria-label="${esc(tt.ten)}"></span>
        ${dauMauDong(c)}<span class="conv-row__name" title="${esc(customer)}">${esc(customer)}</span>
        ${nhomBadge(c)}
      </span>
      <span class="row__time">${clock(c.updated_at)}</span>
    </span>
    <span class="conv-row__bottom">
      <span class="conv-row__preview">
        <span class="conv-row__kenh">${esc(kenhTen)}</span>
        <span class="conv-row__sep" aria-hidden="true">·</span>
        ${tinHtml}
      </span>
      ${phuPhai ? `<span class="conv-row__meta">${phuPhai}</span>` : ""}
    </span>
    ${chipNhanDong(c)}
  </button>${nutPhanLoaiDong(c)}</div>`;
}

function wireConvRows(scope) {
  $$(`${scope} [data-conv]`).forEach((el) =>
    el.addEventListener("click", async () => {
      const nextId = el.dataset.conv;
      if (typeof donTaoXacNhanChuyenHT === "function" && !(await donTaoXacNhanChuyenHT(nextId))) return;
      state.openConv = nextId;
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
      const dong = $(`#convlist [data-conv="${id}"]`);
      dong?.classList.remove("is-unread");
      dong?.querySelector(".unread")?.remove();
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
  const html = list.length
    ? list.map((c) => convRow(c)).join("") + nutThem
    : `<p class="empty">${state.convTim || state.convNhan || dangLocHopThu()
      ? "Không có hội thoại nào khớp." : "Chưa có hội thoại nào."}</p>`;
  const box = $("#convlist");
  if (!box || box._convListHtml === html) return;
  box._convListHtml = html;
  box.innerHTML = html;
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
  // Ô "Phân loại" mở từ một dòng cần thẻ đang gắn của đúng dòng ấy.
  state.convTheoId = Object.fromEntries(gop.map((c) => [String(c.id), c]));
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

function _taoNodeMuc(key, html) {
  const tpl = document.createElement("template");
  tpl.innerHTML = html.trim();
  const el = tpl.content.firstElementChild;
  if (el) {
    el.dataset.mucKey = key;
    el._mucHtml = html;
  }
  return el;
}

/* Cập nhật tại chỗ các mục trong `#thread` theo (key, html).
 * VÌ SAO KHÔNG `innerHTML = ...` MỖI NHỊP 6 GIÂY:
 * Đập bỏ `#thread` phá huỷ toàn bộ thẻ `<img>`, làm chiều cao ảnh sụp về 0 rồi
 * nở lại (gây giật layout, tải lại ảnh và đẩy lệch `scrollTop` khi đang đọc tin
 * cũ). Khi dữ liệu tin nhắn không đổi, hàm này không chạm vào DOM chút nào. */
function _dongBoLuongTin(threadEl, mucs, { moiMo, dangODay }) {
  if (!threadEl) return [];
  if (!mucs.length) {
    if (threadEl.dataset.rong !== "1") {
      threadEl.innerHTML = '<p class="empty">Chưa có tin nhắn.</p>';
      threadEl.dataset.rong = "1";
    }
    return [];
  }
  // Nhánh nhanh: đúng số mục, đúng thứ tự khoá và đúng HTML -> 0 DOM mutation.
  if (
    threadEl.dataset.rong !== "1"
    && threadEl.children.length === mucs.length
    && mucs.every((m, i) => {
      const ch = threadEl.children[i];
      return ch && ch.dataset.mucKey === m.key && ch._mucHtml === m.html;
    })
  ) {
    return [];
  }
  delete threadEl.dataset.rong;
  const cuTheoKhoa = new Map();
  [...threadEl.children].forEach((ch) => {
    if (ch.dataset && ch.dataset.mucKey) cuTheoKhoa.set(ch.dataset.mucKey, ch);
    else ch.remove();
  });
  const daDoi = [];
  const khoaMoi = new Set(mucs.map((m) => m.key));
  cuTheoKhoa.forEach((el, k) => {
    if (!khoaMoi.has(k)) el.remove();
  });
  mucs.forEach((m, i) => {
    const cu = cuTheoKhoa.get(m.key);
    const taiViTri = threadEl.children[i] || null;
    if (cu && cu._mucHtml === m.html) {
      if (taiViTri !== cu) threadEl.insertBefore(cu, taiViTri);
      return;
    }
    const moi = _taoNodeMuc(m.key, m.html);
    if (!moi) return;
    if (cu && cu.parentNode === threadEl) {
      cu.replaceWith(moi);
      if (threadEl.children[i] !== moi) threadEl.insertBefore(moi, threadEl.children[i] || null);
    } else {
      threadEl.insertBefore(moi, taiViTri);
    }
    daDoi.push(moi);
  });
  if (moiMo || dangODay) {
    threadEl._tuCuonDay = true;
    threadEl.scrollTop = threadEl.scrollHeight;
    daDoi.forEach((el) => {
      el.querySelectorAll("img").forEach((img) => {
        if (!img.complete) {
          img.addEventListener("load", () => {
            if (threadEl._tuCuonDay) threadEl.scrollTop = threadEl.scrollHeight;
          }, { once: true });
        }
      });
    });
  }
  return daDoi;
}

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
    const cd = $("#convdetail");
    if (cd) {
      delete cd.dataset.convId;
      delete cd.dataset.headSig;
      delete cd.dataset.formSig;
      cd.innerHTML = '<p class="empty">Không tìm thấy hội thoại.</p>';
    }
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
  const msgs = xenGhiChu(c.messages, ghiChu, deXuat).map((muc, idx) => {
    if (muc.loai === "ghichu") {
      return { key: `g:${muc.g.id || muc.g.tao_luc || idx}`, html: veGhiChuTrongLuong(muc.g) };
    }
    if (muc.loai === "dexuat") {
      return { key: `d:${muc.d.id || muc.d.tao_luc || idx}`, html: veTheDeXuat(muc.d) };
    }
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

    return {
      key: `m:${m.id}`,
      html: `<div class="msg msg--${m.role} ${draft ? "msg--draft" : ""} ${dangSua ? "msg--dangsua" : ""}">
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
    </div>`,
    };
  });
  if (c.typing) {
    msgs.push({ key: "typing", html: '<div class="msg msg--agent"><div class="typing"><i></i><i></i><i></i></div></div>' });
  }

  /* AI giữ hay NGƯỜI giữ — và người nào. Luật nút (trạng thái × quyền) nằm
   * ở `hanhDongXuLy` (03b-thanh-hoi-thoai.js), một hàm thuần test chạy thật.
   * `assigned_to` so với `state.toiId` (nạp từ /toi lúc kiểm phiên). */
  const nguoiGiu = c.mode === "human" ? (c.assigned_to ? String(c.assigned_to) : "") : "";
  const laCuaToi = !!nguoiGiu && nguoiGiu === String(state.toiId || "");
  /* "Chuyển nhân viên…" chỉ hiện khi máy chủ nói người này giao được cho người khác
   * (quản trị, hoặc quản lý của KÊNH này). Hỏi MỘT lần mỗi kênh rồi nhớ —
   * không hỏi mỗi 6 giây. */
  state.convDangMo = c;
  if (typeof donTaoKiemTraChuyenHoiThoai === "function") donTaoKiemTraChuyenHoiThoai(String(c.id));
  // Đề xuất AI của hội thoại đang mở — "Lịch sử xử lý" trong panel Chi tiết
  // (19-trach-nhiem.js) gộp chúng vào cùng dòng thời gian, không tải lại.
  state.deXuatDangMo = { id: String(c.id), ds: deXuat || [] };
  state.giaoDuoc = state.giaoDuoc || {};
  const giaoDuoc = state.giaoDuoc[c.account_id];
  if (giaoDuoc === undefined && state.toiQuyen && state.toiQuyen.has("hoi_thoai.nhan")) {
    state.giaoDuoc[c.account_id] = null;
    api(`/inbox/conversations/${id}/nguoi-nhan-duoc`)
      .then((r) => {
        state.giaoDuoc[c.account_id] = !!r.co_the_giao_khac;
        if (r.co_the_giao_khac && state.openConv === id) loadThread(id);
      })
      .catch(() => { state.giaoDuoc[c.account_id] = false; });
  }
  /* Nhãn và ghi chú nội bộ có quyền riêng từ 0058 (`hoi_thoai.ghi_chu`).
   * Vẽ nút cho người không có quyền là mời một 403 mỗi lần bấm. */
  const traLoiDuoc = !!(state.toiQuyen && state.toiQuyen.has("hoi_thoai.tra_loi"));
  const ghiChuDuoc = !!(state.toiQuyen && state.toiQuyen.has("hoi_thoai.ghi_chu"));
  const ghi = ghiChuDuoc && dangGhiChu(id);
  const aiBat = state.runtime ? state.runtime.enabled !== false : true;
  const hd = hanhDongXuLy(c, { toiId: state.toiId, quyen: state.toiQuyen, giaoDuoc: !!giaoDuoc, aiBat });

  const detailEl = $("#convdetail");
  const thread_cu = $("#thread");
  const cungHT = !!(detailEl && detailEl.dataset.convId === String(c.id) && thread_cu);

  /* Nhớ bản nháp, con trỏ và vị trí cuộn trước khi cập nhật các phần thay đổi. */
  const o_cu = $("#replyform") ? $('#replyform [name="text"]') : null;
  const dang_focus = o_cu && document.activeElement === o_cu;
  const con_tro = o_cu ? o_cu.selectionStart : null;
  const o_sua_cu = $("[data-sua-o]");
  const sua_dang_focus = o_sua_cu && document.activeElement === o_sua_cu;
  const sua_con_tro = o_sua_cu ? o_sua_cu.selectionStart : null;
  // Cách đáy dưới 40px thì coi như đang theo dõi tin mới -> cuộn tiếp.
  // Ở xa hơn nghĩa là đang đọc đoạn cũ -> giữ nguyên chỗ họ đang đọc.
  const dang_o_day = !thread_cu
    || thread_cu.scrollHeight - thread_cu.scrollTop - thread_cu.clientHeight < 40;
  const drawer_cu = $("#convo-drawer");
  const backdrop_cu = $("#convo-drawer-backdrop");
  const giuDrawer = !!(drawer_cu && backdrop_cu && state.moChiTietHT === String(c.id));
  const drawer_cuon_cu = giuDrawer ? ($(".convo-drawer__content")?.scrollTop || 0) : 0;

  const headHtml = veThanhThongTin(c, hd);
  const formSig = JSON.stringify([traLoiDuoc, ghiChuDuoc, ghi, nhom]);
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

  let daDoiHead = false;
  let daDoiForm = false;
  let daDoiTin = [];

  if (!cungHT) {
    if (giuDrawer) {
      drawer_cu.remove();
      backdrop_cu.remove();
    }
    detailEl.innerHTML = `
      ${veThanhThongTin(c, hd)}
      ${giuDrawer ? "" : veChiTietHoiThoai(c, laCuaToi)}
      <div class="thread" id="thread"></div>
      ${formSoan}`;
    detailEl.dataset.convId = String(c.id);
    detailEl.dataset.headSig = headHtml;
    detailEl.dataset.formSig = formSig;
    daDoiHead = true;
    daDoiForm = true;
    const threadMoi = $("#thread");
    if (threadMoi) {
      threadMoi.addEventListener("scroll", () => {
        if (threadMoi.scrollHeight - threadMoi.scrollTop - threadMoi.clientHeight >= 40) {
          threadMoi._tuCuonDay = false;
        }
      }, { passive: true });
      daDoiTin = _dongBoLuongTin(threadMoi, msgs, { moiMo: true, dangODay: true });
    }
    if (giuDrawer) {
      detailEl.appendChild(backdrop_cu);
      detailEl.appendChild(drawer_cu);
      if (typeof capNhatChiTietHoiThoai === "function") capNhatChiTietHoiThoai(drawer_cu, c, laCuaToi);
      const content = $(".convo-drawer__content");
      if (content && drawer_cuon_cu > 0) content.scrollTop = drawer_cuon_cu;
    } else {
      const d = $("#convo-drawer");
      if (d && d.classList.contains("is-animating")) {
        d.addEventListener("animationend", () => d.classList.remove("is-animating"), { once: true });
      }
    }
  } else {
    // Cùng hội thoại: chỉ cập nhật phần thực sự đổi (tiêu đề, ngăn Chi tiết, tin, ô soạn).
    if (headHtml !== detailEl.dataset.headSig) {
      const oldHead = detailEl.querySelector(".convo__title");
      const tpl = document.createElement("template");
      tpl.innerHTML = headHtml.trim();
      const newHead = tpl.content.firstElementChild;
      if (oldHead && newHead) oldHead.replaceWith(newHead);
      detailEl.dataset.headSig = headHtml;
      daDoiHead = true;
    }
    if (state.moChiTietHT === String(c.id)) {
      if (drawer_cu) {
        if (typeof capNhatChiTietHoiThoai === "function") capNhatChiTietHoiThoai(drawer_cu, c, laCuaToi);
        const content = $(".convo-drawer__content");
        if (content && drawer_cuon_cu > 0) content.scrollTop = drawer_cuon_cu;
      } else {
        const htmlDrawer = veChiTietHoiThoai(c, laCuaToi);
        if (htmlDrawer) {
          const t = document.createElement("div");
          t.innerHTML = htmlDrawer;
          while (t.firstChild) detailEl.appendChild(t.firstChild);
        }
      }
    } else if (drawer_cu || backdrop_cu) {
      drawer_cu?.remove();
      backdrop_cu?.remove();
    }
    daDoiTin = _dongBoLuongTin(thread_cu, msgs, { moiMo: false, dangODay: dang_o_day });
    if (formSig !== detailEl.dataset.formSig) {
      const oldForm = $("#replyform");
      if (formSoan) {
        const tpl = document.createElement("template");
        tpl.innerHTML = formSoan.trim();
        const newForm = tpl.content.firstElementChild;
        if (oldForm && newForm) oldForm.replaceWith(newForm);
        else if (newForm) detailEl.appendChild(newForm);
      } else {
        oldForm?.remove();
      }
      detailEl.dataset.formSig = formSig;
      daDoiForm = true;
    }
  }

  state.vuaMoChiTietHT = null;

  danhDauDaDoc(id, c.messages);
  cuonToiChiTietNeuHep();
  if (state.mobileViewingChat) {
    $(".convo")?.classList.add("is-chat-active");
  } else if (!state.openConv) {
    $(".convo")?.classList.remove("is-chat-active");
  }

  if (daDoiForm) {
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
      state.soanVuaDoi = false;
      o_moi.focus();
    }
    if (o_moi) {
      ganMauNhanh(o_moi);
      o_moi.addEventListener("input", () => {
        state.nhapTheoHoiThoai = state.nhapTheoHoiThoai || {};
        state.nhapTheoHoiThoai[khoaNhap(id)] = o_moi.value;
      });
      o_moi.addEventListener("keydown", (ev) => {
        if (ev.key !== "Enter" || ev.shiftKey || ev.isComposing || ev.keyCode === 229) return;
        ev.preventDefault();
        $("#replyform").requestSubmit();
      });
    }
  }

  /* Chỉ gắn sự kiện trên các node tin vừa thêm/đổi — không gắn trùng lên tin cũ. */
  const ganTin = (goc) => {
    const o_sua = goc.querySelector("[data-sua-o]");
    if (o_sua) {
      if (state.suaText != null) o_sua.value = state.suaText;
      else state.suaText = o_sua.value;
      const dem = goc.querySelector("[data-sua-dem]");
      const gian = () => {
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
    goc.querySelectorAll("[data-edit]").forEach((b) => b.addEventListener("click", () => {
      state.dangSua = b.dataset.edit;
      state.suaText = null;
      state.suaVuaMo = true;
      loadThread(id);
    }));
    goc.querySelectorAll("[data-edit-cancel]").forEach((b) => b.addEventListener("click", () => {
      state.dangSua = null; state.suaText = null; loadThread(id);
    }));
    goc.querySelectorAll("[data-xem-goc]").forEach((b) => b.addEventListener("click", () => {
      state.xemGoc = state.xemGoc === b.dataset.xemGoc ? null : b.dataset.xemGoc;
      loadThread(id);
    }));
    goc.querySelectorAll("[data-approve]").forEach((b) =>
      b.addEventListener("click", async () => {
        const mid = b.dataset.approve;
        const coSua = state.dangSua === mid;
        const gui = (xac_nhan) => api("/messages/" + mid + "/approve", {
          method: "POST",
          body: coSua ? JSON.stringify({ noi_dung: state.suaText || "", xac_nhan }) : undefined,
        });
        try {
          let r;
          try {
            r = await gui(false);
          } catch (e) {
            const ct = e.chi_tiet;
            if (!ct || !ct.can_xac_nhan) throw e;
            const dong_y = confirm(
              "Nội dung có cụm bị cấm trong quảng cáo mỹ phẩm:\n\n    "
              + (ct.cum || []).join(", ")
            + "\n\nVẫn gửi? Lần bỏ qua này sẽ vào nhật ký."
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
  };
  daDoiTin.forEach(ganTin);

  if (daDoiHead) {
    const openContact = $("#open-contact");
    if (openContact) openContact.addEventListener("click", () => {
      if (state.toiQuyen && !state.toiQuyen.has("khach.doc")) return;
      openCustomer(openContact.dataset.contact);
    });
  }

  if (daDoiForm) {
    const nutKem = $("[data-dinhkem]");
    const oTep = $("#tep-dinhkem");
    if (nutKem && oTep) {
      nutKem.addEventListener("click", () => oTep.click());
      oTep.addEventListener("change", async () => {
        const f = oTep.files && oTep.files[0];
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
          const oChu = $('#replyform [name="text"]');
          if (oChu && oChu.value.trim()) fd.append("chu_thich", oChu.value.trim());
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
        const laGhiChu = dangGhiChu(id);
        try {
          const r = await guiTuKhungSoan(id, text, laGhiChu);
          if (laGhiChu) toast("Đã lưu ghi chú nội bộ — khách không thấy.");
          else toast(r.ok ? "Đang gửi cho khách — xem trạng thái dưới tin." : "Không gửi được: " + r.detail, !r.ok);
          ev.target.reset();
          if (state.nhapTheoHoiThoai) {
            delete state.nhapTheoHoiThoai[laGhiChu ? `${id}:ghichu` : String(id)];
          }
          refresh();
        } catch (e) { toast(e.message, true); }
      });
    }
  }
}

document.addEventListener("click", async (ev) => {
  if (ev.target.closest("#btn-convo-back")) {
    if (typeof donTaoXacNhanChuyenHT === "function" && !(await donTaoXacNhanChuyenHT(null))) return;
    const daMo = Boolean(state.openConv || state.mobileViewingChat);
    state.openConv = null;
    state.mobileViewingChat = false;
    state.moChiTietHT = null;
    $(".convo")?.classList.remove("is-chat-active");
    $$("#convlist .row.is-on").forEach((r) => r.classList.remove("is-on"));
    const cd = $("#convdetail");
    if (cd) {
      delete cd.dataset.convId;
      delete cd.dataset.headSig;
      delete cd.dataset.formSig;
      cd.innerHTML = '<p class="empty">Chọn một hội thoại ở cột bên trái để xem chi tiết.</p>';
    }
    if (daMo && typeof _dongNganHoacQuayLai === "function") _dongNganHoacQuayLai("#/hoithoai");
  }
});

