"""Cấu hình tập trung. Mọi giá trị đọc từ .env, không hardcode ở nơi khác."""
from datetime import date
from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from agent.core.phien_ban_graph import GRAPH_VERSION_MAC_DINH

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    # --- Nhà cung cấp model ---
    # gemini_api = Gemini qua Google AI Studio (chỉ cần API key)
    # gemini     = Gemini qua Vertex AI (cần dự án GCP + gcloud trên máy)
    # vertex     = Claude qua Vertex AI (GCP ADC, không cần API key)
    # anthropic  = Claude qua API trực tiếp của Anthropic (cần API key)
    # Cùng model, cùng giá. Đổi giá trị này là đổi đường đi, không đụng mã.
    #
    # Mặc định phải KHỚP `.env.example` (=gemini_api). Lệch nhau thì ai chạy
    # không có `.env` đi một đường, ai `cp .env.example .env` đi đường khác —
    # và người thứ nhất nhận lỗi gcloud khó hiểu thay vì câu "thiếu API key"
    # mà `san_sang` nói rất rõ.
    llm_provider: str = "gemini_api"
    anthropic_api_key: str = ""
    # Gemini qua Google AI Studio (provider gemini_api). Nhập được trên
    # dashboard; ở đây chỉ là đường lui — xem agent/cau_hinh_dong.py.
    gemini_api_key: str = ""
    # OpenAI API
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"

    # --- Vertex AI ---
    gcp_project_id: str = ""
    gcp_region: str = "global"          # cho Claude trên Vertex
    gemini_region: str = "us-central1"  # cho Gemini trên Vertex
    model_chat: str = "gemini-2.5-flash"
    model_hard: str = "gemini-2.5-pro"
    model_cheap: str = "gemini-2.5-flash-lite"

    # Vai của tiến trình: "tat_ca" | "api" | "worker".
    # Chạy nhiều bản API phải đặt "api" cho chúng và dựng ĐÚNG MỘT tiến
    # trình "worker" — xem agent.main.nen_chay_vong_nen.
    vai_tro_tien_trinh: str = "tat_ca"

    # --- Webhook chung ---
    webhook_public_url: str = "http://host.docker.internal:8000/webhook"
    webhook_secret: str = ""

    # --- Zalo OA (cổng chính thức, GĐ2) ---
    # Dựng sẵn và TẮT: thiếu ba khoá dưới thì registry không bật kênh. Đây
    # là đường đúng để thay Zalo cá nhân — nick cá nhân vi phạm điều khoản
    # Zalo, và khoá nick là mất luôn lịch sử hội thoại với khách.
    zalo_oa_app_id: str = ""
    zalo_oa_secret_key: str = ""
    # Chỉ là hạt giống cho lần làm mới ĐẦU TIÊN. Zalo xoay vòng refresh
    # token mỗi lần đổi, nên bản đang dùng nằm ở bảng `zalo_oa_token` trong
    # CSDL — máy tự ghi mỗi giờ, không phải thứ người sửa tay trong .env.
    zalo_oa_refresh_token: str = ""
    zalo_oa_api_base: str = "https://openapi.zalo.me/v3.0/oa"
    zalo_oa_oauth_url: str = "https://oauth.zaloapp.com/v4/oa/access_token"
    # Cửa sổ được nhắn tự do, tính từ tin CUỐI của khách. Để trong cấu hình
    # chứ không gõ vào mã vì Zalo đã đổi con số này ít nhất một lần — và
    # một hằng số sai nằm trong mã thì phải sửa mã mới chữa được.
    # 0 = tắt phép kiểm, CHỈ dùng khi thử.
    zalo_oa_cua_so_gio: float = 168.0     # 7 ngày

    # --- Facebook Messenger (nối THẲNG, không qua Chatwoot) ---
    # Đường thứ hai tới Messenger, cùng tồn tại với Chatwoot có chủ ý: đi
    # thẳng thì bớt một Rails + một Postgres + một Redis phải nuôi, đi qua
    # Chatwoot thì được hộp thư gộp cho người trực. Chọn theo việc.
    # KHÔNG bỏ qua được App Review của Meta — đó là luật của họ, không phải
    # hệ quả kiến trúc.
    messenger_page_id: str = ""
    # App ID của chính app này. Dùng để nhận ra 'nhân viên đã xong,
    # quyền vừa được trả về cho ta' trong sự kiện pass_thread_control.
    messenger_app_id: str = ""
    messenger_page_token: str = ""        # Page access token dài hạn
    messenger_app_secret: str = ""        # ký X-Hub-Signature-256
    messenger_verify_token: str = ""      # dội lại hub.challenge lần bắt tay
    # --- Graph API: MỘT phiên bản cho toàn hệ thống ---
    #
    # Trước đây bốn chỗ tự khai, và chúng LỆCH NHAU: adapter gửi/nhận tin
    # dùng v23.0 trong khi OAuth và đăng ký webhook dùng v21.0. Hai phiên bản
    # Graph có thể khác nhau ở tên trường và ở hành vi — nên một nửa hệ thống
    # nói chuyện với Meta bằng một hợp đồng, nửa kia bằng hợp đồng khác.
    #
    # Meta ngừng hỗ trợ từng phiên bản theo lịch. Gom về một chỗ để nâng cấp
    # là sửa một dòng, không phải đi tìm bốn chỗ và bỏ sót một.
    graph_version: str = GRAPH_VERSION_MAC_DINH

    @property
    def graph_base(self) -> str:
        return f"https://graph.facebook.com/{self.graph_version}"

    messenger_api_base: str = ""
    # Cửa sổ tiêu chuẩn của Meta, tính từ tin CUỐI của khách. Ngoài cửa sổ
    # phải dùng Message Tag hoặc quảng cáo — cơ chế khác, không phải việc
    # của adapter. 0 = tắt phép kiểm, CHỈ dùng khi thử.
    messenger_cua_so_gio: float = 24.0
    # Mỗi ngần này giây hỏi Trang Facebook có tin nào chưa nhận không — bù cho
    # webhook khi tên miền công khai chết. 0 = tắt, chỉ còn trông vào webhook.
    # Xem agent/omnichannel/inbox/lay_bu_facebook.py.
    facebook_lay_bu_moi_giay: float = 30.0
    # Ứng dụng Meta ĐÃ được duyệt tính năng Human Agent chưa. Bật thì nhân
    # viên trả lời được tới 7 ngày sau tin cuối của khách (thẻ HUMAN_AGENT);
    # tắt thì ngoài 24 giờ API trả 409 thay vì xếp hàng một tin chắc chắn
    # bị từ chối. Xem agent/omnichannel/outbox/cua_so_gui.py.
    meta_the_human_agent: bool = False

    # --- Meta OAuth: nối Trang bằng ĐĂNG NHẬP thay vì dán token ---
    # Đây là thông tin của ỨNG DỤNG Meta, KHÁC token của từng Trang. App
    # secret chỉ dùng phía máy chủ khi đổi code lấy token; nó không bao giờ
    # được đưa vào URL trình duyệt. Để trống thì rơi về messenger_app_*.
    meta_app_id: str = ""
    meta_app_secret: str = ""

    # --- Google: nguồn tri thức (BA-AI-01) ---
    # Toàn bộ tệp khoá JSON của service account. Thường nhập trên dashboard
    # (mã hoá trong CSDL); đặt ở đây chỉ để máy chủ có sẵn. Trống = tính
    # năng đồng bộ Google TẮT, và dashboard/san_sang nói rõ là chưa cấu hình.
    google_service_account_json: str = ""

    # --- Zalo cá nhân: bí mật CỦA MÁY CHỦ, không hỏi người dùng ---
    # Mọi tài khoản Zalo cá nhân dùng chung đúng hai giá trị này. Trước đây
    # form kết nối bắt người dùng tự mở `.env` chép `ZALO_SIDECAR_SECRET`
    # sang — bất khả thi khi hệ thống chạy trên tên miền cho nhiều người,
    # và chép tay chuỗi 32 ký tự thì sai một byte là HMAC hỏng câm.
    # Xem agent/omnichannel/accounts/bi_mat_may_chu.py
    zalo_sidecar_secret: str = ""
    zalo_sidecar_url: str = "http://127.0.0.1:3210"
    # Nhận tin NHÓM Zalo (thread_type=1) VÀO HỘP THƯ hay không. Mặc định
    # BẬT: tin nhóm hiện trên dashboard, đánh dấu "Nhóm", mang tên nhóm và
    # tên người gửi từng tin — để NHÂN VIÊN đọc và trả lời.
    #
    # Công tắc này KHÔNG điều khiển AI. AI không bao giờ nói trong nhóm, bật
    # hay tắt cũng vậy (xu_ly_tin_vao + chốt outbox). Trước 20.11.2026 nó
    # mặc định TẮT vì AI từng soạn câu tư vấn cho cả nhóm khoá luận; chặn
    # AI ở đúng chỗ rồi thì bỏ tin nhóm chỉ còn là bỏ khách hỏi hàng trong
    # nhóm. Tắt thì tin nhóm bị bỏ, có ghi `zalo_personal.bo_tin_nhom`.
    zalo_nhan_tin_nhom: bool = True

    # --- Vận chuyển ---
    # `mock` là mặc định CÓ CHỦ Ý: nó không gọi mạng, không tốn phí, không
    # tạo vận đơn thật. Đổi sang `ghn` là hành động có hậu quả tiền bạc, nên
    # nó phải là một quyết định rõ ràng của người vận hành.
    shipping_provider: str = "mock"
    # Mặc định trỏ SANDBOX của GHN. Lên thật thì đổi sang
    # https://online-gateway.ghn.vn/shiip/public-api/v2
    ghn_api_url: str = "https://dev-online-gateway.ghn.vn/shiip/public-api/v2"
    ghn_token: str = ""
    # VietQR: tài khoản NHẬN tiền của cửa hàng. Sửa được ở dashboard (cấu
    # hình động); đây chỉ là đường lui. Không bí mật — số tài khoản in ngay
    # trên mã QR khách quét — nhưng sai một số là tiền khách chuyển đi đâu
    # không ai biết, nên có kiểm định dạng ở cau_hinh_dong.kiem_gia_tri.
    vietqr_bin: str = ""
    # "bat" = tự ẩn bình luận có số điện thoại dưới bài đăng (khách vẫn thấy
    # bình luận của mình, người khác thì không). Mặc định TẮT: ẩn là hành
    # động công khai trên Trang của cửa hàng, phải do họ chọn.
    an_binh_luan_co_sdt: str = "tat"
    # "bat" = hỏi khách chấm 1–5 sau khi hội thoại được giải quyết. Mặc định
    # TẮT: thêm một tin vào hội thoại của khách là quyết định của cửa hàng.
    csat_bat: str = "tat"
    # "bat" = tin đầu của mỗi hội thoại mà AGENT trả lời kèm một câu báo khách
    # đang nói với trợ lý AI, cách gặp người, và ảnh/tình trạng da là dữ liệu
    # nhạy cảm (NĐ 356/2025 Điều 10 khoản 3, Điều 6 khoản 4). Mặc định BẬT —
    # khác CSAT — vì đây là nghĩa vụ luật định, không phải tính năng tuỳ chọn.
    thong_bao_ai: str = "bat"
    # Không hứa "24/7": ở chế độ Gợi ý, câu trả lời chờ nhân viên duyệt —
    # ban đêm không ai duyệt thì "24/7" là hứa sai.
    # {ten} = tên thương hiệu trong danh mục. Câu CỐ ĐỊNH, không để model
    # soạn: lời hứa "nhắn gặp nhân viên" được giữ bằng mã (thong_bao_ai.py).
    tin_thong_bao_ai: str = (
        "Dạ em là trợ lý AI của {ten} ạ. Mình muốn nói chuyện "
        "với nhân viên thì nhắn \"gặp nhân viên\" nha. Ảnh hoặc thông tin về "
        "tình trạng da mình gửi là dữ liệu nhạy cảm — shop chỉ dùng để tư vấn "
        "cho mình và giữ bảo mật ạ."
    )
    vietqr_so_tk: str = ""
    vietqr_ten_tk: str = ""
    ghn_shop_id: str = ""
    # GHTK. Mặc định trỏ STAGING (khachhang-staging.ghtklab.com để lấy token
    # thử). Lên thật: https://services.giaohangtietkiem.vn
    ghtk_api_url: str = "https://services-staging.ghtklab.com"
    ghtk_token: str = ""
    # Mã đối tác gửi trong header X-Client-Source (trang GHTK cấp kèm token).
    ghtk_ma_doi_tac: str = ""
    # Nơi lấy hàng: mã kho trên GHTK, HOẶC đủ năm trường lấy hàng dưới đây.
    ghtk_kho_id: str = ""
    ghtk_lay_ten: str = ""
    ghtk_lay_sdt: str = ""
    ghtk_lay_dia_chi: str = ""
    ghtk_lay_tinh: str = ""
    ghtk_lay_huyen: str = ""
    ghtk_lay_phuong: str = ""
    # Bí mật nằm trong URL webhook. TRỐNG = TỪ CHỐI mọi webhook vận chuyển,
    # không phải chấp nhận tất cả — xem agent/shipping/service.py
    shipping_webhook_secret: str = ""

    # --- Dữ liệu ---
    database_url: str = "postgresql://agent:agent@localhost:5433/marketing_agent"

    # --- Kho bí mật của tài khoản kênh ---
    # Danh sách `version:base64-key-32-byte`, phân cách bằng dấu phẩy. Cho
    # phép giữ key cũ để giải mã trong lúc xoay vòng và mã hóa mới bằng bản
    # active. Không in hai giá trị này ra log hoặc readiness report.
    credential_master_keys: str = ""
    credential_active_key_version: int = 1

    # Giọng đọc (TTS) và dựng video đã GỠ ngày 19.11.2026 — hệ thống chỉ còn
    # làm chăm sóc khách. `.env` cũ còn TTS_*/VIDEO_*/VEO_* thì vô hại:
    # `extra="ignore"` ở trên bỏ qua khoá lạ.

    # --- Sao lưu ---
    # Mất dữ liệu là loại hỏng DUY NHẤT trong hệ thống này không sửa được
    # sau, nên mặc định BẬT. Bản sao nằm ở data/backup, không lên repo.
    sao_luu_moi_ngay: bool = True
    sao_luu_giu_lai: int = 14
    # Mật khẩu mã hoá bản sao lưu (AES-256-GCM, scripts/deployment/goi_ma_hoa.py). TRỐNG
    # = bản sao lưu nằm dạng thường — trong đó có ảnh da, số điện thoại,
    # địa chỉ khách; san_sang cảnh báo. Sinh: python -m scripts.setup.sinh_token
    # SAO_LUU_MAT_KHAU — và CẤT MỘT BẢN NGOÀI MÁY: mất mật khẩu là mất luôn
    # mọi bản sao lưu.
    sao_luu_mat_khau: str = ""
    # Thư mục ngoài máy (ổ USB, thư mục OneDrive/Google Drive đang đồng bộ).
    # Chỉ bản ĐÃ MÃ HOÁ được chép ra đây. Trống = chỉ có một bản, cùng máy —
    # ổ cứng hỏng hay máy mất là mất cả dữ liệu lẫn bản sao.
    sao_luu_thu_muc_ngoai: str = ""

    # --- Địa chỉ công khai ---
    # URL mà Zalo OA / Meta gọi ngược lại được (webhook, OAuth callback).
    # Trong Docker Desktop phải là host.docker.internal, không phải localhost.
    # Phân phối bài lên mạng xã hội (n8n, Meta Page, TikTok) đã GỠ ngày
    # 19.11.2026 cùng các khoá N8N_*/FB_PAGE_*/IG_USER_ID/TIKTOK_*.
    public_base_url: str = "http://host.docker.internal:8000"

    # --- Langfuse ---
    # LANGFUSE_PUBLIC_KEY/SECRET_KEY đã GỠ: không mã nào gửi trace (gói
    # langfuse không còn trong requirements), nên điền hai khoá ấy không có
    # gì xảy ra — một công tắc nói dối. Trước đây chúng chỉ "được đọc" bởi
    # thuộc tính `langfuse_on` mà chính nó cũng không ai gọi. Số liệu token,
    # chi phí, độ trễ lấy từ bảng `messages` (GET /api/cost). `.env` cũ còn
    # hai khoá thì vô hại: `extra="ignore"` bỏ qua.
    langfuse_host: str = "http://localhost:3001"

    # --- Bảo vệ dữ liệu cá nhân (Luật 91/2025/QH15, NĐ 356/2025/NĐ-CP) ---
    # Luật Điều 3 khoản 3: dữ liệu chỉ được lưu trong thời hạn phù hợp với mục đích đã
    # thông báo. 180 ngày là mức hợp lý cho mục đích chăm sóc khách hàng:
    # đủ dài để tra lại lịch sử tư vấn, đủ ngắn để không giữ vô thời hạn.
    # KHÔNG áp cho đơn hàng — chứng từ kế toán có thời hạn riêng dài hơn
    # nhiều (Luật Kế toán 2015, Điều 41).
    luu_hoi_thoai_ngay: int = 180
    # Email / số điện thoại nhận yêu cầu về dữ liệu, hiện trên trang công khai
    # /quyen-rieng-tu. Trống thì trang chỉ khách nhắn ngay trong hội thoại.
    lien_he_rieng_tu: str = ""
    # Tự dọn dữ liệu quá hạn mỗi ngày. Tắt thì phải tự bấm trên dashboard.
    tu_dong_don_du_lieu: bool = True
    # Media khách gửi (ảnh, video, tệp) tải về `data/media`: giữ bao nhiêu
    # ngày kể từ lần gửi GẦN NHẤT của cùng nội dung. 180 theo quyết định của
    # chủ dự án (rà soát 20.11.2026), khớp thời hạn hội thoại. Đổi được trên
    # dashboard (`MEDIA_LUU_NGAY`, agent/cau_hinh_dong.py) — giá trị ở đây
    # chỉ là mặc định khi chưa ai đặt.
    media_luu_ngay: int = 180
    # Trần dung lượng MỘT tệp tải về (MB). Video điện thoại vài phút đã quá
    # 25MB; tệp vượt trần được đánh dấu `qua_lon`, link gốc vẫn còn để xem.
    media_toi_da_mb: int = 25
    # Thẻ phân loại (agent/operations/nhan.py). Ba giá trị dưới đây chỉ là mặc
    # định khi chưa ai đặt trên dashboard (NHAN_*, agent/cau_hinh_dong.py).
    nhan_hien_the_khach: str = "bat"
    nhan_toi_da_hoi_thoai: int = 5
    nhan_nv_tao_the: str = "tat"

    # --- Canh gác ---
    # Hỏi sức khoẻ đều đặn và báo khi trạng thái ĐỔI sang hỏng. Báo mỗi lần
    # kiểm thì sau nửa tiếng người ta tắt thông báo, và lần hỏng thật tiếp
    # theo không ai đọc.
    canh_gac_bat: bool = True
    canh_gac_moi_giay: int = 300
    # Nơi nhận báo động. Đi qua webhook chứ không gửi thẳng Zalo hay email:
    # nơi nhận là việc của doanh nghiệp, và n8n đã chạy sẵn để định tuyến.
    # Để rỗng thì chỉ ghi vào nhật ký.
    canh_gac_webhook: str = ""
    # Địa chỉ ping "còn sống" (Healthchecks.io hoặc bản tự dựng, BSD-3).
    # Người canh gọi mỗi lượt; HẾT tín hiệu thì Healthchecks báo bạn. Đây là
    # đường DUY NHẤT báo được khi cả máy tắt — mọi báo động khác chạy trên
    # chính cái máy đó. Coi như bí mật: ai có URL là ping giả được.
    canh_gac_ping_url: str = ""
    # Che SĐT, email, CCCD của khách trước khi gửi model ở nước ngoài, đổi lại
    # khi gọi công cụ và khi trả lời (agent/security/che_du_lieu.py). Mặc định BẬT:
    # giảm thiểu dữ liệu chuyển ra nước ngoài — Luật BVDLCN 91/2025 Điều 20.
    che_du_lieu_gui_model: bool = True
    # Khách đã được chuyển cho người mà chờ quá số phút này thì canh gác
    # báo động. Đây là phép kiểm DUY NHẤT hướng ra phía khách: tám phép
    # còn lại hỏi "hệ thống có sống không", phép này hỏi "có ai đang bị bỏ
    # quên không". Hệ thống sống nguyên vẹn mà khách ngồi chờ hai tiếng thì
    # vẫn là hỏng, chỉ là hỏng ở phía không có mã nào chạy.
    cho_nguoi_toi_da_phut: int = 30

    # --- Vận hành ---
    agent_enabled: bool = True
    agent_mode: str = "assist"          # assist | auto
    # Tách câu trả lời dài thành 2-3 tin và nghỉ giữa các tin đúng khoảng
    # thời gian gõ. Tắt đi thì gửi một cục, nhanh hơn nhưng lộ máy ngay.
    nhip_nguoi_that: bool = True
    # Câu báo cho khách khi agent chuyển người. CỐ ĐỊNH, không phải lời
    # model sinh ra: lúc chuyển người là lúc agent đã tự nhận không đủ thẩm
    # quyền, nên đó chính là lúc KHÔNG nên để nó tự chọn chữ.
    tin_chuyen_nguoi: str = (
        "Dạ phần này em nhờ bạn có chuyên môn bên em hỗ trợ mình cho chắc "
        "ạ. Bạn ấy sẽ nhắn lại cho mình sớm nhé."
    )
    # Ngoài giờ trực, câu trên là một lời nói dối: không ai đang ngồi đó, và
    # "sớm" nghĩa là sáu tiếng nữa. Cả hệ thống được xây quanh nguyên tắc
    # không phát ngôn không có căn cứ; đây là chỗ hở cuối cùng trong nguyên
    # tắc đó. Nói rõ mấy giờ có người thì khách chờ được — không nói thì
    # khách bỏ đi.
    gio_lam_viec_bat: bool = True
    gio_lam_viec_bat_dau: int = 8       # giờ Việt Nam, UTC+7
    gio_lam_viec_ket_thuc: int = 21     # 20:59 còn trong giờ, 21:00 thì hết
    # Hai công tắc SLA, MẶC ĐỊNH TẮT theo quyết định của chủ dự án (13.11.2026).
    # Mã và test giữ nguyên; bật lại bằng .env, không cần sửa mã hay CSDL.
    #   SLA_THEO_GIO_LAM_VIEC (DEV-06): hạn SLA chỉ chạy trong giờ làm việc
    #       GIO_LAM_VIEC_*; tắt = tính liên tục 24/7.
    #   SLA_CHU_KY_KHI_MO_LAI (DEV-01): khách nhắn lại sau khi đã giải quyết
    #       thì mở chu kỳ SLA mới với hạn mới; tắt = giữ nguyên hạn của lượt
    #       đầu (hội thoại mở lại có thể đã quá hạn ngay).
    sla_theo_gio_lam_viec: bool = False
    sla_chu_ky_khi_mo_lai: bool = False
    # Khi hội thoại trễ SLA (agent/omnichannel/sla/sla.py):
    #   "bao" (mặc định) = chỉ ghi sự kiện vi phạm (inbox_events) cho chuông
    #       thông báo trong ứng dụng — chủ dự án không muốn sinh công việc;
    #   "bao_va_nang_uu_tien" = thêm nâng ưu tiên một bậc (không rút hạn).
    sla_khi_tre: str = "bao"
    # Cảnh báo sớm SLA khi đã dùng N% thời gian cho phép — cả hạn phản hồi
    # đầu lẫn hạn giải quyết. Đổi được ở dashboard (SLA_NGUONG_CANH_BAO).
    sla_nguong_canh_bao: int = 80
    # Tự giải quyết hội thoại nhàn rỗi quá N giờ, khi không còn việc dở nào
    # (agent/omnichannel/handover/giai_quyet.py). 0 = tắt.
    tu_giai_quyet_sau_gio: float = 4.0
    tin_chuyen_nguoi_ngoai_gio: str = (
        "Dạ phần này em nhờ bạn có chuyên môn bên em hỗ trợ mình cho chắc ạ. "
        "Giờ này bên em ngoài giờ làm việc rồi, bạn ấy sẽ nhắn lại cho mình "
        "từ {gio_mo} sáng mai nhé."
    )
    # Cookie phiên chỉ gửi qua HTTPS. Bật cứng thì đăng nhập trên
    # http://localhost hỏng, nên để theo cấu hình — và BẮT BUỘC bật khi
    # đưa lên server thật.
    # --- MCP qua HTTP ---
    # Đặt token là BẬT; để rỗng là TẮT hẳn. Fail-closed có chủ đích: máy chủ
    # MCP mở ra toàn bộ danh mục, đơn hàng và kho tri thức cho bất kỳ client
    # nào gọi được. Một tính năng như vậy không được bật theo mặc định chỉ
    # vì nó tiện.
    #
    # Sinh token: python -c "import secrets; print(secrets.token_urlsafe(32))"
    mcp_token: str = ""
    # Quan sát khi host (agent/quan_sat.py). Trống = tắt.
    # SENTRY_DSN: gửi lỗi về Sentry hoặc GlitchTip tự host.
    # METRICS_TOKEN: bật /metrics cho Prometheus (Bearer). Trống thì /metrics 404.
    sentry_dsn: str = ""
    # Gói cước của cửa hàng (agent/goi_cuoc.py). Mặt phẳng điều khiển đặt
    # theo gói; 0 = không giới hạn — chạy một cửa hàng như cũ không đổi gì.
    goi_cuoc: str = "khong_gioi_han"
    gioi_han_kenh: int = 0
    gioi_han_nhan_vien: int = 0
    gioi_han_hoi_thoai_ai_thang: int = 0
    # Ngày CUỐI còn dùng được, giờ Việt Nam. Trống = không có hạn. Ngày sai
    # thì app không lên: lờ đi là một cửa hàng hết hạn chạy miễn phí mãi.
    goi_het_han: date | None = None

    @field_validator("goi_het_han", mode="before")
    @classmethod
    def _han_trong_la_khong_han(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    metrics_token: str = ""
    # --- Cổng nền tảng (agent/cong_nen_tang/) — do mặt phẳng điều khiển đặt ---
    # Một ứng dụng Meta / Zalo OA của nhà cung cấp dùng chung cho mọi cửa hàng:
    # đăng nhập quay về cổng, webhook tới cổng rồi được dẫn về cửa hàng theo
    # tuyến cửa hàng tự khai. Thiếu MỘT trong bốn giá trị là coi như không có
    # cổng — chạy một cửa hàng như cũ không đổi gì.
    #   URL     : địa chỉ công khai của cổng (HTTPS) — dùng làm địa chỉ quay về.
    #   NOI_BO  : địa chỉ cổng trong mạng nội bộ — cửa hàng khai tuyến ở đây.
    #   KHOA    : khoá RIÊNG của cửa hàng này với cổng.
    cong_nen_tang_url: str = ""
    cong_nen_tang_noi_bo: str = ""
    cong_nen_tang_khoa: str = ""
    ma_cua_hang: str = ""
    # App ID của ứng dụng DÙNG CHUNG. Kênh đi qua cổng khi App ID đang dùng
    # bằng đúng giá trị này — so GIÁ TRỊ chứ không đoán theo việc nó nằm trong
    # .env hay CSDL: dashboard có nút chép giá trị .env vào CSDL, và cửa hàng
    # chuyển từ máy cũ mang ứng dụng riêng ngay trong .env.
    cong_meta_app_id: str = ""
    cong_zalo_oa_app_id: str = ""

    # Mẫu gói tin gửi tới CANH_GAC_WEBHOOK. Để trống là dùng dạng mặc định.
    #
    # Chỗ trống dùng được: {muc_do} {tieu_de} {chi_tiet} {trang_thai}
    # Ví dụ cho Telegram (một dòng, dùng \n để xuống dòng trong tin nhắn):
    #   {"chat_id":"<chat id>","text":"[{muc_do}] {tieu_de} — {chi_tiet}"}
    #
    # Trung lập với nhà cung cấp CÓ CHỦ Ý: nơi nhận báo động là quyết định
    # vận hành của doanh nghiệp, không phải hằng số trong mã.
    canh_gac_goi_tin: str = ""
    # Báo NHÂN VIÊN mỗi khi có việc mới cần người (khách được chuyển người,
    # giao hàng thất bại…), ở MỌI kênh. Rỗng thì đi chung CANH_GAC_WEBHOOK
    # với mẫu CANH_GAC_GOI_TIN. Đặt riêng khi muốn tin khách cần người vào
    # một nhóm khác với tin máy hỏng.
    bao_nhan_vien_webhook: str = ""
    bao_nhan_vien_goi_tin: str = ""
    bao_nhan_vien_chuyen_nguoi: bool = True

    cookie_bao_mat: bool = False

    @property
    def cookie_can_secure(self) -> bool:
        """
        Cookie phiên có cần cờ Secure không.

        Địa chỉ công khai là https thì CÓ, bất kể `cookie_bao_mat`. Đo được
        14.10.2026: `.env` đang chạy để PUBLIC_BASE_URL=https://… (tunnel)
        cùng COOKIE_BAO_MAT=false — bật tunnel xong không ai biết còn một cờ
        thứ hai phải đổi theo, và cookie phiên đi được qua HTTP trần.

        Cờ vẫn giữ để BẬT tay khi đứng sau reverse proxy mà URL nội bộ là
        http. Không bao giờ dùng để TẮT khi đã https.
        """
        return self.cookie_bao_mat or self.public_base_url.lower().startswith("https://")
    # Nhịp hỏi CSDL của luồng realtime (SSE) trên dashboard.
    #
    # Đây là TOÀN BỘ độ trễ người trực cảm nhận: tin khách đã nằm trong CSDL
    # từ trước, dashboard chỉ chưa biết cho tới lượt hỏi kế tiếp. 1 giây làm
    # giao diện có cảm giác chậm hơn hẳn Zalo dù phía sau đã xong việc.
    #
    # Truy vấn đằng sau là một lần quét chỉ mục trên `inbox_events.
    # sequence_id`, rất rẻ. Nới lên chỉ khi có RẤT nhiều người trực cùng mở
    # dashboard, và biết rằng đổi lại là giao diện chậm đi đúng chừng ấy.
    sse_poll_seconds: float = 0.25
    confidence_floor: float = 0.55
    max_cost_per_conversation: float = 0.25

    # TRẦN CHI PHÍ TOÀN CỤC THEO NGÀY, tính bằng USD. `0` = tắt.
    #
    # Trần mỗi hội thoại ở trên chặn được MỘT hội thoại chạy loạn. Nó
    # không chặn được nhiều hội thoại cùng chạy đúng luật: 0,25 × 10.000
    # = 2.500 USD, và không có gì nói 'khoan đã'. Một bài viral, một vòng
    # lặp trong adapter kênh, hay một người nhắn từ nhiều tài khoản đều
    # tới đó được — không đường nào cần kẻ xấu.
    #
    # 25 USD/ngày là khoảng 1.000 lượt trả lời — rộng rãi cho một cửa
    # hàng, và vẫn là một con số hữu hạn khi có sự cố lúc 3 giờ sáng.
    tran_chi_phi_ngay_usd: float = 25.0
    # Trần chi phí riêng cho PHÒNG THỬ agent trên dashboard, USD/ngày.
    # Sổ riêng với `tran_chi_phi_ngay_usd`: một buổi thử không được đẩy hệ
    # thống chạm trần và chuyển mọi khách thật sang người.
    phong_thu_tran_ngay_usd: float = 1.0
    # Đơn từ mức này trở lên KHÔNG được agent tự chốt — vào hàng chờ duyệt.
    nguong_tu_chot_vnd: int = 1_000_000

    # --- Kỹ năng cắm thêm (plugin) ---
    # Host mà plugin `goi_api_doc` được phép gọi tới, cách nhau bằng dấu phẩy.
    #
    # MẶC ĐỊNH RỖNG, và đó là chủ ý: agent không được gọi ra ngoài tới bất kỳ
    # đâu cho tới khi quản trị viên chủ động ghi host vào đây. Ô này cố ý
    # KHÔNG sửa được từ dashboard — sửa được từ dashboard thì chiếm một tài
    # khoản quản trị là chiếm luôn đường ra mạng của máy chủ.
    ky_nang_host_cho_phep: str = ""

    # Máy chủ MCP chạy NGAY TRÊN máy này mà agent được gọi, dạng host:cổng
    # cách nhau bằng dấu phẩy (ví dụ "127.0.0.1:8765"). Rào SSRF cấm mọi địa
    # chỉ nội bộ, nhưng máy chủ MCP hay chạy ở loopback — nên mở từng cặp
    # host:cổng một, và chỉ từ .env, không từ dashboard (cùng lý do ở trên).
    mcp_may_chu_noi_bo: str = ""

    # --- Kho / ERP ---
    # tep = danh mục và kho của hệ thống (MẶC ĐỊNH — giữ clone sạch chạy được).
    # Đổi giá trị này là đổi nguồn dữ liệu sản phẩm, không đụng agent.
    erp_loai: str = "tep"
    # Chốt khóa một chiều sau production cutover (WP-PE-08): khi bật `True`, hệ thống
    # cấm hạ cấp `ERP_LOAI` về `tep`/`odoo` và giữ khóa cứng toàn bộ đường ghi kho PG.
    single_sor_cutover_locked: bool = False
    # ĐÍCH ĐẨY, tách khỏi NGUỒN ĐỌC ở trên. Rỗng = như trước giờ (đẩy theo
    # ERP_LOAI). `erpnext` đi cùng ERP_LOAI=tep = chế độ ADAPTER: kho của hệ
    # thống (Postgres + catalog) là chính, ERPNext chỉ NHẬN Sales Order của
    # đơn đã chốt, mã vận đơn và lệnh ẩn danh khách — không đọc giá/tồn từ nó.
    # Cố ý KHÔNG nằm trong cấu hình động: đổi nơi dữ liệu khách đi tới chỉ
    # qua `.env` + khởi động lại, cùng khuôn ERP_LOAI.
    erp_dich_day_don: str = ""
    # Tuổi thọ của số liệu. Quá hạn mà gọi ERP hỏng thì cổng trả None chứ
    # KHÔNG trả số cũ — xem agent/erp/cong.py.
    erp_ttl_gia: float = 900.0
    erp_ttl_ton: float = 60.0
    erp_ngat_mach_so_lan: int = 5
    erp_ngat_mach_giay: float = 30.0
    # HẠN THỜI GIAN CHO ĐƯỜNG TRẢ LỜI KHÁCH, không phải cho tác vụ nền.
    #
    # Adapter để 15 giây là hạn của thư viện HTTP — hợp lý cho một script
    # chạy nền, quá dài cho một người đang ngồi nhìn khung chat. ERP treo là
    # khách chờ trọn 15 giây rồi mới nhận "em chưa tra được".
    #
    # 4 giây × 2 lần thử ≈ 8 giây xấu nhất, vẫn ngắn hơn một lần 15 giây, và
    # đổi lại bắt được cú chớp mạng.
    erp_han_cho_giay: float = 4.0
    # THỬ LẠI CHỈ ÁP CHO THAO TÁC ĐỌC.
    #
    # `Cong` chỉ bọc `gia`, `ton_kho`, `danh_muc`, `suc_khoe` — đều đọc, nên
    # gọi lại vô hại. Đường GHI đơn đi qua `agent/erp/day_don.py`, không qua
    # đây, và ở đó thử lại mù là nguy cơ tạo đơn trùng.
    #
    # 2 = một lần thử lại. Đặt 1 là tắt hẳn.
    erp_so_lan_thu: int = 2
    # TRẦN SỐ Ô CACHE mỗi loại (giá, tồn) — cache LRU, đầy thì bỏ ô cũ nhất.
    #
    # Bản trước dùng `dict` thuần, lớn mãi không giới hạn. Với 22 mã thì
    # không sao; với danh mục vài chục nghìn mã thì đó là rò bộ nhớ chạy
    # suốt đời tiến trình — và nó không nổ, chỉ phình.
    erp_cache_toi_da: int = 5_000
    # Bắt buộc khi erp_loai != "tep". `Bin` của ERPNext và `stock.quant` của
    # Odoo đều theo TỪNG KHO, nên "còn bao nhiêu" là câu hỏi không có đáp án
    # nếu không nói kho nào — adapter NÉM ngay lúc dựng nếu thiếu, chứ không
    # lặng lẽ cộng tồn của mọi kho lại thành một con số trông rất hợp lý.
    erp_ma_kho: str = ""
    erp_ma_kho_hong: str = ""
    erp_pricelist: str = ""
    erp_company: str = ""

    # Đẩy đơn agent chốt sang ERP. MẶC ĐỊNH TẮT, theo đúng khuôn
    # `shipping_provider="mock"` ở trên: bật lên tạo dữ liệu KHÔNG XOÁ ĐƯỢC
    # trong ERP của cửa hàng, nên nó phải là quyết định rõ ràng của người
    # vận hành, không phải hệ quả của việc cập nhật mã.
    # Tắt thì đơn vẫn lưu Postgres như trước — ERP chỉ là không biết.
    erp_ghi_don: bool = False
    # Submit đơn sau khi tạo. ERPNext CHỈ giữ chỗ tồn kho khi Sales Order
    # ở trạng thái chính thức; để nháp thì đơn nằm trong ERP mà kho không
    # biết gì — xem agent/erp/erpnext.py::tao_don.
    erp_submit_don: bool = False
    # Ngày giao hẹn = hôm nay + số này. Bắt buộc với Sales Order.
    erp_ngay_giao_sau: int = 3
    # Để trống là TỰ DÒ một nhóm lá từ ERP. ERPNext từ chối nhóm cha.
    erp_nhom_khach: str = ""
    erp_khu_vuc_khach: str = ""

    # --- ERPNext (khi erp_loai = "erpnext") ---
    erpnext_url: str = ""
    erpnext_api_key: str = ""
    erpnext_api_secret: str = ""

    # --- Odoo (khi erp_loai = "odoo") ---
    # ERP_MA_KHO ở đây nhận mã kho (`stock.warehouse.code`) hoặc id dạng số.
    odoo_url: str = ""
    odoo_db: str = ""
    odoo_dang_nhap: str = ""
    odoo_api_key: str = ""

    # --- Thương mại B1-Lean: Quote TTL (DA-03), Lease/Retry/Reconcile (DA-04) & Cổng gửi DH-29 ---
    commerce_quote_ttl_seconds: int = 1800
    commerce_command_lease_seconds: float = 60.0
    commerce_command_max_attempts: int = 5
    commerce_reconcile_base_backoff_seconds: float = 2.0
    commerce_reconcile_max_backoff_seconds: float = 300.0
    commerce_reconcile_poll_seconds: float = 15.0
    commerce_voucher_reconcile_interval_seconds: float = 600.0
    # Giữ TẮT mặc định cho tới khi WP-CM-01a hoàn tất gia cố D-02 trên outbox_loop:
    # ý định thông báo DH-29 vẫn được ghi bền vững vào outbox_jobs nhưng worker chưa tự đẩy ra kênh ngoài.
    commerce_dh29_dispatch_enabled: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
