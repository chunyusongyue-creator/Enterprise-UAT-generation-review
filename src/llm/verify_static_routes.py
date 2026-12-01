"""Offline route manifest validation only; NOT a live web/Agent/API test.

Run from a project root after copying files into src/llm:
    python src/llm/verify_static_routes.py
"""
from pathlib import Path
import sys

# Works both in the delivery folder and in src/llm.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from model_registry import (
    get_all_generator_prompt_routes, get_generator_prompt_class_name,
    get_generator_prompt_versions,
)

expected = {
    "hy4-preview": ("H0", "H1", "H2", "H3", "H4"),
    "glm-5.3": ("H0", "H1", "H2", "H3"),
    "deepseek-v4.1-flash": ("H0", "H1", "H2"),
}
for model, versions in expected.items():
    assert get_generator_prompt_versions(model) == versions

routes = get_all_generator_prompt_routes()
assert len(routes) == 24
assert len([route for route in routes if route[0] == "codebuddy_cli"]) == 12
assert len([route for route in routes if route[0] == "direct_api"]) == 12
assert len(set(routes)) == 24
for backend, model, version, class_name in routes:
    assert get_generator_prompt_class_name(model, version) == class_name

for backend, model, version, class_name in routes:
    print(f"{backend:<13} | {model:<21} | {version} | {class_name}")
print("PASS: 24 declared static routes. Real app/ai_main/Agent Prompt loading and API calls NOT tested.")
