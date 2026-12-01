from __future__ import annotations

import re
from typing import Any

from src.llm.codebuddy_client import CodeBuddyClient
from src.models.requirement import Requirement


class AIRequirementExtractor:
    """
    AI Requirement 语义增强器。

    推荐流程：
        DocumentParser
        -> RequirementExtractor（Python 初步提取）
        -> AIRequirementExtractor（AI 语义增强）
        -> RequirementValidator（Python 最终校验）

    设计原则：
    1. 正常 Enhancement 模式不新增、不删除 Python 已提取的 Requirement。
    2. Requirement ID 始终保持不变。
    3. title / description / source_section 保留 Python 初提取结果。
    4. AI 主要增强角色、前置条件、流程、规则、输入输出、场景和验收标准。
    5. 原文未明确的信息不得自行编造，应标记为 TBD / 待确认 / 文档未明确。
    6. 仅当 Python RequirementExtractor 返回 0 条时，可由
       discover_base_requirements() 作为兜底从原文“发现”基础 Requirement；
       发现结果随后仍由 Python 统一编号并进入正常 Enhancement / Validator 流程。
    """

    # Prompt-aware Adaptive Batch 默认预算。
    #
    # 这里用“字符数 + 预计输出字符数”做稳定、无额外依赖的近似工作量。
    # 它不是模型 token 的精确计数，但能避免只按 Requirement 数量切批。
    MAX_REQUIREMENTS_PER_BATCH = 10
    TARGET_PROMPT_CHARS = 46000
    HARD_PROMPT_CHARS = 62000
    ESTIMATED_OUTPUT_CHARS_PER_REQUIREMENT = 2600
    TARGET_TOTAL_WORKLOAD_CHARS = 76000

    # Python 初步提取为 0 时才启用的 AI Discovery Fallback。
    # 采用分块 + overlap，避免大文档一次性塞给模型。
    DISCOVERY_CHUNK_CHARS = 18000
    DISCOVERY_CHUNK_OVERLAP_CHARS = 1800
    MAX_DISCOVERED_REQUIREMENTS = 300

    def __init__(self, client: CodeBuddyClient) -> None:
        self.client = client

    def extract(
        self,
        document_text: str,
        base_requirements: list[Requirement],
    ) -> list[Requirement]:
        """对 Python 初步提取结果做 AI 语义增强。"""

        document_text = (document_text or "").strip()

        if not document_text:
            raise ValueError("document_text 不能为空。")

        if not base_requirements:
            raise ValueError("base_requirements 不能为空。")

        prompt, document_context = self.build_batch_prompt(
            document_text=document_text,
            base_requirements=base_requirements,
        )

        metrics = self.estimate_batch_workload(
            document_text=document_text,
            base_requirements=base_requirements,
            prepared_prompt=prompt,
            prepared_context=document_context,
        )

        print(
            "[Requirement Enhancement]",
            "Batch Requirements:",
            len(base_requirements),
            "| Document chars:",
            len(document_text),
            "| Selected context chars:",
            metrics["context_chars"],
            "| Prompt chars:",
            metrics["prompt_chars"],
            "| Estimated output chars:",
            metrics["estimated_output_chars"],
            "| Estimated workload chars:",
            metrics["estimated_total_chars"],
        )

        response = self.client.generate_structured(
            prompt=prompt,
            schema=self._response_schema(),
        )

        ai_items = response.get("requirements", [])

        if not isinstance(ai_items, list):
            raise RuntimeError(
                "AI Requirement Extraction 返回格式错误："
                "requirements 必须是 list。"
            )

        return self._merge_results(
            base_requirements=base_requirements,
            ai_items=ai_items,
        )

    def enrich(
        self,
        document_text: str,
        base_requirements: list[Requirement],
    ) -> list[Requirement]:
        """extract() 的别名。"""
        return self.extract(
            document_text=document_text,
            base_requirements=base_requirements,
        )


    def discover_base_requirements(
        self,
        document_text: str,
    ) -> list[Requirement]:
        """
        当 Python RequirementExtractor 完全未识别到 Requirement 时，
        使用 AI 做一次“基础 Requirement Discovery”兜底。

        该模式与正常 Enhancement 不同：
        - 只在 deterministic extraction = 0 时使用；
        - 只从原文抽取明确存在的 Requirement；
        - 不补造规则，不推测隐藏 Requirement；
        - 最终 Requirement ID 由 Python 按文档顺序统一生成。
        """

        text = (document_text or "").strip()

        if not text:
            return []

        chunks = self._split_discovery_chunks(text)
        discovered_items: list[dict[str, Any]] = []

        print(
            "[Requirement Discovery Fallback]",
            "Chunks:",
            len(chunks),
            "| Document chars:",
            len(text),
        )

        for chunk_index, chunk_text in enumerate(chunks, start=1):
            prompt = self._build_discovery_prompt(
                document_text=chunk_text,
                chunk_index=chunk_index,
                total_chunks=len(chunks),
            )

            print(
                "[Requirement Discovery Fallback]",
                f"Chunk {chunk_index}/{len(chunks)}",
                "| Context chars:",
                len(chunk_text),
                "| Prompt chars:",
                len(prompt),
            )

            response = self.client.generate_structured(
                prompt=prompt,
                schema=self._discovery_response_schema(),
            )

            items = response.get("requirements", [])

            if not isinstance(items, list):
                raise RuntimeError(
                    "AI Requirement Discovery 返回格式错误："
                    "requirements 必须是 list。"
                )

            for item in items:
                if isinstance(item, dict):
                    discovered_items.append(item)

        requirements = self._build_discovered_requirements(
            discovered_items
        )

        print(
            "[Requirement Discovery Fallback]",
            "Discovered Requirements:",
            len(requirements),
        )

        return requirements

    @classmethod
    def _split_discovery_chunks(
        cls,
        document_text: str,
    ) -> list[str]:
        """按段落边界进行字符预算分块，并保留少量 overlap。"""

        text = str(document_text or "").strip()
        if not text:
            return []

        max_chars = max(6000, int(cls.DISCOVERY_CHUNK_CHARS))
        overlap_chars = max(
            0,
            min(
                int(cls.DISCOVERY_CHUNK_OVERLAP_CHARS),
                max_chars // 3,
            ),
        )

        if len(text) <= max_chars:
            return [text]

        paragraphs = [
            part.strip()
            for part in re.split(r"\n{1,}", text)
            if part.strip()
        ]

        chunks: list[str] = []
        current: list[str] = []
        current_chars = 0

        def flush_current() -> None:
            nonlocal current, current_chars
            if not current:
                return

            chunk = "\n".join(current).strip()
            if chunk:
                chunks.append(chunk)

            if overlap_chars <= 0:
                current = []
                current_chars = 0
                return

            overlap_parts: list[str] = []
            used = 0

            for part in reversed(current):
                extra = len(part) + (1 if overlap_parts else 0)
                if overlap_parts and used + extra > overlap_chars:
                    break
                overlap_parts.append(part)
                used += extra

            current = list(reversed(overlap_parts))
            current_chars = len("\n".join(current))

        for paragraph in paragraphs:
            # 极长单段直接按字符切开，避免无法分块。
            if len(paragraph) > max_chars:
                flush_current()
                start = 0
                step = max(1000, max_chars - overlap_chars)
                while start < len(paragraph):
                    piece = paragraph[start:start + max_chars].strip()
                    if piece:
                        chunks.append(piece)
                    start += step
                current = []
                current_chars = 0
                continue

            extra = len(paragraph) + (1 if current else 0)
            if current and current_chars + extra > max_chars:
                flush_current()

            current.append(paragraph)
            current_chars = len("\n".join(current))

        flush_current()

        # 精确去除由于 overlap 机制产生的完全重复 chunk。
        unique_chunks: list[str] = []
        seen = set()
        for chunk in chunks:
            key = re.sub(r"\s+", " ", chunk).strip().lower()
            if not key or key in seen:
                continue
            seen.add(key)
            unique_chunks.append(chunk)

        return unique_chunks

    @staticmethod
    def _build_discovery_prompt(
        document_text: str,
        chunk_index: int,
        total_chunks: int,
    ) -> str:
        return f"""
你是 Requirement Discovery Fallback Agent。

当前 Python RequirementExtractor 没有从文档中识别到任何 Requirement。
你的任务是：只根据下面原始文档片段，抽取文档中“明确写出来”的业务/功能/校验/权限/状态 Requirement。

这是兜底发现，不是需求补全，也不是生成 Test Case。

必须遵守：
1. 只能抽取原文明确存在的 Requirement。
2. 不得根据行业常识、银行经验或上下文猜测额外规则。
3. 不得为了让 Requirement 更完整而补充阈值、权限、公式、状态转换、API、UI、数据库行为等原文没有的事实。
4. 标题、目录、角色名称、字段名清单、背景说明本身不是 Requirement，除非原文同时表达了明确约束或行为。
5. 支持识别中英文 SRS / BRD 常见表达，例如：
   - 系统必须 / 应 / 不得 / 可以 / 支持
   - shall / must / should / required / cannot / not allowed
   - If ... system displays an error
   - T1 / T3.1 / F5 / REQ-001 等显式编号
6. 如果某句话只是模糊背景，宁可不抽取，也不要脑补。
7. description 尽量保留原文核心措辞，不改写成更强的规则。
8. source_id：原文有显式编号时填写，例如 T82、F31、REQ-007；没有则留空。
9. source_section：填写原文中可识别的最近章节/模块名；无法确定则留空。
10. 不要返回重复 Requirement。

当前片段：{chunk_index}/{total_chunks}

==============================
原始文档片段
==============================

{document_text}

==============================
输出要求
==============================

只输出符合 JSON Schema 的结果。
""".strip()

    @staticmethod
    def _discovery_response_schema() -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "requirements": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "source_id": {"type": "string"},
                            "title": {"type": "string"},
                            "description": {"type": "string"},
                            "source_section": {"type": "string"},
                        },
                        "required": [
                            "source_id",
                            "title",
                            "description",
                            "source_section",
                        ],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["requirements"],
            "additionalProperties": False,
        }

    @classmethod
    def _build_discovered_requirements(
        cls,
        items: list[dict[str, Any]],
    ) -> list[Requirement]:
        """清洗、去重并由 Python 统一编号 AI Discovery 的候选 Requirement。"""

        cleaned_items: list[dict[str, str]] = []
        seen_source_ids: set[str] = set()
        seen_descriptions: set[str] = set()

        for item in items:
            if not isinstance(item, dict):
                continue

            source_id = cls._clean_text(item.get("source_id", ""))
            title = cls._clean_text(item.get("title", ""))
            description = cls._clean_text(item.get("description", ""))
            source_section = cls._clean_text(item.get("source_section", ""))

            if not description or len(description) < 4:
                continue

            source_key = re.sub(r"\s+", "", source_id).lower()
            description_key = re.sub(
                r"[\s，。；：、,.!！?？]+",
                "",
                description.lower(),
            )

            # 有显式 Source ID 时以 Source ID 去重；
            # 无 Source ID 时才用正文去重。
            if source_key:
                if source_key in seen_source_ids:
                    continue
                seen_source_ids.add(source_key)
            else:
                if not description_key or description_key in seen_descriptions:
                    continue
                seen_descriptions.add(description_key)

            if not title:
                title = re.split(
                    r"[。！？；;]",
                    description,
                    maxsplit=1,
                )[0].strip()
                if len(title) > 40:
                    title = title[:40] + "..."
                if not title:
                    title = "业务需求"

            section = source_section or "AI Requirement Discovery Fallback"
            if source_id:
                section = f"{section} / 原编号 {source_id}"

            cleaned_items.append({
                "title": title,
                "description": description,
                "source_section": section,
            })

            if len(cleaned_items) >= cls.MAX_DISCOVERED_REQUIREMENTS:
                break

        return [
            Requirement(
                requirement_id=f"REQ-{index:03d}",
                title=item["title"],
                description=item["description"],
                source_section=item["source_section"],
            )
            for index, item in enumerate(cleaned_items, start=1)
        ]


    def build_batch_prompt(
        self,
        document_text: str,
        base_requirements: list[Requirement],
    ) -> tuple[str, str]:
        """构造当前 Enhancement Batch 的实际 Prompt 与裁剪后的文档上下文。"""
        document_context = self._select_document_context(
            document_text=document_text,
            base_requirements=base_requirements,
        )
        prompt = self._build_prompt(
            document_text=document_context,
            base_requirements=base_requirements,
        )
        return prompt, document_context

    def estimate_batch_workload(
        self,
        document_text: str,
        base_requirements: list[Requirement],
        *,
        prepared_prompt: str | None = None,
        prepared_context: str | None = None,
    ) -> dict[str, int | bool]:
        """
        估算一个 Requirement Enhancement Batch 的真实工作量。

        同时考虑：
        - 实际 Prompt 字符数；
        - 预计 Structured Output 大小；
        - Requirement 数量上限。

        这用于 Python 侧 Batch Planner，不改变业务语义。
        """
        requirements = list(base_requirements or [])

        if prepared_prompt is None or prepared_context is None:
            prompt, context = self.build_batch_prompt(
                document_text=document_text,
                base_requirements=requirements,
            )
        else:
            prompt = str(prepared_prompt)
            context = str(prepared_context)

        prompt_chars = len(prompt)
        context_chars = len(context)
        estimated_output_chars = (
            len(requirements)
            * int(self.ESTIMATED_OUTPUT_CHARS_PER_REQUIREMENT)
        )
        estimated_total_chars = (
            prompt_chars
            + estimated_output_chars
        )

        return {
            "requirement_count": len(requirements),
            "context_chars": context_chars,
            "prompt_chars": prompt_chars,
            "estimated_output_chars": estimated_output_chars,
            "estimated_total_chars": estimated_total_chars,
            "over_target": bool(
                len(requirements) > self.MAX_REQUIREMENTS_PER_BATCH
                or prompt_chars > self.TARGET_PROMPT_CHARS
                or estimated_total_chars > self.TARGET_TOTAL_WORKLOAD_CHARS
            ),
            "over_hard_prompt": bool(
                prompt_chars > self.HARD_PROMPT_CHARS
            ),
        }

    @classmethod
    def _select_document_context(
        cls,
        document_text: str,
        base_requirements: list[Requirement],
        max_chars: int = 24000,
        window_chars: int = 2600,
    ) -> str:
        """
        为当前 Requirement Batch 选择与其最相关的原文上下文。

        目的：
        - 小文档仍使用完整原文；
        - 大文档不再让每个 Batch 重复携带整份文档；
        - 优先围绕 source_section / title / description 找原文窗口；
        - 找不到锚点时保守保留文档头尾，而不是返回空上下文。

        该方法只做文本裁剪，不生成任何业务事实。
        """
        text = str(document_text or "").strip()

        if not text:
            return ""

        max_chars = max(4000, int(max_chars or 24000))

        if len(text) <= max_chars:
            return text

        anchors: list[str] = []

        for requirement in base_requirements:
            for value in (
                getattr(requirement, "source_section", ""),
                getattr(requirement, "title", ""),
                getattr(requirement, "description", ""),
            ):
                value = str(value or "").strip()
                if not value:
                    continue

                # Description 可能很长，只取足以定位原文的前段。
                if len(value) > 140:
                    value = value[:140]

                if value not in anchors:
                    anchors.append(value)

        lowered = text.lower()
        spans: list[tuple[int, int]] = []

        for anchor in anchors:
            candidates = [anchor]

            # 对较长描述，再尝试按标点切成短句定位。
            if len(anchor) > 40:
                candidates.extend(
                    part.strip()
                    for part in re.split(r"[。；;，,\n]", anchor)
                    if len(part.strip()) >= 8
                )

            found = False
            for candidate in candidates:
                needle = candidate.lower()
                if not needle:
                    continue

                pos = lowered.find(needle)
                if pos < 0:
                    continue

                start = max(0, pos - window_chars)
                end = min(len(text), pos + len(candidate) + window_chars)
                spans.append((start, end))
                found = True
                break

            if len(spans) >= max(2, len(base_requirements) * 2):
                break

        if not spans:
            # 无法可靠定位时保守保留文档首尾，避免完全失去全局背景。
            head = max_chars * 2 // 3
            tail = max_chars - head
            return (
                text[:head]
                + "\n\n...[中间原文因 Batch 上下文控制被省略]...\n\n"
                + text[-tail:]
            )

        spans.sort()
        merged: list[list[int]] = []

        for start, end in spans:
            if not merged or start > merged[-1][1] + 200:
                merged.append([start, end])
            else:
                merged[-1][1] = max(merged[-1][1], end)

        pieces: list[str] = []
        used = 0

        for start, end in merged:
            piece = text[start:end].strip()
            if not piece:
                continue

            remaining = max_chars - used
            if remaining <= 0:
                break

            piece = piece[:remaining]
            pieces.append(piece)
            used += len(piece)

        if not pieces:
            return text[:max_chars]

        return (
            "\n\n===== RELEVANT DOCUMENT WINDOW =====\n\n"
        ).join(pieces)

    def _build_prompt(
        self,
        document_text: str,
        base_requirements: list[Requirement],
    ) -> str:
        base_text = self._format_base_requirements(base_requirements)

        return f"""
你是 Requirement Extraction Agent。

你的任务不是生成 UAT Test Case，也不是进行测试质量审核。
你的唯一任务是：基于原始业务需求文档，对 Python 已初步提取出的
Requirement 进行语义识别与字段增强。

如果项目中存在 requirement-extraction 或 banking-requirement-guard
相关 Skill，请严格遵守。

==============================
一、必须遵守的原则
==============================

1. 只能依据下面提供的“原始需求文档”进行判断。
2. 不得创造文档中不存在的业务规则、权限、阈值、公式、流程或接口行为。
3. 对于文档没有明确说明的内容，可以写“待确认”“TBD”或“文档未明确”，
   不允许自行补全成确定事实。
4. 不得新增 Requirement。
5. 不得删除 Requirement。
6. 不得合并或拆分 Requirement。
7. 必须保持每一个 requirement_id 与 Python 初步提取结果完全一致。
8. title、description 和 source_section 的核心含义不得改变。
9. 不要生成 Test Case。
10. 不要计算 Coverage。
11. 不要评价 PASS / FAIL。
12. 输出必须严格符合给定 JSON Schema。
13. 正式 acceptance_criteria 的身份、数量、顺序和原文由 Python 掌握：
    必须原样返回，不得新增、删除、改写或重排。
14. 已通过审核的人工澄清、银行知识库线索，都不得转写为新的正式 AC；
    如需记录，只能写入 business_rules / inputs / outputs 等非权威描述字段。

==============================
二、需要增强的字段
==============================

请为每一个 Requirement 识别或补充：
- requirement_type
- user_roles
- preconditions
- business_process
- business_rules
- inputs
- outputs
- normal_scenarios
- exception_scenarios
- acceptance_criteria

requirement_type：
Requirement 类型，例如 Functional / Business Rule / Permission /
Validation / Status / Audit / Exception 等；无法判断可留空。

user_roles：
原文明确涉及的业务角色。

preconditions：
执行业务功能前需要满足的条件。

business_process：
原文明确描述的业务步骤或流程。

business_rules：
明确的业务规则、限制、状态规则、权限规则和校验规则。

inputs：
业务输入、字段、参数或用户提供的数据。

outputs：
系统输出、处理结果、状态、提示或生成的信息。

normal_scenarios：
原文支持的正常业务场景。

exception_scenarios：
原文支持的异常、失败、拒绝、冲突、无效输入或不可执行场景。

acceptance_criteria：
必须原样返回“Python 初步提取结果”中该 Requirement 的 acceptance_criteria：
条数、顺序、文本完全一致；不得新增、删除、改写或重排。
人工澄清与知识库内容不得在这里变成新的正式 AC。

==============================
三、防幻觉要求
==============================

例如，如果文档只写“系统根据业务规则计算利率”，但没有具体利率：
错误：利率为 4.5%
正确：利率具体计算规则待确认

如果文档没有写“只有申请发起人可以取消”，则不得自行增加该规则。

业务规则存在缺失时，宁可标记 TBD / 待确认，也不要猜测。

==============================
四、Python 初步提取结果
==============================

{base_text}

==============================
五、原始需求文档
==============================

{document_text}

==============================
六、输出要求
==============================

逐个返回与 Python 初步提取 Requirement 对应的结果。
必须保证：
- requirement_id 不变
- 不新增 Requirement
- 不删除 Requirement
- 所有判断有原始文档依据
- 未明确内容不得当作确定业务规则
""".strip()

    @staticmethod
    def _response_schema() -> dict[str, Any]:
        string_array = {
            "type": "array",
            "items": {"type": "string"},
        }

        return {
            "type": "object",
            "properties": {
                "requirements": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "requirement_id": {"type": "string"},
                            "requirement_type": {"type": "string"},
                            "user_roles": string_array,
                            "preconditions": string_array,
                            "business_process": string_array,
                            "business_rules": string_array,
                            "inputs": string_array,
                            "outputs": string_array,
                            "normal_scenarios": string_array,
                            "exception_scenarios": string_array,
                            "acceptance_criteria": string_array,
                        },
                        "required": [
                            "requirement_id",
                            "requirement_type",
                            "user_roles",
                            "preconditions",
                            "business_process",
                            "business_rules",
                            "inputs",
                            "outputs",
                            "normal_scenarios",
                            "exception_scenarios",
                            "acceptance_criteria",
                        ],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["requirements"],
            "additionalProperties": False,
        }

    def _merge_results(
        self,
        base_requirements: list[Requirement],
        ai_items: list[dict[str, Any]],
    ) -> list[Requirement]:
        """
        将 AI 增强字段合并回 Python Requirement。

        - 数量和 ID 以 base_requirements 为准
        - AI 返回额外 ID -> 忽略
        - AI 漏掉某个 ID -> 保留原 Requirement
        - title / description / source_section 不由 AI 修改
        """

        ai_by_id: dict[str, dict[str, Any]] = {}

        for item in ai_items:
            if not isinstance(item, dict):
                continue

            requirement_id = self._clean_text(
                item.get("requirement_id", "")
            )

            if not requirement_id:
                continue

            if requirement_id not in ai_by_id:
                ai_by_id[requirement_id] = item

        enhanced_requirements: list[Requirement] = []

        for base in base_requirements:
            ai_item = ai_by_id.get(base.requirement_id)

            if ai_item is None:
                enhanced_requirements.append(base)
                continue

            enhanced = Requirement(
                requirement_id=base.requirement_id,
                title=base.title,
                description=base.description,
                requirement_type=(
                    self._clean_text(ai_item.get("requirement_type", ""))
                    or base.requirement_type
                ),
                user_roles=self._merge_list(
                    base.user_roles,
                    ai_item.get("user_roles", []),
                ),
                preconditions=self._merge_list(
                    base.preconditions,
                    ai_item.get("preconditions", []),
                ),
                business_process=self._merge_list(
                    base.business_process,
                    ai_item.get("business_process", []),
                ),
                business_rules=self._merge_list(
                    base.business_rules,
                    ai_item.get("business_rules", []),
                ),
                inputs=self._merge_list(
                    base.inputs,
                    ai_item.get("inputs", []),
                ),
                outputs=self._merge_list(
                    base.outputs,
                    ai_item.get("outputs", []),
                ),
                normal_scenarios=self._merge_list(
                    base.normal_scenarios,
                    ai_item.get("normal_scenarios", []),
                ),
                exception_scenarios=self._merge_list(
                    base.exception_scenarios,
                    ai_item.get("exception_scenarios", []),
                ),
                acceptance_criteria=self._merge_list(
                    base.acceptance_criteria,
                    ai_item.get("acceptance_criteria", []),
                ),
                source_section=base.source_section,
            )

            enhanced_requirements.append(enhanced)

        return enhanced_requirements

    @staticmethod
    def _format_base_requirements(
        requirements: list[Requirement],
    ) -> str:
        blocks: list[str] = []

        for req in requirements:
            blocks.append(
                "\n".join(
                    [
                        f"Requirement ID: {req.requirement_id}",
                        f"Title: {req.title}",
                        f"Description: {req.description}",
                        f"Requirement Type: {req.requirement_type}",
                        f"User Roles: {req.user_roles}",
                        f"Preconditions: {req.preconditions}",
                        f"Business Process: {req.business_process}",
                        f"Business Rules: {req.business_rules}",
                        f"Inputs: {req.inputs}",
                        f"Outputs: {req.outputs}",
                        f"Normal Scenarios: {req.normal_scenarios}",
                        f"Exception Scenarios: {req.exception_scenarios}",
                        f"Acceptance Criteria: {req.acceptance_criteria}",
                        f"Source Section: {req.source_section}",
                    ]
                )
            )

        return "\n\n------------------------------\n\n".join(blocks)

    @staticmethod
    def _clean_text(value: Any) -> str:
        if value is None:
            return ""
        return str(value).strip()

    @classmethod
    def _normalize_list(cls, value: Any) -> list[str]:
        if not isinstance(value, list):
            return []

        result: list[str] = []

        for item in value:
            text = cls._clean_text(item)
            if text:
                result.append(text)

        return result

    @classmethod
    def _merge_list(
        cls,
        base_values: Any,
        ai_values: Any,
    ) -> list[str]:
        """Python 原值在前，AI 新识别内容追加在后，精确去重。"""

        merged: list[str] = []
        seen: set[str] = set()

        for value in (
            cls._normalize_list(base_values)
            + cls._normalize_list(ai_values)
        ):
            normalized_key = value.strip().lower()

            if normalized_key in seen:
                continue

            seen.add(normalized_key)
            merged.append(value)

        return merged
