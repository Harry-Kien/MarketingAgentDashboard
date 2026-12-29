# Tệp này lưu UTF-8 CÓ BOM, đừng bỏ: Windows PowerShell 5.1 (bản có sẵn trên Windows) đọc tệp
# không BOM theo bảng mã ANSI, chữ tiếng Việt trong chuỗi vỡ thành dấu nháy lạc và cả tệp
# không phân tích được — script cài đặt chết ngay dòng đầu trên đúng máy nó sinh ra để phục vụ.
# Cài đặt từ đầu trên một máy trống.
#
#     git clone <repo>
#     cd Marketing
#     .\scripts\cai_dat.ps1
#
# Script này KHÔNG tự tạo tài khoản, không tự điền khoá API, và không tự
# khởi động dịch vụ bên thứ ba cần đăng nhập. Nó dựng phần dựng được và
# NÓI RÕ phần còn lại — im lặng bỏ qua một bước là để người cài tưởng đã
# xong trong khi hệ thống thiếu một nửa.

$ErrorActionPreference = "Stop"
$goc = Split-Path -Parent $PSScriptRoot
Set-Location $goc

function Buoc($n, $t) { Write-Host "`n[$n] $t" -ForegroundColor Cyan }
function Xong($t)      { Write-Host "    $t" -ForegroundColor Green }
function Can($t)       { Write-Host "    CẦN LÀM: $t" -ForegroundColor Yellow }

Buoc 1 "Kiểm điều kiện"
foreach ($lenh in @("python", "docker", "git")) {
    if (-not (Get-Command $lenh -ErrorAction SilentlyContinue)) {
        Write-Host "    THIẾU: $lenh" -ForegroundColor Red
        exit 1
    }
}
Xong "python, docker, git đều có"

Buoc 2 "Môi trường Python"
if (-not (Test-Path ".venv")) { python -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install -q --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -q -r requirements.txt
Xong "thư viện đã cài (phiên bản ghim trong requirements.txt)"

Buoc 3 "Cấu hình"
if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Xong ".env tạo từ bản mẫu"
    Can "mở .env điền GCP_PROJECT_ID và đổi WEBHOOK_SECRET"
} else {
    Xong ".env đã có"
    $mau = Select-String -Path ".env" -Pattern "doi-chuoi-nay-di|your-gcp-project-id" -Quiet
    if ($mau) { Can "trong .env còn giá trị mẫu chưa đổi — grep 'doi-chuoi-nay-di'" }
}

Buoc 4 "Hạ tầng"
docker compose up -d
Xong "Postgres đã chạy"

Buoc 5 "Cơ sở dữ liệu và dữ liệu mẫu"
# Hai lệnh dưới đều có thể TỪ CHỐI có chủ ý (demo_seed không ghi hội thoại giả vào CSDL
# đã có hội thoại thật). Báo "đã nạp" bất kể mã thoát là đúng kiểu xanh giả mà phần
# đầu tệp này cấm: người cài tưởng có dữ liệu mẫu trong khi không có gì được nạp.
& .\.venv\Scripts\python.exe -m scripts.setup.demo_seed
$mauXong = ($LASTEXITCODE -eq 0)
& .\.venv\Scripts\python.exe -m scripts.data.ingest
$triThucXong = ($LASTEXITCODE -eq 0)
if ($mauXong) { Xong "hội thoại mẫu đã nạp" } else { Can "hội thoại mẫu CHƯA nạp — đọc lý do ở trên; chạy lại: python -m scripts.setup.demo_seed" }
if ($triThucXong) { Xong "kho tri thức đã nạp" } else { Can "kho tri thức CHƯA nạp — chạy lại: python -m scripts.data.ingest" }

Buoc 6 "Kiểm thử"
& .\.venv\Scripts\python.exe -m pytest tests/ -q
if ($LASTEXITCODE -ne 0) {
    Write-Host "    KIỂM THỬ HỎNG — dừng ở đây, đừng chạy tiếp" -ForegroundColor Red
    exit 1
}

Write-Host "`n=== CÒN LẠI, PHẢI LÀM BẰNG TAY ===" -ForegroundColor Yellow
Write-Host @"
    1. Tài khoản đăng nhập dashboard:
         .\.venv\Scripts\python.exe -m scripts.setup.tao_tai_khoan admin "mật khẩu mạnh" --quan-tri

    2. Xác thực Google Cloud (cho model và embedding):
         gcloud auth application-default login

    Chạy hệ thống:
         .\.venv\Scripts\python.exe -m uvicorn agent.main:app --host 127.0.0.1 --port 8000
"@ -ForegroundColor Gray
