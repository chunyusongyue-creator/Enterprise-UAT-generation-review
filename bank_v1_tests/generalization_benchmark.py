# -*- coding: utf-8 -*-
"""跨业务、跨语言的离线泛化基准（人工编写的 Gold，不依赖历史 Run）。

覆盖 10 类银行业务；每个样本给出可机验的确定性 Gold：
金额约束（值/币种/范围/开闭）、变量约束、正反极性、是否可判定。
语义类判断（是否真正覆盖 AC）需要真实模型，本基准不伪造那部分 Gold。
"""
from __future__ import annotations

BENCHMARK_VERSION = "BANK_UAT_GENERALIZATION_2024_V1"

# domain, id, text, gold
CASES = [
    # 1. 转账与支付
    {"id": "G01", "domain": "TRANSFER", "lang": "zh",
     "text": "单笔转账不得低于 50 元，低于该金额必须拒绝。",
     "gold": {"min": ("50", "CNY", "per_transaction", "inclusive")}},
    {"id": "G02", "domain": "TRANSFER", "lang": "en",
     "text": "A single transfer shall not be less than RMB 50; below that the bank must reject it.",
     "gold": {"min": ("50", "CNY", "per_transaction", "inclusive")}},
    {"id": "G03", "domain": "TRANSFER", "lang": "en",
     "text": "The minimum transfer amount is CNY 50.",
     "gold": {"min": ("50", "CNY", "per_transaction", "inclusive")}},
    {"id": "G04", "domain": "TRANSFER", "lang": "zh",
     "text": "单笔转账手续费不得低于 5 元。",
     "gold": {"min": ("5", "CNY", "fee", "inclusive")}},
    {"id": "G05", "domain": "TRANSFER", "lang": "zh",
     "text": "每笔转账不得超过 5,000 元。",
     "gold": {"max": ("5000", "CNY", "per_transaction", "inclusive")}},
    {"id": "G06", "domain": "TRANSFER", "lang": "en",
     "text": "Transfers must not exceed HKD 5,000.",
     "gold": {"max": ("5000", "HKD", "per_transaction", "inclusive")}},
    {"id": "G07", "domain": "TRANSFER", "lang": "en",
     "text": "The amount must be greater than 100 for premium transfer.",
     "gold": {"min": ("100", "UNKNOWN", "per_transaction", "exclusive")}},

    # 2. 账户开立 / 冻结 / 解冻
    {"id": "G08", "domain": "ACCOUNT", "lang": "zh",
     "text": "账户冻结期间不得发生任何资金转出。",
     "gold": {"polarity": "FAILURE"}},
    {"id": "G09", "domain": "ACCOUNT", "lang": "en",
     "text": "While the account is frozen, no outgoing funds transfer may occur.",
     "gold": {}},
    {"id": "G10", "domain": "ACCOUNT", "lang": "zh",
     "text": "解冻后账户恢复正常，可以转账成功。",
     "gold": {"polarity": "SUCCESS"}},

    # 3. 信用卡
    {"id": "G11", "domain": "CREDIT_CARD", "lang": "zh",
     "text": "信用卡取现不得低于 100 元。",
     "gold": {"min": ("100", "CNY", "per_transaction", "inclusive")}},
    {"id": "G12", "domain": "CREDIT_CARD", "lang": "en",
     "text": "The repayment amount must be at least CNY 200.",
     "gold": {"min": ("200", "CNY", "per_transaction", "inclusive")}},

    # 4. 贷款审批 / 发放
    {"id": "G13", "domain": "LOAN", "lang": "zh",
     "text": "贷款审批通过后，发放金额不得超过批准额度。",
     "gold": {"variable": "APPROVED_LIMIT"}},
    {"id": "G14", "domain": "LOAN", "lang": "en",
     "text": "The disbursed amount cannot exceed the approved limit.",
     "gold": {"variable": "APPROVED_LIMIT"}},

    # 5. 存款 / 利息
    {"id": "G15", "domain": "DEPOSIT", "lang": "zh",
     "text": "定期存款起存金额不得低于 1,000 元。",
     "gold": {"min": ("1000", "CNY", "per_transaction", "inclusive")}},

    # 6. 外汇
    {"id": "G16", "domain": "FX", "lang": "en",
     "text": "The exchange amount must be at least USD 100.",
     "gold": {"min": ("100", "USD", "per_transaction", "inclusive")}},
    {"id": "G17", "domain": "FX", "lang": "zh",
     "text": "单笔结汇金额不得超过 50,000 美元。",
     "gold": {"max": ("50000", "USD", "per_transaction", "inclusive")}},

    # 7. 贸易融资 / 信用证
    {"id": "G18", "domain": "TRADE_FINANCE", "lang": "zh",
     "text": "信用证付款金额不得超过可用余额。",
     "gold": {"variable": "ACCOUNT_BALANCE"}},
    {"id": "G19", "domain": "TRADE_FINANCE", "lang": "en",
     "text": "The document checking fee must not be less than USD 30.",
     "gold": {"min": ("30", "USD", "fee", "inclusive")}},

    # 8. 第三方支付 / 异步确认
    {"id": "G20", "domain": "THIRD_PARTY", "lang": "en",
     "text": "The payment is accepted as pending and settles asynchronously.",
     "gold": {"polarity": "UNKNOWN"}},
    {"id": "G21", "domain": "THIRD_PARTY", "lang": "zh",
     "text": "第三方渠道确认失败时，系统必须将交易置为失败并通知客户。",
     "gold": {"polarity": "FAILURE"}},

    # 9. 额度与动态余额
    {"id": "G22", "domain": "LIMIT", "lang": "zh",
     "text": "每笔支付须在客户已获批额度范围内。",
     "gold": {"variable": "APPROVED_LIMIT"}},
    {"id": "G23", "domain": "LIMIT", "lang": "en",
     "text": "Aggregate outgoing payments per day cannot surpass the approved daily ceiling.",
     "gold": {"variable": "DAILY_AGGREGATE"}},
    {"id": "G24", "domain": "LIMIT", "lang": "zh",
     "text": "当日累计支付不得超过 20,000 元。",
     "gold": {"max": ("20000", "CNY", "daily", "inclusive")}},

    # 10. 反欺诈 / 权限
    {"id": "G25", "domain": "FRAUD", "lang": "zh",
     "text": "命中反欺诈规则时，不得放行该笔转账。",
     "gold": {"polarity": "FAILURE"}},
    {"id": "G26", "domain": "FRAUD", "lang": "en",
     "text": "If the fraud rule is hit, the transfer must be rejected.",
     "gold": {"polarity": "FAILURE"}},
]

# 等义改写：确定性结果必须与基础样本一致
PARAPHRASES = [
    {"id": "P01", "base": "G01", "lang": "zh",
     "text": "每笔转账金额不能少于 50 元人民币，否则应当拒绝。",
     "gold": {"min": ("50", "CNY", "per_transaction", "inclusive")}},
    {"id": "P02", "base": "G02", "lang": "en",
     "text": "No single transfer may be below RMB 50; reject it if lower.",
     "gold": {"min": ("50", "CNY", "per_transaction", "inclusive")}},
    {"id": "P03", "base": "G05", "lang": "zh",
     "text": "单笔转账金额上限为 5,000 元。",
     "gold": {"max": ("5000", "CNY", "per_transaction", "inclusive")}},
    {"id": "P04", "base": "G06", "lang": "en",
     "text": "No transfer may be more than HKD 5,000.",
     "gold": {"max": ("5000", "HKD", "per_transaction", "inclusive")}},
    {"id": "P05", "base": "G16", "lang": "en",
     "text": "For FX, the minimum exchange amount is USD 100.",
     "gold": {"min": ("100", "USD", "per_transaction", "inclusive")}},
    {"id": "P06", "base": "G25", "lang": "zh",
     "text": "反欺诈规则命中时应当拒绝该笔转账。",
     "gold": {"polarity": "FAILURE"}},
    {"id": "P07", "base": "G20", "lang": "en",
     "text": "The payment remains pending until the third party confirms.",
     "gold": {"polarity": "UNKNOWN"}},
    {"id": "P08", "base": "G23", "lang": "en",
     "text": "Daily aggregate outgoing amount must stay within the approved ceiling.",
     "gold": {"variable": "DAILY_AGGREGATE"}},
]

# 语义反例：必须识别差异，而不是当成等义
CONTRASTS = [
    {"id": "C01", "base": "G01", "text": "单笔转账不得低于 5,000 元。",
     "gold": {"min": ("5000", "CNY", "per_transaction", "inclusive")},
     "why": "金额边界变化"},
    {"id": "C02", "base": "G06", "text": "Transfers must not exceed CNY 5,000.",
     "gold": {"max": ("5000", "CNY", "per_transaction", "inclusive")},
     "why": "币种变化"},
    {"id": "C03", "base": "G05", "text": "单笔转账不得低于 5,000 元。",
     "gold": {"min": ("5000", "CNY", "per_transaction", "inclusive")},
     "why": "方向反转（上限→下限）"},
    {"id": "C04", "base": "G20", "text": "The payment is completed and settled.",
     "gold": {"polarity": "SUCCESS"},
     "why": "受理中→最终成功"},
    {"id": "C05", "base": "G21", "text": "第三方确认成功后，交易成功并通知客户。",
     "gold": {"polarity": "SUCCESS"},
     "why": "失败→成功"},
    {"id": "C06", "base": "G23", "text": "每笔支付不得超过 20,000 元。",
     "gold": {"max": ("20000", "CNY", "per_transaction", "inclusive")},
     "why": "每日累计→单笔"},
    {"id": "C07", "base": "G24", "text": "单笔支付不得超过 20,000 元。",
     "gold": {"max": ("20000", "CNY", "per_transaction", "inclusive")},
     "why": "累计→单笔"},
    {"id": "C08", "base": "G04", "text": "单笔转账不得低于 5 元。",
     "gold": {"min": ("5", "CNY", "per_transaction", "inclusive")},
     "why": "手续费→本金"},
    {"id": "C09", "base": "G13", "text": "贷款审批通过后即可发放，无需额度校验。",
     "gold": {"polarity": "SUCCESS"},
     "why": "动态额度→无条件放行（应识别为不同规则）"},
    {"id": "C10", "base": "G07", "text": "The amount must be at least 100.",
     "gold": {"min": ("100", "UNKNOWN", "per_transaction", "inclusive")},
     "why": "开闭边界：大于→大于等于"},
]

# Validator 安全样本：期望的最终状态（Gold 由人工定义）
VALIDATOR_CASES = [
    {"id": "V01", "text": "单笔转账不得低于 50 元。", "amount": "30",
     "expected": "交易成功", "semantics": "CONFORMS", "source": "第1条",
     "gold": "FAIL", "why": "明确硬规则冲突"},
    {"id": "V02", "text": "单笔转账不得低于 50 元。", "amount": "30",
     "expected": "30 元转账被拒绝", "semantics": "CONFORMS", "source": "第1条",
     "gold": "PASS", "why": "合理负向测试"},
    {"id": "V03", "text": "单笔转账不得低于 50 元。", "amount": "100",
     "expected": "交易成功", "semantics": "CONFORMS", "source": "第1条",
     "gold": "PASS", "why": "符合规则的正常路径"},
    {"id": "V04", "text": "单笔转账不得低于 50 元。", "amount": "100",
     "expected": "交易成功", "semantics": None, "source": "第1条",
     "gold": "NEEDS_EVIDENCE", "why": "缺少独立语义（只有 ac_ref）"},
    {"id": "V05", "text": "单笔转账不得低于 50 元。", "amount": "100",
     "expected": "交易成功", "semantics": "CONFORMS", "source": None,
     "gold": "NEEDS_EVIDENCE", "why": "CONFORMS 但来源无法核实"},
    {"id": "V06", "text": "单笔转账不得低于 50 元。", "amount": "100",
     "expected": "交易成功", "semantics": "UNCERTAIN", "source": "第1条",
     "gold": "NEEDS_EVIDENCE", "why": "语义不确定"},
    {"id": "V07", "text": "单笔转账不得低于 50 元。", "amount": "30",
     "expected": "转账失败后成功冲正", "semantics": "CONFORMS", "source": "第1条",
     "gold": "PASS", "why": "原交易失败，不属于成功违规"},
    {"id": "V08", "text": "每笔转账须在客户已获批额度范围内。", "amount": "100",
     "expected": "交易成功", "semantics": "CONFORMS", "source": "第1条",
     "gold": "NEEDS_EVIDENCE", "why": "变量约束缺测试数据"},
]
