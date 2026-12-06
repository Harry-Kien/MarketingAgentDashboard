# RB-KN05.2-001 — Business Requirements Baseline v1.0 (bản tổng hợp làm việc)

**Ngày:** 05/12/2026  
**Trạng thái:** Chính sách nghiệp vụ đã xác nhận; ma trận tổng hợp dùng làm đầu vào Gap Analysis, chưa thay thế baseline Release 1 hoặc checklist chính thức.  
**Căn cứ:** Các quyết định trong cuộc trao đổi KN-05.2; báo cáo `KN-05.2_AS_IS_Analysis.md` ngày 05/12/2026. Không phải kết quả nghiệm thu.  
**Mục tiêu:** Xác định WHAT trung lập công nghệ cho hệ thống CSKH đa kênh tích hợp AI Agent; chưa chọn nội bộ, ERPNext hay hai chế độ. Không mặc định mọi chức năng phải nằm trên Dashboard CSKH; bề mặt quản trị và cách thực hiện sẽ đánh giá ở bước thiết kế.

## 1. Phạm vi và quy ước

Must: bắt buộc; Should: nên có; Could: tùy nguồn lực; Won't: ngoài phạm vi hiện tại. SP và TK đã được xác nhận cả đề xuất; GC, DH, KH, VC giữ mức ưu tiên đã đề xuất và các chính sách được xác nhận, theo kết quả rà soát cuối. Bốn thay đổi đã xác nhận: GC-05 Should → Could; TK-05 Must → Should; DH-19 Should → Could; VC-25 Should → Could. SP-14 và SP-20 giữ mã để truy vết nhưng Won't. Không coi các mục chức năng là số task phát triển độc lập. Các quy tắc chi tiết dưới đây tổng hợp từ đề xuất trước; những điểm chưa xác định được ghi ở mục 6.

| Nhóm | Must | Should | Could | Won't | Tổng |
|---|---:|---:|---:|---:|---:|
| Sản phẩm | 13 | 4 | 1 | 2 | 20 |
| Giá và khuyến mãi | 16 | 4 | 2 | 1 | 23 |
| Tồn kho | 13 | 7 | 2 | 1 | 23 |
| Đơn hàng | 21 | 5 | 1 | 2 | 29 |
| Khách hàng | 23 | 7 | 1 | 2 | 33 |
| Vận chuyển | 27 | 2 | 3 | 1 | 33 |
| **Tổng** | 113 | 29 | 10 | 9 | 161 |

## 2. Danh mục chức năng có mã truy vết

### 2.1. Sản phẩm

| Mã | Chức năng | Ưu tiên |
|---|---|---|
| SP-01 | Xem danh sách sản phẩm | Must |
| SP-02 | Tìm kiếm, lọc sản phẩm | Must |
| SP-03 | Xem chi tiết sản phẩm | Must |
| SP-04 | Thêm sản phẩm | Must |
| SP-05 | Chỉnh sửa sản phẩm | Must |
| SP-06 | Xóa sản phẩm chưa phát sinh giao dịch | Should |
| SP-07 | Ngừng và mở lại kinh doanh sản phẩm | Must |
| SP-08 | Quản lý danh mục sản phẩm | Must |
| SP-09 | Quản lý hình ảnh sản phẩm | Must |
| SP-10 | Quản lý thông tin tư vấn sản phẩm | Must |
| SP-11 | Nhập sản phẩm hàng loạt từ Excel | Should |
| SP-12 | Xuất danh mục sản phẩm | Could |
| SP-13 | Quản lý thương hiệu | Should |
| SP-14 | Quản lý biến thể sản phẩm | Won't |
| SP-15 | AI tiếp nhận sản phẩm mới | Must |
| SP-16 | AI tra cứu và tư vấn sản phẩm | Must |
| SP-17 | AI gửi hình ảnh sản phẩm | Must |
| SP-18 | AI nhận biết sản phẩm ngừng bán | Must |
| SP-19 | Quản lý lịch sử thay đổi sản phẩm | Should |
| SP-20 | AI tự thêm, sửa, xóa sản phẩm | Won't |

### 2.2. Giá và khuyến mãi

| Mã | Chức năng | Ưu tiên |
|---|---|---|
| GC-01 | Tra cứu giá bán sản phẩm | Must |
| GC-02 | Thiết lập giá bán sản phẩm | Must |
| GC-03 | Thay đổi giá bán sản phẩm | Must |
| GC-04 | Lưu lịch sử thay đổi giá | Should |
| GC-05 | Thiết lập thời gian hiệu lực của giá | Could |
| GC-06 | Quản lý nhiều bảng giá | Could |
| GC-07 | Xem danh sách chương trình khuyến mãi | Must |
| GC-08 | Tạo chương trình khuyến mãi | Must |
| GC-09 | Chỉnh sửa chương trình khuyến mãi | Must |
| GC-10 | Ngừng hoặc kích hoạt khuyến mãi | Must |
| GC-11 | Tạo và quản lý mã giảm giá | Must |
| GC-12 | Thiết lập điều kiện áp dụng | Must |
| GC-13 | Thiết lập thời gian áp dụng | Must |
| GC-14 | Giới hạn số lượt sử dụng | Must |
| GC-15 | Theo dõi lịch sử sử dụng mã giảm giá | Should |
| GC-16 | Tự động tính khuyến mãi hợp lệ | Must |
| GC-17 | Nhân viên áp dụng mã giảm giá | Must |
| GC-18 | AI tra cứu và tư vấn khuyến mãi | Must |
| GC-19 | AI áp dụng mã giảm giá hợp lệ | Must |
| GC-20 | AI đề xuất giảm giá ngoài chính sách | Should |
| GC-21 | Phê duyệt giảm giá ngoài chính sách | Should |
| GC-22 | Kiểm tra lại giá và khuyến mãi trước khi chốt đơn | Must |
| GC-23 | AI tự tạo chương trình khuyến mãi | Won't |

### 2.3. Tồn kho

| Mã | Chức năng | Ưu tiên |
|---|---|---|
| TK-01 | Xem danh sách tồn kho | Must |
| TK-02 | Tìm kiếm, lọc tồn kho theo sản phẩm | Must |
| TK-03 | Xem chi tiết tồn kho từng SKU | Must |
| TK-04 | Nhập kho | Must |
| TK-05 | Xuất kho thủ công | Should |
| TK-06 | Kiểm kê và điều chỉnh tồn kho | Must |
| TK-07 | Giữ hàng khi chốt đơn | Must |
| TK-08 | Giải phóng hàng khi hủy đơn | Must |
| TK-09 | Xuất kho khi bàn giao hàng | Must |
| TK-10 | Nhập hàng hoàn sau khi kiểm tra | Must |
| TK-11 | Xem lịch sử biến động tồn kho | Must |
| TK-12 | Ngăn chặn bán vượt tồn kho | Must |
| TK-13 | Chống trừ kho và hoàn kho trùng lặp | Must |
| TK-14 | Cảnh báo tồn kho thấp | Should |
| TK-15 | Quản lý lô hàng | Should |
| TK-16 | Quản lý hạn sử dụng | Should |
| TK-17 | Cảnh báo sản phẩm cận hạn | Should |
| TK-18 | Quản lý nhiều kho | Could |
| TK-19 | Chuyển hàng giữa các kho | Could |
| TK-20 | Báo cáo nhập – xuất – tồn | Should |
| TK-21 | AI tra cứu tồn kho | Must |
| TK-22 | AI tra cứu hạn sử dụng | Should |
| TK-23 | AI tự ý nhập kho hoặc kiểm kê | Won't |

### 2.4. Đơn hàng

| Mã | Chức năng | Ưu tiên |
|---|---|---|
| DH-01 | Xem danh sách đơn hàng | Must |
| DH-02 | Tìm kiếm và lọc đơn hàng | Must |
| DH-03 | Xem chi tiết đơn hàng | Must |
| DH-04 | Nhân viên tạo đơn hàng | Must |
| DH-05 | Chỉnh sửa thông tin giao hàng | Must |
| DH-06 | Chỉnh sửa sản phẩm và số lượng | Must |
| DH-07 | Áp dụng mã giảm giá | Must |
| DH-08 | Xác nhận và phê duyệt đơn hàng | Must |
| DH-09 | Hủy đơn hàng | Must |
| DH-10 | Theo dõi trạng thái đơn hàng | Must |
| DH-11 | Lưu lịch sử thay đổi đơn hàng | Must |
| DH-12 | Ghi nhận trạng thái thanh toán | Must |
| DH-13 | In hoặc xuất thông tin đơn hàng | Should |
| DH-14 | Thống kê đơn hàng | Should |
| DH-15 | Tiếp nhận yêu cầu đổi trả | Must |
| DH-16 | Phê duyệt yêu cầu đổi trả | Must |
| DH-17 | Xử lý trả hàng toàn bộ | Must |
| DH-18 | Xử lý trả hàng một phần | Should |
| DH-19 | Đổi sang sản phẩm khác | Could |
| DH-20 | Ghi nhận kết quả hoàn tiền thủ công | Should |
| DH-21 | Tích hợp cổng thanh toán và hoàn tiền tự động | Won't |
| DH-22 | AI tạo đơn hàng | Must |
| DH-23 | AI tra cứu đơn hàng | Must |
| DH-24 | AI sửa đơn theo quyền được cấp | Must |
| DH-25 | AI hủy đơn theo quyền được cấp | Must |
| DH-26 | AI tiếp nhận yêu cầu đổi trả | Must |
| DH-27 | AI đề xuất phương án xử lý đổi trả | Should |
| DH-28 | AI tự quyết định hoàn tiền | Won't |
| DH-29 | AI thông báo kết quả xử lý cho khách | Must |

### 2.5. Khách hàng

| Mã | Chức năng | Ưu tiên |
|---|---|---|
| KH-01 | Xem danh sách khách hàng | Must |
| KH-02 | Tìm kiếm và lọc khách hàng | Must |
| KH-03 | Xem chi tiết hồ sơ Customer 360 | Must |
| KH-04 | Tự động tạo hồ sơ khi khách liên hệ | Must |
| KH-05 | Thêm khách hàng thủ công | Should |
| KH-06 | Chỉnh sửa thông tin khách hàng | Must |
| KH-07 | Quản lý địa chỉ giao hàng | Must |
| KH-08 | Quản lý trường thông tin tùy chỉnh | Must |
| KH-09 | Quản lý ghi chú khách hàng | Must |
| KH-10 | Phân công nhân viên phụ trách | Must |
| KH-11 | Liên kết tài khoản khách hàng đa kênh | Must |
| KH-12 | Gộp hồ sơ khách hàng trùng lặp | Must |
| KH-13 | Hoàn tác gộp hồ sơ | Must |
| KH-14 | Gắn nhãn khách hàng | Must |
| KH-15 | Phân nhóm khách hàng | Should |
| KH-16 | Phân nhóm tự động theo quy tắc | Should |
| KH-17 | Phân hạng thành viên VIP | Could |
| KH-18 | Chương trình tích điểm khách hàng | Won't |
| KH-19 | Xem lịch sử hội thoại đa kênh | Must |
| KH-20 | Xem lịch sử mua hàng | Must |
| KH-21 | Xem lịch sử khiếu nại và yêu cầu hỗ trợ | Should |
| KH-22 | Thống kê tổng giá trị mua hàng | Should |
| KH-23 | Xem lịch sử thay đổi hồ sơ | Should |
| KH-24 | AI tra cứu hồ sơ khách hàng | Must |
| KH-25 | AI tra cứu lịch sử mua hàng | Must |
| KH-26 | AI ghi nhớ nhu cầu và sở thích khách hàng | Must |
| KH-27 | AI cá nhân hóa nội dung tư vấn | Must |
| KH-28 | AI cập nhật thông tin khách đã xác nhận | Must |
| KH-29 | AI đề xuất gắn nhãn khách hàng | Should |
| KH-30 | AI tự động gộp hồ sơ khách hàng | Won't |
| KH-31 | Quản lý sự đồng thuận của khách hàng | Must |
| KH-32 | Xử lý yêu cầu xóa hoặc ẩn danh dữ liệu | Must |
| KH-33 | Phân quyền truy cập hồ sơ khách hàng | Must |

### 2.6. Vận chuyển

| Mã | Chức năng | Ưu tiên |
|---|---|---|
| VC-01 | Kết nối GHN | Must |
| VC-02 | Kết nối GHTK | Must |
| VC-03 | Quản lý cấu hình kết nối | Must |
| VC-04 | Kiểm tra trạng thái kết nối | Must |
| VC-05 | Kích hoạt, ngừng và chuyển hãng vận chuyển | Must |
| VC-06 | Sử dụng nhiều hãng đồng thời | Could |
| VC-07 | Xem danh sách vận đơn | Must |
| VC-08 | Tìm kiếm và lọc vận đơn | Must |
| VC-09 | Xem chi tiết vận đơn | Must |
| VC-10 | Tính phí vận chuyển | Must |
| VC-11 | Nhân viên tạo vận đơn | Must |
| VC-12 | Hủy vận đơn | Must |
| VC-13 | Chống tạo vận đơn trùng lặp | Must |
| VC-14 | Cập nhật trạng thái qua Webhook | Must |
| VC-15 | Chủ động tra cứu trạng thái từ hãng | Must |
| VC-16 | Đối soát vận đơn khi mất kết nối hoặc timeout | Must |
| VC-17 | Lưu lịch sử trạng thái vận chuyển | Must |
| VC-18 | In hoặc tải nhãn vận đơn | Should |
| VC-19 | So sánh phí giữa nhiều hãng vận chuyển | Could |
| VC-20 | Ghi nhận thời điểm bàn giao hàng | Must |
| VC-21 | Xử lý giao hàng thất bại | Must |
| VC-22 | Xử lý vận đơn đang hoàn và đã hoàn | Must |
| VC-23 | Liên kết hàng hoàn với nghiệp vụ nhập kho | Must |
| VC-24 | Ghi nhận số tiền thu hộ COD | Must |
| VC-25 | Đối soát tiền COD với hãng vận chuyển | Could |
| VC-26 | AI tra cứu phí vận chuyển | Must |
| VC-27 | AI tạo vận đơn theo quyền được cấp | Must |
| VC-28 | AI tra cứu trạng thái vận đơn | Must |
| VC-29 | AI thông báo mã vận đơn cho khách | Must |
| VC-30 | AI thông báo thay đổi trạng thái giao hàng | Must |
| VC-31 | AI yêu cầu hủy vận đơn theo quyền được cấp | Must |
| VC-32 | AI hỗ trợ xử lý giao hàng thất bại | Should |
| VC-33 | AI tự thay đổi cấu hình hãng vận chuyển | Won't |

## 3. Chính sách và quy tắc nghiệp vụ

### 3.1. Sản phẩm
- SKU độc lập, không sản phẩm cha–biến thể, thuộc tính động, BOM, quản lý nhà cung cấp hay quy đổi đơn vị phức tạp. Một đơn vị tính chính mỗi SKU.
- Dữ liệu: mã, tên, danh mục, thương hiệu, dung tích, đơn vị tính, giá/tồn hiển thị, mô tả, thành phần, công dụng, loại da phù hợp, cách dùng, lưu ý, ảnh đại diện/chi tiết và nguồn gốc ảnh, trạng thái, ngày tạo/cập nhật. Giá/tồn do nhóm nghiệp vụ tương ứng quản lý. Giá vốn không phải yêu cầu đã chốt.
- BR-SP-01: SKU duy nhất.
- BR-SP-02: Không xóa sản phẩm đã phát sinh giao dịch, chỉ ngừng bán.
- BR-SP-03: Sản phẩm ngừng bán không được tạo đơn mới.
- BR-SP-04: Thay đổi sản phẩm không làm đổi lịch sử giao dịch.
- BR-SP-05: AI chỉ tư vấn từ thông tin doanh nghiệp cung cấp/phê duyệt.
- BR-SP-06: AI không tự thay đổi sản phẩm.
- BR-SP-07: SKU đủ điều kiện phải được AI tra cứu không cần sửa code/restart.
- BR-SP-08: Giá/tồn chốt đơn lấy từ nguồn có thẩm quyền, không lấy dữ liệu tĩnh RAG.
- Quyền: quản trị viên/nhân viên theo quyền quản trị sản phẩm; AI tra cứu, tư vấn, gửi ảnh, không CRUD.

### 3.2. Giá và khuyến mãi

| Mã | Loại / điều kiện khuyến mãi | Ưu tiên |
|---|---|---|
| KM-01 | Giảm theo phần trăm | Must |
| KM-02 | Giảm số tiền cố định | Must |
| KM-03 | Giảm theo sản phẩm | Must |
| KM-04 | Giảm theo giá trị đơn hàng | Must |
| KM-05 | Miễn phí vận chuyển | Should |
| KM-06 | Mua X tặng Y | Should |
| KM-07 | Combo | Could |
| KM-08 | Theo nhóm khách hàng | Could |
| KM-09 | Theo khung giờ | Could |
| KM-10 | Tích điểm đổi ưu đãi | Won't |

KM-01–10 là các phân loại bổ sung cho GC, không cộng thêm vào 161 mục. Phần trăm/cố định là cách tính; sản phẩm/giá trị đơn là phạm vi/điều kiện.

- Một chương trình/đơn, không cộng dồn; hỗ trợ tự động hoặc nhập mã; AI đề xuất giảm ngoài chính sách, người có thẩm quyền duyệt (GC-20/21 Should); hoàn lượt mã nếu hủy trước bàn giao hãng.
- Thông tin chương trình: mã, tên, mô tả, tự động/nhập mã, loại và mức giảm, trần giảm, sản phẩm/danh mục áp dụng, giá trị hoặc lượng tối thiểu, thời gian, tổng lượt và lượt mỗi khách, trạng thái, người tạo/cập nhật.
- BR-GC-01: Giá bán không âm.
- BR-GC-02: Thay đổi giá không sửa giá trị đơn lịch sử.
- BR-GC-03: Mã giảm giá duy nhất.
- BR-GC-04: Chỉ áp dụng khi còn hiệu lực và đủ điều kiện.
- BR-GC-05: Tổng tiền sau giảm không âm.
- BR-GC-06: AI không tự quyết giảm ngoài chính sách.
- BR-GC-07: Kiểm tra lại giá và khuyến mãi trước chốt.
- BR-GC-08: Giá trị thay đổi so với báo giá phải được khách xác nhận lại.
- BR-GC-09: Kiểm soát lượt mã đồng thời, không vượt giới hạn.
- BR-GC-10: Lưu giá gốc, mức giảm, chương trình và giá cuối lúc chốt.
- Quyền: admin/nhân viên theo quyền thiết lập giá và chương trình; AI tra cứu/áp dụng hợp lệ/đề xuất ngoại lệ, không phê duyệt ngoại lệ.

### 3.3. Tồn kho
- Một kho ở phạm vi bắt buộc; đa kho/chuyển kho Could. Không quản lý kệ, mua hàng, dự báo hoặc tự đặt hàng nhà cung cấp.
- Tách tồn thực tế, tồn đã giữ, tồn khả dụng = tồn thực tế − tồn đã giữ (trong mô hình hàng đủ điều kiện bán). Giữ khi xác nhận/duyệt thành công, không giữ khi chờ duyệt. Bàn giao thực tế: giảm tồn thực tế và giải phóng lượng giữ tương ứng. Hủy trước xuất: chỉ giải phóng giữ. Hàng hoàn phải được kiểm tra trước nhập lại.
- BR-TK-01: Không để tồn thực tế hoặc khả dụng âm.
- BR-TK-02: Một nguồn có thẩm quyền cho tồn mỗi SKU.
- BR-TK-03: AI tư vấn theo tồn khả dụng.
- BR-TK-04: Kiểm tra và giữ hàng chống xung đột đồng thời.
- BR-TK-05: Hủy trước xuất giải phóng giữ hàng.
- BR-TK-06: Đã xuất không tự cộng kho khi yêu cầu hủy.
- BR-TK-07: Kiểm tra hàng hoàn thực tế trước nhập.
- BR-TK-08: Lưu lịch sử và nguyên nhân biến động.
- BR-TK-09: AI không tự điều chỉnh số liệu kho.
- BR-TK-10: Chống giữ/xuất/hoàn trùng giao dịch.

### 3.4. Đơn hàng
- Sáu chính sách đã xác nhận: giữ hàng khi xác nhận/duyệt thành công; sửa trực tiếp trước tạo vận đơn, sau đó xử lý vận đơn trước; AI sửa/hủy theo ủy quyền và điều kiện, ngoài quyền chuyển phê duyệt; AI tiếp nhận/kiểm tra/đề xuất đổi trả, nhân viên phê duyệt và kiểm hàng; COD và ghi nhận chuyển khoản thủ công; ghi lượt mã khi xác nhận và kiểm tra lại lúc duyệt.
- Vòng đời đề xuất: chờ duyệt (nếu cần) → xác nhận → chuẩn bị → bàn giao → đang giao → hoàn thành; có nhánh hủy, giao thất bại/giao lại/hoàn, đổi trả. Tách trạng thái đơn, hàng hóa, thanh toán, vận chuyển, đổi trả; tên trạng thái kỹ thuật chưa chốt.
- BR-DH-01: Mã đơn duy nhất.
- BR-DH-02: Có xác nhận khách trước chốt.
- BR-DH-03: Kiểm tra giá, khuyến mãi, tồn khả dụng trước xác nhận.
- BR-DH-04: Giữ hàng khi xác nhận thành công.
- BR-DH-05: Sửa đơn kiểm tra lại giá/tồn/khuyến mãi bị ảnh hưởng.
- BR-DH-06: Thay đổi quyền lợi khách phải xác nhận lại.
- BR-DH-07: Hủy trước xuất giải phóng hàng giữ.
- BR-DH-08: Hoàn lượt mã khi hủy trước bàn giao hãng.
- BR-DH-09: Đã giao thành công không hủy trực tiếp, chuyển đổi trả.
- BR-DH-10: AI chỉ thực hiện trong phạm vi ủy quyền.
- BR-DH-11: Không xóa cứng đơn đã giao dịch.
- BR-DH-12: Lưu lịch sử, người thực hiện và lý do.
- BR-DH-13: Chống tạo đơn/giao dịch trùng.

### 3.5. Khách hàng
- Sáu chính sách xác nhận: phát hiện/đề xuất hồ sơ trùng, nhân viên xác nhận gộp; AI cập nhật trường cho phép khi khách xác nhận, định danh quan trọng kiểm tra bổ sung; nhiều địa chỉ; lịch sử mua liên kết khách trong phạm vi quyền; nhãn thủ công và theo quy tắc; trí nhớ cần thiết có nguồn gốc, kiểm soát/xóa được.
- Customer 360 là hồ sơ thống nhất; trí nhớ AI không thay thế dữ liệu đã xác minh. Hồ sơ gồm định danh, liên hệ, địa chỉ, giao dịch, hội thoại, nhãn, ghi chú, chủ sở hữu, đồng thuận; trí nhớ gồm nhu cầu, sở thích và ngữ cảnh có nguồn gốc.
- BR-KH-01: Mã khách nội bộ duy nhất.
- BR-KH-02: Một khách liên kết nhiều tài khoản giao tiếp.
- BR-KH-03: Không tự gộp theo tên hoặc số điện thoại chưa xác minh.
- BR-KH-04: Gộp có lịch sử và hoàn tác.
- BR-KH-05: Cập nhật từ dữ liệu xác nhận.
- BR-KH-06: Đổi hồ sơ không đổi giao dịch lịch sử.
- BR-KH-07: AI truy cập đúng phạm vi.
- BR-KH-08: Không ghi đè dữ liệu xác minh bằng suy luận AI.
- BR-KH-09: Lịch sử mua theo định danh khách, không giới hạn một hội thoại.
- BR-KH-10: Bảo vệ dữ liệu, lưu trữ/xóa/ẩn danh theo chính sách.
- BR-KH-11: Truy vết thay đổi quan trọng.
- Quyền: gộp/hoàn tác, xóa/ẩn danh bởi người có quyền; AI không tự gộp/xóa; AI cập nhật có điều kiện, đề xuất nhãn. Cách liên kết ERP Customer chưa chọn.

### 3.6. Vận chuyển
- Bảy chính sách xác nhận: một hãng tạo vận đơn mới tại một thời điểm, admin chuyển hãng; AI tạo theo điều kiện/ủy quyền; AI hủy trước lấy hàng nếu hãng hỗ trợ, khác thì chuyển người; xuất kho theo xác nhận bàn giao thực tế hoặc sự kiện lấy hàng đáng tin; hãng là nguồn trạng thái vận đơn; thông báo tự động các mốc quan trọng; nhân viên nhận và kiểm tra hàng hoàn trước nhập.
- Luồng: xác nhận đơn/giữ hàng → tạo vận đơn → chờ lấy → bàn giao/xuất kho → đang giao → giao thành công; giao thất bại có thể giao lại hoặc hoàn. Hủy vận đơn khác hủy đơn.
- BR-VC-01: Chỉ tạo vận đơn khi đơn xác nhận, đủ thông tin, giữ hàng thành công.
- BR-VC-02: Một vận đơn hoạt động/đơn tại một thời điểm.
- BR-VC-03: COD = số tiền khách còn phải thanh toán.
- BR-VC-04: Tạo vận đơn không xuất kho.
- BR-VC-05: Xuất kho có bằng chứng bàn giao tin cậy.
- BR-VC-06: Không tạo lại khi chưa rõ kết quả lần trước.
- BR-VC-07: Webhook trùng không gây giao dịch trùng.
- BR-VC-08: Không tự nhập kho theo trạng thái đã hoàn của hãng.
- BR-VC-09: Hủy vận đơn không mặc nhiên hủy đơn.
- BR-VC-10: AI thực hiện trong ủy quyền.
- BR-VC-11: Không suy diễn trạng thái giao khi thiếu thông tin hãng.
- BR-VC-12: Lưu lịch sử, kết quả, lỗi tích hợp.
- Quyền: admin quản lý kết nối, nhân viên theo quyền tạo/hủy/xác nhận bàn giao/kiểm hàng; AI tra cứu, tạo/hủy theo ủy quyền, thông báo và đề xuất xử lý, không tự đổi cấu hình hay xác nhận bàn giao bằng suy luận.

## 4. Quy tắc liên nghiệp vụ đã xác nhận

| Mã | Quy tắc |
|---|---|
| BR-CROSS-01 | Khi duyệt đơn, kiểm tra lại giá, tồn kho, khuyến mãi; nếu điều kiện thay đổi yêu cầu xác nhận lại. |
| BR-CROSS-02 | Khi sửa đơn, cập nhật nhất quán đơn, lượng giữ, khuyến mãi, phí vận chuyển và COD bị ảnh hưởng. |
| BR-CROSS-03 | Hủy vận đơn để tạo lại không tự giải phóng hàng hoặc hoàn lượt mã. |
| BR-CROSS-04 | Chuyển hãng chỉ đổi hãng tạo vận đơn mới; vận đơn cũ vẫn phải được theo dõi/xử lý. |
| BR-CROSS-05 | Bảo toàn thông tin giá, sản phẩm, người nhận tại thời điểm giao dịch trong lịch sử. |
| BR-CROSS-06 | AI không báo thành công khi nghiệp vụ chưa thành công hoặc chưa rõ kết quả. |

## 5. Trách nhiệm và truy vết liên nhóm

Giữ nguyên mã gốc để không mất truy vết. Không cộng trùng khối lượng triển khai cho các yêu cầu sử dụng chung dịch vụ. Các liên kết dưới đây là chuẩn hóa đề xuất, không xóa yêu cầu gốc.

| Nghiệp vụ dùng chung | Chủ trách nhiệm nghiệp vụ | Yêu cầu liên quan |
|---|---|---|
| Giá/tồn hiển thị sản phẩm | GC/TK | SP-01/03/16; GC-01; TK-01/03/21 |
| Áp mã và tính tiền | GC | GC-16/17/19/22; DH-07/22 |
| Giữ/giải phóng | TK | TK-07/08/12/13; DH-08/09/22/25 |
| Hoàn lượt mã | GC | BR-GC-09; BR-DH-08; DH-09/25 |
| Địa chỉ | KH | KH-07/28; DH-05 |
| Bàn giao/xuất kho | TK, nhận bằng chứng VC | TK-09/13; VC-20 |
| Nhập hàng hoàn | TK | TK-10; DH-15–19; VC-22/23 |
| Tạo/hủy vận đơn | VC | VC-11/12/27/31; DH-05/06/09/24/25 |
| Lịch sử mua | DH cung cấp, KH sử dụng | DH-01/03/23; KH-20/25 |
| Thanh toán/COD | DH, VC truyền số tiền và nhận kết quả | DH-12/20; VC-24/25 |
| Thông báo khách | CSKH/AI, nhận sự kiện DH/VC | DH-29; VC-29/30 |

Phụ thuộc chính: sản phẩm → giá/khuyến mãi và tồn; khách hàng + giá + tồn → xác nhận/sửa/hủy đơn; đơn đã xác nhận và giữ hàng → vận chuyển; kết quả bàn giao/hoàn → nghiệp vụ kho; các AI Tool gọi dịch vụ nghiệp vụ tương ứng, không phát triển logic nghiệp vụ riêng. Không phải thứ tự triển khai kỹ thuật cuối cùng.

## 6. Điểm cần làm rõ, không tự coi là đã chốt

- Chính sách đã xác nhận có giá trị; các mức ưu tiên ban đầu GC/DH/KH/VC chưa được người dùng xác nhận riêng từng dòng, ngoài các mục đã rà soát và các loại KM. Dùng ma trận làm baseline làm việc, ghi nhận mọi xung đột trước khi đóng chính thức. Đặc biệt KH-16 (Should) và GC-20/21, DH-27 (Should) cần phân biệt chính sách bắt buộc khi triển khai với mức ưu tiên triển khai tính năng.
- Chưa quyết định cách chọn giữa nhiều khuyến mãi hợp lệ (khách chọn hay tự chọn lợi nhất), cách tính/ưu tiên giảm ngoài chính sách so với chương trình, làm tròn, xử lý lượt mã khi sửa đơn, chi tiết điều kiện từng chương trình.
- Chưa xác định cách lưu hàng không đạt chất lượng, kiểm kê khi tồn thực tế thấp hơn lượng giữ, giữ hàng hết hạn, hoặc các trường hợp bàn giao một phần. Không tự giả định đã hỗ trợ.
- Chưa chốt điều kiện cụ thể đổi trả, thanh toán/hoàn tiền thủ công, phạm vi sửa đơn sau bàn giao, quy tắc nhận diện và xác minh khách, phân quyền chi tiết từng trường.
- Chưa xác định chính sách chuyển hãng với đơn đang giao trên cấu hình KN-05.1; không bỏ chốt bảo vệ trước khi phân tích. Cần kiểm tra API GHN/GHTK cho hủy, lấy hàng, đối soát và thông báo theo từng kênh.
- Chưa xác định phiên bản ERPNext, quyền API, Custom Fields, cấu hình thực tế, mức độ dùng ERP tại doanh nghiệp mục tiêu. Không suy luận từ `.env` mẫu, test mock hoặc khả năng ERP chung.
- Chưa phân tích thay đổi so với baseline Release 1 và checklist hiện hành. Không tự mở rộng quyền AI hoặc phạm vi Release 1, cần ghi nhận change request nếu khác.

## 7. Tiêu chí kiểm tra xuyên suốt (đầu vào Gap Analysis, chưa phải AC đầy đủ)

- SKU mới có đủ dữ liệu thương mại và tư vấn được sử dụng không restart; SKU ngừng bán không được chốt; lịch sử không đổi.
- Đơn chờ duyệt không giữ kho/lượt mã; khi duyệt lại kiểm tra điều kiện và xác nhận của khách nếu thay đổi. Hai đơn cạnh tranh không vượt tồn hay giới hạn mã; khi lỗi không báo thành công.
- Ví dụ kho 100, chốt 5: thực tế 100, giữ 5, khả dụng 95; bàn giao: 95/0/95; hủy trước bàn giao (thay cho xuất): 100/0/100. Hàng hoàn đạt kiểm tra mới nhập lại. Sự kiện trùng không tăng/giảm lần hai.
- Sửa đơn điều chỉnh lượng giữ và các khoản liên quan nhất quán; nếu chưa xử lý được vận đơn hoặc kết quả chưa rõ, không hoàn tất sửa một phần.
- Hủy vận đơn để tạo lại không hủy đơn, không hoàn mã/giải phóng hàng. Đổi hãng không bỏ theo dõi vận đơn cũ. Webhook trùng, đến muộn hoặc timeout phải được xử lý an toàn.
- Gộp khách có kiểm tra và hoàn tác, không tự gộp; lịch sử theo định danh và quyền; trí nhớ có nguồn gốc và xóa được; dữ liệu giao dịch lịch sử không bị đổi theo hồ sơ.

## 8. Ràng buộc bước tiếp theo

Gap Analysis chỉ đánh giá hiện trạng và chênh lệch đối với từng mã yêu cầu, không chọn kiến trúc, không sửa code/cấu hình/checklist, không chạy giao dịch ghi production/ERPNext thật. Giữ riêng khả năng có sẵn của ERPNext, khả năng đã tích hợp và bằng chứng nghiệm thu. Sau Gap Analysis mới phân tích ba phương án theo TC-01–12 đã thảo luận (đáp ứng yêu cầu, tái sử dụng code, phát triển mới, sửa đổi, phức tạp, nhất quán, rủi ro, tài nguyên, bảo trì/mở rộng, doanh nghiệp mục tiêu, trọng tâm khóa luận, kiểm thử).
