"""
Lớp gọi model — trung lập với nhà cung cấp.

Hỗ trợ 4 đường, đổi bằng LLM_PROVIDER (dashboard → Cài đặt & Quản trị → Cấu hình AI Agent → Cấu hình cơ bản,
hoặc .env):
  gemini_api - Gemini qua Google AI Studio API key. Không cần dự án GCP.
  gemini     - Gemini trên Vertex AI (MẶC ĐỊNH). Cùng project, cùng ADC với
               embedding của RAG. Hạn mức Gemini tách biệt với hạn mức Claude.
  vertex     - Claude trên Vertex AI. Cần project ĐƯỢC CẤP QUOTA Claude;
               project mới mặc định quota = 0 và mọi lời gọi trả 429.
  anthropic  - Claude qua API trực tiếp, chỉ cần API key.

ĐỊNH DẠNG TRUNG LẬP
-------------------
Phần trên (agent.py) không được biết mình đang nói chuyện với nhà cung cấp
nào. Nó dựng danh sách `messages` theo dạng dưới đây, lớp này dịch sang
định dạng riêng của từng bên:

    {"role": "user",      "content": "..."}
    {"role": "assistant", "content": "...", "tool_calls": [{id,name,input}]}
    {"role": "tool",      "results": [{id, name, output: dict}]}

`content` của vai "user" nhận thêm dạng DANH SÁCH KHỐI, để gửi kèm ảnh:

    {"role": "user", "content": [
        {"type": "text",  "text": "..."},
        {"type": "image", "media_type": "image/jpeg", "data": "<base64>"},
    ]}

Dạng chuỗi thuần vẫn chạy y như cũ — mọi lời gọi hiện có không phải sửa.
"""
# ĐỌC: ══ TRẠM C1 · ỐNG DẪN TỚI MÔ HÌNH ═══════════════════════════════════
# ĐỌC: Bản đồ đầy đủ ba chặng: agent/ky_nang/__init__.py
# ĐỌC:
# ĐỌC:   TRƯỚC  B2  core/agent.py — respond() đã dựng xong system, messages
# ĐỌC:              và danh sách công cụ ĐÃ LỌC theo bật/tắt
# ĐỌC:   SAU    C2  core/tools.py — run_tool() thi hành ý định mô hình trả về
# ĐỌC:
# ĐỌC: Tệp này là ỐNG DẪN, không phải một agent thứ hai: nó không quyết định
# ĐỌC: gì về nội dung, chỉ dịch định dạng và chuyển tiếp. Đó là lý do
# ĐỌC: `test_chi_mot_noi_truyen_cong_cu_cho_model` loại trừ đúng tệp này khi
# ĐỌC: đếm số nơi truyền `tools=` — đếm cả nó thì con số nói về số nhà cung
# ĐỌC: cấp được hỗ trợ, không nói về số agent, và khẳng định trung tâm của
# ĐỌC: kiến trúc mất hết ý nghĩa.
# ĐỌC:
# ĐỌC: BA THỨ ĐỔI THEO NHÀ CUNG CẤP, và phần trên không được biết thứ nào:
# ĐỌC:   lược đồ công cụ   input_schema (trung lập) → parameters (Gemini)
# ĐỌC:   khớp kết quả      Gemini theo TÊN hàm · Anthropic theo id
# ĐỌC:                     Gemini không cấp id nên tệp này TỰ SINH id
# ĐỌC:   điểm lưu đệm      Claude trên Vertex phải đặt cache_control THỦ CÔNG
# ĐỌC:                     Gemini nối stable+volatile rồi cache ngầm
# ĐỌC:
# ĐỌC: `cached_system(stable, volatile)` chỉ đóng gói; hai hàm `_complete_*`
# ĐỌC: mới đặt điểm cache. Phần ổn định phải là CÙNG MỘT CHUỖI ở mọi request
# ĐỌC: thì điểm cache mới đọc lại được — nên hướng dẫn gói kỹ năng và ngữ
# ĐỌC: cảnh RAG nằm ở phần `volatile`, không phải `stable`.
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from agent.core.tls import ngu_canh_tls
from agent import cau_hinh_dong
from agent.config import settings
from agent.ai_agent.bang_gia import (
    PRICING,
)

logger = logging.getLogger(__name__)

MAX_RETRIES = 4          # cho 429/503 tam thoi cua Vertex

# Mã HTTP đáng thử lại: lỗi thoáng qua phía máy chủ và giới hạn tốc độ.
# Xem chú thích trong `_goi_gemini` về vì sao 502 phải có mặt ở đây.
MA_THU_LAI = frozenset({429, 500, 502, 503, 504})
CACHE_READ_RATE = 0.10
CACHE_WRITE_RATE = 1.25


@dataclass(slots=True)
class LLMResult:
    text: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    cache_read: int = 0
    cache_write: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    tool_calls: list[dict] = field(default_factory=list)
    stop_reason: str = ""


def provider() -> str:
    # Đọc qua cấu hình động để đổi provider trên dashboard có hiệu lực
    # ngay; `.env` vẫn là đường lui bên trong `lay()`.
    return (cau_hinh_dong.lay("LLM_PROVIDER") or "gemini").strip().lower()


def thieu_cau_hinh() -> str:
    """
    Nhà cung cấp hiện hành còn THIẾU gì để gọi được model — rỗng khi đủ.

    Không gọi mạng: chỉ bắt "chưa nhập khoá / chưa đặt dự án", không bắt
    "khoá sai". Dashboard dùng nó cho đèn đầu trang — đèn ấy trước đây chỉ vẽ
    công tắc ngắt khẩn cấp, nên cửa hàng chưa nhập khoá nào vẫn thấy chấm xanh
    "Đang chạy" trong khi mọi tin khách rơi vào chuyển người.
    """
    p = provider()
    khoa = {"gemini_api": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY",
            "openai": "OPENAI_API_KEY"}.get(p)
    if khoa:
        return "" if cau_hinh_dong.lay(khoa) else f"Chưa có {khoa} cho nhà cung cấp {p}"
    du_an = settings.gcp_project_id
    if not du_an or du_an.startswith("your-"):
        return f"Chưa đặt GCP_PROJECT_ID cho nhà cung cấp {p}"
    return ""


def price(model: str, t_in: int, t_out: int, c_read: int = 0, c_write: int = 0) -> float:
    p_in, p_out = PRICING.get(model, (1.0, 5.0))
    return (
        t_in * p_in
        + c_read * p_in * CACHE_READ_RATE
        + c_write * p_in * CACHE_WRITE_RATE
        + t_out * p_out
    ) / 1_000_000


def cached_system(stable: str, volatile: str = "") -> dict:
    """
    Gói system prompt. Phần ỔN ĐỊNH tách khỏi phần BIẾN ĐỘNG để lớp dưới
    đặt điểm cache đúng chỗ — đặt ngược lại là mọi request đều ghi cache mới
    và không bao giờ đọc lại được.
    """
    return {"stable": stable, "volatile": volatile}


# ===============================================================
#  Gemini trên Vertex AI
# ===============================================================

_creds = None


def _vertex_token(lam_moi: bool = False) -> str:
    """
    Token ADC, tự làm mới khi hết hạn. ĐỒNG BỘ — xem _token() bên dưới.

    `lam_moi=True` bỏ token đang giữ dù google-auth còn coi là hợp lệ: Vertex
    đã trả 401 cho chính token ấy (xem _complete_gemini).
    """
    global _creds
    import google.auth
    import google.auth.transport.requests

    if _creds is None:
        _creds, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
    if lam_moi or not _creds.valid:
        _creds.refresh(google.auth.transport.requests.Request())
    return _creds.token


async def _token(lam_moi: bool = False) -> str:
    """
    Lấy token ADC mà KHÔNG chặn vòng lặp sự kiện.

    `_creds.refresh()` của google-auth là lời gọi mạng ĐỒNG BỘ. Gọi thẳng
    nó trong coroutine thì trong lúc chờ, toàn bộ tiến trình đứng im: poller
    ngừng lấy tin Zalo, API dashboard ngừng trả lời, hàng đợi gửi tin ngừng
    chạy. Token hết hạn mỗi giờ nên chuyện này xảy ra đều đặn, và khi mạng
    tới GCP chậm thì cả hệ thống treo theo mà không có dấu vết gì trong log.

    `to_thread` đẩy nó sang luồng khác; `wait_for` đặt trần thời gian để một
    lần làm mới hỏng không kéo dài vô hạn.
    """
    try:
        return await asyncio.wait_for(asyncio.to_thread(_vertex_token, lam_moi), timeout=30)
    except asyncio.TimeoutError as exc:
        raise RuntimeError(
            "Quá 30 giây không lấy được token Vertex. Kiểm tra mạng tới GCP "
            "hoặc chạy lại: gcloud auth application-default login"
        ) from exc


def _gemini_url(model: str, *, project: str | None = None) -> str:
    region = settings.gemini_region or "us-central1"
    host = (
        "aiplatform.googleapis.com"
        if region == "global"
        else f"{region}-aiplatform.googleapis.com"
    )
    return (
        f"https://{host}/v1/projects/{project or settings.gcp_project_id}"
        f"/locations/{region}/publishers/google/models/{model}:generateContent"
    )


GEMINI_API_GOC = "https://generativelanguage.googleapis.com/v1beta"


async def _gemini_dich(
    model: str, *, provider_name: str | None = None, api_key: str = "",
    project: str = "",
) -> tuple[str, dict[str, str]]:
    """
    URL và header cho một lượt gọi Gemini, theo provider.

    Hai đường tới cùng một model: Vertex (token ADC, cần dự án GCP) và
    Gemini API (chỉ cần API key). Body giống hệt nhau, nên chỉ tách phần
    này ra — và `kiem_khoa` truyền khoá CHƯA LƯU vào đây để thử.
    """
    p = (provider_name or provider()).strip().lower()
    if p == "gemini_api":
        key = api_key or cau_hinh_dong.lay("GEMINI_API_KEY")
        if not key:
            raise RuntimeError(
                "Chưa có GEMINI_API_KEY. Nhập ở dashboard → Cài đặt & Quản trị → Cấu hình AI Agent → Cấu hình cơ bản, "
                "hoặc đặt trong .env"
            )
        return (
            f"{GEMINI_API_GOC}/models/{model}:generateContent",
            {"x-goog-api-key": key, "Content-Type": "application/json"},
        )
    project = project or settings.gcp_project_id
    if not project or project.startswith("your-"):
        raise RuntimeError("Chưa đặt GCP_PROJECT_ID trong .env")
    return (
        _gemini_url(model, project=project),
        {"Authorization": f"Bearer {await _token()}", "Content-Type": "application/json"},
    )


def _gemini_parts(content) -> list[dict]:
    """Nội dung vai user -> `parts` của Gemini. Chuỗi thuần hoặc danh sách khối."""
    if isinstance(content, str):
        return [{"text": content}]
    parts: list[dict] = []
    for blk in content or []:
        if blk.get("type") == "image":
            parts.append(
                {
                    "inlineData": {
                        "mimeType": blk.get("media_type", "image/jpeg"),
                        "data": blk["data"],
                    }
                }
            )
        elif blk.get("text"):
            parts.append({"text": blk["text"]})
    return parts or [{"text": ""}]


def _anthropic_content(content):
    """Nội dung vai user -> khối của Anthropic. Chuỗi thuần đi thẳng."""
    if isinstance(content, str):
        return content
    blocks: list[dict] = []
    for blk in content or []:
        if blk.get("type") == "image":
            blocks.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": blk.get("media_type", "image/jpeg"),
                        "data": blk["data"],
                    },
                }
            )
        elif blk.get("text"):
            blocks.append({"type": "text", "text": blk["text"]})
    return blocks or ""


def _to_gemini(messages: list[dict], tools: list[dict] | None) -> tuple[list, list]:
    """Dịch định dạng trung lập -> `contents` + `tools` của Gemini."""
    contents: list[dict] = []
    for m in messages:
        role = m.get("role")

        if role == "user":
            contents.append({"role": "user", "parts": _gemini_parts(m["content"])})

        elif role == "assistant":
            parts: list[dict] = []
            if m.get("content"):
                parts.append({"text": m["content"]})
            for call in m.get("tool_calls") or []:
                parts.append(
                    {"functionCall": {"name": call["name"], "args": call["input"]}}
                )
            if parts:
                contents.append({"role": "model", "parts": parts})

        elif role == "tool":
            # Gemini khớp kết quả theo TÊN hàm, không theo id như Anthropic.
            parts = [
                {
                    "functionResponse": {
                        "name": r["name"],
                        "response": r["output"] if isinstance(r["output"], dict)
                        else {"result": r["output"]},
                    }
                }
                for r in m.get("results") or []
            ]
            if parts:
                contents.append({"role": "user", "parts": parts})

    gem_tools = []
    if tools:
        gem_tools = [
            {
                "functionDeclarations": [
                    {
                        "name": t["name"],
                        "description": t["description"],
                        "parameters": t["input_schema"],
                    }
                    for t in tools
                ]
            }
        ]
    return contents, gem_tools


# Ngân sách token SUY NGHĨ của Gemini 2.5, theo mức effort.
#
# Đây là cái bẫy: token suy nghĩ ĐẾM VÀO `maxOutputTokens` nhưng KHÔNG hiện
# trong `candidatesTokenCount`. Nên một lời gọi có thể dừng vì MAX_TOKENS
# trong khi báo cáo chỉ 465 token ra — nhìn như model tự ý cắt ngang. Đúng
# lỗi đó đã làm hỏng bước viết kịch bản video.
#
# Trước đây `effort` chỉ có tác dụng với Claude; Gemini bỏ qua hoàn toàn dù
# nó là nhà cung cấp MẶC ĐỊNH của hệ thống này.
THINKING_BUDGET = {"low": 0, "medium": 1024, "high": 8192, "max": 24576}


async def _complete_gemini(
    *, system: dict, messages: list[dict], model: str, max_tokens: int,
    tools: list[dict] | None, effort: str = "medium",
    dich: tuple[str, dict] | None = None, ep_cong_cu: str | None = None,
) -> LLMResult:
    contents, gem_tools = _to_gemini(messages, tools)
    sys_text = "\n\n".join(x for x in (system.get("stable"), system.get("volatile")) if x)

    ngan_sach = THINKING_BUDGET.get(effort, 1024)
    body: dict[str, Any] = {
        "contents": contents,
        "generationConfig": {
            "maxOutputTokens": max_tokens,
            "temperature": 0.3,
            # Chặn trần phần suy nghĩ để nó không nuốt hết chỗ dành cho câu
            # trả lời. Không đặt thì Gemini 2.5 tự quyết, và với việc trả JSON
            # dài nó hay tiêu gần hết ngân sách vào suy nghĩ rồi bị cắt ngang.
            "thinkingConfig": {"thinkingBudget": ngan_sach},
        },
    }
    if sys_text:
        body["systemInstruction"] = {"parts": [{"text": sys_text}]}
    if gem_tools:
        body["tools"] = gem_tools
        if ep_cong_cu:
            body["toolConfig"] = {"functionCallingConfig": {
                "mode": "ANY", "allowedFunctionNames": [ep_cong_cu]}}

    url, headers = dich or await _gemini_dich(model)

    started = time.perf_counter()
    # Mã tạm thời -> thử lại có giãn cách, thay vì để cả lượt trả lời hỏng.
    #
    # Bản trước chỉ thử lại 429 và 503. Nhưng chính lượt chạy bộ 56 câu vàng
    # gặp một **502** từ frontend của Google — cùng loại lỗi thoáng qua, mà
    # không được thử lại, nên hội thoại rơi thẳng sang người.
    #
    # 500/502/504 đều là lỗi phía máy chủ và đều đáng thử lại. Mã 4xx khác
    # thì KHÔNG: 400 là body sai, 401/403 là hỏng xác thực, 404 là sai model
    # — thử lại chỉ làm khách chờ lâu hơn rồi vẫn hỏng.
    #
    # 401 có đường riêng. Vertex thỉnh thoảng từ chối một token ADC còn hạn
    # (canh gác ghi 12 ngày trong hai tháng; lượt thử 22.12.2026 gặp nó ở câu
    # giữa của ba câu liên tiếp). Gửi lại bằng token CŨ thì vô ích, nên 401
    # không nằm trong MA_THU_LAI: bỏ token, xin token mới, gửi lại MỘT lần.
    # Khoá hỏng thật thì lần đó cũng 401 và lỗi nổi lên như trước. Khoá API
    # (Gemini API, không có header Authorization) không có gì để làm mới.
    delay = 2.0
    last = ""
    da_lam_moi_token = False
    async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=120.0) as client:
        for attempt in range(MAX_RETRIES):
            r = await client.post(
                url,
                headers=headers,
                json=body,
            )
            if r.status_code < 400:
                break
            last = f"Gemini {r.status_code}: {r.text[:300]}"
            if r.status_code == 401 and "Authorization" in headers and not da_lam_moi_token:
                da_lam_moi_token = True
                logger.warning("gemini.401_lam_moi_token")
                headers = {**headers, "Authorization": f"Bearer {await _token(lam_moi=True)}"}
                continue
            if r.status_code not in MA_THU_LAI or attempt == MAX_RETRIES - 1:
                raise RuntimeError(last)
            await asyncio.sleep(delay)
            delay *= 2
        else:  # pragma: no cover
            raise RuntimeError(last)

    data = r.json()
    candidates = data.get("candidates") or []
    text_parts: list[str] = []
    tool_calls: list[dict] = []
    if candidates:
        for part in candidates[0].get("content", {}).get("parts", []) or []:
            if "text" in part:
                text_parts.append(part["text"])
            elif "functionCall" in part:
                fc = part["functionCall"]
                tool_calls.append(
                    {
                        # Gemini không cấp id; tự sinh để phần trên dùng thống nhất.
                        "id": f"call_{len(tool_calls)}_{fc.get('name')}",
                        "name": fc.get("name"),
                        "input": fc.get("args") or {},
                    }
                )

    u = data.get("usageMetadata") or {}
    t_in = int(u.get("promptTokenCount") or 0)
    # Token SUY NGHĨ tính giá như token ĐẦU RA nhưng KHÔNG nằm trong
    # `candidatesTokenCount` — Gemini báo riêng ở `thoughtsTokenCount`. Bỏ
    # nó là đo thiếu: với effort "medium" mỗi vòng có thể suy nghĩ tới 1024
    # token, gấp mấy lần câu trả lời. Trần chi phí hội thoại và trần ngày
    # khi ấy đều chạy trên con số thấp hơn số tiền thật bị trừ — trần đặt
    # 25 USD mà hoá đơn ra gấp đôi, và không có gì báo.
    t_out = int(u.get("candidatesTokenCount") or 0) + int(u.get("thoughtsTokenCount") or 0)
    c_read = int(u.get("cachedContentTokenCount") or 0)

    return LLMResult(
        text="".join(text_parts).strip(),
        model=model,
        tokens_in=max(0, t_in - c_read),
        tokens_out=t_out,
        cache_read=c_read,
        cost_usd=price(model, max(0, t_in - c_read), t_out, c_read),
        latency_ms=int((time.perf_counter() - started) * 1000),
        tool_calls=tool_calls,
        stop_reason=(candidates[0].get("finishReason") if candidates else "") or "",
    )


# ===============================================================
#  Claude (Vertex hoặc API trực tiếp)
# ===============================================================

_ANTHROPIC_CACHE: dict[tuple, Any] = {}


def xoa_cache_client() -> None:
    """Gọi khi khoá đổi. Giữ client cũ là chạy khoá cũ sau khi đã báo 'đã lưu'."""
    _ANTHROPIC_CACHE.clear()


cau_hinh_dong.dang_ky_huy_cache("llm", lambda: xoa_cache_client(), nhom="model")


def _anthropic_client(*, provider_name: str | None = None, api_key: str = ""):
    p = (provider_name or provider()).strip().lower()
    if p == "anthropic":
        key = api_key or cau_hinh_dong.lay("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError(
                "LLM_PROVIDER=anthropic nhưng thiếu ANTHROPIC_API_KEY. Nhập ở "
                "dashboard → Cài đặt & Quản trị → Cấu hình AI Agent → Cấu hình cơ bản, hoặc đặt trong .env"
            )
        khoa_cache: tuple[str, ...] = ("anthropic", key)
        if khoa_cache not in _ANTHROPIC_CACHE:
            from anthropic import Anthropic

            _ANTHROPIC_CACHE[khoa_cache] = Anthropic(api_key=key)
        return _ANTHROPIC_CACHE[khoa_cache]

    from anthropic import AnthropicVertex

    if not settings.gcp_project_id or settings.gcp_project_id.startswith("your-"):
        raise RuntimeError("Chưa đặt GCP_PROJECT_ID trong .env")
    khoa_cache = ("vertex", settings.gcp_project_id, settings.gcp_region)
    if khoa_cache not in _ANTHROPIC_CACHE:
        _ANTHROPIC_CACHE[khoa_cache] = AnthropicVertex(
            project_id=settings.gcp_project_id, region=settings.gcp_region
        )
    return _ANTHROPIC_CACHE[khoa_cache]


def _to_anthropic(messages: list[dict]) -> list[dict]:
    out: list[dict] = []
    for m in messages:
        role = m.get("role")
        if role == "user":
            out.append({"role": "user", "content": _anthropic_content(m["content"])})
        elif role == "assistant":
            blocks: list[dict] = []
            if m.get("content"):
                blocks.append({"type": "text", "text": m["content"]})
            for call in m.get("tool_calls") or []:
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": call["id"],
                        "name": call["name"],
                        "input": call["input"],
                    }
                )
            if blocks:
                out.append({"role": "assistant", "content": blocks})
        elif role == "tool":
            out.append(
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": r["id"],
                            "content": json.dumps(r["output"], ensure_ascii=False),
                        }
                        for r in m.get("results") or []
                    ],
                }
            )
    return out


async def _complete_claude(
    *, system: dict, messages: list[dict], model: str, max_tokens: int,
    tools: list[dict] | None, effort: str, client=None,
) -> LLMResult:
    # Vertex KHÔNG có automatic prompt caching -> đặt cache_control thủ công
    # lên khối ổn định; ngữ cảnh RAG biến động nằm SAU điểm cache.
    blocks: list[dict] = [
        {
            "type": "text",
            "text": system.get("stable", ""),
            "cache_control": {"type": "ephemeral"},
        }
    ]
    if system.get("volatile"):
        blocks.append({"type": "text", "text": system["volatile"]})

    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "system": blocks,
        "messages": _to_anthropic(messages),
        "output_config": {"effort": effort},
    }
    if tools:
        kwargs["tools"] = tools

    started = time.perf_counter()
    # `messages.create` của client ĐỒNG BỘ là lời gọi mạng chặn — vài giây
    # tới vài chục giây. Gọi thẳng trong coroutine thì suốt thời gian đó cả
    # tiến trình đứng im: poller ngừng lấy tin, dashboard ngừng trả lời, hàng
    # đợi gửi ngừng chạy (cùng lý do `_token()` ở trên đẩy sang luồng khác).
    # Dựng client lấy từ cấu hình ngay tại đây, NGOÀI luồng phụ: lỗi thiếu
    # khoá vẫn nổ đúng chỗ như cũ.
    khach = client or _anthropic_client()
    resp = await asyncio.to_thread(khach.messages.create, **kwargs)

    text_parts: list[str] = []
    tool_calls: list[dict] = []
    for block in resp.content:
        if block.type == "text":
            text_parts.append(block.text)
        elif block.type == "tool_use":
            tool_calls.append(
                {"id": block.id, "name": block.name, "input": block.input}
            )

    u = resp.usage
    t_in = getattr(u, "input_tokens", 0) or 0
    t_out = getattr(u, "output_tokens", 0) or 0
    c_read = getattr(u, "cache_read_input_tokens", 0) or 0
    c_write = getattr(u, "cache_creation_input_tokens", 0) or 0

    return LLMResult(
        text="".join(text_parts).strip(),
        model=model,
        tokens_in=t_in,
        tokens_out=t_out,
        cache_read=c_read,
        cache_write=c_write,
        cost_usd=price(model, t_in, t_out, c_read, c_write),
        latency_ms=int((time.perf_counter() - started) * 1000),
        tool_calls=tool_calls,
        stop_reason=resp.stop_reason or "",
    )


# ===============================================================
#  OpenAI
# ===============================================================

def _openai_url(path: str = "/chat/completions", base_url: str = "") -> str:
    # `base_url` tường minh thắng: "Kiểm tra kết nối" chạy bằng endpoint NGƯỜI
    # VỪA GÕ. Không có tham số này thì ô endpoint gõ mới bị lặng lẽ bỏ qua và
    # phép kiểm báo xanh cho endpoint ĐANG LƯU — xanh giả.
    base = (base_url or cau_hinh_dong.lay("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    p = path.lstrip("/")
    return f"{base}/{p}"


def _openai_key(api_key: str = "") -> str:
    key = api_key or cau_hinh_dong.lay("OPENAI_API_KEY")
    if not key:
        raise RuntimeError(
            "LLM_PROVIDER=openai nhưng thiếu OPENAI_API_KEY. Nhập ở "
            "dashboard → Cài đặt & Quản trị → Cấu hình AI Agent → Cấu hình cơ bản, hoặc đặt trong .env"
        )
    return key


def _openai_content(content):
    if isinstance(content, str):
        return content
    parts: list[dict] = []
    for blk in content or []:
        if blk.get("type") == "image":
            mime = blk.get("media_type", "image/jpeg")
            b64 = blk.get("data", "")
            parts.append({
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{b64}"},
            })
        elif blk.get("text"):
            parts.append({"type": "text", "text": blk["text"]})
    return parts or ""


def _to_openai(messages: list[dict], tools: list[dict] | None) -> tuple[list[dict], list[dict] | None]:
    oa_msgs: list[dict] = []
    for m in messages:
        role = m.get("role")
        if role == "user":
            oa_msgs.append({"role": "user", "content": _openai_content(m.get("content"))})
        elif role == "assistant":
            msg: dict[str, Any] = {"role": "assistant"}
            if m.get("content"):
                msg["content"] = m["content"]
            oa_tool_calls: list[dict[str, Any]] = []
            for tc in m.get("tool_calls") or []:
                inp = tc.get("input") or {}
                args_str = inp if isinstance(inp, str) else json.dumps(inp, ensure_ascii=False)
                oa_tool_calls.append({
                    "id": tc.get("id") or f"call_{len(oa_tool_calls)}",
                    "type": "function",
                    "function": {
                        "name": tc["name"],
                        "arguments": args_str,
                    },
                })
            if oa_tool_calls:
                msg["tool_calls"] = oa_tool_calls
            oa_msgs.append(msg)
        elif role == "tool":
            for r in m.get("results") or []:
                out = r.get("output", "")
                content_str = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
                oa_msgs.append({
                    "role": "tool",
                    "tool_call_id": r.get("id", ""),
                    "content": content_str,
                })

    oa_tools = None
    if tools:
        oa_tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "parameters": t.get("input_schema", {"type": "object", "properties": {}}),
                },
            }
            for t in tools
        ]
    return oa_msgs, oa_tools


async def _complete_openai(
    *, system: dict, messages: list[dict], model: str, max_tokens: int,
    tools: list[dict] | None, api_key: str = "", base_url: str = "",
    ep_cong_cu: str | None = None,
) -> LLMResult:
    oa_messages, oa_tools = _to_openai(messages, tools)
    sys_text = "\n\n".join(x for x in (system.get("stable"), system.get("volatile")) if x)
    if sys_text:
        oa_messages = [{"role": "system", "content": sys_text}, *oa_messages]

    key = _openai_key(api_key=api_key)
    url = _openai_url("/chat/completions", base_url=base_url)
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    body: dict[str, Any] = {
        "model": model,
        "messages": oa_messages,
        "max_tokens": max_tokens,
    }
    if oa_tools:
        body["tools"] = oa_tools
        if ep_cong_cu:
            body["tool_choice"] = {"type": "function", "function": {"name": ep_cong_cu}}

    started = time.perf_counter()
    delay = 2.0
    last = ""
    async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=120.0) as client:
        for attempt in range(MAX_RETRIES):
            r = await client.post(url, headers=headers, json=body)
            if r.status_code < 400:
                break
            last = f"OpenAI {r.status_code}: {r.text[:300]}"
            if r.status_code not in MA_THU_LAI or attempt == MAX_RETRIES - 1:
                raise RuntimeError(last)
            await asyncio.sleep(delay)
            delay *= 2
        else:  # pragma: no cover
            raise RuntimeError(last)

    data = r.json()
    choices = data.get("choices") or []
    choice = choices[0] if choices else {}
    msg = choice.get("message") or {}
    text = msg.get("content") or ""

    tool_calls: list[dict] = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        args_raw = fn.get("arguments") or "{}"
        try:
            args = json.loads(args_raw) if isinstance(args_raw, str) else args_raw
        except Exception:  # noqa: BLE001
            # Đối số hỏng (model bị cắt ở max_tokens giữa chuỗi JSON...) thì
            # công cụ chạy với {} — trả kết quả chung chung, agent trả lời
            # lệch mà nhìn câu trả lời không đoán được vì sao. Ghi lại.
            logger.warning("llm: arguments JSON hỏng cho công cụ %s (%d ký tự)",
                           fn.get("name", ""), len(str(args_raw)))
            args = {}
        tool_calls.append({
            "id": tc.get("id") or f"call_{len(tool_calls)}",
            "name": fn.get("name", ""),
            "input": args,
        })

    u = data.get("usage") or {}
    t_in = int(u.get("prompt_tokens") or 0)
    t_out = int(u.get("completion_tokens") or 0)
    prompt_details = u.get("prompt_tokens_details") or {}
    c_read = int(prompt_details.get("cached_tokens") or 0)

    return LLMResult(
        text=text.strip(),
        model=model,
        tokens_in=max(0, t_in - c_read),
        tokens_out=t_out,
        cache_read=c_read,
        cost_usd=price(model, max(0, t_in - c_read), t_out, c_read),
        latency_ms=int((time.perf_counter() - started) * 1000),
        tool_calls=tool_calls,
        stop_reason=choice.get("finish_reason") or "",
    )


# ===============================================================
#  Cửa vào duy nhất
# ===============================================================

async def complete(
    *,
    system: dict,
    messages: list[dict],
    model: str | None = None,
    max_tokens: int = 4096,
    tools: list[dict] | None = None,
    effort: str = "medium",
    ep_cong_cu: str | None = None,
) -> LLMResult:
    """
    `ep_cong_cu`: bắt mô hình gọi đúng công cụ này ở lần gọi này.

    Claude KHÔNG nhận ép công cụ khi đang bật suy nghĩ (trả 400, hỏng cả lượt),
    nên đường Claude chỉ dựa vào lời nhắc trong `messages`.
    """
    p = provider()
    # Qua cấu hình động: MODEL_CHAT đổi trên dashboard phải có hiệu lực ngay,
    # không phải chỉ hiện "đã lưu" trong khi model cũ vẫn chạy.
    model = model or cau_hinh_dong.lay("MODEL_CHAT")

    if p in ("gemini", "gemini_api"):
        return await _complete_gemini(
            system=system, messages=messages, model=model,
            max_tokens=max_tokens, tools=tools, effort=effort, ep_cong_cu=ep_cong_cu,
        )
    if p in ("vertex", "anthropic"):
        return await _complete_claude(
            system=system, messages=messages, model=model,
            max_tokens=max_tokens, tools=tools, effort=effort,
        )
    if p == "openai":
        return await _complete_openai(
            system=system, messages=messages, model=model,
            max_tokens=max_tokens, tools=tools, ep_cong_cu=ep_cong_cu,
        )
    raise RuntimeError(
        f"LLM_PROVIDER không hợp lệ: {p!r}. Nhận: gemini_api | gemini | vertex | anthropic | openai."
    )


async def kiem_khoa(
    *, provider_name: str, api_key: str = "", model: str = "", project: str = "",
    timeout: float = 45.0, base_url: str = "",
) -> tuple[bool, str, int]:
    """
    Gọi một câu 8 token bằng ĐÚNG tham số truyền vào, không đụng cấu hình
    toàn cục. Đây là đường duy nhất để kiểm một khoá trước khi lưu — và
    cũng là đường `suc_khoe` dùng, để không có hai bản kiểm lệch nhau.
    """
    p = provider_name.strip().lower()
    model = model or cau_hinh_dong.lay("MODEL_CHEAP")
    system = cached_system("Trả lời đúng một chữ: ok")
    messages = [{"role": "user", "content": "ok?"}]
    t0 = time.perf_counter()
    try:
        if p in ("gemini", "gemini_api"):
            dich = await _gemini_dich(model, provider_name=p, api_key=api_key, project=project)
            r = await asyncio.wait_for(
                _complete_gemini(system=system, messages=messages, model=model,
                                 max_tokens=8, tools=None, effort="low", dich=dich),
                timeout,
            )
        elif p in ("anthropic", "vertex"):
            if p == "anthropic":
                # KHÔNG đi qua `_anthropic_client`: nó nhớ client theo khoá,
                # nên thử một khoá CHƯA LƯU là để lại client của khoá ấy nằm
                # trong `_ANTHROPIC_CACHE` của tiến trình. Không ai bấm Lưu
                # thì cache vẫn giữ nó, và `xoa_cache_client()` chỉ chạy khi
                # có người đổi cấu hình — nghĩa là có thể không bao giờ.
                # Dựng thẳng thì client sống đúng bằng lời gọi kiểm này.
                from anthropic import Anthropic

                key = api_key or cau_hinh_dong.lay("ANTHROPIC_API_KEY")
                if not key:
                    raise RuntimeError(
                        "LLM_PROVIDER=anthropic nhưng thiếu ANTHROPIC_API_KEY. Nhập ở "
                        "dashboard → Cài đặt & Quản trị → Cấu hình AI Agent → Cấu hình cơ bản, hoặc đặt trong .env"
                    )
                client = Anthropic(api_key=key)
            else:
                # vertex: xác thực qua gcloud, không có bí mật nào để rớt lại.
                client = _anthropic_client(provider_name="vertex")
            r = await asyncio.wait_for(
                _complete_claude(system=system, messages=messages, model=model,
                                 max_tokens=8, tools=None, effort="low", client=client),
                timeout,
            )
        elif p == "openai":
            r = await asyncio.wait_for(
                _complete_openai(system=system, messages=messages, model=model,
                                 max_tokens=8, tools=None, api_key=api_key,
                                 base_url=base_url),
                timeout,
            )
        else:
            return False, f"provider không hợp lệ: {provider_name!r}", 0
    except asyncio.TimeoutError:
        return False, f"quá {int(timeout)} giây không trả lời", int((time.perf_counter() - t0) * 1000)
    except Exception as exc:  # noqa: BLE001
        ms = int((time.perf_counter() - t0) * 1000)
        loi = str(exc)
        if "429" in loi or "exhaust" in loi.lower():
            return False, "HẾT HẠN MỨC — khoá đúng nhưng nhà cung cấp từ chối phục vụ thêm", ms
        return False, f"{type(exc).__name__}: {loi}"[:200], ms
    return True, f"{r.model} · {r.latency_ms}ms", r.latency_ms
