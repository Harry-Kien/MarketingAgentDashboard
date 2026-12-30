/* ---------------- Màn "Bắt đầu": cửa hàng còn thiếu gì để nhận khách ----------------
 *
 * Mục trên thanh bên chỉ hiện khi CÒN việc bắt buộc, và khi ấy là màn mở đầu
 * tiên sau đăng nhập. Xong hết thì tự nhường chỗ cho Hội thoại; sau này hỏng lại
 * (khoá AI bị xoá, kênh cuối cùng bị gỡ) thì tự hiện lên.
 */

/* Đang đứng ở màn này thì giữ mục lại: vừa làm xong việc cuối mà mục biến mất
   dưới tay là tưởng bấm hỏng. */
function batDauCanHien() {
  return !!state.batDau && (!state.batDau.xong_het || state.view === "batdau");
}

let batDauLuot = 0;             // chung cho mọi nơi gọi: câu trả lời cũ về muộn thì bỏ
let batDauLuc = -Infinity;

/* Trả null khi đã có lượt gọi mới hơn. */
async function batDauGoi() {
  const nay = ++batDauLuot;
  batDauLuc = Date.now();
  const d = await api("/bat-dau");
  if (nay !== batDauLuot) return null;
  batDauDat(d);
  return d;
}

function batDauDat(d) {
  state.batDau = d;
  batDauVeMuc();
}

function batDauVeMuc() {
  const nut = $('.rail__item[data-view="batdau"]');
  if (nut) nut.hidden = !manDuocThay("batdau") || !batDauCanHien();
  const so = $("#c-batdau");
  if (so) so.textContent = state.batDau?.con_lai || "";
}

/* Chờ tối đa `cho` ms để biết có mở màn này trước không. Quá giờ thì vào như
   thường và mục hiện lên sau: danh sách việc không được chặn người ta trả lời khách. */
async function batDauTai(cho) {
  // Quyền SỬA, không phải xem: nhân viên thường xem được cấu hình nhưng không lo việc này.
  if (!coQuyen("cau_hinh.sua")) return;
  const tai = batDauGoi()
    .catch((e) => console.error("Không tải được danh sách bắt đầu:", e));
  await Promise.race([tai, new Promise((xong) => { setTimeout(xong, cho); })]);
}

/* Gọi mỗi nhịp làm mới (6 giây) nhưng chỉ hỏi máy chủ mỗi phút: người khác làm xong
   việc, khoá AI bị xoá, hay lượt tải lúc đăng nhập hỏng thì mục tự đúng lại mà không
   phải tải lại trang. Đang đứng ở màn này thì chính màn ấy tự tải. */
function nhipBatDau() {
  if (!coQuyen("cau_hinh.sua")) return;
  batDauVeMuc();                // vừa rời màn sau khi xong hết: ẩn mục ngay
  if (state.view === "batdau" || Date.now() - batDauLuc < 60000) return;
  batDauGoi().catch((e) => console.error("Không tải được danh sách bắt đầu:", e));
}

window.bdVe = function bdVe(d, duocToi) {
  const bat = d.buoc.filter((b) => b.bat_buoc);
  const them = d.buoc.filter((b) => !b.bat_buoc);
  const ke = bat.find((b) => b.xong === false);
  const hang = (b) => {
    const xong = b.xong === true;
    const chu = xong ? "Đã xong" : b.xong === false ? "Chưa xong" : "Chưa kiểm tra được";
    const nut = xong ? "" : duocToi(b.toi)
      ? `<button type="button" class="btn btn--sm${b === ke ? " btn--primary" : ""}" data-bd-toi="${esc(b.toi)}">${esc(b.nut)}</button>`
      : '<span class="hint">Cần người có quyền làm việc này</span>';
    return `<li class="bd-viec${xong ? " is-xong" : ""}">
      <span class="bd-dau" aria-hidden="true">${xong ? "✓" : b.xong === false ? "" : "?"}</span>
      <div class="bd-chu"><b>${esc(b.ten)}</b><span class="sr-only"> (${chu})</span>
        ${xong ? "" : `<p>${esc(b.vi_sao)}</p>`}<p class="bd-ghi">${esc(b.ghi_chu)}</p></div>
      <div class="bd-nut">${nut}</div></li>`;
  };
  const da = d.tong - d.con_lai;
  return `<section class="panel bd">
    <h2 class="panel__head">${d.xong_het ? "Cửa hàng đã sẵn sàng nhận khách" : "Chuẩn bị nhận khách"}
      <button type="button" class="btn btn--sm btn--ghost" data-bd-lai="1">Kiểm tra lại</button></h2>
    <div class="bd-tien"><progress max="${d.tong}" value="${da}" aria-label="Tiến độ chuẩn bị"></progress>
      <span>Xong ${da}/${d.tong} việc bắt buộc</span></div>
    <ol class="bd-ds">${bat.map(hang).join("")}</ol>
    <h3 class="bd-phu">Nên làm thêm</h3>
    <ul class="bd-ds">${them.map(hang).join("")}</ul>
  </section>`;
};

window.GAN_TAB["bat-dau"] = (cho) => {
  async function tai() {
    const nay = batDauLuot + 1;
    try {
      const d = await batDauGoi();
      if (!d) return;
      cho.innerHTML = window.bdVe(d, tabDuocThay);
    } catch (e) {
      if (nay !== batDauLuot) return;
      cho.innerHTML = `<section class="panel"><p class="empty">Chưa tải được danh sách: ${esc(e.message)}</p>
        <button type="button" class="btn btn--sm" data-bd-lai="1">Thử lại</button></section>`;
    }
  }
  cho.addEventListener("click", (e) => {
    const toi = e.target.closest("[data-bd-toi]");
    if (toi) { doiMan(toi.dataset.bdToi); return; }
    const lai = e.target.closest("[data-bd-lai]");
    if (lai) { lai.disabled = true; tai(); }
  });
  cho.addEventListener("tab:hien", tai);
  cho.innerHTML = '<p class="empty">Đang kiểm tra cửa hàng…</p>';
  tai();
};
