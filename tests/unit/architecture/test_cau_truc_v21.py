"""Giữ hợp đồng hệ thống khi thay đổi cách tổ chức tệp."""
from __future__ import annotations

import ast
import hashlib
import importlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CONTRACT = json.loads((ROOT / "docs/architecture/v21/contracts.json").read_text(encoding="utf-8"))


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _without_description(value):
    if isinstance(value, dict):
        return {k: _without_description(v) for k, v in value.items() if k != "description"}
    if isinstance(value, list):
        return [_without_description(v) for v in value]
    return value


def test_openapi_va_rbac_giu_nguyen_hop_dong_baseline():
    from agent.main import app
    from scripts.reporting.sinh_bang_yeu_cau import _route_quyen

    assert _digest(_without_description(app.openapi())) == CONTRACT["openapi_sha256"]
    permissions = sorted((m, p, q) for (m, p), q in _route_quyen().items())
    assert _digest(permissions) == CONTRACT["permissions_sha256"]


def test_sql_va_giao_dien_khong_doi_trong_dot_di_chuyen():
    for name, expected in CONTRACT["preserved_files"].items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == expected, name


def test_file_map_day_du_va_khong_mat_test_cu():
    mapping = json.loads((ROOT / "docs/architecture/v21/file-map.json").read_text(encoding="utf-8"))["files"]
    assert len({r["old"] for r in mapping}) == len(mapping)
    assert len({r["new"] for r in mapping}) == len(mapping)
    for row in mapping:
        assert (ROOT / row["new"]).is_file(), row
        assert row["reason"], row
    for name, expected in CONTRACT["test_functions"].items():
        tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
        actual = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        assert set(expected) <= actual, name


def test_nghiep_vu_danh_muc_va_ma_don_khong_phu_thuoc_ai_hoac_http():
    for name in ("danh_muc", "don_hang"):
        tree = ast.parse((ROOT / f"agent/commerce/{name}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith(("agent.ai_agent", "agent.api"))
            elif isinstance(node, ast.Import):
                assert not any(a.name.startswith(("agent.ai_agent", "agent.api")) for a in node.names)


def test_cli_cu_va_moi_dung_cung_mot_module():
    mapping = json.loads((ROOT / "docs/architecture/v21/file-map.json").read_text(encoding="utf-8"))["files"]
    for row in mapping:
        if row["action"] != "move+cli-shim":
            continue
        old = row["old"][:-3].replace("/", ".")
        new = row["new"][:-3].replace("/", ".")
        assert importlib.import_module(old) is importlib.import_module(new), row
