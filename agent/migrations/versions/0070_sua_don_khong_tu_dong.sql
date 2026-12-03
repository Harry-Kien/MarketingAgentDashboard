-- SỬA ĐƠN ĐÃ XÁC NHẬN: KHÔNG BAO GIỜ Ở MỨC "TỰ ĐỘNG" (GAP-17-01, 03.12.2026).
--
-- Từ bản này, duyệt một đề xuất `sua_don` thì hệ thống SỬA THẬT Sales Order
-- trên ERPNext ("Update Items") khi đủ điều kiện. Chủ dự án chốt: sửa một
-- chứng từ đã vào sổ luôn cần NGƯỜI có thẩm quyền duyệt — AI không tự sửa.
--
-- Ràng buộc nằm HAI chỗ, đúng nguyên tắc của repo:
--   mã   agent/core/uy_quyen.py — `muc_cho_phep` của `sua_don` không có
--        `tu_dong`; API và `luu_chinh_sach` từ chối; `muc_hop_le` kẹp về
--        mặc định nếu đọc phải giá trị lạ.
--   CSDL dưới đây — một câu UPDATE tay hay một bản mã sau quên kiểm cũng
--        không đưa được `sua_don` lên Tự động.
--
-- Trước 0070 `sua_don` có `ho_tro=False` nên API không ghi được dòng nào cho
-- nó; câu UPDATE dưới chỉ phòng dòng chèn tay — siết về Có phê duyệt (an
-- toàn hơn), không nới. Không có nó thì một dòng như thế làm ALTER bên dưới
-- hỏng và ứng dụng KHÔNG KHỞI ĐỘNG ĐƯỢC.
UPDATE ai_uy_quyen SET muc = 'co_phe_duyet', sua_boi = 'migration-0070', sua_luc = now()
 WHERE hanh_dong = 'sua_don' AND muc = 'tu_dong';

ALTER TABLE ai_uy_quyen DROP CONSTRAINT IF EXISTS ai_uy_quyen_sua_don_khong_tu_dong;
ALTER TABLE ai_uy_quyen ADD CONSTRAINT ai_uy_quyen_sua_don_khong_tu_dong
    CHECK (hanh_dong <> 'sua_don' OR muc <> 'tu_dong');
