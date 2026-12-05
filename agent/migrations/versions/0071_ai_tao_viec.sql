-- AI CHỦ ĐỘNG TẠO CÔNG VIỆC (GAP-17-02, mục 14.3 và 17.5 — 06.12.2026).
--
-- Công cụ `tao_cong_viec` của AI tạo việc nguồn 'agent'. Nhưng nguồn 'agent'
-- đã mang HAI nghĩa cũ, mỗi nghĩa có một luật riêng:
--   * việc tự sinh cũ "Khách cần người trả lời" (trước mục 14.2) — Resolve
--     và trả-về-agent ĐÓNG HỘ nó (`giai_quyet.dong_viec_tu_sinh`);
--   * việc xử lý ĐƠN (`loai_xu_ly_don`) — `idx_cong_viec_agent_mot_viec`
--     giữ MỘT việc mở mỗi hội thoại, và `tao_tu_yeu_cau_xu_ly_don` UPSERT
--     lên chính việc đang chiếm chỗ ấy.
--
-- Để việc AI chủ động tạo lọt vào hai luật đó là hai lỗi im lặng: Resolve
-- đóng hộ "gọi lại khách hẹn giao" như thể đã làm xong, và yêu cầu huỷ đơn
-- của khách GHI ĐÈ tiêu đề/mô tả lên việc AI vừa tạo. Nên phải PHÂN BIỆT được
-- ở CSDL, không chỉ trong mã — cột cờ dưới đây.

ALTER TABLE cong_viec ADD COLUMN IF NOT EXISTS ai_chu_dong BOOLEAN NOT NULL DEFAULT false;

-- Chỉ mục "một việc agent đang mở mỗi hội thoại" giữ NGUYÊN nghĩa cho hai
-- loại cũ, chỉ loại việc AI chủ động ra. Bộ chỉ mục mới hẹp hơn bộ cũ nên
-- dữ liệu đang chạy không thể vi phạm nó.
DROP INDEX IF EXISTS idx_cong_viec_agent_mot_viec;
CREATE UNIQUE INDEX IF NOT EXISTS idx_cong_viec_agent_mot_viec
    ON cong_viec (conversation_id)
    WHERE nguon = 'agent' AND NOT ai_chu_dong AND trang_thai IN ('moi', 'dang_lam');

-- Chống trùng việc AI chủ động: một việc ĐANG MỞ cho cùng tiêu đề trên cùng
-- hội thoại. Ở CSDL chứ không chỉ trong mã: hai lượt trả lời song song cùng
-- thấy "chưa có việc". Không giới hạn theo trạng thái thì việc đã xong chặn
-- mãi lần tạo lại — nên chỉ mục một-phần chỉ tính việc đang mở.
CREATE UNIQUE INDEX IF NOT EXISTS idx_cong_viec_ai_mot_tieu_de
    ON cong_viec (conversation_id, lower(tieu_de))
    WHERE ai_chu_dong AND trang_thai IN ('moi', 'dang_lam');
