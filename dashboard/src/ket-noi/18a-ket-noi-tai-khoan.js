/* ---------------- danh sách tài khoản kênh (bảng hợp nhất — KN-01) ----------------
 *
 * Tách khỏi 10-vong-lam-moi.js (quá 1000 dòng).
 *
 * BẢNG QUẢN LÝ TẬP TRUNG (KN-01, UX-08-02, UX-20-02)
 * --------------------------------------------------
 * Thay bố cục card dài lặp theo từng nền tảng bằng MỘT bảng tài khoản thống
 * nhất: Tên tài khoản · Kênh · Trạng thái · Thao tác (⋮). Trạng thái luôn đọc
 * từ sức khoẻ thật của máy chủ (`suc-khoe-tong`); các nhóm quản lý, webhook và
 * khả năng nền tảng nằm gọn trong cửa sổ Chi tiết & Quản lý tài khoản.
 */

/* Số tài khoản hiện sẵn trong bảng trước khi thu gọn. Một tài khoản Meta có
 * thể nối hàng chục Trang; thu gọn giúp bảng không dài vô tận mà vẫn mở/đóng
 * lại được hai chiều. */
const SO_HIEN_SAN = 10;

const KENH_META = ["facebook", "instagram", "whatsapp"];
const KENH_KET_NOI = ["zalo_personal", "zalo_oa", "facebook", "instagram", "whatsapp", "webchat", "telegram"];
/* Adapter cũ đã gỡ khỏi mã nguồn ở TECH-04 — không cho phép kích hoạt lại. */
const KN_ADAPTER_DA_GO = new Set(["zalocrm", "chatwoot"]);

function knLaLegacyDaGo(account) {
  return Boolean(account && KN_ADAPTER_DA_GO.has(String(account.channel || "").toLowerCase()));
}

function knLaPhongThu(account) {
  return Boolean(account && (
    String(account.channel || "").toLowerCase() === "phong_thu"
    || String(account.external_account_id || "").toLowerCase() === "phong-thu"
  ));
}

/*
 * URL callback theo KÊNH, không theo từng tài khoản.
 * Meta chỉ cho khai MỘT callback URL cho mỗi app (`/webhook/native/meta`).
 */
function callbackTheoKenh(channel) {
  if (KENH_META.includes(channel)) return `${goc_cong_khai()}/webhook/native/meta`;
  if (channel === "zalo_personal") return `${goc_cong_khai()}/webhook/native/zalo-personal`;
  return "";
}

function connectionCallback(account) {
  if (KENH_META.includes(account.channel)) return "";
  if (account.channel === "zalo_oa") {
    return `${goc_cong_khai()}/webhook/native/zalo-oa/${account.id}`;
  }
  return callbackTheoKenh(account.channel);
}

/* Thứ tự hiện tài khoản trong bảng. Số nhỏ lên trên: đang chạy -> đang lỗi/mất
 * kết nối -> chờ xác minh -> tạm ngắt -> adapter cũ đã gỡ. */
const UU_TIEN_TRANG_THAI = {
  active: 0, degraded: 1, reauth_required: 2, pending: 3, disabled: 4,
};

const ACCOUNT_STATUS_LABEL = {
  pending: "Chờ xác minh", active: "Sẵn sàng", degraded: "Gián đoạn",
  reauth_required: "Cần đăng nhập lại", disabled: "Đã tạm ngắt",
};

const KN_TT_TAM = {
  active: "hoat_dong", pending: "chua_ket_noi", degraded: "loi",
  reauth_required: "can_xac_thuc", disabled: "tam_ngat",
};

const KN_THU_TU_TOM_TAT = ["hoat_dong", "loi", "can_xac_thuc", "chua_ket_noi", "tam_ngat"];
const KN_NHAN_TT_MAC_DINH = {
  hoat_dong: "Hoạt động", chua_ket_noi: "Chưa kết nối", tam_ngat: "Tạm ngắt",
  can_xac_thuc: "Cần xác thực lại", loi: "Lỗi",
};

function htmlToken(token) {
  return `<code class="token-hien">${esc(token)}</code>`
    + '<button type="button" class="btn btn--sm" data-copytoken>Chép</button>';
}

function oTokenDaHien(kenh) {
  const t = (state.tokenHien || {})[kenh];
  if (!t) return "";
  if (Date.now() > t.het) { delete state.tokenHien[kenh]; return ""; }
  return htmlToken(t.token);
}

document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-copytoken]");
  if (!b) return;
  const chuoi = b.closest(".token-slot")?.querySelector(".token-hien")?.textContent || "";
  try {
    await navigator.clipboard.writeText(chuoi);
    toast("Đã chép. Dán vào ô \"Xác minh mã\" bên Meta.");
  } catch {
    toast("Không chép tự động được. Bôi đen chuỗi rồi chép tay.", true);
  }
});

/* Bảng DỰ PHÒNG cho máy chủ cũ chưa gửi `giai_thich`. Nó không biết kênh, nên
 * không được nói điều chỉ đúng cho một kênh: câu "kiểm tra dịch vụ trung gian
 * (sidecar)" từng hiện cho cả Telegram, kênh không có sidecar nào. */
const GOI_Y_LOI = {
  "provider.unreachable": "Không liên lạc được với nền tảng — đợi ít phút rồi bấm Kiểm tra kết nối lại.",
  "provider.unauthorized": "Nền tảng từ chối thông tin đăng nhập — token sai hoặc đã hết hạn, hãy kết nối lại.",
  "provider.rejected": "Nền tảng từ chối yêu cầu — xem lý do ở trên.",
  "provider.invalid_response": "Nền tảng trả về dữ liệu không đọc được — thử lại sau ít phút.",
  "provider.token_expired": "Token đã hết hạn — đăng nhập lại để gia hạn.",
  "provider.not_connected": "Tài khoản chưa kết nối phiên — chờ hệ thống tự khôi phục hoặc xác thực lại nếu phiên đã hết.",
};

/* Lời của MÁY CHỦ trước (`giai_thich` — nó biết kênh nên chỉ đúng việc cần
 * làm), bảng trên chỉ dùng khi máy chủ không gửi. Mã đứng CUỐI cho người hỗ trợ. */
function lyDoKetNoi(kq) {
  const ma = kq && kq.code;
  const tho = (kq && kq.detail && kq.detail.ly_do) || "";
  /* Adapter không kèm lời nào thì lý do chỉ là chính cái mã — đừng lặp lại nó. */
  const ly_do = tho && tho !== ma ? tho : "";
  const g = kq && kq.giai_thich;
  /* Lý do do chính máy chủ viết đã mở đầu bằng tiêu đề thì nó tự đủ — ghép
   * thêm là một câu nói hai lần. Cùng luật với `cau_cho_nguoi` ở máy chủ. */
  const tuDu = Boolean(g && g.tieu_de && ly_do.toLowerCase().startsWith(g.tieu_de.toLowerCase()));
  const cau = tuDu ? ly_do : (g && g.tieu_de
    ? `${g.tieu_de}${ly_do ? ` (${ly_do})` : ""}${g.cach_sua ? ` — ${g.cach_sua}` : ""}`
    : ([GOI_Y_LOI[ma], ly_do].filter(Boolean).join(" — ") || "Nền tảng chưa xác nhận kết nối."));
  return ma ? `${cau} (mã: ${ma})` : cau;
}

/* ---------------- trạng thái mở/đóng `<details>` sống qua vòng làm mới ---------------- */
function knMo(khoa, macDinh = false) {
  const m = (state.knMo || {})[khoa];
  return (m === undefined ? macDinh : m) ? " open" : "";
}
document.addEventListener("toggle", (e) => {
  const d = e.target;
  if (!(d instanceof HTMLDetailsElement) || !d.dataset.knMo) return;
  state.knMo = state.knMo || {};
  state.knMo[d.dataset.knMo] = d.open;
}, true);

function knTrangThai(account) {
  const h = (state.knSucKhoe || {})[account.id];
  if (h && h.trang_thai) return h;
  const tt = KN_TT_TAM[account.status] || "loi";
  return {
    trang_thai: tt,
    nhan_trang_thai: (state.knNhanTT || {})[tt] || KN_NHAN_TT_MAC_DINH[tt] || tt,
    viec: account.ly_do_hong || "",
    hanh_dong: "",
    canh_bao: false,
    giai_thich: null,
  };
}

/* Chỉ hiện nút Quét QR cho Zalo cá nhân khi thực sự cần xác thực lại
 * (`can_xac_thuc`) hoặc chưa từng đăng nhập (`chua_ket_noi`). Không hiện khi
 * mất kết nối Sidecar, mất mạng đang nối lại, lỗi chưa xác định hay đã tạm ngắt. */
function knCanQuetQrZalo(account, h) {
  if (!account || account.channel !== "zalo_personal" || account.status === "disabled") return false;
  const tt = h && h.trang_thai;
  return tt === "can_xac_thuc" || tt === "chua_ket_noi";
}

function knPillTT(h) {
  const lop = h.trang_thai === "loi" && h.muc === "vang" ? "canh-bao" : h.trang_thai;
  return `<span class="knh-tt knh-tt--${esc(lop)}">${esc(h.nhan_trang_thai)}</span>${
    h.canh_bao ? ' <span class="knh-tt knh-tt--canh-bao">Cần để ý</span>' : ""}`;
}

function knBadgeKenh(account) {
  if (knLaLegacyDaGo(account)) {
    return '<span class="src src--plain" title="Adapter cũ đã ngừng hỗ trợ">Kênh cũ</span>';
  }
  return srcBadge(account.channel);
}

function knViecDeDoc(h) {
  const g = h.giai_thich;
  if (g && g.ly_do_goc && String(h.viec || "").trim() === g.ly_do_goc) return "";
  return h.viec || "";
}

function knLoiDeDoc(g) {
  if (!g) return "";
  return `<div class="knh-loi" role="note"><b>${esc(g.tieu_de)}</b>
    <span><em>Nguyên nhân:</em> ${esc(g.nguyen_nhan)}</span>
    <span><em>Cách xử lý:</em> ${esc(g.cach_sua)}</span></div>`;
}

/* Lời giải thích nằm trong ⓘ (title); chỉ nhóm NGUY HIỂM giữ dòng chữ nhìn
 * thấy — năm dòng xám dưới năm nhóm là năm dòng người ta thôi đọc. */
function knNhomNut(ten, ghi, nut, nguyHiem = false) {
  if (!nut.trim()) return "";
  return `<div class="knh-nhom${nguyHiem ? " knh-nhom--nguy" : ""}">
    <div class="knh-nhom__dau"><span class="knh-nhom__ten">${esc(ten)}</span>${nguyHiem ? ""
      : `<span class="i-goi-y" tabindex="0" role="img" aria-label="${esc(ghi)}" title="${esc(ghi)}">i</span>`}</div>
    <div class="knh-nhom__nut">${nut}</div>
    ${nguyHiem ? `<p class="knh-nhom__ghi">${esc(ghi)}</p>` : ""}</div>`;
}

/* "Khả năng được nền tảng hỗ trợ" — đặt trong chi tiết tài khoản thay vì lặp
 * lại trên từng card; luôn ghi rõ đây là khả năng nền tảng, không phải trạng thái. */
function knKhaNang(p) {
  if (!p || !p.kha_nang || !p.kha_nang.length) return "";
  const co = p.kha_nang.filter((k) => k.co).length;
  return `<details class="knh-khanang" data-kn-mo="kn:${esc(p.ma)}"${knMo("kn:" + p.ma)}>
    <summary>Khả năng được nền tảng hỗ trợ <span class="hint">${co}/${p.kha_nang.length}</span></summary>
    <p class="knh-ghi">Khả năng của nền tảng, KHÔNG phải trạng thái tài khoản.</p>
    <ul class="knh-khanang__ds">${p.kha_nang.map((k) => `<li class="${k.co ? "is-co" : "is-khong"}"
      aria-label="${esc(k.nhan)}: ${k.co ? "có" : "chưa hỗ trợ"}"><span aria-hidden="true">${k.co ? "✓" : "—"}</span> ${esc(k.nhan)}</li>`).join("")}</ul>
  </details>`;
}

function knNangCaoTaiKhoan(account, h, t, p) {
  const g = h.giai_thich;
  const callback = connectionCallback(account) || callbackTheoKenh(account.channel);
  const wh = p && p.webhook;
  const meta = KENH_META.includes(account.channel);
  const suaKenh = typeof coQuyen !== "function" || coQuyen("kenh.sua");
  /* Kênh đang dùng ứng dụng của nhà cung cấp dịch vụ (qua cổng nền tảng): địa
   * chỉ webhook của ứng dụng là của CỔNG. In "Callback URL" theo tên miền cửa
   * hàng kèm nút "Xem verify token" là mời chủ cửa hàng đi khai lại webhook
   * của ứng dụng chung — làm thật thì cắt tin của mọi cửa hàng khác.
   * WhatsApp KHÔNG dùng chung được: nó vẫn tự khai, nên vẫn thấy đủ. */
  const nhomCong = ["facebook", "instagram"].includes(account.channel) ? "meta"
    : (account.channel === "zalo_oa" ? "zalo_oa" : "");
  const quaCong = Boolean(nhomCong && (state.knQuaCong || {})[nhomCong]);
  const dong = [
    ["Mã trạng thái", `<code>${esc(account.status)}</code> (${esc(ACCOUNT_STATUS_LABEL[account.status] || account.status)})`],
    g ? ["Mã lỗi", `<code>${esc(g.ma)}</code>`] : null,
    /* Lý do chỉ là chính cái mã thì nền tảng chưa nói gì — đừng gán lời cho nó. */
    g && g.ly_do_goc && g.ly_do_goc !== g.ma ? ["Lý do gốc từ nền tảng", esc(g.ly_do_goc)] : null,
    ["ID trên nền tảng", esc(account.external_account_id || "chưa có")],
    quaCong ? ["Webhook", "Do nhà cung cấp dịch vụ quản lý — cửa hàng không khai địa chỉ webhook hay verify token cho kênh này."] : null,
    callback && !quaCong ? ["Callback URL", `<code class="callback">${esc(callback)}</code>`] : null,
    t && t.url_webhook && t.url_webhook !== callback && !quaCong ? ["Webhook", `<code class="callback">${esc(t.url_webhook)}</code>`] : null,
    wh && wh.xac_minh && !quaCong ? ["Xác minh webhook", esc(wh.xac_minh)] : null,
    wh && (wh.su_kien || []).length ? ["Sự kiện", esc((wh.su_kien || []).join(", "))] : null,
    t ? ["Xác minh gần nhất", t.kiem ? `${esc(knttLuc(t.kiem.luc))} · <code>${esc(t.kiem.code || "")}</code>${
      t.kiem.ly_do && t.kiem.ly_do !== t.kiem.code ? " — " + esc(t.kiem.ly_do) : ""}` : "Chưa xác minh lần nào."] : null,
    t ? ["Webhook nhận vào", knttThongKe(t.webhook)] : (wh ? ["Webhook của kênh", knttThongKe(wh.thong_ke)] : null),
  ].filter(Boolean);
  const lsWh = (state.knLsWh || {})[account.id] || "";
  return `<details class="knh-nangcao" data-kn-mo="nc:${esc(account.id)}"${knMo("nc:" + account.id)}>
    <summary>Chi tiết nâng cao &amp; webhook</summary>
    <dl class="knh-dl">${dong.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>
    ${meta && suaKenh && !quaCong ? `<div class="rowbtns"><button type="button" class="btn btn--sm" data-verifytoken-kenh="${esc(account.id)}">Xem verify token</button></div>
      <div class="token-slot" data-tokenslot-kenh="${esc(account.channel)}">${oTokenDaHien(account.channel)}</div>` : ""}
    ${t ? `<div class="rowbtns"><button type="button" class="btn btn--sm btn--ghost" data-kntt-lstk="${esc(account.id)}">Lịch sử webhook</button></div>
      <div class="kntt-lstk">${lsWh}</div>` : ""}
  </details>`;
}

/* Mục trong menu ba chấm (⋮) — lọc theo nền tảng, trạng thái, legacy và quyền. */
function knMenuMuc(account, h) {
  const _q = (q) => (typeof coQuyen === "function" ? coQuyen(q) : true);
  const tt = h.trang_thai;
  const tat = account.status === "disabled";
  const laLegacyDaGo = knLaLegacyDaGo(account);
  const suaKenh = _q("kenh.sua");
  const noiKenh = _q("kenh.noi");
  const dieuKhienAi = _q("agent.dieu_khien");
  const dn = state.knDangNhap || {};
  const muc = [];

  muc.push(`<button type="button" role="menuitem" class="kn-menu__muc" data-kn-chitiet="${esc(account.id)}">Xem chi tiết &amp; quản lý</button>`);
  if (suaKenh && !tat && !laLegacyDaGo) {
    muc.push(`<button type="button" role="menuitem" class="kn-menu__muc" data-verify="${esc(account.id)}">Kiểm tra kết nối</button>`);
  }
  if (noiKenh && knCanQuetQrZalo(account, h)) {
    muc.push(`<button type="button" role="menuitem" class="kn-menu__muc" data-qr="${esc(account.id)}" data-dang-chay="${account.status === "active" ? "1" : "0"}">Quét QR</button>`);
  }
  if (suaKenh && account.channel === "telegram") {
    muc.push(`<button type="button" role="menuitem" class="kn-menu__muc" data-kn-doi-token="${esc(account.id)}">Dán bot token mới</button>`);
  }
  /* WhatsApp nối bằng token DÁN TAY: "Kết nối lại Meta" (đăng nhập Facebook)
   * không cấp token cho nó — bấm xong vẫn đỏ, không còn nút nào khác để thử. */
  if (suaKenh && !laLegacyDaGo && account.channel === "whatsapp") {
    muc.push(`<button type="button" role="menuitem" class="kn-menu__muc" data-kn-doi-khoa-wa="${esc(account.id)}">Dán lại access token</button>`);
  }
  if (suaKenh && !laLegacyDaGo && ["loi", "can_xac_thuc"].includes(tt)) {
    if (["facebook", "instagram"].includes(account.channel) && dn.meta) {
      muc.push(`<button type="button" role="menuitem" class="kn-menu__muc" data-kn-ket-noi-lai="meta">Kết nối lại Meta</button>`);
    } else if (account.channel === "zalo_oa" && dn.zalo_oa) {
      muc.push(`<button type="button" role="menuitem" class="kn-menu__muc" data-kn-ket-noi-lai="zalo_oa">Kết nối lại Zalo OA</button>`);
    }
  }
  if (suaKenh && ["facebook", "instagram"].includes(account.channel) && account.status === "pending") {
    muc.push(`<button type="button" role="menuitem" class="kn-menu__muc" data-subwebhook="${esc(account.id)}">Bật nhận tin</button>`);
  }
  if (dieuKhienAi && !laLegacyDaGo) {
    muc.push(`<button type="button" role="menuitem" class="kn-menu__muc" data-agentbat="${esc(account.id)}" data-bat="${account.agent_bat === false ? "1" : "0"}">${account.agent_bat === false ? "Bật AI cho kênh" : "Tắt AI cho kênh"}</button>`);
  }
  muc.push(`<button type="button" role="menuitem" class="kn-menu__muc" data-kn-dtg="${esc(account.id)}">Xem dòng thời gian</button>`);
  if (suaKenh) {
    if (tat) {
      if (!laLegacyDaGo && account.has_credentials !== false) {
        muc.push(`<button type="button" role="menuitem" class="kn-menu__muc" data-kn-lam="bat_lai" data-kn-id="${esc(account.id)}">Bật lại</button>`);
      }
    } else {
      muc.push(`<button type="button" role="menuitem" class="kn-menu__muc kn-menu__muc--nguy" data-disable="${esc(account.id)}" data-ten-tk="${esc(account.display_name)}">Tạm ngắt</button>`);
    }
  }
  return muc.join("");
}

/* Một dòng trong bảng tài khoản kết nối thống nhất (KN-01). */
function knDongTaiKhoan(account) {
  const h = knTrangThai(account);
  const tt = h.trang_thai;
  const laLegacy = Boolean(account.is_legacy) || knLaLegacyDaGo(account);
  const suCo = (tt !== "hoat_dong" && tt !== "tam_ngat") || h.canh_bao;
  const moTaSuCo = suCo
    ? (knViecDeDoc(h) || (h.giai_thich && h.giai_thich.tieu_de) || "")
    : "";
  return `<tr class="kn-bang__dong kn-bang__dong--${esc(tt)}" id="kn-tk-${esc(account.id)}">
    <td class="kn-bang__cot-ten">
      <div class="kn-bang__ten-hang">
        <button type="button" class="kn-bang__ten" data-kn-chitiet="${esc(account.id)}">${esc(account.display_name)}</button>
        ${account.agent_bat === false && !knLaLegacyDaGo(account)
          ? `<span class="knh-tt knh-tt--ai-tat" title="${esc(account.agent_tat_ly_do || "không ghi lý do")}">AI đang tắt</span>` : ""}
        ${laLegacy ? '<span class="tag tag--plain">Dữ liệu lịch sử</span>' : ""}
      </div>
      ${moTaSuCo ? `<p class="kn-bang__suco">${esc(moTaSuCo)}</p>` : ""}
    </td>
    <td>${knBadgeKenh(account)}</td>
    <td>${knPillTT(h)}</td>
    <td class="kn-bang__cot-tac">
      <div data-kn-menu>
        <button type="button" class="btn btn--sm btn--ghost kn-menu__nut" data-kn-menu-nut="${esc(account.id)}"
          aria-haspopup="menu" aria-expanded="false" aria-label="Thao tác cho ${esc(account.display_name)}">⋮</button>
        <div class="kn-menu__ds" role="menu" hidden>${knMenuMuc(account, h)}</div>
      </div>
    </td>
  </tr>`;
}

/* Nội dung cửa sổ Chi tiết & Quản lý tài khoản — giữ đủ các nhóm chức năng hiện có. */
function knChiTietTaiKhoan(account) {
  const _q = (q) => (typeof coQuyen === "function" ? coQuyen(q) : true);
  const h = knTrangThai(account);
  const tt = h.trang_thai;
  const t = (state.knttTk || {})[account.id];
  const p = ((state.knttKenh || {}).theoKenh || {})[account.channel];
  const tat = account.status === "disabled";
  const laLegacyDaGo = knLaLegacyDaGo(account);
  const suaKenh = _q("kenh.sua");
  const noiKenh = _q("kenh.noi");
  const dieuKhienAi = _q("agent.dieu_khien");
  const suaCauHinh = _q("cau_hinh.sua");
  const dn = state.knDangNhap || {};

  const fb = suaCauHinh && !laLegacyDaGo && t && t.an_binh_luan_co_sdt
    ? `<label class="field kntt-fb"><span>Tự ẩn bình luận có số điện thoại</span>
        <select data-kntt-fb="${esc(account.id)}">
          <option value="chung"${t.an_binh_luan_co_sdt.rieng ? "" : " selected"}>Theo cấu hình chung (đang ${
            t.an_binh_luan_co_sdt.chung === "bat" ? "bật" : "tắt"})</option>
          <option value="bat"${t.an_binh_luan_co_sdt.rieng === "bat" ? " selected" : ""}>Bật cho Trang này</option>
          <option value="tat"${t.an_binh_luan_co_sdt.rieng === "tat" ? " selected" : ""}>Tắt cho Trang này</option>
        </select></label>` : "";

  const nutKetNoi = laLegacyDaGo ? "" : [
    noiKenh && knCanQuetQrZalo(account, h)
      ? `<button type="button" class="btn btn--sm" data-qr="${esc(account.id)}" data-dang-chay="${account.status === "active" ? "1" : "0"}">Quét QR</button>` : "",
    suaKenh && ["facebook", "instagram"].includes(account.channel) && account.status === "pending"
      ? `<button type="button" class="btn btn--sm" data-subwebhook="${esc(account.id)}">Nhận tin</button>` : "",
    suaKenh && account.channel === "telegram"
      ? `<button type="button" class="btn btn--sm${["loi", "can_xac_thuc"].includes(tt) ? " btn--primary" : ""}" data-kn-doi-token="${esc(account.id)}">Dán bot token mới</button>` : "",
    suaKenh && account.channel === "whatsapp"
      ? `<button type="button" class="btn btn--sm${["loi", "can_xac_thuc"].includes(tt) ? " btn--primary" : ""}" data-kn-doi-khoa-wa="${esc(account.id)}">Dán lại access token</button>` : "",
    suaKenh && ["loi", "can_xac_thuc"].includes(tt) && ["facebook", "instagram"].includes(account.channel) && dn.meta
      ? '<button type="button" class="btn btn--sm btn--primary" data-kn-ket-noi-lai="meta">Kết nối lại Meta</button>' : "",
    suaKenh && ["loi", "can_xac_thuc"].includes(tt) && account.channel === "zalo_oa" && dn.zalo_oa
      ? '<button type="button" class="btn btn--sm btn--primary" data-kn-ket-noi-lai="zalo_oa">Kết nối lại Zalo OA</button>' : "",
  ].join("");

  const nutBatTat = tat
    ? (!laLegacyDaGo && account.has_credentials !== false
      ? `<button type="button" class="btn btn--sm" data-kn-lam="bat_lai" data-kn-id="${esc(account.id)}">Bật lại</button>` : "")
    : `<button type="button" class="btn btn--sm" data-disable="${esc(account.id)}" data-ten-tk="${esc(account.display_name)}">Tạm ngắt</button>`;

  const nhom = [
    knNhomNut("Kết nối", "Đăng nhập hoặc làm mới phiên với nền tảng.", nutKetNoi),
    knNhomNut("Kiểm tra", "Chỉ hỏi nền tảng và ghi kết quả — không đổi cấu hình.", [
      suaKenh && !tat && !laLegacyDaGo
        ? `<button type="button" class="btn btn--sm" data-verify="${esc(account.id)}">Kiểm tra kết nối</button>` : "",
      `<button type="button" class="btn btn--sm btn--ghost" data-health="${esc(account.id)}">Lần kiểm gần nhất</button>`,
      `<button type="button" class="btn btn--sm btn--ghost" data-kn-dtg="${esc(account.id)}">Dòng thời gian</button>`,
    ].join("")),
    dieuKhienAi && !laLegacyDaGo ? knNhomNut("Điều khiển AI", "Bật/tắt AI trả lời riêng tài khoản này. Tin khách vẫn vào, tắt thì chuyển cho người.", [
      `<button type="button" class="btn btn--sm" data-agentbat="${esc(account.id)}"
        data-bat="${account.agent_bat === false ? "1" : "0"}">${account.agent_bat === false ? "Bật AI" : "Tắt AI"}</button>`,
      hoSoAgent.ds.length ? `<select class="hsa-chon" data-hsagan="${esc(account.id)}"
        title="Hồ sơ agent trả lời kênh này" aria-label="Hồ sơ agent cho ${esc(account.display_name)}">
        <option value="">Hồ sơ mặc định</option>
        ${hoSoAgent.ds.map((x) => `<option value="${esc(x.id)}"${x.id === account.agent_ho_so_id ? " selected" : ""}>${esc(x.ten)}</option>`).join("")}
      </select>` : "",
    ].join("")) : "",
    fb ? knNhomNut("Tuỳ chọn Trang", "Áp dụng riêng cho Trang này.", fb) : "",
    suaKenh ? knNhomNut("Quản lý tài khoản", laLegacyDaGo
      ? "Tài khoản thuộc adapter cũ đã ngừng hỗ trợ — chỉ lưu giữ dữ liệu lịch sử, không thể kích hoạt lại."
      : "Tạm ngắt giữ dữ liệu; Xoá là vĩnh viễn, chỉ khi chưa có hội thoại.", [
      nutBatTat,
      `<button type="button" class="btn btn--sm btn--halt" data-xoa-tk="${esc(account.id)}"
        data-ten-tk="${esc(account.display_name)}">Xoá</button>`,
    ].join(""), true) : "",
  ].join("");

  return `<div class="kn-ct kn-ct--${esc(tt)}">
    <div>
      <h3 class="kn-hop__ten" id="knChiTietTieuDe">${esc(account.display_name)}</h3>
      <div class="kn-ct__meta">${knBadgeKenh(account)} ${knPillTT(h)}${account.agent_bat === false && !laLegacyDaGo
        ? ` <span class="knh-tt knh-tt--ai-tat" title="${esc(account.agent_tat_ly_do || "không ghi lý do")}">AI đang tắt</span>` : ""}</div>
    </div>
    ${laLegacyDaGo ? '<div class="knh-ghi-chu">Tài khoản thuộc adapter cũ đã bị loại bỏ — chỉ giữ để tra cứu lịch sử hội thoại, không thể kích hoạt lại.</div>' : ""}
    ${knViecDeDoc(h) && !laLegacyDaGo ? `<p class="row__sub kn-ct__viec">${esc(knViecDeDoc(h))}</p>` : ""}
    ${tt === "hoat_dong" && !h.canh_bao ? "" : knLoiDeDoc(h.giai_thich)}
    <div class="knh-nhom-ds">${nhom}</div>
    <div class="token-slot" data-tokenslot="${esc(account.id)}">${(state.sucKhoeKenh || {})[account.id] || ""}</div>
    <div class="kn-ct__nangcao">
      ${knNangCaoTaiKhoan(account, h, t, p)}
      ${knKhaNang(p)}
    </div>
  </div>`;
}

function knCapNhatTomTatBang(accounts) {
  const o = $("#kn-tk-tomtat");
  if (!o) return;
  const ds = accounts || [];
  if (!ds.length) {
    o.innerHTML = '<span class="kn-tomtat__tong">0 tài khoản</span>';
    return;
  }
  const dem = {};
  ds.forEach((a) => {
    const tt = knTrangThai(a).trang_thai;
    dem[tt] = (dem[tt] || 0) + 1;
  });
  const phan = KN_THU_TU_TOM_TAT.filter((tt) => dem[tt]).map((tt) => {
    const nhan = String((state.knNhanTT || {})[tt] || KN_NHAN_TT_MAC_DINH[tt] || tt).toLowerCase();
    return `<span class="kn-tomtat__muc kn-tomtat__muc--${esc(tt)}">${dem[tt]} ${esc(nhan)}</span>`;
  });
  o.innerHTML = `<span class="kn-tomtat__tong">${ds.length} tài khoản</span>${phan.join("")}`;
}

/* ---------------- mở/đóng menu ba chấm (⋮) & cửa sổ chi tiết ---------------- */
function knDongTatCaMenu(traFocus = false) {
  let nutCu = null;
  $$("[data-kn-menu-nut][aria-expanded='true']").forEach((nut) => {
    nutCu = nut;
    nut.setAttribute("aria-expanded", "false");
    const ds = nut.closest("[data-kn-menu]")?.querySelector(".kn-menu__ds");
    if (ds) ds.hidden = true;
  });
  if (traFocus && nutCu) nutCu.focus();
}

function knMoMenu(nut) {
  const ds = nut.closest("[data-kn-menu]")?.querySelector(".kn-menu__ds");
  if (!ds) return;
  const dangMo = nut.getAttribute("aria-expanded") === "true";
  knDongTatCaMenu(false);
  if (dangMo) return;
  nut.setAttribute("aria-expanded", "true");
  ds.hidden = false;
  /* Định vị fixed theo toạ độ nút ⋮ để không bao giờ bị cắt bởi `.bang-cuon`. */
  const r = nut.getBoundingClientRect();
  const w = ds.offsetWidth || 200;
  const h = ds.offsetHeight || 220;
  const left = Math.max(8, Math.min(window.innerWidth - w - 8, r.right - w));
  const xuongDuoc = r.bottom + 4 + h <= window.innerHeight - 8;
  const top = xuongDuoc ? (r.bottom + 4) : Math.max(8, r.top - h - 4);
  ds.style.left = `${Math.round(left)}px`;
  ds.style.top = `${Math.round(top)}px`;
  ds.querySelector("[role='menuitem']")?.focus();
}

function knChiTietDangMo() {
  const hop = $("#knChiTietHop");
  return Boolean(hop && !hop.classList.contains("is-off") && state.knChiTietId);
}

function knVeLaiChiTiet() {
  if (!knChiTietDangMo()) return;
  const tk = (state.knTaiKhoan || []).find((a) => a.id === state.knChiTietId);
  const o = $("#knChiTietNoiDung");
  if (!tk || !o) { knDongChiTiet(); return; }
  const html = knChiTietTaiKhoan(tk);
  if (o._knHtml === html) return;
  o._knHtml = html;
  o.innerHTML = html;
}

function knMoChiTietTaiKhoan(id) {
  knDongTatCaMenu(false);
  const tk = (state.knTaiKhoan || []).find((a) => a.id === id);
  const hop = $("#knChiTietHop");
  const o = $("#knChiTietNoiDung");
  if (!tk || !hop || !o) return;
  state.knChiTietId = id;
  const html = knChiTietTaiKhoan(tk);
  o._knHtml = html;
  o.innerHTML = html;
  hop.classList.remove("is-off");
  setTimeout(() => $("#knChiTietDong")?.focus(), 0);
}

function knDongChiTiet() {
  const hop = $("#knChiTietHop");
  if (!hop || hop.classList.contains("is-off")) return;
  const idCu = state.knChiTietId;
  state.knChiTietId = null;
  hop.classList.add("is-off");
  if (idCu) $(`#kn-tk-${idCu} .kn-bang__ten`)?.focus();
}

$("#knChiTietDong")?.addEventListener("click", () => knDongChiTiet());
$("#knChiTietHop")?.addEventListener("click", (e) => {
  if (e.target === e.currentTarget) knDongChiTiet();
});

document.addEventListener("click", (e) => {
  if (!e.target.closest("[data-kn-menu]")) knDongTatCaMenu(false);
});
window.addEventListener("resize", () => knDongTatCaMenu(false));
document.addEventListener("scroll", () => knDongTatCaMenu(false), true);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if ($("[data-kn-menu-nut][aria-expanded='true']")) {
      knDongTatCaMenu(true);
      return;
    }
    if ($("#congHoi") && !$("#congHoi").classList.contains("is-off")) return;
    if (knChiTietDangMo()) knDongChiTiet();
  }
});

/* ---------------- tải & dựng bảng tài khoản ---------------- */
async function loadKetNoi() {
  const suaKenh = typeof coQuyen !== "function" || coQuyen("kenh.sua");
  const nutThem = $("#connection-add-toggle");
  if (nutThem) nutThem.hidden = !suaKenh;

  const raw = await api("/channel-accounts");
  const items = raw.filter((a) => !knLaPhongThu(a));

  /* Sắp xếp ổn định: đang chạy -> lỗi/gián đoạn -> chờ xác minh -> tạm ngắt ->
   * adapter cũ đã gỡ; cùng nhóm thì theo tên tiếng Việt để không nhảy dòng mỗi 6s. */
  items.sort((a, b) => {
    const la = knLaLegacyDaGo(a) ? 1 : 0;
    const lb = knLaLegacyDaGo(b) ? 1 : 0;
    if (la !== lb) return la - lb;
    const ua = UU_TIEN_TRANG_THAI[a.status] ?? 9;
    const ub = UU_TIEN_TRANG_THAI[b.status] ?? 9;
    if (ua !== ub) return ua - ub;
    return String(a.display_name || "").localeCompare(String(b.display_name || ""), "vi");
  });

  state.knTaiKhoan = items;
  knCapNhatTomTatBang(items);

  const choMeta = items.filter((a) => ["facebook", "instagram"].includes(a.channel) && a.status === "pending");
  const viecChung = suaKenh && choMeta.length
    ? `<div class="kn-bang-chung"><span class="row__sub">${choMeta.length} Trang Meta chưa bật nhận tin.</span>
        <button type="button" class="btn btn--sm btn--go" data-subwebhook-all="meta">Nhận tin cho tất cả (${choMeta.length})</button></div>` : "";

  const moRong = Boolean(state.knBangMoRong);
  const html = items.length
    ? `${viecChung}
      <div class="bang-cuon kn-bang-boc${items.length > SO_HIEN_SAN && !moRong ? " is-thu-gon" : ""}" data-body="kn-bang">
        <table class="bang kn-bang" aria-label="Danh sách tài khoản kết nối">
          <thead><tr>
            <th>Tên tài khoản</th>
            <th>Kênh</th>
            <th>Trạng thái</th>
            <th class="kn-bang__cot-tac">Thao tác</th>
          </tr></thead>
          <tbody>${items.map(knDongTaiKhoan).join("")}</tbody>
        </table>
      </div>
      ${items.length > SO_HIEN_SAN ? `<button type="button" class="kn-bang__them" data-mo="kn-bang"
        data-them="Xem thêm ${items.length - SO_HIEN_SAN} tài khoản" data-bot="Thu gọn">
        ${moRong ? "Thu gọn" : `Xem thêm ${items.length - SO_HIEN_SAN} tài khoản`}</button>` : ""}`
    /* Màn hình đầu tiên của người mới: nút bắt đầu nằm NGAY GIỮA, kèm lời
       nói kênh nào nhanh nhất — không bắt họ đi tìm nút ở góc rồi tự đoán. */
    : (suaKenh
      ? `<div class="empty kn-trong">
          <p><b>Chưa có kênh nào được nối.</b></p>
          <p>Nhanh nhất là Telegram hoặc Web chat: khoảng hai phút, không chờ ai duyệt.</p>
          <button type="button" class="btn btn--primary" data-kn-mo-them>+ Nối kênh đầu tiên</button>
        </div>`
      : '<p class="empty">Chưa có tài khoản kênh nào.</p>');

  const luoi = $("#connectiongrid");
  if (!luoi) return;
  if (knChiTietDangMo()) knVeLaiChiTiet();
  if (luoi._knHtml === html) return;
  knDongTatCaMenu(false);
  luoi._knHtml = html;
  luoi.innerHTML = html;
}

/* ---------------- uỷ quyền thao tác chung cho cả bảng (⋮) & cửa sổ chi tiết ---------------- */
async function knXuLyClick(e) {
  const menuNut = e.target.closest("[data-kn-menu-nut]");
  if (menuNut) { knMoMenu(menuNut); return; }

  const chiTiet = e.target.closest("[data-kn-chitiet]");
  if (chiTiet) { knMoChiTietTaiKhoan(chiTiet.dataset.knChitiet); return; }

  const mo = e.target.closest("[data-mo]");
  if (mo) {
    const than = document.querySelector(`[data-body="${mo.dataset.mo}"]`);
    if (!than) return;
    const dangThuGon = than.classList.toggle("is-thu-gon");
    state.knBangMoRong = !dangThuGon;
    mo.textContent = dangThuGon ? mo.dataset.them : mo.dataset.bot;
    if (dangThuGon) than.scrollIntoView({ block: "nearest" });
    return;
  }

  /* Đóng menu ba chấm trước khi thực thi hành động chọn từ menu. */
  if (e.target.closest(".kn-menu__ds")) knDongTatCaMenu(false);

  const lam = e.target.closest("[data-kn-lam]");
  if (lam) { await knLam(lam); return; }

  const noiLai = e.target.closest("[data-kn-ket-noi-lai]");
  if (noiLai) {
    knDongChiTiet();
    /* Gọi thẳng, KHÔNG await gì trước: cửa sổ đăng nhập phải mở ngay trong
     * cú bấm này (xem `knBatDauOAuth`). */
    const kq = await knBatDauOAuth(noiLai.dataset.knKetNoiLai);
    if (!kq.ok) toast(kq.tin, true);
    return;
  }

  const doiKhoaWa = e.target.closest("[data-kn-doi-khoa-wa]");
  if (doiKhoaWa) {
    knDongChiTiet();
    try { await knDoiKhoaWhatsApp(doiKhoaWa.dataset.knDoiKhoaWa); }
    catch (err) { toast(err.message, true); }
    return;
  }

  const doiToken = e.target.closest("[data-kn-doi-token]");
  if (doiToken) {
    knDongChiTiet();
    try { await knDoiTokenTelegram(doiToken.dataset.knDoiToken); }
    catch (err) { toast(err.message, true); }
    return;
  }

  const dtg = e.target.closest("[data-kn-dtg]");
  if (dtg) { knDongChiTiet(); knMoDongThoiGian(dtg.dataset.knDtg); return; }

  const verify = e.target.closest("[data-verify]");
  if (verify) {
    verify.disabled = true;
    try {
      const result = await api(`/channel-accounts/${verify.dataset.verify}/verify`, { method: "POST" });
      toast(result.ok ? "Kết nối tốt — nền tảng đã xác nhận tài khoản."
        : `Chưa xác minh được: ${lyDoKetNoi(result)}`, !result.ok);
      await loadSucKhoeKenh();
      await loadKetNoi();
    } catch (err) { toast(err.message, true); }
    finally { verify.disabled = false; }
    return;
  }

  const health = e.target.closest("[data-health]");
  if (health) { await kenhSucKhoe(health); return; }

  const disable = e.target.closest("[data-disable]");
  if (disable) {
    const ten = disable.dataset.tenTk || "tài khoản này";
    const ok = await hoiHop({
      tieu_de: `Tạm ngắt “${ten}”?`,
      phu: "Tài khoản ngừng nhận và gửi tin cho tới khi bật lại — tin khách gửi trong lúc ngắt KHÔNG vào hệ thống. Lịch sử hội thoại và thông tin đăng nhập vẫn giữ nguyên.",
      nut: "Tạm ngắt", nguy_hiem: true,
    });
    if (!ok) return;
    try {
      await api(`/channel-accounts/${disable.dataset.disable}/disable`, { method: "POST" });
      toast("Đã tạm ngắt tài khoản.");
      await loadSucKhoeKenh();
      await loadKetNoi();
    } catch (err) { toast(err.message, true); }
    return;
  }

  const agentBat = e.target.closest("[data-agentbat]");
  if (agentBat) {
    const bat = agentBat.dataset.bat === "1";
    let ly_do = "";
    if (!bat) {
      const d = await hoiHop({
        tieu_de: "Tắt AI cho tài khoản này",
        phu: "Tin khách vẫn vào và vẫn chuyển cho người — hệ thống tự tạo một công việc cho mỗi hội thoại.",
        truong: [{
          name: "ly_do", label: "Lý do", hint: "hiện trên dòng tài khoản và trong nhật ký",
          placeholder: "Ví dụ: Trang không phải shop mỹ phẩm", maxlength: 300,
        }],
        nut: "Tắt AI", nguy_hiem: true,
      });
      if (!d) return;
      ly_do = d.ly_do || "";
    }
    try {
      const d = await api(`/channel-accounts/${agentBat.dataset.agentbat}/agent`, {
        method: "POST", body: JSON.stringify({ bat, ly_do }),
      });
      toast(d.agent_bat
        ? `AI đã bật lại cho “${d.display_name}”.`
        : `AI đã tắt cho “${d.display_name}”. Tin khách vẫn vào và chuyển cho người.`);
      await loadKetNoi();
    } catch (err) { toast(err.message, true); }
    return;
  }

  const xoaTk = e.target.closest("[data-xoa-tk]");
  if (xoaTk) {
    const id = xoaTk.dataset.xoaTk;
    const ten = xoaTk.dataset.tenTk || "tài khoản này";
    let truoc;
    try {
      truoc = await api("/channel-accounts/" + id + "/co-xoa-duoc");
    } catch (err) { toast(err.message, true); return; }
    if (!truoc.xoa_duoc) {
      await hoiHop({
        tieu_de: `Không xoá được “${ten}”`,
        phu: `Còn ${truoc.dang_giu.join(", ")}. Lịch sử khách không bị xoá theo tài khoản — đó là bằng chứng của cửa hàng. Dùng “Tạm ngắt” để ngừng kênh mà vẫn giữ dữ liệu.`,
        nut: "Đã hiểu",
      });
      return;
    }
    const ok = await hoiHop({
      tieu_de: `Xoá vĩnh viễn “${ten}”?`,
      phu: "Thông tin đăng nhập đã lưu bị xoá theo và KHÔNG khôi phục được; muốn dùng lại phải nối lại từ đầu. Tài khoản này chưa có hội thoại nào nên không mất lịch sử. Chỉ muốn dừng tạm thời thì dùng “Tạm ngắt”.",
      nut: "Xoá vĩnh viễn", nguy_hiem: true,
    });
    if (!ok) return;
    try {
      await api("/channel-accounts/" + id, { method: "DELETE" });
      toast("Đã xoá \"" + ten + "\"");
      knDongChiTiet();
      await loadSucKhoeKenh();
      await loadKetNoi();
    } catch (err) { toast(err.message, true); }
    return;
  }

  const qr = e.target.closest("[data-qr]");
  if (qr) {
    if (qr.dataset.dangChay === "1" && !(await hoiHop({
      tieu_de: "Quét lại mã QR?",
      phu: "Tài khoản đang hoạt động. Quét lại sẽ đăng nhập lại phiên Zalo; trong lúc chờ quét, tin có thể gián đoạn vài phút.",
      nut: "Quét lại",
    }))) return;
    quetQR(qr.dataset.qr);
    return;
  }

  const subAll = e.target.closest("[data-subwebhook-all]");
  if (subAll) {
    const kenh = subAll.dataset.subwebhookAll;
    const cho = (await api("/channel-accounts")).filter((a) =>
      (kenh === "meta" ? ["facebook", "instagram"].includes(a.channel) : a.channel === kenh)
      && a.status === "pending");
    if (!cho.length) { toast("Không còn Trang nào chờ."); return; }
    subAll.disabled = true;
    const chuCu = subAll.textContent;
    const hong = [];
    let xong = 0;
    for (const [i, tk] of cho.entries()) {
      subAll.textContent = `Đang đăng ký ${i + 1}/${cho.length}...`;
      try {
        await api(`/channel-accounts/${tk.id}/dang-ky-webhook`, { method: "POST" });
        xong += 1;
      } catch (err) {
        hong.push(`${tk.display_name}: ${err.message}`);
      }
    }
    subAll.disabled = false;
    subAll.textContent = chuCu;
    if (hong.length) {
      toast(`${xong} Trang đã đăng ký. ${hong.length} Trang HỎNG — xem mục Nhật ký.`, true);
      console.warn("Trang đăng ký webhook thất bại:", hong);
    } else {
      toast(`${xong} Trang đã đăng ký webhook — tin khách sẽ về từ giờ.`);
    }
    await loadSucKhoeKenh();
    await loadKetNoi();
    return;
  }

  const subOne = e.target.closest("[data-subwebhook]");
  if (subOne) {
    subOne.disabled = true;
    const chu = subOne.textContent;
    subOne.textContent = "Đang đăng ký...";
    try {
      const r = await api(`/channel-accounts/${subOne.dataset.subwebhook}/dang-ky-webhook`, { method: "POST" });
      toast(`${r.trang} đã đăng ký webhook — tin khách sẽ về từ giờ.`);
      await loadSucKhoeKenh();
      await loadKetNoi();
    } catch (err) { toast(err.message, true); }
    finally { subOne.disabled = false; subOne.textContent = chu; }
    return;
  }

  const vt = e.target.closest("[data-verifytoken], [data-verifytoken-kenh]");
  if (vt) {
    const id = vt.dataset.verifytoken || vt.dataset.verifytokenKenh;
    const cho = vt.dataset.verifytokenKenh
      ? vt.closest(".kn-ct")?.querySelector("[data-tokenslot-kenh]")
      : document.querySelector(`[data-tokenslot="${id}"]`);
    vt.disabled = true;
    try {
      const r = await api(`/channel-accounts/${id}/verify-token`);
      const kenh = cho && cho.dataset.tokenslotKenh;
      if (kenh) {
        state.tokenHien = state.tokenHien || {};
        state.tokenHien[kenh] = { token: r.verify_token, het: Date.now() + 60000 };
        cho.innerHTML = oTokenDaHien(kenh);
      } else if (cho) {
        cho.innerHTML = htmlToken(r.verify_token);
      }
    } catch (err) { toast(err.message, true); }
    finally { vt.disabled = false; }
    return;
  }

  const ls = e.target.closest("[data-kntt-lstk]");
  if (ls) {
    ls.disabled = true;
    try {
      const html = knttBangWebhook(await api(`/ket-noi/webhook?account_id=${encodeURIComponent(ls.dataset.knttLstk)}`));
      state.knLsWh = state.knLsWh || {};
      state.knLsWh[ls.dataset.knttLstk] = html;
      const o = ls.closest(".knh-nangcao")?.querySelector(".kntt-lstk");
      if (o) o.innerHTML = html;
    } catch (err) { toast(err.message, true); }
    finally { ls.disabled = false; }
  }
}

async function knXuLyChange(e) {
  const hs = e.target.closest("[data-hsagan]");
  if (hs) {
    try {
      const d = await api(`/channel-accounts/${hs.dataset.hsagan}/ho-so-agent`, {
        method: "PUT",
        body: JSON.stringify({ ho_so_id: hs.value || null }),
      });
      toast(d.ho_so_id
        ? `“${d.display_name}” dùng hồ sơ ${hs.options[hs.selectedIndex].text}.`
        : `“${d.display_name}” quay về cấu hình mặc định.`);
      await loadKetNoi();
    } catch (err) { toast(err.message, true); loadKetNoi(); }
    return;
  }
  const fb = e.target.closest("[data-kntt-fb]");
  if (fb) {
    try {
      await api(`/ket-noi/kenh/${fb.dataset.knttFb}/tuy-chon`, {
        method: "PUT", body: JSON.stringify({ an_binh_luan_co_sdt: fb.value }),
      });
      toast("Đã lưu tuỳ chọn ẩn bình luận cho Trang này");
      const tk = (state.knttTk || {})[fb.dataset.knttFb];
      if (tk && tk.an_binh_luan_co_sdt) tk.an_binh_luan_co_sdt.rieng = fb.value === "chung" ? null : fb.value;
    } catch (err) { toast(err.message, true); }
  }
}

/* Hỗ trợ bàn phím trong menu ba chấm (mũi tên lên/xuống). */
$("#connectiongrid")?.addEventListener("keydown", (e) => {
  const ds = e.target.closest(".kn-menu__ds");
  if (!ds || !["ArrowDown", "ArrowUp"].includes(e.key)) return;
  e.preventDefault();
  const nutDs = $$("[role='menuitem']", ds);
  const idx = nutDs.indexOf(document.activeElement);
  const buoc = e.key === "ArrowDown" ? 1 : nutDs.length - 1;
  nutDs[(idx + buoc) % nutDs.length]?.focus();
});

$("#connectiongrid")?.addEventListener("click", knXuLyClick);
$("#connectiongrid")?.addEventListener("change", knXuLyChange);
$("#knChiTietHop")?.addEventListener("click", knXuLyClick);
$("#knChiTietHop")?.addEventListener("change", knXuLyChange);
