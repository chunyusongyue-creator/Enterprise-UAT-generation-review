"""Legacy rule-based UAT entrypoint.

This entrypoint never ran the mandatory AI Enhancement or Enhancement
Integrity Guard, so it must not generate formal UAT output.  Use ai_main.py
(CLI/UI formal entrypoint) instead.
"""
raise SystemExit(
    "main.py is disabled: legacy rule-based generation bypasses mandatory "
    "AI Enhancement and Enhancement Integrity Guard. Use ai_main.py."
)
