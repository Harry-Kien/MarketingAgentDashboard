/* ---------------- tab chạy lệch gói giao diện ----------------
 *
 * Máy chủ chọn gói (`app.js` / `app-erpnext.js`) ở lượt TẢI TRANG, theo chế độ
 * kho lúc ấy (agent/giao_dien.py). Tab đã mở thì không ai chọn lại hộ — mà ở
 * contact center người trực để tab suốt ca. Chế độ đổi là tab ấy chạy tiếp
 * gói cũ trên máy chủ mới:
 *
 *   · gói ERPNext, máy chủ về kho của hệ thống: mọi lời gọi Đơn / Kho / Vận
 *     chuyển nhận 503 ERPNEXT_MODE_REQUIRED, và vòng làm mới báo "Không nối
 *     được máy chủ" mỗi 6 giây — sai nguyên nhân, không lối ra;
 *   · gói mặc định, máy chủ sang ERPNext: tệ hơn, vì KHÔNG lỗi nào hiện. Màn
 *     Đơn / Kho đọc bộ route của kho Postgres trong khi nguồn chuẩn đã đổi.
 *
 * Máy chủ là nguồn sự thật: `/api/toi` mang `goi_giao_dien`, tab so với gói
 * mình đang chạy ở mỗi nhịp làm mới (10-vong-lam-moi.js).
 *
 * KHÔNG tự `location.reload()`: tự tải lại là xoá chữ người trực đang gõ dở
 * cho khách. Chỉ hiện dải có nút, người dùng bấm khi đã lưu xong việc.
 * Canh: tests/unit/dashboard/test_tab_lech_goi_giao_dien.py. */

// Trùng `MA_LOI` ở agent/api/commerce/chot_che_do.py — có test canh hai phía.
const MA_LOI_CAN_ERPNEXT = "ERPNEXT_MODE_REQUIRED";

const _goiLech = { dangLech: false, daNhacThieu: false };

/* Tên gói như máy chủ gọi (`GOI_*` ở agent/giao_dien.py). */
function tenGoiDangChay() { return dangChayGoiErpnext() ? "erpnext" : "mac_dinh"; }

/* Máy chủ KHÔNG nói gói nào (rỗng / thiếu trường) thì không coi là lệch:
 * không biết mà bảo tải lại là dải hiện mãi, tải lại bao nhiêu lần cũng thế.
 * Tên gói tab này chưa từng biết thì VẪN là lệch — máy chủ đã có gói khác. */
function goiLech(goiMayChu, goiDangChay) {
  return typeof goiMayChu === "string" && goiMayChu !== "" && goiMayChu !== goiDangChay;
}

function cauGoiLech(goiMayChu) {
  const lam = " Lưu việc đang làm dở rồi bấm Tải lại.";
  if (goiMayChu === "erpnext") {
    return "Cửa hàng đã chuyển sang dùng ERPNext làm nguồn kho và đơn hàng, nhưng tab này mở từ trước "
      + "nên còn chạy giao diện cũ: số liệu Đơn hàng và Kho ở đây không còn là số chuẩn." + lam;
  }
  if (goiMayChu === "mac_dinh") {
    return "Cửa hàng đã chuyển về dùng kho của hệ thống, nhưng tab này mở từ trước nên còn chạy giao diện "
      + "ERPNext: màn Đơn hàng, Kho và Vận chuyển ở đây không dùng được." + lam;
  }
  return "Giao diện đã đổi sang bản khác với bản tab này đang chạy." + lam;
}

/* Nơi DUY NHẤT bật / tắt dải. Gọi với gói máy chủ vừa báo, từ hai đường:
 * nhịp `/api/toi` và lỗi 503 của chốt chế độ (xem `goiTheoLoi`). */
function datGoiMayChu(goiMayChu) {
  if (typeof goiMayChu !== "string" || !goiMayChu) {
    /* Máy chủ thôi báo gói thì phép so này chết câm. Không đoán, nhưng để
     * lại MỘT dòng — không phải một dòng mỗi 6 giây. */
    if (!_goiLech.daNhacThieu) {
      _goiLech.daNhacThieu = true;
      console.warn("/api/toi không báo goi_giao_dien — không kiểm được tab này có chạy đúng gói giao diện không");
    }
    return;
  }
  const lech = goiLech(goiMayChu, tenGoiDangChay());
  const cau = lech ? cauGoiLech(goiMayChu) : "";
  const dai = $("#goi-lech"), noi = $("#goiLechNoi");
  /* Chỉ ghi khi chữ ĐỔI: dải là `role="alert"`, ghi lại cùng một câu mỗi 6
   * giây là trình đọc màn hình đọc lại nó mỗi 6 giây. */
  if (noi && noi.textContent !== cau) noi.textContent = cau;
  if (dai) dai.hidden = !lech;
  /* Toast MỘT lần lúc vừa lệch: dải nằm đầu trang, người đang cuộn giữa danh
   * sách dài cần biết là có nó. Thiếu khung dải (HTML lệch với gói) thì toast
   * mang cả câu — vẫn có người biết. */
  if (lech && !_goiLech.dangLech) {
    toast(dai && noi ? "Tab này đang chạy giao diện cũ — xem dải thông báo đầu trang rồi bấm Tải lại." : cau, true);
  }
  _goiLech.dangLech = lech;
}

/* 503 của chốt chế độ (`can_che_do_erpnext`) là máy chủ TỰ NÓI nó không ở chế
 * độ ERPNext. Trả tên gói đúng khi lỗi ấy có nghĩa "tab lệch gói", "" khi
 * không.
 *
 * Chỉ gói ERPNext mới suy được như vậy. Gói mặc định không gọi bộ route này
 * (test_hai_bien_the_giao_dien canh); nếu nó vẫn nhận mã ấy thì đó là lỗi MÃ,
 * tải lại không chữa được — bảo người dùng tải lại là đẩy họ vào vòng lặp. */
function goiTheoLoi(maHttp, chiTiet) {
  const laChot = maHttp === 503 && !!chiTiet && typeof chiTiet === "object"
    && chiTiet.ma_loi === MA_LOI_CAN_ERPNEXT;
  return laChot && dangChayGoiErpnext() ? "mac_dinh" : "";
}

/* Câu thay cho thông điệp của chốt khi lỗi ấy thật ra là lệch gói: câu của
 * máy chủ ("thao tác ở màn Đơn hàng / Kho") chỉ người tới màn ấy — đúng cái
 * màn đang hỏng ở tab này. */
const CAU_LOI_GOI_LECH = "Cửa hàng không còn dùng ERPNext nên thao tác này không chạy được ở tab đang mở "
  + "— bấm Tải lại ở dải thông báo đầu trang.";

$("#goiLechTaiLai")?.addEventListener("click", () => location.reload());
