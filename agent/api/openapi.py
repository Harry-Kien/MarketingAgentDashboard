"""Giữ tên schema công khai ổn định khi module Python được di chuyển.

FastAPI ghép đường dẫn module vào tên khi hai model trùng tên lớp. Client
sinh từ OpenAPI đang dùng những tên ấy, nên đổi thư mục không được đổi
luôn hợp đồng tài liệu của client.
"""
from typing import Any

from fastapi import FastAPI

_TEN_ON_DINH = {
    "agent__api__customers__contacts__HoSoIn": "agent__api__contacts__HoSoIn",
    "agent__api__ai__ho_so_agent__HoSoIn": "agent__api__ho_so_agent__HoSoIn",
    "agent__api__ai__goi_ky_nang__BatTatBody": "agent__api__goi_ky_nang__BatTatBody",
    "agent__api__ai__ky_nang_api__BatTatBody": "agent__api__ky_nang_api__BatTatBody",
    "agent__api__integrations__mcp_may_chu__BatTatBody": "agent__api__mcp_may_chu__BatTatBody",
    "agent__api__operations__lich_ca__LichIn": "agent__api__lich_ca__LichIn",
    "agent__api__omnichannel__sla_cau_hinh__LichIn": "agent__api__sla_cau_hinh__LichIn",
}


def on_dinh_ten_schema(app: FastAPI) -> None:
    tao_goc = app.openapi

    def tao() -> dict[str, Any]:
        schema = tao_goc()
        models = schema.get("components", {}).get("schemas", {})
        doi = {moi: cu for moi, cu in _TEN_ON_DINH.items() if moi in models}
        if not doi:
            return schema
        for moi, cu in doi.items():
            if cu in models:
                raise RuntimeError(f"Tên OpenAPI bị trùng khi giữ tương thích: {cu}")
            models[cu] = models.pop(moi)
        refs = {f"#/components/schemas/{moi}": f"#/components/schemas/{cu}"
                for moi, cu in doi.items()}

        def thay(nut: Any) -> None:
            if isinstance(nut, dict):
                if "$ref" in nut and nut["$ref"] in refs:
                    nut["$ref"] = refs[nut["$ref"]]
                for con in nut.values():
                    thay(con)
            elif isinstance(nut, list):
                for con in nut:
                    thay(con)

        thay(schema)
        return schema

    app.openapi = tao  # type: ignore[method-assign]
