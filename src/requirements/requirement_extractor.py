import os
import re
from typing import List, Optional, Tuple

from src.models.requirement import Requirement


class RequirementExtractor:
    """
    从 DocumentParser 解析后的文本中提取业务需求。

    支持两类输入：

    1. 表格型需求文档
       - 不再固定只读取 [Table 1]
       - 会扫描所有 [Table N]
       - 根据表头判断某个表是否像“需求表”
       - 例如：
         编号 | 需求点 | 需求描述
         需求编号 | 功能名称 | 需求说明
         ID | Requirement | Description

    2. 粗略 / 半结构化自然语言需求
       - 当没有识别到需求表时，从“主要需求 / 业务需求 /
         功能需求 / 粗略需求描述”等章节中提取自然语言需求

    设计原则：
    - 不依赖固定 16 条 Requirement；
    - 不依赖固定 Table 1；
    - 不把所有表格都当成需求表；
    - 优先根据表头识别真正的 Requirement Table；
    - 不自行补充文档中不存在的业务规则；
    - 待确认内容保留在 Requirement 描述中，
      由后续 Generator / Reviewer 处理 TBD / Requirement Gap。
    """

    # =========================================================
    # 表头别名
    # =========================================================

    ID_HEADERS = {
        "编号",
        "需求编号",
        "需求id",
        "id",
        "requirement id",
        "requirement_id",
        "req id",
        "req_id",
    }

    TITLE_HEADERS = {
        "需求点",
        "需求名称",
        "需求标题",
        "功能名称",
        "功能点",
        "功能",
        "业务功能",
        "requirement",
        "title",
        "requirement title",
    }

    DESCRIPTION_HEADERS = {
        "需求描述",
        "需求说明",
        "功能描述",
        "业务需求",
        "业务描述",
        "详细描述",
        "description",
        "requirement description",
        "details",
    }

    # =========================================================
    # 对外入口
    # =========================================================

    @staticmethod
    def extract(
        document_text: str,
        *,
        allow_ai_fallback: bool = True,
    ) -> List[Requirement]:

        if not document_text:
            return []

        document_text = (
            document_text
            # A Windows UTF-8 BOM would hide the very first Requirement
            # heading and silently drop it from the extraction.
            .replace("\ufeff", "")
            .replace("\r\n", "\n")
            .replace("\r", "\n")
        )

        # =====================================================
        # 第一优先级：
        # 扫描所有 Table，并自动识别需求表
        # =====================================================

        table_requirements = (
            RequirementExtractor
            ._extract_from_all_requirement_tables(
                document_text
            )
        )

        if table_requirements:
            return table_requirements

        # =====================================================
        # 第二优先级：
        # 显式 Requirement ID / SRS 编号
        #
        # 兼容常见正式 SRS 写法，例如：
        #   REQ-001 ...
        #   Requirement 12 ...
        #   T1 ... / T3.1 ... / F31 ...
        #
        # 这些编号本身只作为 Source ID 保存，
        # 系统内部仍统一生成 REQ-001 / REQ-002 ...。
        # =====================================================

        explicit_requirements = (
            RequirementExtractor
            ._extract_from_explicit_requirement_ids(
                document_text
            )
        )

        if explicit_requirements:
            return explicit_requirements

        # =====================================================
        # 第三优先级：明确的 User Story + Acceptance Criteria 分组
        # 只在没有需求表和显式 Requirement ID 时尝试，避免改变
        # 既有 SRS / Guru99 等文档的提取优先级。
        # =====================================================

        user_story_requirements = (
            RequirementExtractor._extract_from_user_story_sections(
                document_text
            )
        )

        if user_story_requirements:
            return user_story_requirements

        # =====================================================
        # 第四优先级：
        # 没有需求表 / 显式 Requirement ID / User Story 时，
        # 再处理粗略自然语言需求。
        # =====================================================

        rough_requirements = (
            RequirementExtractor
            ._extract_from_rough_text(
                document_text
            )
        )

        if rough_requirements:
            return rough_requirements

        # =====================================================
        # 最终兜底：
        # deterministic Python 完全识别不到时才调用 AI。
        #
        # 正常文档不会触发额外模型调用；只有前面三层均为 0
        # 才进入 AI Requirement Discovery Fallback。
        # =====================================================

        if not allow_ai_fallback:
            # 生成前预检等只读场景：只用 Python 三层规则，绝不触发模型调用。
            print("[Requirement Extraction] Python-only mode: AI fallback disabled.",
                  flush=True)
            return []

        return (
            RequirementExtractor
            ._extract_with_ai_fallback(
                document_text
            )
        )

    @staticmethod
    def _extract_with_ai_fallback(
        document_text: str
    ) -> List[Requirement]:
        """
        Python 规则全部返回 0 时的最后兜底。

        采用 lazy import，避免正常 deterministic extraction 路径
        引入 AI 依赖或产生额外 CodeBuddy 调用。
        """

        print(
            "[Requirement Extraction] "
            "Python deterministic extraction returned 0; "
            "starting AI Requirement Discovery Fallback."
        )

        try:
            from src.llm.client_factory import create_llm_client
            from src.requirements.ai_requirement_extractor import (
                AIRequirementExtractor
            )

            # Reuse the project backend selection instead of hard-coding
            # CodeBuddy, so the AI fallback follows UAT_LLM_BACKEND.
            client = create_llm_client(
                backend=os.environ.get("UAT_LLM_BACKEND", "").strip() or None,
                model=(os.environ.get("UAT_CODEBUDDY_MODEL", "").strip()
                       or os.environ.get("UAT_MODEL_FAMILY", "").strip()
                       or None),
                skill_names=["requirement-extraction",
                             "banking-requirement-guard"],
            )

            extractor = AIRequirementExtractor(
                client=client
            )

            requirements = (
                extractor.discover_base_requirements(
                    document_text=document_text
                )
            )

        except Exception as exc:
            raise RuntimeError(
                "Python Requirement Extraction 返回 0 条，"
                "且 AI Requirement Discovery Fallback 执行失败："
                f"{exc}"
            ) from exc

        if requirements:
            print(
                "[Requirement Extraction] "
                "AI Discovery Fallback succeeded:",
                len(requirements),
            )
        else:
            print(
                "[Requirement Extraction] "
                "AI Discovery Fallback returned 0 Requirements."
            )

        return requirements

    # =========================================================
    # 扫描所有 Table
    # =========================================================

    @staticmethod
    def _extract_from_all_requirement_tables(
        document_text: str
    ) -> List[Requirement]:

        tables = (
            RequirementExtractor
            ._split_tables(
                document_text
            )
        )

        extracted_rows = []

        for table_name, table_lines in tables:

            result = (
                RequirementExtractor
                ._parse_requirement_table(
                    table_name=table_name,
                    table_lines=table_lines
                )
            )

            if result:
                extracted_rows.extend(
                    result
                )

        if not extracted_rows:
            return []

        # =====================================================
        # 去重
        # =====================================================

        unique_rows = []

        seen = set()

        for row in extracted_rows:

            normalized = (
                RequirementExtractor
                ._normalize_for_duplicate_check(
                    row["title"]
                    + " "
                    + row["description"]
                )
            )

            if not normalized:
                continue

            if normalized in seen:
                continue

            seen.add(
                normalized
            )

            unique_rows.append(
                row
            )

        # =====================================================
        # 统一生成内部 Requirement ID
        #
        # 不使用原表编号直接作为系统内部 ID，
        # 避免不同表格出现重复编号。
        # 原始编号保留在 source_section 中。
        # =====================================================

        requirements: List[Requirement] = []

        for index, row in enumerate(
            unique_rows,
            start=1
        ):

            requirement_id = (
                f"REQ-{index:03d}"
            )

            source_section = (
                row["table_name"]
            )

            if row["source_id"]:
                source_section += (
                    f" / 原编号 {row['source_id']}"
                )

            requirement = Requirement(
                requirement_id=(
                    requirement_id
                ),
                title=(
                    row["title"]
                ),
                description=(
                    row["description"]
                ),
                source_section=(
                    source_section
                )
            )

            requirements.append(
                requirement
            )

        return requirements

    # =========================================================
    # 把 DocumentParser 输出拆成多个 Table
    #
    # 例如：
    # [Table 1]
    # ...
    # [Table 2]
    # ...
    # =========================================================

    @staticmethod
    def _split_tables(
        document_text: str
    ) -> List[Tuple[str, List[str]]]:

        tables: List[
            Tuple[str, List[str]]
        ] = []

        current_table_name: Optional[str] = None
        current_lines: List[str] = []

        for raw_line in (
            document_text.splitlines()
        ):

            line = raw_line.strip()

            table_match = re.fullmatch(
                r"\[Table\s+(\d+)\]",
                line,
                flags=re.IGNORECASE
            )

            if table_match:

                if (
                    current_table_name
                    is not None
                ):

                    tables.append(
                        (
                            current_table_name,
                            current_lines
                        )
                    )

                current_table_name = (
                    f"Table "
                    f"{table_match.group(1)}"
                )

                current_lines = []

                continue

            if (
                current_table_name
                is not None
            ):

                if line:
                    current_lines.append(
                        line
                    )

        if (
            current_table_name
            is not None
        ):

            tables.append(
                (
                    current_table_name,
                    current_lines
                )
            )

        return tables

    # =========================================================
    # 判断并解析单个 Table
    # =========================================================

    @staticmethod
    def _parse_requirement_table(
        table_name: str,
        table_lines: List[str]
    ) -> List[dict]:

        if not table_lines:
            return []

        # =====================================================
        # 找表头
        #
        # 不假设第一行一定就是表头，
        # 允许前面存在少量说明文字。
        # =====================================================

        header_index = None
        header_columns = None
        header_mapping = None

        for index, line in enumerate(
            table_lines[:5]
        ):

            if "|" not in line:
                continue

            columns = [
                part.strip()
                for part in line.split("|")
            ]

            mapping = (
                RequirementExtractor
                ._detect_requirement_header(
                    columns
                )
            )

            if mapping is not None:

                header_index = index
                header_columns = columns
                header_mapping = mapping

                break

        if (
            header_index is None
            or
            header_columns is None
            or
            header_mapping is None
        ):

            # 不是需求表
            return []

        result = []

        # =====================================================
        # 解析表体
        # =====================================================

        for line in (
            table_lines[
                header_index + 1:
            ]
        ):

            if "|" not in line:
                continue

            parts = [
                part.strip()
                for part in line.split("|")
            ]

            # 不足的列补空字符串
            while (
                len(parts)
                <
                len(header_columns)
            ):

                parts.append("")

            source_id = ""

            id_index = (
                header_mapping.get(
                    "id"
                )
            )

            title_index = (
                header_mapping.get(
                    "title"
                )
            )

            description_index = (
                header_mapping.get(
                    "description"
                )
            )

            if id_index is not None:

                source_id = (
                    RequirementExtractor
                    ._safe_get(
                        parts,
                        id_index
                    )
                )

            title = ""

            if title_index is not None:

                title = (
                    RequirementExtractor
                    ._safe_get(
                        parts,
                        title_index
                    )
                )

            description = ""

            if (
                description_index
                is not None
            ):

                description = (
                    RequirementExtractor
                    ._safe_get(
                        parts,
                        description_index
                    )
                )

            # =================================================
            # 有些需求表只有：
            # 需求编号 | 需求描述
            #
            # 此时从描述中生成简短标题。
            # =================================================

            if (
                not title
                and
                description
            ):

                title = (
                    RequirementExtractor
                    ._build_title(
                        description
                    )
                )

            # =================================================
            # 有些表只有标题，没有描述。
            # 为避免误把普通清单当完整需求，
            # 不把这种行当成 Requirement。
            # =================================================

            if (
                not title
                or
                not description
            ):

                continue

            # 跳过明显的重复表头
            if (
                RequirementExtractor
                ._looks_like_header_value(
                    title
                )
                or
                RequirementExtractor
                ._looks_like_header_value(
                    description
                )
            ):

                continue

            result.append({
                "table_name": (
                    table_name
                ),
                "source_id": (
                    source_id
                ),
                "title": (
                    title
                ),
                "description": (
                    description
                )
            })

        return result

    # =========================================================
    # 判断表头是不是 Requirement Table
    #
    # 返回：
    # {
    #   "id": 0,
    #   "title": 1,
    #   "description": 2
    # }
    #
    # 识别规则：
    # - 必须有 Description 类字段
    # - 同时至少有 Title 或 ID 之一
    #
    # 这样可以避免把：
    # 状态 | 说明
    # 角色 | 权限
    # 版本 | 日期
    # 误判为需求表。
    # =========================================================

    @staticmethod
    def _detect_requirement_header(
        columns: List[str]
    ) -> Optional[dict]:

        mapping = {
            "id": None,
            "title": None,
            "description": None,
        }

        for index, column in enumerate(
            columns
        ):

            normalized = (
                RequirementExtractor
                ._normalize_header(
                    column
                )
            )

            if (
                normalized
                in
                RequirementExtractor.ID_HEADERS
            ):

                mapping["id"] = index
                continue

            if (
                normalized
                in
                RequirementExtractor.TITLE_HEADERS
            ):

                mapping["title"] = index
                continue

            if (
                normalized
                in
                RequirementExtractor.DESCRIPTION_HEADERS
            ):

                mapping["description"] = index
                continue

        has_description = (
            mapping["description"]
            is not None
        )

        has_identity_or_title = (
            mapping["id"]
            is not None
            or
            mapping["title"]
            is not None
        )

        if (
            has_description
            and
            has_identity_or_title
        ):

            return mapping

        return None

    # =========================================================
    # 显式 Requirement ID / SRS 编号提取
    # =========================================================

    @staticmethod
    def _extract_from_explicit_requirement_ids(
        document_text: str
    ) -> List[Requirement]:
        """
        识别常见正式 SRS 中的显式 Requirement 编号。

        支持示例：
        - REQ-001 / REQ_001 / REQ 001
        - Requirement 1 / Requirement 1.2
        - T1 / T3.1 / T82
        - F5 / F31

        说明：
        - 原编号只作为 source_section 的 Source ID 保存；
        - 系统内部仍统一使用 REQ-001、REQ-002 ...；
        - 不根据编号含义自行补充任何业务事实。
        """

        lines = [
            line.strip()
            for line in document_text.splitlines()
            if line.strip()
        ]

        if not lines:
            return []

        # ID 后至少需要有一段正文，避免把单独的章节号误判为 Requirement。
        explicit_pattern = re.compile(
            r"^(?:"
            r"(?P<req>REQ(?:UIREMENT)?[\s_\-]*\d+(?:\.\d+)?)"
            r"|(?P<tf>[TF]\d+(?:\.\d+)?)"
            r")"
            r"\s*(?:[:：\-–—\.\)）]\s*)?"
            r"(?P<body>.+)$",
            flags=re.IGNORECASE,
        )

        extracted: List[dict] = []
        current_section = ""
        seen_source_ids = set()

        for line in lines:
            # 保留最近的短标题作为 source_section 上下文。
            if (
                RequirementExtractor._looks_like_srs_heading(line)
                and not explicit_pattern.match(line)
            ):
                current_section = line
                continue

            match = explicit_pattern.match(line)
            if not match:
                continue

            source_id = (
                match.group("req")
                or match.group("tf")
                or ""
            ).strip()
            body = (match.group("body") or "").strip()

            body = RequirementExtractor._clean_candidate(body)

            if len(body) < 4:
                continue

            # T/F/REQ 编号已经提供很强的结构证据。
            # 对正文只做最小排除，避免章节标题或目录项误入。
            if RequirementExtractor._looks_like_navigation_or_metadata(body):
                continue

            source_key = source_id.lower()
            if source_key in seen_source_ids:
                # 同一显式 Source ID 重复出现时保留首次出现，
                # 例如目录与正文重复时避免重复 Requirement。
                continue

            # 不按正文去重：不同 Source ID 可能拥有相同规则文本，
            # 但属于不同字段、角色或模块，仍是独立 Requirement。
            seen_source_ids.add(source_key)

            extracted.append({
                "source_id": source_id,
                "section": current_section,
                "description": body,
            })

        requirements: List[Requirement] = []

        for index, item in enumerate(extracted, start=1):
            source_section = item["section"] or "显式 Requirement ID"
            source_section += f" / 原编号 {item['source_id']}"

            requirements.append(
                Requirement(
                    requirement_id=f"REQ-{index:03d}",
                    title=(
                        RequirementExtractor
                        ._build_title(item["description"])
                    ),
                    description=item["description"],
                    source_section=source_section,
                )
            )

        return requirements

    @staticmethod
    def _looks_like_srs_heading(
        text: str
    ) -> bool:
        """识别可作为 Source Section 的常见中英文 SRS 标题。"""

        value = text.strip()
        if not value or len(value) > 120:
            return False

        normalized = re.sub(r"\s+", " ", value).strip().lower()

        # 常见编号章节标题：3.2 Technical Requirements
        normalized = re.sub(
            r"^\d+(?:\.\d+)*[\s\.\-:：]*",
            "",
            normalized,
        ).strip()

        heading_keywords = (
            "requirement",
            "requirements",
            "functional validation",
            "functional validations",
            "technical requirement",
            "technical requirements",
            "business requirement",
            "business requirements",
            "specific requirement",
            "specific requirements",
            "new account",
            "fund transfer",
            "manager",
            "customer",
            "业务需求",
            "功能需求",
            "需求说明",
            "技术需求",
            "功能校验",
        )

        if normalized in heading_keywords:
            return True

        # 纯短标题（无明显句号/谓词）可作为章节上下文，
        # 但不把长句业务正文误当标题。
        if (
            len(value) <= 40
            and not re.search(
                r"[。！？!?;；]",
                value,
            )
            and not RequirementExtractor._looks_like_requirement(value)
        ):
            return True

        return False

    @staticmethod
    def _looks_like_navigation_or_metadata(
        text: str
    ) -> bool:
        """排除目录、版本、页码等明显非业务 Requirement 内容。"""

        normalized = text.strip().lower()

        if not normalized:
            return True

        excluded = (
            "table of contents",
            "document version",
            "version history",
            "revision history",
            "copyright",
            "page ",
            "目录",
            "版本记录",
            "修订记录",
            "文档版本",
        )

        return any(
            normalized.startswith(item)
            for item in excluded
        )

    # =========================================================
    # User Story + Acceptance Criteria 结构化提取
    # =========================================================

    @staticmethod
    def _extract_from_user_story_sections(
        document_text: str
    ) -> List[Requirement]:
        """将明确编号的 User Story 视为一条 Requirement，AC 保留为子项。

        仅识别原文已有 US-... 标题和 Acceptance Criteria 小节；
        不对没有该结构的粗略需求/SRS 推测分组，也不补造业务规则。
        """
        heading_pattern = re.compile(
            r"^(?:#{1,6}\s*)?"
            r"(?P<source_id>US(?:-[A-Za-z0-9]+){1,4})"
            r"\s*[:：–—-]\s*(?P<title>.+?)\s*$",
            flags=re.IGNORECASE,
        )
        ac_heading_pattern = re.compile(
            r"(?:acceptance\s+criteria|验收标准|验收条件)\s*[:：]?",
            flags=re.IGNORECASE,
        )
        ac_item_pattern = re.compile(r"^(?:\d+[.)、．]|[-*•])\s+\S")

        sections: List[dict] = []
        current: Optional[dict] = None
        in_acceptance_criteria = False

        for raw_line in document_text.splitlines():
            line = raw_line.strip()
            if not line:
                continue

            heading = heading_pattern.fullmatch(line)
            if heading:
                current = {
                    "source_id": heading.group("source_id").upper(),
                    "title": heading.group("title").strip(),
                    "story_lines": [],
                    "acceptance_criteria": [],
                }
                sections.append(current)
                in_acceptance_criteria = False
                continue

            if current is None:
                continue

            label = line.lstrip("#").strip()
            if ac_heading_pattern.fullmatch(label):
                in_acceptance_criteria = True
                continue

            if in_acceptance_criteria:
                if ac_item_pattern.match(line):
                    # 保留原文（包括验收标准原始编号），不拆成 Requirement。
                    current["acceptance_criteria"].append(line)
                elif line.startswith("#"):
                    # 其他 Markdown 小节已结束 AC 列表。
                    in_acceptance_criteria = False
                continue

            if not line.startswith("#"):
                current["story_lines"].append(line)

        # 必须有可验证的 User Story + AC 结构，才启用本专用路径。
        # 其他格式走原有的通用粗略文本提取逻辑。
        if not sections or not any(
            section["acceptance_criteria"] for section in sections
        ):
            return []

        result: List[Requirement] = []
        seen_ids: set[str] = set()
        for section in sections:
            source_id = section["source_id"]
            if source_id in seen_ids:
                continue
            seen_ids.add(source_id)

            description = "\n".join(section["story_lines"]).strip()
            if not description:
                description = section["title"]
            result.append(
                Requirement(
                    requirement_id=f"REQ-{len(result) + 1:03d}",
                    title=section["title"],
                    description=description,
                    acceptance_criteria=list(section["acceptance_criteria"]),
                    source_section=f"User Story / 原编号 {source_id}",
                )
            )

        return result

    # =========================================================
    # 粗略自然语言需求提取
    # =========================================================

    @staticmethod
    def _extract_from_rough_text(
        document_text: str
    ) -> List[Requirement]:

        requirements: List[Requirement] = []

        lines = [
            line.strip()
            for line
            in document_text.splitlines()
            if line.strip()
        ]

        if not lines:
            return requirements

        requirement_section_names = [
            "粗略需求描述",
            "主要需求",
            "业务需求",
            "功能需求",
            "需求说明",
            "需求描述",
            "业务功能",
            "功能说明",
            "requirements",
            "specific requirements",
            "business requirements",
            "functional requirements",
            "technical requirements",
            "functional validations",
        ]

        stop_section_names = [
            "待进一步确认",
            "待确认",
            "待明确",
            "目前待进一步确认的问题",
            "待确认事项",
            "实验用途",
            "研究用途",
            "附录",
            "备注",
        ]

        start_index = None

        for index, line in enumerate(
            lines
        ):

            if (
                RequirementExtractor
                ._contains_section_name(
                    line,
                    requirement_section_names
                )
            ):

                start_index = index + 1
                break

        # =====================================================
        # 有明确需求章节
        # =====================================================

        if start_index is not None:

            candidate_lines = []

            for line in (
                lines[start_index:]
            ):

                if (
                    RequirementExtractor
                    ._contains_section_name(
                        line,
                        stop_section_names
                    )
                ):

                    break

                # 跳过 DocumentParser 输出的表格区域，
                # 防止把未识别的普通表格误当自然语言需求。
                if re.fullmatch(
                    r"\[Table\s+\d+\]",
                    line,
                    flags=re.IGNORECASE
                ):

                    continue

                candidate_lines.append(
                    line
                )

        # =====================================================
        # 没有明确需求章节
        # =====================================================

        else:

            candidate_lines = [
                line
                for line in lines
                if (
                    RequirementExtractor
                    ._looks_like_requirement(
                        line
                    )
                )
            ]

        cleaned_candidates = []

        seen = set()

        for candidate in candidate_lines:

            # 表格行不进入自然语言 fallback
            if "|" in candidate:
                continue

            candidate = (
                RequirementExtractor
                ._clean_candidate(
                    candidate
                )
            )

            if not candidate:
                continue

            if (
                RequirementExtractor
                ._looks_like_heading(
                    candidate
                )
            ):

                continue

            if len(candidate) < 8:
                continue

            normalized = (
                RequirementExtractor
                ._normalize_for_duplicate_check(
                    candidate
                )
            )

            if not normalized:
                continue

            if normalized in seen:
                continue

            seen.add(
                normalized
            )

            cleaned_candidates.append(
                candidate
            )

        for index, description in enumerate(
            cleaned_candidates,
            start=1
        ):

            requirement = Requirement(
                requirement_id=(
                    f"REQ-{index:03d}"
                ),
                title=(
                    RequirementExtractor
                    ._build_title(
                        description
                    )
                ),
                description=(
                    description
                ),
                source_section=(
                    "粗略业务需求"
                )
            )

            requirements.append(
                requirement
            )

        return requirements

    # =========================================================
    # 工具方法
    # =========================================================

    @staticmethod
    def _safe_get(
        values: List[str],
        index: int
    ) -> str:

        if (
            index < 0
            or
            index >= len(values)
        ):

            return ""

        return values[index].strip()

    @staticmethod
    def _normalize_header(
        text: str
    ) -> str:

        text = text.strip().lower()

        text = re.sub(
            r"\s+",
            " ",
            text
        )

        text = (
            text
            .replace("：", "")
            .replace(":", "")
        )

        return text

    @staticmethod
    def _looks_like_header_value(
        text: str
    ) -> bool:

        normalized = (
            RequirementExtractor
            ._normalize_header(
                text
            )
        )

        all_headers = (
            RequirementExtractor.ID_HEADERS
            |
            RequirementExtractor.TITLE_HEADERS
            |
            RequirementExtractor.DESCRIPTION_HEADERS
        )

        return (
            normalized in all_headers
        )

    @staticmethod
    def _contains_section_name(
        line: str,
        section_names: List[str]
    ) -> bool:

        normalized = (
            RequirementExtractor
            ._normalize_heading_text(
                line
            )
        )

        for section_name in (
            section_names
        ):

            normalized_section = (
                RequirementExtractor
                ._normalize_heading_text(
                    section_name
                )
            )

            if (
                normalized
                ==
                normalized_section
            ):

                return True

            if (
                normalized.endswith(
                    normalized_section
                )
                and
                len(normalized)
                <=
                len(
                    normalized_section
                ) + 5
            ):

                return True

        return False

    @staticmethod
    def _looks_like_requirement(
        text: str
    ) -> bool:

        if len(text) < 8:
            return False

        # 表格内容不进入全文自然语言识别
        if "|" in text:
            return False

        if re.fullmatch(
            r"\[Table\s+\d+\]",
            text,
            flags=re.IGNORECASE
        ):

            return False

        excluded_keywords = [
            "文档说明",
            "业务背景",
            "研究背景",
            "实验用途",
            "研究用途",
            "课程研究项目",
        ]

        for keyword in (
            excluded_keywords
        ):

            if keyword in text:
                return False

        requirement_keywords = [
            "可以",
            "能够",
            "应该",
            "应当",
            "需要",
            "必须",
            "不能",
            "不得",
            "允许",
            "不允许",
            "支持",
            "负责",
            "限制",
            "如果",
            "当",
            "达到",
            "超过",
            "低于",
            "失败",
            "异常",
            "状态",
            "审批",
            "提交",
            "查询",
            "查看",
            "新增",
            "修改",
            "删除",
            "取消",
            "生成",
            "记录",
            "通知",
        ]

        if any(
            keyword in text
            for keyword
            in requirement_keywords
        ):
            return True

        # 英文 SRS / BRD 常见 Requirement 语言。
        # 使用单词边界，避免 can / must 等短词误命中更长单词。
        english_patterns = [
            r"\bshall\b",
            r"\bmust\b",
            r"\bshould\b",
            r"\bmay\b",
            r"\bcan\b",
            r"\bcannot\b",
            r"\bcan't\b",
            r"\bis required\b",
            r"\bare required\b",
            r"\bmust not\b",
            r"\bnot allowed\b",
            r"\bdisplays? an? error\b",
            r"\bif\b.+\bsystem\b",
            r"\bsystem\b.+\b(?:allow|reject|display|validate|require|support|record|generate|create|update|delete|submit|transfer)\w*\b",
        ]

        lowered = text.lower()

        return any(
            re.search(pattern, lowered)
            for pattern in english_patterns
        )

    @staticmethod
    def _clean_candidate(
        text: str
    ) -> str:

        text = text.strip()

        text = re.sub(
            r"^[•●▪■◆◇\-–—]+\s*",
            "",
            text
        )

        text = re.sub(
            r"^(?:\(?\d+\)?[\.、．）)]?)\s*",
            "",
            text
        )

        text = re.sub(
            r"\s+",
            " ",
            text
        )

        return text.strip()

    @staticmethod
    def _looks_like_heading(
        text: str
    ) -> bool:

        heading_keywords = [
            "业务背景",
            "粗略需求描述",
            "主要需求",
            "业务需求",
            "功能需求",
            "需求说明",
            "需求描述",
            "待进一步确认的问题",
            "待进一步确认",
            "待确认事项",
            "实验用途",
            "研究用途",
            "requirements",
            "specific requirements",
            "business requirements",
            "functional requirements",
            "technical requirements",
            "functional validations",
        ]

        normalized = (
            RequirementExtractor
            ._normalize_heading_text(
                text
            )
        )

        for heading in (
            heading_keywords
        ):

            if (
                normalized
                ==
                RequirementExtractor
                ._normalize_heading_text(
                    heading
                )
            ):

                return True

        if (
            len(text) <= 12
            and
            not any(
                mark in text
                for mark in [
                    "。",
                    "；",
                    "，",
                    ".",
                ]
            )
        ):

            return True

        return False

    @staticmethod
    def _build_title(
        description: str
    ) -> str:

        first_part = re.split(
            r"[。！？；;]",
            description,
            maxsplit=1
        )[0]

        if len(first_part) > 30:

            first_part = re.split(
                r"[，,]",
                first_part,
                maxsplit=1
            )[0]

        first_part = first_part.strip()

        if len(first_part) > 30:

            first_part = (
                first_part[:30]
                + "..."
            )

        if not first_part:
            return "业务需求"

        return first_part

    @staticmethod
    def _normalize_heading_text(
        text: str
    ) -> str:

        text = text.strip()

        text = re.sub(
            r"^[一二三四五六七八九十百]+[、.．]\s*",
            "",
            text
        )

        text = re.sub(
            r"^\d+[、.．]\s*",
            "",
            text
        )

        text = re.sub(
            r"\s+",
            "",
            text
        )

        return text

    @staticmethod
    def _normalize_for_duplicate_check(
        text: str
    ) -> str:

        text = text.lower()

        text = re.sub(
            r"\s+",
            "",
            text
        )

        text = re.sub(
            r"[，。；：、,.!！?？]",
            "",
            text
        )

        return text
