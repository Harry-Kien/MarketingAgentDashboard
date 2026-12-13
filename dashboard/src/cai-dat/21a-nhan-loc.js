/* ---------------- Thẻ trong ô chọn của quy tắc ---------------- */
/* Bộ lọc thẻ KHÔNG nằm ở đây: hộp thư dùng bảng ba cột (trạng thái đọc /
 * thẻ hội thoại / thẻ khách hàng, chọn nhiều) ở 14-cskh.js, danh sách khách
 * dùng bảng chọn nhiều ở 04-khach-hang.js — mỗi màn MỘT bộ lọc, lọc ở MÁY
 * CHỦ theo ID (khách thứ 101 mang thẻ thì lọc phía giao diện nói "không có
 * ai" — sai mà trông đúng), đổi tên thẻ không làm gãy bộ lọc đang chọn. */

/* ---------------- Thẻ trong quy tắc tự động (mục 7.8) ---------------- */
/* Sáu ô chọn của biểu mẫu quy tắc: ô `data-qt-nhan="hoi_thoai"` chỉ có thẻ
 * hội thoại, ô `"khach"` chỉ có thẻ khách. Quy tắc giữ ID thẻ: đổi tên hay
 * xếp lại thứ tự không làm gãy quy tắc. Tên theo id giữ trong
 * `state.tenNhan` để câu mô tả quy tắc đọc được ("có thẻ Chờ hàng"). */
async function napONhanQuyTac() {
  state.tenNhan = state.tenNhan || {};
  for (const loai of Object.keys(LOAI_NHAN)) {
    let ds = [];
    try { ds = (await api(LOAI_NHAN[loai].duong)).nhan || []; } catch { ds = []; }
    ds.forEach((n) => { state.tenNhan[n.id] = n.ten; });
    const html = '<option value="">— không xét —</option>'
      + ds.map((n) => `<option value="${esc(n.id)}">${esc(n.ten)}</option>`).join("");
    $$(`[data-qt-nhan="${loai}"]`).forEach((o) => {
      // Giữ lựa chọn đang có; chỉ thay khi danh sách đổi (làm mới 6 giây).
      if (o.dataset.html === html) return;
      const giu = o.value;
      o.innerHTML = html;
      o.dataset.html = html;
      if (giu) _datONhan(o, giu);
    });
  }
}

/* Chọn một id trong ô; thẻ đã ngừng (không có trong ô) thì thêm một dòng
 * "(ngừng dùng)" — không thì mở sửa quy tắc là mất lặng lẽ điều kiện cũ. */
function _datONhan(o, id) {
  if (!id) { o.value = ""; return; }
  if (![...o.options].some((x) => x.value === id)) {
    const x = document.createElement("option");
    x.value = id;
    x.textContent = `${tenNhanTheoId(id)} (ngừng dùng)`;
    o.appendChild(x);
  }
  o.value = id;
}

function tenNhanTheoId(id) {
  return (state.tenNhan && state.tenNhan[id]) || "(thẻ ngừng dùng)";
}
