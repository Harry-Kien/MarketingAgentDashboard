/* ---------------- Ủy quyền thực thi của AI (mục 17) ----------------
 *
 * Hai phần:
 *   1. Tab Cấu hình AI Agent → Chính sách & Ủy quyền (`GAN_TAB["ai-chinh-sach"]`):
 *      mức của từng hành động — Không sử dụng / Có phê duyệt / Tự động.
 *   2. THẺ ĐỀ XUẤT trong luồng hội thoại: AI đã chuẩn bị một hành động cụ
 *      thể và chờ người có thẩm quyền. Thẻ là NỘI BỘ — nằm giữa khung, viền
 *      riêng, không bao giờ trông như tin đã gửi khách. Không có ô sửa: ở
 *      giai đoạn này người duyệt chỉ Duyệt hoặc Từ chối (phiếu việc 17.10).
 *
 * Mọi chốt thật nằm ở máy chủ (agent/core/uy_quyen.py, agent/api/uy_quyen_ai.py).
 * Nút ẩn/hiện ở đây chỉ để không mời một 403 — máy chủ vẫn kiểm lại.
 */

const dxTien = (n) => Number(n || 0).toLocaleString("vi-VN") + "đ";

const DX_TAG = {
  cho_duyet: "assist", da_duyet: "assist", da_thuc_hien: "auto",
  dang_thuc_thi: "assist", cho_xu_ly_thu_cong: "assist",
  loi: "halt", tu_choi: "plain", het_han: "plain",
};

function dxCoQuyen(q) {
  return !!(state.toiQuyen && state.toiQuyen.has(q));
}

/* ---------- 1. Tab Ủy quyền ---------- */

const DX_NHAN_MUC = {
  khong_su_dung: "Không sử dụng",
  co_phe_duyet: "Có phê duyệt",
  tu_dong: "Tự động",
};

function dxTinhQuyenHieuLuc(h, mucCauHinh, aiBat, cheDo) {
  if (h.ho_tro === false || h.dich_vu_san_sang === false) {
    return {
      nhan: "Chưa kích hoạt dịch vụ — Chuyển nhân viên",
      tone: "halt",
      flag: "halt",
      giaiThich: h.wp_phu_thuoc
        ? `Dịch vụ nghiệp vụ đang chờ triển khai (${h.wp_phu_thuoc}); mức cấu hình được lưu tách biệt nhưng thực thi vẫn bị chặn an toàn.`
        : "Dịch vụ nghiệp vụ chưa được triển khai; hệ thống luôn chuyển nhân viên.",
    };
  }
  if (h.cong_cu_bat === false) {
    return {
      nhan: "Công cụ đang tắt — Không tự thực hiện",
      tone: "halt",
      flag: "halt",
      giaiThich: `Công cụ ${h.cong_cu || h.ma} đang bị vô hiệu hóa ở Kỹ năng & Công cụ.`,
    };
  }
  if (!aiBat) {
    return {
      nhan: "Tạm ngừng xử lý hội thoại mới",
      tone: "halt",
      flag: "halt",
      giaiThich: "AI xử lý hội thoại toàn hệ thống đang tắt (quyền đã lưu vẫn được giữ nguyên).",
    };
  }
  if (mucCauHinh === "khong_su_dung") {
    return {
      nhan: "Không tự thực hiện",
      tone: "plain",
      flag: "halt",
      giaiThich: h.ma === "huy_don"
        ? "Chỉ ghi nhận yêu cầu huỷ lên đơn rồi chuyển nhân viên."
        : "Chuyển nhân viên xử lý.",
    };
  }
  if (cheDo !== "auto") {
    return {
      nhan: "Chờ phê duyệt",
      tone: "assist",
      flag: "assist",
      giaiThich: mucCauHinh === "tu_dong"
        ? "Đang ở chế độ Tự hành Gợi ý nên hành động tạo đề xuất chờ nhân viên duyệt."
        : "Tạo đề xuất chờ nhân viên có thẩm quyền duyệt.",
    };
  }
  if (mucCauHinh === "co_phe_duyet") {
    return {
      nhan: "Chờ phê duyệt",
      tone: "assist",
      flag: "assist",
      giaiThich: "Tạo đề xuất chờ nhân viên có thẩm quyền duyệt.",
    };
  }
  const giaiThichTuDong = {
    tao_don: "Tự chốt đơn dưới hạn mức khi đủ điều kiện; từ hạn mức trở lên vẫn chờ duyệt.",
    huy_don: "Tự huỷ đơn khi đủ điều kiện trạng thái đơn/vận đơn; còn ERP hoặc hoàn tiền sẽ chuyển nhân viên.",
    sua_don: "Chỉ thực thi khi đơn chưa bàn giao vận chuyển (OPEN-09) và khách đã xác nhận.",
    tao_van_don: "Chỉ tạo vận đơn khi thoả trọn bộ tiền điều kiện cứng OPEN-08.",
    huy_van_don: "Chỉ gửi yêu cầu huỷ vận đơn trước điểm bàn giao vận chuyển (OPEN-09).",
    tiep_nhan_doi_tra: "Chỉ tiếp nhận hồ sơ đổi trả cho đơn đã giao; không tự duyệt đổi trả hay hoàn tiền.",
    tao_cong_viec: "Tự tạo việc nội bộ gắn hội thoại (chưa phân công); trùng tiêu đề với việc đang mở thì không tạo thêm.",
  };
  return {
    nhan: "Tự động có điều kiện",
    tone: "auto",
    flag: "auto",
    giaiThich: giaiThichTuDong[h.ma] || giaiThichTuDong.huy_don,
  };
}

const DX_DIEU_KIEN_NGAN = {
  tao_don: "Lên đơn từ giá danh mục và tồn kho sống khi khách đã xác nhận. Ở mức Tự động, đơn từ hạn mức trở lên vẫn chờ duyệt.",
  huy_don: "Huỷ đơn và trả kho với đơn chưa giao; không tự huỷ bên hệ thống kho/hãng vận chuyển. Ở mức Không sử dụng chỉ ghi nhận yêu cầu rồi chuyển nhân viên.",
  sua_don: "AI chỉ đề xuất. Người duyệt bấm Duyệt thì hệ thống sửa Sales Order trên ERPNext nếu đủ điều kiện (khách đã xác nhận, chưa có vận đơn, chưa qua bàn giao vận chuyển); không đủ thì chuyển xử lý thủ công.",
  tao_van_don: "Tạo vận đơn khi đơn đã xác nhận, giữ đủ tồn kho, địa chỉ hợp lệ và không trùng vận đơn hay kẹt đối soát (OPEN-08).",
  huy_van_don: "Yêu cầu huỷ vận đơn trước khi bưu tá lấy hàng (OPEN-09); sau bàn giao luôn chuyển nhân viên.",
  tiep_nhan_doi_tra: "Tiếp nhận yêu cầu đổi trả cho đơn đã giao; tuyệt đối không tự duyệt đổi trả hoặc hoàn tiền.",
  tao_cong_viec: "Tạo việc nội bộ khi có việc ngoài nhắn tin cần người làm; không tạo khi chỉ chuyển hội thoại cho người.",
};

function dxTip(nhan, thanHtml) {
  return `<span class="sla-tip-boc">
    <button type="button" class="sla-goi-y" data-sla-tip aria-expanded="false" aria-label="${esc(nhan)}">?</button>
    <span class="sla-tip" role="tooltip">${thanHtml}</span>
  </span>`;
}

function dxHieuLucHtml(hl) {
  return `<b>Quyền hiệu lực:</b> ${esc(hl.nhan)} — ${esc(hl.giaiThich)}`;
}

function dxDongHanhDong(h, sua, aiBat, cheDo) {
  const mucChon = h.muc_cau_hinh || h.muc;
  /* Chỉ mời những mức máy chủ nhận (`muc_cho_phep`): «Sửa đơn đã xác nhận»
     không có Tự động — chọn rồi mới nhận 422 là mời người ta thử sai. */
  const mucs = h.muc_cho_phep || ["khong_su_dung", "co_phe_duyet", "tu_dong"];
  const o = `<select class="dx-chon" data-dx-muc="${esc(h.ma)}"${sua ? "" : " disabled"} aria-label="Quyền cấu hình cho ${esc(h.ten)}">${mucs.map((m) => `<option value="${m}"${m === mucChon ? " selected" : ""}>${esc(DX_NHAN_MUC[m])}</option>`).join("")}
  </select>`;
  const hl = dxTinhQuyenHieuLuc(h, mucChon, aiBat, cheDo);
  const moTa = DX_DIEU_KIEN_NGAN[h.ma] || [h.mo_ta, h.ghi_chu].filter(Boolean).join(" ");
  const macDinh = DX_NHAN_MUC[h.mac_dinh] || h.mac_dinh;
  const boSung = [
    `Mặc định: ${macDinh}.`,
    h.quyen_thi_hanh ? "Người duyệt cần có quyền xử lý đơn hàng." : "",
    h.sua_boi ? `Cập nhật gần nhất bởi ${h.sua_boi}.` : "",
  ].filter(Boolean).join(" ");
  const tipNghiepVu = dxTip(
    `Giải thích ${h.ten}`,
    `<span class="sla-tip__y" data-dx-hieu-luc="${esc(h.ma)}">${dxHieuLucHtml(hl)}</span>`
    + (moTa ? `<span class="sla-tip__y">${esc(moTa)}</span>` : "")
    + `<span class="sla-tip__y">${esc(boSung)}</span>`
  );
  const hanMuc = h.co_nguong
    ? `<div class="dx-hang dx-hang--phu">
        <div class="dx-nhan-hang">
          <span class="dx-ten-phu">Hạn mức tự động tạo đơn</span>
          ${dxTip(
            "Giải thích Hạn mức tự động tạo đơn",
            `<span class="sla-tip__y">Áp dụng khi Tạo đơn hàng ở mức Tự động và Chế độ tự hành là Tự động. Đơn từ hạn mức này trở lên chuyển sang Chờ duyệt.</span>`
            + `<span class="sla-tip__y">Mặc định hệ thống: ${esc(dxTien(h.nguong_mac_dinh))}.</span>`
          )}
        </div>
        <div class="dx-o-nhap">
          <input type="number" min="0" step="1000" aria-label="Hạn mức tự động tạo đơn (đ)" data-dx-nguong="${esc(h.ma)}" value="${esc(h.nguong_vnd ?? "")}"${sua ? "" : " disabled"}>
          <span class="dx-don-vi">đ</span>
        </div>
      </div>`
    : "";
  return `<div class="dx-muc" data-dx-dong="${esc(h.ma)}">
    <div class="dx-hang">
      <div class="dx-nhan-hang">
        <b class="dx-ten">${esc(h.ten)}</b>
        ${tipNghiepVu}
      </div>
      <div class="dx-dieu-khien">${o}</div>
    </div>
    ${hanMuc}
  </div>`;
}

async function ganChinhSachUyQuyen(goc) {
  if (!goc) return;
  const sua = dxCoQuyen("agent.dieu_khien");
  let duLieuHien = null;

  const datLoiForm = (msg) => {
    const kq = $("[data-dx-kq]", goc);
    if (!kq) return;
    kq.textContent = msg || "";
    kq.hidden = !msg;
  };

  const capNhatHieuLuc = () => {
    if (!duLieuHien) return;
    const aiBat = state.runtime ? state.runtime.enabled !== false : duLieuHien.ai_bat !== false;
    const cheDo = (state.runtime && state.runtime.mode) || duLieuHien.che_do_chung || "assist";
    const ds = (duLieuHien.hanh_dong || []).filter((h) => h.ho_tro && h.cau_hinh_duoc);
    ds.forEach((h) => {
      const dong = goc.querySelector(`[data-dx-dong="${CSS.escape(h.ma)}"]`);
      if (!dong) return;
      const sel = dong.querySelector(`[data-dx-muc="${CSS.escape(h.ma)}"]`);
      const muc = sel ? sel.value : h.muc;
      const hl = dxTinhQuyenHieuLuc(h, muc, aiBat, cheDo);
      const khoiHl = dong.querySelector(`[data-dx-hieu-luc="${CSS.escape(h.ma)}"]`);
      if (khoiHl) khoiHl.innerHTML = dxHieuLucHtml(hl);
    });
  };
  window.capNhatQuyenHieuLuc = capNhatHieuLuc;

  const ve = (d) => {
    duLieuHien = d;
    if (typeof applyRuntime === "function" && (d.ai_bat !== undefined || d.che_do_chung)) {
      applyRuntime({
        ...(state.runtime || {}),
        enabled: d.ai_bat !== undefined ? !!d.ai_bat : (state.runtime ? state.runtime.enabled : true),
        mode: d.che_do_chung || (state.runtime && state.runtime.mode) || "assist",
      });
    }
    const aiBat = state.runtime ? state.runtime.enabled !== false : d.ai_bat !== false;
    const cheDo = (state.runtime && state.runtime.mode) || d.che_do_chung || "assist";
    const coTheCauHinh = (d.hanh_dong || []).filter((h) => h.ho_tro && h.cau_hinh_duoc);
    const tipNhom = dxTip(
      "Giải thích phạm vi Quyền thực thi nghiệp vụ",
      `<span class="sla-tip__y">Cấu hình tại đây áp dụng chung toàn hệ thống và có thể bị giới hạn thêm theo tài khoản kênh, trạng thái hội thoại hoặc công tắc công cụ.</span>`
      + `<span class="sla-tip__y">Các hành động ngoài phạm vi ủy quyền và chuyển nhân viên khi chạm ranh giới an toàn luôn tuân theo quy tắc bắt buộc.</span>`
    );
    const tipHan = dxTip(
      "Giải thích Thời hạn đề xuất nghiệp vụ",
      `<span class="sla-tip__y">Thời gian đề xuất của AI còn hiệu lực để nhân viên phê duyệt.</span>`
      + `<span class="sla-tip__y">Mặc định: 24 giờ. Phạm vi cho phép: 1–${esc(d.han_toi_da_gio)} giờ.</span>`
    );
    goc.innerHTML = `<section class="panel dx-chinh-sach dx-khung">
      <h2 class="panel__head"><span>Quyền thực thi nghiệp vụ</span>${tipNhom}</h2>
      <div>
        ${coTheCauHinh.map((h) => dxDongHanhDong(h, sua, aiBat, cheDo)).join("")}
        <div class="dx-muc">
          <div class="dx-hang">
            <div class="dx-nhan-hang">
              <span class="dx-ten">Thời hạn đề xuất nghiệp vụ</span>
              ${tipHan}
            </div>
            <div class="dx-o-nhap">
              <input type="number" min="1" max="${esc(d.han_toi_da_gio)}" step="1" required aria-label="Thời hạn đề xuất nghiệp vụ (giờ)" data-dx-han value="${esc(d.han_gio)}"${sua ? "" : " disabled"}>
              <span class="dx-don-vi">giờ</span>
            </div>
          </div>
        </div>
      </div>
      <div class="dx-cuoi">
        <span class="dx-loi" data-dx-kq aria-live="polite" hidden></span>
        ${sua ? '<button type="button" class="btn btn--sm btn--go" data-dx-luu>Lưu cấu hình ủy quyền</button>'
        : '<span class="row__sub">Bạn chỉ có quyền xem cấu hình này.</span>'}
      </div>
    </section>`;
  };
  /* Lần đầu tab hiện, khe vừa gắn mô-đun vừa phát `tab:hien` — gộp hai lời
   * gọi đang bay làm một, không tải hai lần. */
  let dangNap = null;
  let luotLuu = 0;
  const nap = () => dangNap || (dangNap = (async () => {
    const mocLuu = luotLuu;
    try {
      const d = await api("/ai-uy-quyen");
      if (mocLuu === luotLuu) ve(d);
    } catch (e) {
      if (mocLuu === luotLuu) {
        duLieuHien = null;
        goc.innerHTML = `<p class="empty">Không tải được cấu hình ủy quyền: ${esc(e.message)}</p>`;
      }
    }
  })().finally(() => { dangNap = null; }));
  goc.addEventListener("change", (e) => {
    if (e.target.closest("[data-dx-muc]")) capNhatHieuLuc();
  });
  goc.addEventListener("click", async (e) => {
    const nutLuu = e.target.closest("[data-dx-luu]");
    if (!nutLuu || nutLuu.disabled) return;
    datLoiForm("");
    const han = $("[data-dx-han]", goc);
    const maxHan = Number(han?.getAttribute("max") || 168);
    const hanVal = han ? han.value.trim() : "";
    const hanGio = Number(hanVal);
    if (!hanVal || !Number.isInteger(hanGio) || hanGio < 1 || hanGio > maxHan) {
      const msg = `Thời hạn đề xuất phải là số nguyên từ 1 tới ${maxHan} giờ.`;
      datLoiForm(msg);
      toast(msg, true);
      return;
    }
    const hanh_dong = {};
    $$("[data-dx-muc]", goc).forEach((s) => { hanh_dong[s.dataset.dxMuc] = { muc: s.value }; });
    for (const o of $$("[data-dx-nguong]", goc)) {
      const ma = o.dataset.dxNguong;
      const v = o.value.trim();
      if (v !== "") {
        const so = Number(v);
        if (!Number.isFinite(so) || so < 0) {
          const msg = "Hạn mức tự động tạo đơn không được âm.";
          datLoiForm(msg);
          toast(msg, true);
          return;
        }
        if (hanh_dong[ma]) hanh_dong[ma].nguong_vnd = Math.trunc(so);
      }
    }
    luotLuu += 1;
    nutLuu.disabled = true;
    try {
      ve(await api("/ai-uy-quyen", {
        method: "PUT",
        body: JSON.stringify({ hanh_dong, han_gio: hanGio }),
      }));
      toast("Đã lưu cấu hình ủy quyền");
    } catch (err) {
      datLoiForm("Lưu thất bại: " + err.message);
      toast(err.message, true);
    } finally {
      const nutSau = $("[data-dx-luu]", goc);
      if (nutSau) nutSau.disabled = !dxCoQuyen("agent.dieu_khien");
    }
  });
  goc.addEventListener("tab:hien", nap);
  await nap();
}

window.GAN_TAB["ai-chinh-sach"] = (el) => ganChinhSachUyQuyen(el);

/* ---------- 2. Thẻ đề xuất trong hội thoại ---------- */

function dxDongHang(items) {
  return (items || []).map((it) => `<li>${esc(it.so_luong)} × ${esc(it.ten)}${it.don_gia != null ? ` — ${esc(dxTien(it.don_gia))}` : ""}</li>`).join("");
}

function dxTrangThaiDon(x) {
  if (!x) return "<p class=\"hint\">—</p>";
  const phan = [];
  if (x.trang_thai) phan.push(`<div><b>Trạng thái:</b> ${esc(x.trang_thai)}</div>`);
  if (x.items && x.items.length) phan.push(`<ul class="ctt__ds">${dxDongHang(x.items)}</ul>`);
  const phiShip = x.phi_van_chuyen ?? x.shipping_fee_vnd;
  if (phiShip != null) phan.push(`<div><b>Phí vận chuyển:</b> ${esc(dxTien(phiShip))}</div>`);
  if (x.tong_tien != null) phan.push(`<div><b>Tổng:</b> ${esc(dxTien(x.tong_tien))}</div>`);
  if (x.nguoi_nhan) phan.push(`<div><b>Giao tới:</b> ${esc([x.nguoi_nhan, x.sdt, x.dia_chi].filter(Boolean).join(" · "))}</div>`);
  if (x.tra_kho && x.tra_kho.length) phan.push(`<div><b>Trả về kho:</b> ${esc(x.tra_kho.join(", "))}</div>`);
  if (x.ghi_chu) phan.push(`<div><b>Ghi chú:</b> ${esc(x.ghi_chu)}</div>`);
  return phan.join("") || "<p class=\"hint\">—</p>";
}

function dxKetQua(d) {
  if (d.trang_thai === "cho_xu_ly_thu_cong") {
    return `<p class="row__sub"><b>Chờ xử lý thủ công — chưa sửa đơn:</b> ${esc(d.loi || "")}</p>`;
  }
  if (d.trang_thai === "da_thuc_hien" && d.ket_qua) {
    const k = d.ket_qua;
    if (k.qua === "tu_dong_erp") {
      const t = k.truoc || {};
      const s = k.sau || {};
      const dongERP = [
        `<b>Đã sửa Sales Order ${esc(k.erp_ma_don || "?")} trên ERPNext</b> — duyệt bởi ${esc(k.boi || "?")}`,
        k.ma_don ? `Mã đơn ${esc(k.ma_don)}` : "",
        t.tong_tien != null && s.tong_tien != null ? `Tổng: ${esc(dxTien(t.tong_tien))} → ${esc(dxTien(s.tong_tien))}` : "",
      ].filter(Boolean);
      return `<p class="row__sub">${dongERP.join("<br>")}</p>`;
    }
    if (k.qua === "xu_ly_thu_cong") {
      const dongTC = [
        `<b>Đã xử lý thủ công bởi ${esc(k.boi || "?")}</b> (không tự động sửa ERPNext)`,
        k.ma_don ? `Mã đơn ${esc(k.ma_don)}` : "",
        k.ghi_chu ? `Ghi chú: ${esc(k.ghi_chu)}` : "",
        k.ma_tham_chieu ? `Mã tham chiếu: ${esc(k.ma_tham_chieu)}` : "",
      ].filter(Boolean);
      return `<p class="row__sub">${dongTC.join("<br>")}</p>`;
    }
    const dong = [
      k.ma_don ? `Mã đơn ${esc(k.ma_don)}` : "",
      /* Tạo vận đơn / tạo công việc (GAP-17-02): người duyệt phải thấy CÁI
         đã ra đời, không chỉ chữ "Đã thực hiện". */
      k.ma_van_don ? `Mã vận đơn ${esc(k.ma_van_don)}${k.hang ? ` (${esc(String(k.hang).toUpperCase())})` : ""}` : "",
      k.cong_viec_id ? `Đã tạo công việc «${esc(k.tieu_de || "")}» — xem ở màn Công việc` : "",
      k.qua === "man_don_hang" ? `Đã ${esc(k.viec || "xử lý")} ở màn Đơn hàng bởi ${esc(k.boi || "?")}` : "",
      k.can_huy_tay ? `⚠ ${esc(k.can_huy_tay)}` : "",
      k.can_hoan_tien ? `⚠ ${esc(k.can_hoan_tien)}` : "",
    ].filter(Boolean);
    return dong.length ? `<p class="row__sub">${dong.join("<br>")}</p>` : "";
  }
  if (d.trang_thai === "loi") return `<p class="row__sub"><b>Không thực hiện:</b> ${esc(d.loi || "")}</p>`;
  if (d.trang_thai === "tu_choi" && d.ly_do_tu_choi) return `<p class="row__sub"><b>Lý do từ chối:</b> ${esc(d.ly_do_tu_choi)}</p>`;
  return "";
}

window._dxDeXuatCache = window._dxDeXuatCache || {};

/* Thẻ NỘI BỘ: phân biệt rõ với tin khách và tin đã gửi (17.10). */
function veTheDeXuat(d) {
  if (d && d.id) window._dxDeXuatCache[String(d.id)] = d;
  const dx = d.de_xuat || {};
  const cc = d.can_cu || {};
  const ai = [
    d.duyet_boi ? `duyệt bởi ${d.duyet_boi}` : "",
    d.tu_choi_boi ? `từ chối bởi ${d.tu_choi_boi}` : "",
  ].filter(Boolean).join(" · ");
  const ds = (mang) => (mang || []).map((x) => `<li>${esc(typeof x === "string" ? x : `${x.ten}: ${x.chi_tiet}`)}</li>`).join("");
  /* Form tạo đơn nhận đề xuất AI chỉ có ở gói ERPNext
     (thuong-mai-erpnext/05c-don-tao-khung.js). Gói mặc định không có hàm ấy —
     vẽ nút ra là một nút bấm không làm gì. */
  const nutTiepNhanForm = (
    typeof window.donTaoMoTuDeXuatAI === "function"
    && d.hanh_dong === "tao_don"
    && d.trang_thai === "cho_duyet"
    && dxCoQuyen("don.tao")
    && dxCoQuyen("kho.doc")
  ) ? `<button type="button" class="btn btn--sm" data-dx-tiep-nhan-don="${esc(d.id)}">Tiếp nhận vào form tạo đơn</button>` : "";
  const nut = d.trang_thai === "cho_duyet"
    ? (d.duoc_duyet
      ? `${nutTiepNhanForm}
         <button type="button" class="btn btn--sm btn--go" data-dx-duyet="${esc(d.id)}">Phê duyệt</button>
         <button type="button" class="btn btn--sm btn--halt" data-dx-tu-choi="${esc(d.id)}" data-dx-loai="${esc(d.hanh_dong)}">Từ chối</button>`
      : `${nutTiepNhanForm}<span class="row__sub hint">Cần quyền ${esc((d.thieu_quyen || []).join(" + "))} để duyệt.</span>`)
    : d.trang_thai === "cho_xu_ly_thu_cong"
      ? (d.duoc_hoan_tat_thu_cong
        ? `<button type="button" class="btn btn--sm btn--go" data-dx-thu-cong="${esc(d.id)}">Xác nhận đã xử lý thủ công</button>`
        : `<span class="row__sub hint">Cần quyền ${esc((d.thieu_quyen || []).join(" + "))} để xác nhận xử lý thủ công.</span>`)
      : "";
  return `<div class="msg msg--dexuat" role="note" aria-label="Đề xuất hành động của AI — nội bộ">
    <div class="dx-the">
      <div class="dx-the__dau">
        <span class="dx-the__nhan">Đề xuất của AI · nội bộ, khách không thấy</span>
        <span class="tag tag--${DX_TAG[d.trang_thai] || "plain"}">${esc(d.nhan_trang_thai)}</span>
      </div>
      <b class="dx-the__tieu">${esc(dx.tieu_de || d.ten_hanh_dong)}</b>
      <p class="row__sub">${esc(dx.ly_do || "")}</p>
      <p class="row__sub"><b>Vì sao cần duyệt:</b> ${esc(d.ly_do_can_duyet)}</p>
      <div class="dx-the__hai">
        <div><h4 class="ctt__dau">Trước</h4>${dxTrangThaiDon(dx.truoc)}</div>
        <div><h4 class="ctt__dau">${d.hanh_dong !== "sua_don" ? "Sau khi thực hiện"
          : d.trang_thai === "da_thuc_hien" ? "Sau khi sửa" : "Khách yêu cầu — chưa sửa đơn"}</h4>${dxTrangThaiDon(dx.sau)}</div>
      </div>
      <h4 class="ctt__dau">Căn cứ hệ thống đã kiểm</h4>
      ${(cc.nguon || []).length ? `<ul class="ctt__ds">${ds(cc.nguon)}</ul>` : '<p class="hint">Không có.</p>'}
      ${(cc.rui_ro || []).length ? `<h4 class="ctt__dau">Rủi ro</h4><ul class="ctt__ds">${ds(cc.rui_ro)}</ul>` : ""}
      ${(cc.thieu || []).length ? `<h4 class="ctt__dau">Điều kiện còn thiếu</h4><ul class="ctt__ds">${ds(cc.thieu)}</ul>` : ""}
      ${dxKetQua(d)}
      <div class="msg__meta">
        <span>${esc([gioTin(d.tao_luc), "AI Agent", d.trang_thai === "cho_duyet" && d.het_han_luc
    ? "hết hạn " + gioTin(d.het_han_luc) : "", ai].filter(Boolean).join(" · "))}</span>
        ${d.message_id ? `<button type="button" class="msg__goc-nut" data-dx-can-cu="${esc(d.message_id)}">Xem căn cứ lượt trả lời</button>` : ""}
        ${nut}
      </div>
    </div>
  </div>`;
}

/* Từ chối BẢN NHÁP AI: bản nháp thành "Đã huỷ", không gửi được nữa. Không
 * xoá — lịch sử phải còn thấy AI đã soạn gì và ai đã bác. */
document.addEventListener("click", async (e) => {
  const nut = e.target.closest("[data-tu-choi-nhap]");
  if (!nut) return;
  const v = await hoiHop({
    tieu_de: "Từ chối bản nháp AI", nut: "Từ chối", nguy_hiem: true,
    phu: "Bản nháp sẽ không gửi cho khách. Bạn tự trả lời khách ở ô soạn bên dưới.",
    truong: [{ name: "ly_do", label: "Lý do (không bắt buộc)", type: "textarea", maxlength: 500 }],
  });
  if (v === null) return;
  try {
    await api(`/messages/${nut.dataset.tuChoiNhap}/tu-choi`, {
      method: "POST", body: JSON.stringify({ ly_do: v.ly_do || "" })
    });
    toast("Đã từ chối bản nháp");
  } catch (err) {
    toast(err.message, true);
  }
  if (state.openConv) await loadThread(state.openConv);
});

document.addEventListener("click", async (e) => {
  const tiepNhanDon = e.target.closest("[data-dx-tiep-nhan-don]");
  if (tiepNhanDon) {
    const dxObj = window._dxDeXuatCache && window._dxDeXuatCache[String(tiepNhanDon.dataset.dxTiepNhanDon)];
    if (dxObj && typeof window.donTaoMoTuDeXuatAI === "function") {
      window.donTaoMoTuDeXuatAI(dxObj, state.convDangMo || null);
    }
    return;
  }
  const duyet = e.target.closest("[data-dx-duyet]");
  const tuChoi = e.target.closest("[data-dx-tu-choi]");
  const thuCong = e.target.closest("[data-dx-thu-cong]");
  const canCu = e.target.closest("[data-dx-can-cu]");
  if (canCu) {
    state.chiTietTin = state.chiTietTin || new Set();
    state.chiTietTin.add(String(canCu.dataset.dxCanCu));
    if (state.openConv) await loadThread(state.openConv);
    return;
  }
  if (!duyet && !tuChoi && !thuCong) return;
  const nut = duyet || tuChoi || thuCong;
  try {
    if (duyet) {
      nut.disabled = true;
      const r = await api(`/ai-de-xuat/${duyet.dataset.dxDuyet}/duyet`, { method: "POST" });
      const choThuCong = r.trang_thai === "cho_xu_ly_thu_cong";
      toast(choThuCong ? `Chờ xử lý thủ công — chưa sửa đơn: ${r.loi || ""}`
        : r.ok ? "Đã duyệt và thực hiện" : `Đã duyệt nhưng không thực hiện được: ${r.loi || ""}`, !r.ok && !choThuCong);
    } else if (thuCong) {
      const v = await hoiHop({
        tieu_de: "Xác nhận đã xử lý thủ công",
        nut: "Xác nhận hoàn tất",
        phu: "Chỉ xác nhận sau khi bạn đã tự kiểm tra và sửa đơn trên sổ đơn / ERPNext. Hệ thống sẽ đối soát lại đơn nhưng KHÔNG tự sửa ERPNext.",
        truong: [
          { name: "ghi_chu", label: "Ghi chú kết quả đã xử lý (bắt buộc)", type: "textarea", required: true, maxlength: 1000 },
          { name: "ma_tham_chieu", label: "Mã tham chiếu / chứng từ ERP (nếu có)", maxlength: 120 },
        ],
      });
      if (v === null) return;
      const ghiChu = (v.ghi_chu || "").trim();
      if (ghiChu.length < 3) { toast("Cần ghi chú kết quả xử lý (tối thiểu 3 ký tự).", true); return; }
      nut.disabled = true;
      await api(`/ai-de-xuat/${thuCong.dataset.dxThuCong}/hoan-tat-thu-cong`, {
        method: "POST",
        body: JSON.stringify({ ghi_chu: ghiChu, ma_tham_chieu: (v.ma_tham_chieu || "").trim() }),
      });
      toast("Đã ghi nhận hoàn tất xử lý thủ công");
    } else {
      const canLyDo = tuChoi.dataset.dxLoai === "sua_don";
      const v = await hoiHop({
        tieu_de: "Từ chối đề xuất của AI", nut: "Từ chối", nguy_hiem: true,
        truong: [{ name: "ly_do", label: canLyDo ? "Lý do từ chối (bắt buộc)" : "Lý do (không bắt buộc)", type: "textarea", maxlength: 500 }],
      });
      if (v === null) return;
      if (canLyDo && !(v.ly_do || "").trim()) { toast("Cần lý do từ chối đề xuất sửa đơn.", true); return; }
      const r = await api(`/ai-de-xuat/${tuChoi.dataset.dxTuChoi}/tu-choi`, {
        method: "POST", body: JSON.stringify({ ly_do: v.ly_do || "" })
      });
      toast(r.canh_bao || "Đã từ chối đề xuất", !!r.canh_bao);
    }
  } catch (err) {
    toast(err.message, true);
  } finally {
    nut.disabled = false;
    if (state.openConv) await loadThread(state.openConv);
  }
});
