# -*- coding: utf-8 -*-
"""网站选择「模型 + H 版本」必须与路由表、实际类文件三方一致（纯静态，无 API）。"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.llm.model_registry import (  # noqa: E402
    GENERATOR_PROMPT_CLASS_NAMES,
    get_generator_prompt_class_name,
    get_generator_prompt_versions,
)

MODELS = ("hy4-preview", "glm-5.3", "deepseek-v4.1-flash")


def _declared_classes() -> dict[str, Path]:
    """class name -> file that declares it (only src/generation)."""
    found: dict[str, Path] = {}
    for path in (ROOT / "src" / "generation").glob("*.py"):
        text = path.read_text(encoding="utf-8-sig")
        for name in re.findall(r"^class\s+([A-Za-z_]\w*)\s*[(:]", text, re.MULTILINE):
            found[name] = path
    return found


class RouteTableTests(unittest.TestCase):
    def test_01_every_model_has_h2(self):
        for model in MODELS:
            self.assertIn("H2", get_generator_prompt_versions(model), model)

    def test_02_h2_maps_to_its_own_class(self):
        mapping = {model: get_generator_prompt_class_name(model, "H2") for model in MODELS}
        self.assertEqual(mapping, {
            "hy4-preview": "AITestCaseGeneratorH2",
            "glm-5.3": "AITestCaseGeneratorH2GLM53",
            "deepseek-v4.1-flash": "AITestCaseGeneratorH2DeepSeek",
        })
        self.assertEqual(len(set(mapping.values())), 3, "三个模型的 H2 不能共用一个类")

    def test_03_every_declared_class_exists_in_repo(self):
        declared = _declared_classes()
        for model, routes in GENERATOR_PROMPT_CLASS_NAMES.items():
            for version, class_name in routes.items():
                self.assertIn(class_name, declared,
                              f"{model} {version} 声明的 {class_name} 找不到定义")

    def test_04_cross_model_version_is_rejected(self):
        with self.assertRaises(ValueError):
            get_generator_prompt_class_name("deepseek-v4.1-flash", "H3")
        with self.assertRaises(ValueError):
            get_generator_prompt_class_name("hy4-preview", "H5")
        # GLM 没有 H4 实现，必须拒绝，绝不能指向不存在的类
        with self.assertRaises(ValueError):
            get_generator_prompt_class_name("glm-5.3", "H4")
        with self.assertRaises(ValueError):
            get_generator_prompt_class_name("glm-5.3", "H9")

    def test_05_ai_main_guards_route_mismatch(self):
        source = (ROOT / "ai_main.py").read_text(encoding="utf-8")
        self.assertIn("get_generator_prompt_class_name", source)
        self.assertIn("模型/Prompt 路由不一致", source)
        # 三个模型的 H2 分支必须各自导入自己的文件
        self.assertIn("ai_test_case_generator_h2_DeepSeek", source)
        self.assertIn("AITestCaseGeneratorH2GLM53", source)
        self.assertIn("AITestCaseGeneratorH2\n", source + "\n")

    def test_06_endpoint_chain_is_shared_by_generation_and_react(self):
        generator = (ROOT / "src" / "llm" / "direct_api_client.py").read_text(encoding="utf-8")
        react = (ROOT / "bank_uat" / "react.py").read_text(encoding="utf-8")
        self.assertIn("api_endpoints", generator)
        self.assertIn("api_endpoints", react)
        self.assertIn("is_endpoint_problem", react)


if __name__ == "__main__":
    unittest.main(verbosity=2)
