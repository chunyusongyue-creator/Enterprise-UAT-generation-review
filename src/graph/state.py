from typing import TypedDict

from src.models.requirement import Requirement
from src.models.test_case import TestCase


class UATGraphState(TypedDict, total=False):
    """
    LangGraph 在各节点之间传递的共享状态。

    当前版本采用 Document-Level Adaptive Batch 模式：

    Generator 先根据 Requirement 复杂度规划初始 Batch；
    如果 Batch 出现 Timeout / Schema / Model Output 问题，
    会递归缩小到更小粒度。所有成功结果合并后，
    再进行全局 Python Quality Check 与 AI Semantic Review。

    为支持 Initial / Final 两份 UAT Excel，
    当前状态同时保存：

    - initial_test_cases：
      Generator Agent 首次生成后、
      尚未经过 Reviewer Agent 和 Selective Repair
      修改的原始测试集快照。

    - test_cases：
      当前工作测试集。
      Reviewer Agent 审查后，
      Selective Repair 的 rewrite / delete
      只修改这里，不修改 initial_test_cases。

    如果 AI Semantic Review 发现具体问题案例，
    不再整批重新生成全部 Test Cases，
    而是根据 Reviewer 给出的 recommended_action
    执行 Selective Repair：

    - rewrite：
      只重写有问题的 Test Case

    - delete：
      删除实质重复、没有新增测试价值的 Test Case

    - manual_review：
      不自动修改，保留给人工确认

    Selective Repair 默认最多执行三轮统一 Governed Repair。

    rewrite 不再逐条调用大模型：
    - 每 5 条待 rewrite Test Case 组成一个 Repair Batch；
    - 每个 Repair Batch 只调用一次大模型；
    - delete 由 Python 直接执行；
    - manual_review / Requirement-level Gap 只记录，不进入大模型。
    """

    # =====================================================
    # 当前文档中的全部 Requirement
    # =====================================================

    requirements: list[Requirement]

    # =====================================================
    # Adaptive Generation Planner / Batch Checkpoint 状态
    # =====================================================

    # 本次文档级 Complexity Profile、初始 Batch 规划、
    # 最终 Batch Attempt 统计。
    generation_plan: dict

    # 每一次 Generator Batch Attempt 的摘要。
    # SUCCESS / SPLIT / FAILED 都会记录。
    generation_batches: list[dict]

    # 递归缩小到最小粒度后仍无法完成的技术失败。
    # 这些 Requirement 不会被 AI 猜测补造，
    # 而是转为 Requirement-level Manual Review。
    generation_failures: list[dict]

    # Generator 在生成阶段识别出的业务 Requirement Gap。
    #
    # Full：
    # 整条 Requirement 在文档级支持检查后仍无法形成
    # 客观 PASS/FAIL，可允许 0 条可执行 Test Case。
    #
    # Partial：
    # Requirement 仍存在可测试目标，同时有独立重要测试目标
    # 因关键业务信息缺失而被阻断。
    #
    # 该字段作为 LangGraph / generation_plan / Evaluation
    # 之间的稳定 Gap Snapshot，避免只依赖 Generator 实例临时属性。
    requirement_gaps: list[dict]

    # =====================================================
    # Generator Agent 首次生成的原始 Test Case 快照
    #
    # 用途：
    # - 导出 UAT_Initial.xlsx
    # - 与 Final 结果进行 Before / After 对比
    #
    # 重要：
    # Selective Repair 不得修改此字段。
    # =====================================================

    initial_test_cases: list[TestCase]

    # =====================================================
    # 当前生成并保留的全部 TestCase
    #
    # 这是工作测试集：
    # - 首次生成时与 initial_test_cases 内容相同
    # - rewrite 只修改这里
    # - delete 只从这里删除
    # - 最终用于导出 UAT_Final.xlsx
    # =====================================================

    test_cases: list[TestCase]

    # =====================================================
    # Python 确定性质量检查结果
    # =====================================================

    quality_reports: list[dict]

    # =====================================================
    # 当前最后一次 AI Semantic Review 结果
    #
    # Reviewer 将同时检查：
    # - Requirement Coverage
    # - Duplicate Scenario
    # - Unsupported Assumption
    # - Business Rule Hallucination
    # - Cross Requirement
    # - Test Type 合理性
    # - Requirement Gap / TBD
    #
    # 每个 issue 还会返回：
    # - recommended_action:
    #   rewrite / delete / manual_review
    # =====================================================

    review_result: dict

    # 按 Case 累积的 Reviewer 语义结果（含内容指纹与失效轨迹）。
    # 必须在这里声明：LangGraph 只传递 schema 中存在的 channel，
    # 否则 semantic_review_node 返回的 semantic_store 会被丢弃，
    # ai_main 只能看到 None（日志出现“semantic store 缺失”）。
    semantic_store: dict

    # =====================================================
    # 保存每一次 Review Attempt
    #
    # 例如：
    #
    # Attempt 0
    # Attempt 1
    #
    # 用于记录：
    # - 首次整体 Semantic Review
    # - Selective Repair 后再次 Review
    # =====================================================

    review_history: list[dict]

    # =====================================================
    # 整批自动重生成次数
    #
    # 当前设计中保持为 0，
    # 即不再对全部 Test Cases 做 Batch Retry。
    # =====================================================

    retry_count: int

    # =====================================================
    # 整批自动重生成最大次数
    #
    # 当前 ai_main.py 中应设置：
    # MAX_RETRY = 0
    # =====================================================

    max_retry: int

    # =====================================================
    # Selective Repair 当前次数
    #
    # 当前仍沿用 selective_retry_count 字段名，
    # 实际表示发生 rewrite / delete 自动修改的局部修正轮次。
    # manual_review / Requirement Gap 不会触发新的 Repair 轮次。
    # =====================================================

    selective_retry_count: int

    # =====================================================
    # Selective Repair 最大次数
    #
    # 当前设计：MAX_SELECTIVE_RETRY = 3（统一三轮 Governed Repair）
    # =====================================================

    max_selective_retry: int

    # =====================================================
    # 被自动删除的 Test Case ID
    #
    # 主要用于记录 Duplicate Scenario
    # 等 recommended_action = delete 的案例。
    # =====================================================

    deleted_test_case_ids: list[str]

    # =====================================================
    # 需要人工确认的 Test Case ID
    #
    # 主要用于记录：
    # - Requirement Gap / TBD
    # - 无法依据现有 Requirement 自动修复的问题
    #
    # recommended_action = manual_review
    # =====================================================

    manual_review_case_ids: list[str]


    # =====================================================
    # Selective Repair / Delta Review 增量状态
    # =====================================================

    # 最近一轮被 rewrite / delete 改动的 Test Case ID。
    # Repair 后的 Delta Reviewer 只对仍存在的 changed Case 做完整复审，
    # 其他 Case 仅提供精简索引用于 Duplicate / Traceability 对照。
    changed_test_case_ids: list[str]

    # 已执行的 Selective Repair Batch 总数。
    # 当前约定每个 Batch 最多 5 条 rewrite Case，
    # 每个 Batch 对应一次真实大模型调用（Timeout Retry 除外）。
    selective_repair_batch_count: int

    # 最后一次 Reviewer 模式：
    # - full：首次整批审查
    # - delta：Selective Repair 后增量审查
    last_review_mode: str

    # 上一轮 Review 结果。
    # Delta Review 用于保留未自动修改的 manual_review /
    # Requirement-level Gap，不要求模型重复审查这些不变问题。
    previous_review_result: dict

    # 当前 Reviewer 结果拆分后的动作目标。
    pending_rewrite_ids: list[str]
    pending_delete_ids: list[str]
    pending_manual_review_ids: list[str]
    pending_requirement_manual_review_ids: list[str]

    # Requirement-level manual review ID。
    manual_review_requirement_ids: list[str]

    # 面向页面 / 上层调用方的最终业务状态：
    # PASS / COMPLETED_WITH_GAPS / NEEDS_REPAIR / EXECUTION_FAILED
    final_status: str

    # =====================================================
    # 当前整批 UAT 是否通过质量门
    #
    # True：
    # Python Quality + AI Semantic Review 均通过。
    #
    # False：
    # 仍存在需要人工确认或进一步修正的问题。
    # =====================================================

    passed: bool

    # =====================================================
    # Governed Repair Agent 运行状态（真实三轮）
    #
    # 结构由 bank_uat.governed_repair 维护：
    # - attempts：每轮 Reviewer 完成后的真实逐 Case 审核结果与版本快照；
    # - rounds：每轮 Gate1 / ReAct / Gate2 / Batch Repair 的真实记录；
    # - cases：逐 Case 的合法版本、锁定 PASS 版本与轮次轨迹。
    #
    # 该字段是最终 PASS / FALSE / NEED HUMAN 分类的唯一事实来源，
    # 不能由日志、计数或模型文本反推。
    # =====================================================

    repair_agent: dict

    # =====================================================
    # 错误信息
    # =====================================================

    error: str
