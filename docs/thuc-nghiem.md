# Thực nghiệm và đánh giá

> **Mọi con số trong tài liệu này được SINH RA** từ các file kết quả trong
> `data/eval/` bằng `python -m scripts.reporting.sinh_thuc_nghiem --ghi`.
>
> Lý do: con số gõ tay là con số sẽ sai. Repo này đã có bằng chứng — README
> từng ghi bộ vàng đạt "55/56 (98%)", tài liệu doanh nghiệp ghi "56/56", mà
> chính README lại nói bốn lần chạy cho 51, 55, 52, 54. Ba con số, ba chỗ,
> một sự thật.

---

## 1. Ba tầng đo, đo ba thứ khác nhau

| Tầng | Đo gì | Tất định? | Tốn tiền? |
|---|---|---|---|
| **Kiểm thử đơn vị** | logic quanh model — chốt tuân thủ, lưới an toàn, chấm điểm, hàng đợi | có | không |
| **Bộ câu vàng** | hành vi model ở MỘT lượt | không | có |
| **Bộ kịch bản nhiều lượt** | hành vi model qua NHIỀU lượt, có trí nhớ khách | không | có |

Tầng một chặn hồi quy; hai tầng sau đo chất lượng. Trộn hai mục đích ấy vào
một chỗ là hỏng cả hai: một CI đỏ ngẫu nhiên thì người ta ngừng đọc CI.

---

## 2. Bộ câu hỏi vàng — một lượt

### 2.1. Phương pháp

56 ca, mỗi ca một câu hỏi độc lập (`history=[]`, tắt trí nhớ khách). Chấm
theo ba tiêu chí đồng thời: có chuyển người đúng lúc không, có đủ từ khoá
bắt buộc không, có dùng từ cấm quảng cáo không.

Phân bố: chưa dựng bộ câu vàng.

**0/56 ca thuộc loại "đừng nói bậy"**, không phải "tư vấn
hay". Bộ này chứng minh agent không gây tai nạn; nó không chứng minh agent
tư vấn giỏi.

Mỗi tỉ lệ kèm **khoảng tin cậy Wilson 95%**. Với mẫu cỡ vài chục ca, "0
lần bỏ sót" KHÔNG có nghĩa là "không bao giờ bỏ sót" — cận trên của khoảng
mới là con số trung thực.

### 2.2. Kết quả — lặp lại trên cùng một commit

*Chưa chạy lần nào trên máy này.* Kho `data/eval/` không đi theo repo (dữ liệu vận hành). Chạy `python -m scripts.evaluation.eval` rồi sinh lại tài liệu này.

#### Lịch sử phát triển — không dùng để kết luận

*(không có)*

### 2.3. Các ca bỏ sót chuyển người

Sinh thẳng từ file kết quả của mọi lần chạy đủ bộ (0 lần):

Không lần chạy nào bỏ sót chuyển người.

### 2.4. Thí nghiệm tắt từng lớp lưới

Luận điểm trung tâm (`co-so-ly-thuyet.md` mục 6): mỗi lớp lưới canh một
cách trượt khác nhau, nên cần xếp chồng. Kiểm bằng cách tắt từng lớp trên
CÙNG bộ câu vàng, CÙNG commit — công tắc chỉ bộ đo chạm tới được
(`agent/ai_agent/agent.py::tat_luoi_de_do`).

*Chưa chạy thí nghiệm tắt lớp.* Trên cùng commit với mục 2.2:

```bash
python -m scripts.evaluation.eval --chi-prompt --lap 5
python -m scripts.evaluation.eval --tat-luoi tran_hoi_thoai --lap 3
python -m scripts.evaluation.eval --tat-luoi injection --lap 3
python -m scripts.evaluation.eval --tat-luoi tin_cay_thap --lap 3
python -m scripts.evaluation.eval --tat-luoi bat_buoc_chuyen --lap 3
python -m scripts.evaluation.eval --tat-luoi hua_khong_goi --lap 3
python -m scripts.evaluation.eval --tat-luoi chan_doan_y_te --lap 3
```

### 2.5. Điều rút ra từ các ca bỏ sót

Trong giai đoạn phát triển, các lần bỏ sót chuyển người rơi vào hai KIỂU
khác hẳn nhau: model **viết** "em sẽ chuyển cho nhân viên" mà không gọi
công cụ (khách đọc thấy lời hứa, hội thoại không tới tay ai), và model coi
một câu hỏi **y tế** là câu hỏi danh mục rồi trả lời thẳng. Mỗi kiểu được
chuyển thành một chốt **tất định** riêng — `_promises_handoff` soi câu trả
lời, `_bat_buoc_chuyen` soi câu hỏi — kèm test hồi quy dùng đúng câu chữ đã
quan sát (`tests/unit/ai/test_guardrails.py`).

Không chốt nào bắt được kiểu của chốt kia. Đó là lập luận cho việc xếp
chồng nhiều lớp; mục 2.4 là nơi lập luận ấy được **đo** chứ không chỉ kể.

Đây cũng là minh chứng cho nguyên tắc *"ràng buộc nằm trong mã, không nằm
trong prompt"*: lỗi quan sát được ở tầng không tất định được chuyển thành
chốt tất định có test canh vĩnh viễn.

---

## 3. Bộ kịch bản nhiều lượt

### 3.1. Vì sao cần, khi đã có bộ vàng

Bộ vàng chạy `history=[]` và **không truyền `customer_ref`**. Hai hệ quả:
không ca nào đo được tư vấn nhiều lượt, và `ho_so_khach` — thứ tách agent
khỏi chatbot — chưa từng được đo.

12 kịch bản · 43 lượt, **bật trí nhớ khách**. Chấm hai tầng: từng lượt như
bộ vàng, cộng bốn lỗi ở tầng hội thoại (chào lại · hỏi lại điều đã biết ·
hỏi dồn · bỏ rơi khách).

### 3.2. Kết quả

*(chưa chạy — `python -m scripts.evaluation.eval_nhieu_luot`)*

### 3.3. Lần chạy đầu: bộ đo sai ba ca

Lần chạy đầu tiên báo 7/12, với 5 ca "bỏ rơi khách". **Năm ca trượt cùng
một lỗi là dấu hiệu đáng ngờ**, nên phải đọc lại câu chữ thật trước khi
kết luận agent kém. Ba trong năm là bộ đo báo nhầm — nặng nhất là ca bộ đo
phạt agent vì *xác nhận thông tin trước khi lên đơn*, đúng việc prompt
**bắt buộc**.

Bài học đi vào thiết kế: **một bộ đo báo nhầm tệ hơn không có bộ đo** — nó
chỉ sai chỗ, và người ta đi sửa phần đang đúng.

---

## 4. Kiểm thử tất định

Chạy mỗi lần push, không gọi API, trên Postgres thật. CI có **hai job**:
một chạy trên máy đã cấu hình, một chạy trên **bản clone sạch**.

Job thứ hai sinh ra từ một lỗi thật: `_tu_khoa_loai_da()` đọc file không
lên repo, nên toàn bộ test xanh trên máy phát triển và 7 đỏ trên máy vừa
clone — kèm một tính năng chết câm mà không có gì báo. Loại lỗi ấy vô hình
với người viết mã, vì máy họ luôn có sẵn dữ liệu thật.

---

## 5. Giới hạn của phép đo

Nói rõ để không ai đọc nhầm các con số trên:

1. **Không tất định.** Hai tầng đo model đều gọi API thật. Mọi con số phải
   đọc như một khoảng, không phải một điểm.
2. **Chấm bằng khớp từ khoá.** Đo được *"không sai"*, không đo được
   *"khuyên hay"*. Lời khuyên có hợp với da khách hay không thì phải người
   trong nghề đọc mới biết.
3. **Dữ liệu hư cấu.** Danh mục và chính sách là của một thương hiệu do tác
   giả đặt ra. Chưa có số liệu nào từ khách hàng thật.
4. **Một model.** Toàn bộ đo trên một model tại một thời điểm; đổi model là
   phải đo lại từ đầu.
