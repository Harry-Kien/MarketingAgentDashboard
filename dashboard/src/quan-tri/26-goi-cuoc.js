/* ---------------- Gói cước: mức đã dùng và hạn ----------------
 *
 * Gắn qua `GAN_TAB['ht-goi-cuoc']` (khe trong tab Sức khoẻ hệ thống), kèm dải
 * nhắc `#goi-nhac` trên mọi màn khi gói sắp hết hoặc đã hết hạn. Hạn chỉ nằm
 * trong tab Hệ thống thì không ai thấy cho tới lúc AI đã ngừng trả lời.
 */

const GOI_TEN = {
  dung_thu: "Dùng thử", co_ban: "Cơ bản", chuyen_nghiep: "Chuyên nghiệp",
  khong_gioi_han: "Không giới hạn",
};
const GOI_MUC = {
  kenh: "Tài khoản kênh", nhan_vien: "Nhân viên", hoi_thoai_ai_thang: "Hội thoại AI tháng này",
};

const goiNgay = (iso) => String(iso || "").split("-").reverse().join("/");

function goiCauHan(d) {
  if (d.trang_thai === "het_han") {
    return `Gói đã hết hạn ngày ${goiNgay(d.het_han)}. AI đã ngừng trả lời; nhân viên vẫn trả lời khách được. `
      + "Liên hệ nhà cung cấp để gia hạn.";
  }
  if (d.trang_thai === "sap_het") {
    return `Gói dùng tới hết ${goiNgay(d.het_han)} (còn ${d.con_ngay} ngày). Quá ngày này AI sẽ ngừng trả lời.`;
  }
  return d.het_han ? `Dùng tới hết ${goiNgay(d.het_han)}.` : "Không có hạn dùng.";
}

function goiVe(d) {
  const o = Object.entries(d.muc).map(([k, m]) => {
    const day = m.toi_da > 0 && m.da_dung >= m.toi_da;
    return `<div class="readout__cell"><span class="readout__label">${esc(GOI_MUC[k] || k)}</span>
      <span class="readout__value">${esc(m.da_dung)}</span>
      <span class="readout__unit">${m.toi_da > 0 ? `trên ${esc(m.toi_da)}${day ? " · đã hết" : ""}` : "không giới hạn"}</span></div>`;
  }).join("");
  const loai = d.trang_thai === "het_han" ? "halt" : d.trang_thai === "sap_het" ? "assist" : "auto";
  return `<section class="panel">
    <h2 class="panel__head">Gói cước <span class="tag tag--${loai}">${esc(GOI_TEN[d.goi] || d.goi)}</span></h2>
    <p class="panel__note">${esc(goiCauHan(d))}</p>
    <div class="readout">${o}</div></section>`;
}

/* Mỗi 10 phút là đủ: hạn tính theo NGÀY, còn vòng làm mới chạy mỗi 6 giây. */
let goiNhacLuc = 0;
async function nhacHanGoi() {
  const dai = document.getElementById("goi-nhac");
  if (!dai || !state.toiQuyen || !coQuyen("cau_hinh.doc") || Date.now() - goiNhacLuc < 600000) return;
  goiNhacLuc = Date.now();
  try {
    const d = await api("/goi-cuoc");
    const can = d.trang_thai === "sap_het" || d.trang_thai === "het_han";
    dai.hidden = !can;
    dai.classList.toggle("goi-nhac--het", d.trang_thai === "het_han");
    dai.textContent = can ? goiCauHan(d) : "";
  } catch (e) {
    goiNhacLuc = 0;                      // hỏng thì nhịp sau thử lại
    console.error("Không tải được gói cước:", e);
  }
}

window.GAN_TAB = window.GAN_TAB || {};
GAN_TAB["ht-goi-cuoc"] = async (o) => {
  if (!coQuyen("cau_hinh.doc")) return;  // tab này mở cả cho người chỉ xem nhật ký
  const nap = async () => {
    try {
      o.innerHTML = goiVe(await api("/goi-cuoc"));
    } catch (e) {
      o.innerHTML = `<p class="empty">Không tải được gói cước: ${esc(e.message)}</p>`;
    }
  };
  o.addEventListener("tab:hien", nap);
  await nap();
};
