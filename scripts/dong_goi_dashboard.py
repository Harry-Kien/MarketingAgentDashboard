"""Điểm vào tương thích; mã nguồn được tổ chức tại scripts/development/dong_goi_dashboard.py."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if __name__ == "__main__":
    from runpy import run_module
    run_module("scripts.development.dong_goi_dashboard", run_name="__main__")
else:
    from importlib import import_module
    sys.modules[__name__] = import_module("scripts.development.dong_goi_dashboard")
