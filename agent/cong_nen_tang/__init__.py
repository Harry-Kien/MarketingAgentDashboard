"""
Cổng nền tảng — tiến trình RIÊNG, đứng trước mọi cửa hàng.

Vì sao có nó: Meta và Zalo cho mỗi ứng dụng đúng MỘT địa chỉ webhook và một
địa chỉ quay về sau đăng nhập, còn mô hình triển khai là mỗi cửa hàng một
container, một tên miền. Muốn mọi cửa hàng dùng chung một ứng dụng (chủ cửa
hàng chỉ bấm "Đăng nhập Facebook", không phải tự tạo ứng dụng nhà phát triển)
thì phải có một nơi nhận thay rồi chia về đúng cửa hàng.

Cổng cố ý KHÔNG nhập `agent.config`, CSDL hay tầng kênh của cửa hàng: nó
không có CSDL cửa hàng nào để đọc, và càng ít mã chạy ở chỗ nhìn thấy tin
của mọi cửa hàng thì càng ít chỗ để chia nhầm.

Gói này giữ phần KHÔNG nói HTTP (sổ cửa hàng, bảng tuyến, chữ ký); app HTTP
ở `agent/api/cong_nen_tang.py`. Vận hành: docs/deployment/cong-nen-tang.md.
"""
