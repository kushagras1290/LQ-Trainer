"""
html_template.py — Provides HTML_PAGE for the Flask index route.
The raw HTML lives in template.html (extracted from the original mas4.py monolith).
"""
from __future__ import annotations

import pathlib

_TEMPLATE_PATH = pathlib.Path(__file__).parent / "template.html"

try:
    HTML_PAGE: str = _TEMPLATE_PATH.read_text(encoding="utf-8")
except Exception as _exc:
    import traceback
    traceback.print_exc()
    HTML_PAGE = (
        "<!DOCTYPE html><html><body>"
        "<p>HTML template failed to load. Check server logs.</p>"
        "</body></html>"
    )
    print(f"[ERROR] html_template.py: failed to read template.html: {_exc}")
