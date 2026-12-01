# GitHub 人工参考 Test Cases｜10 条复杂需求对应的 19 条案例

> **资料性质**：本文件按 GitHub 作者提供的 QA 文档整理。案例内容为**忠实中文摘要**，保留原始 ID、关联需求、场景、测试条件、关键步骤及验收断言；**不是逐字复制的原文**。如需完整原始文本，以各模块 GitHub 原始文件为准。
> **重要区别**：这套案例为外部参考集，不是银行官方 Ground Truth，也不是经真实执行证明的测试结果。某些 Expected Result 带有未在 10 条输入需求中明确给出的额外实现细节，不应自动要求 AI 生成同样细节。

## 数据集信息

- 原仓库：https://github.com/Adeleke-dev/fintech-digital-banking-qa-lab
- 对比输入：`AI_UAT_10_Complex_Requirements.txt`（10 个原始 User Stories，共 58 条 Acceptance Criteria）
- 参考测试案例：19 个不同 Test Case ID，涉及 4 个模块；`TC-TXN-005` 同时关联两项 User Story。
- 关联方式：使用原文的 `Related User Story`，不是通过名称相似推测。

## 需求—人工案例映射

| User Story ID | 参考 Test Case ID | 参考案例数 |
|---|---|---:|
| US-FUND-002 | TC-FUND-003, TC-FUND-005, TC-FUND-006 | 3 |
| US-FUND-004 | TC-FUND-004 | 1 |
| US-TRANSFER-001 | TC-TRANSFER-001, TC-TRANSFER-002, TC-TRANSFER-003, TC-TRANSFER-008 | 4 |
| US-TRANSFER-002 | TC-TRANSFER-004 | 1 |
| US-TRANSFER-003 | TC-TRANSFER-007 | 1 |
| US-TRANSFER-004 | TC-TRANSFER-005, TC-TRANSFER-006 | 2 |
| US-TXN-001 | TC-TXN-001, TC-TXN-002, TC-TXN-006 | 3 |
| US-TXN-002 | TC-TXN-003, TC-TXN-005 | 2 |
| US-TXN-003 | TC-TXN-004, TC-TXN-005 | 2 |
| US-SEC-002 | TC-SEC-002 | 1 |

## 详细参考案例摘要

### 钱包充值 Wallet Funding（4 条）

**原始文件：** https://github.com/Adeleke-dev/fintech-digital-banking-qa-lab/blob/main/06-test-cases/wallet-funding-test-cases.md

#### TC-FUND-003 — Pending Funding Does Not Credit Wallet Until Confirmation

- **Related User Story**：US-FUND-002
- **Related Requirement（原文）**：BR-FUND-003
- **Related Scenario（原文）**：TS-FUND-003
- **Priority / Risk / Test Type**：P1 / Critical / API / Database
- **Preconditions（前置条件）**：已发起充值，尚未获得服务商最终确认。
- **Test Data（测试数据）**：初始余额 ₦20,000；充值 ₦7,500。
- **Test Steps（操作与验证）**：发起充值；保持外部确认处于 PENDING；查询钱包余额和交易状态。
- **Expected Result（预期结果）**：充值仍为 PENDING；余额不变；成功确认前不得记入充值。
- **Postconditions（后置条件）**：这笔交易继续等待服务商回调。

#### TC-FUND-004 — Duplicate Provider Callback Does Not Double Credit Wallet

- **Related User Story**：US-FUND-004
- **Related Requirement（原文）**：BR-FUND-004
- **Related Scenario（原文）**：TS-FUND-004
- **Priority / Risk / Test Type**：P1 / Critical / API / Database
- **Preconditions（前置条件）**：某笔充值已完成并成功入账。
- **Test Data（测试数据）**：使用同一服务商支付参考号再次发送回调。
- **Test Steps（操作与验证）**：重放相同回调；查看接口响应、余额和交易流水。
- **Expected Result（预期结果）**：识别重复回调；不再次入账；有重复事件记录；不产生第二条成功交易记录。
- **Postconditions（后置条件）**：钱包余额保持正确。

#### TC-FUND-005 — Successful Bank Transfer Funding

- **Related User Story**：US-FUND-002
- **Related Requirement（原文）**：BR-FUND-005
- **Related Scenario（原文）**：TS-FUND-005
- **Priority / Risk / Test Type**：P1 / Critical / Functional / API / Database
- **Preconditions（前置条件）**：客户拥有可用钱包。
- **Test Data（测试数据）**：初始余额 ₦50,000；银行转账充值 ₦20,000。
- **Test Steps（操作与验证）**：发起银行转账充值；模拟服务商确认成功；查看钱包余额及数据库交易记录。
- **Expected Result（预期结果）**：余额为 ₦70,000；交易标记 SUCCESSFUL；充值参考号唯一；历史记录出现该笔充值。
- **Postconditions（后置条件）**：余额体现本次入账。

#### TC-FUND-006 — Delayed Provider Confirmation Keeps Transaction Pending

- **Related User Story**：US-FUND-002
- **Related Requirement（原文）**：BR-FUND-006
- **Related Scenario（原文）**：TS-FUND-006
- **Priority / Risk / Test Type**：P1 / High / API / Database
- **Preconditions（前置条件）**：已发起充值申请。
- **Test Data（测试数据）**：未指定固定金额。
- **Test Steps（操作与验证）**：延迟服务商确认；查询交易状态及余额。
- **Expected Result（预期结果）**：保持 PENDING；余额不变；运营人员可识别该待确认交易。
- **Postconditions（后置条件）**：后续可以进行对账。

### 资金转账 Money Transfer（8 条）

**原始文件：** https://github.com/Adeleke-dev/fintech-digital-banking-qa-lab/blob/main/06-test-cases/money-transfer-test-cases.md

#### TC-TRANSFER-001 — Successful Internal Wallet Transfer

- **Related User Story**：US-TRANSFER-001
- **Related Requirement（原文）**：BR-TRANSFER-001
- **Related Scenario（原文）**：TS-TRANSFER-001
- **Priority / Risk / Test Type**：P1 / Critical / Functional / API / Database
- **Preconditions（前置条件）**：付款和收款钱包均有效；付款方余额充足。
- **Test Data（测试数据）**：付款方余额 ₦50,000；转账 ₦10,000。
- **Test Steps（操作与验证）**：进行内部转账并确认；从 UI、API 和数据库核实双方金额。
- **Expected Result（预期结果）**：付款方扣 ₦10,000，收款方入 ₦10,000；交易为 SUCCESSFUL；有唯一参考号；双方历史记录正确。
- **Postconditions（后置条件）**：账本收支匹配且钱包余额正确。

#### TC-TRANSFER-002 — Insufficient Balance Prevents Transfer

- **Related User Story**：US-TRANSFER-001
- **Related Requirement（原文）**：BR-TRANSFER-002
- **Related Scenario（原文）**：TS-TRANSFER-002
- **Priority / Risk / Test Type**：P1 / Critical / Negative / API / Database
- **Preconditions（前置条件）**：付款钱包可用余额低于拟转出金额。
- **Test Data（测试数据）**：余额 ₦2,000；转出 ₦5,000。
- **Test Steps（操作与验证）**：发起余额不足的转账；提交并检查余额和交易状态。
- **Expected Result（预期结果）**：请求被拒绝，不发生转账处理或余额变化，并提示相关错误。
- **Postconditions（后置条件）**：原有资金记录不被修改。

#### TC-TRANSFER-003 — Duplicate Transfer Request Does Not Double Debit

- **Related User Story**：US-TRANSFER-001
- **Related Requirement（原文）**：BR-TRANSFER-003
- **Related Scenario（原文）**：TS-TRANSFER-003
- **Priority / Risk / Test Type**：P1 / Critical / API / Database / Security
- **Preconditions（前置条件）**：付款方余额充足；有可验证的重复请求保护机制。
- **Test Data（测试数据）**：转账 ₦15,000；两次提交使用相同请求标识。
- **Test Steps（操作与验证）**：提交转账；立即重放相同请求；核对钱包和交易记录。
- **Expected Result（预期结果）**：只处理一次；付款方只扣一次、收款方只收一次；重复请求被拒绝或忽略且有记录。
- **Postconditions（后置条件）**：不产生重复资金影响。

#### TC-TRANSFER-004 — Failed External Transfer After Debit Is Reversed

- **Related User Story**：US-TRANSFER-002
- **Related Requirement（原文）**：BR-TRANSFER-004
- **Related Scenario（原文）**：TS-TRANSFER-008
- **Priority / Risk / Test Type**：P1 / Critical / Functional / API / Database
- **Preconditions（前置条件）**：付款方余额充足，外部转账服务商可进行失败模拟。
- **Test Data（测试数据）**：原余额 ₦100,000；转账 ₦20,000。
- **Test Steps（操作与验证）**：发起外部转账；发生扣款后模拟服务商失败；检查冲正。
- **Expected Result（预期结果）**：原扣款 ₦20,000 被返还；最终状态 REVERSED；冲正记录关联原交易。
- **Postconditions（后置条件）**：客户余额恢复；审计轨迹可追溯。

#### TC-TRANSFER-005 — Per-Transaction Transfer Limit Is Enforced

- **Related User Story**：US-TRANSFER-004
- **Related Requirement（原文）**：BR-TRANSFER-005
- **Related Scenario（原文）**：TS-TRANSFER-009
- **Priority / Risk / Test Type**：P1 / High / Functional / API
- **Preconditions（前置条件）**：客户余额足够，避免余额不足干扰限额判断。
- **Test Data（测试数据）**：单笔限额 ₦50,000；尝试转 ₦60,000。
- **Test Steps（操作与验证）**：提交超单笔限额的转账。
- **Expected Result（预期结果）**：系统拒绝交易；余额不变；给出相关校验信息。
- **Postconditions（后置条件）**：不扣款。

#### TC-TRANSFER-006 — Daily Transfer Limit Is Enforced

- **Related User Story**：US-TRANSFER-004
- **Related Requirement（原文）**：BR-TRANSFER-006
- **Related Scenario（原文）**：TS-TRANSFER-010
- **Priority / Risk / Test Type**：P1 / High / Functional / API / Database
- **Preconditions（前置条件）**：客户当日已累计转账 ₦195,000。
- **Test Data（测试数据）**：日限额 ₦200,000；新增拟转账 ₦10,000。
- **Test Steps（操作与验证）**：再次提交转账并检查日累计额度。
- **Expected Result（预期结果）**：拒绝会导致超额的交易；钱包余额不变；日限额得到执行。
- **Postconditions（后置条件）**：日限额约束仍成立。

#### TC-TRANSFER-007 — Beneficiary Ownership Is Enforced

- **Related User Story**：US-TRANSFER-003
- **Related Requirement（原文）**：BR-TRANSFER-007
- **Related Scenario（原文）**：TS-TRANSFER-013
- **Priority / Risk / Test Type**：P1 / High / Security / API
- **Preconditions（前置条件）**：客户 A 和 B 都保存了各自的收款人。
- **Test Data（测试数据）**：以 A 身份访问 B 的收款人资源。
- **Test Steps（操作与验证）**：登录 A；尝试查看 B 的收款人；尝试更改 B 的收款人。
- **Expected Result（预期结果）**：拒绝跨客户查询及修改；未授权尝试被记录。
- **Postconditions（后置条件）**：收款人归属隔离保持有效。

#### TC-TRANSFER-008 — Debit and Credit Records Remain Balanced

- **Related User Story**：US-TRANSFER-001
- **Related Requirement（原文）**：BR-TRANSFER-001
- **Related Scenario（原文）**：TS-TRANSFER-004
- **Priority / Risk / Test Type**：P1 / Critical / Database / Reconciliation
- **Preconditions（前置条件）**：某笔内部转账已成功完成。
- **Test Data（测试数据）**：使用对应的真实可核对交易记录。
- **Test Steps（操作与验证）**：查询付款钱包、收款钱包及账本；比较借贷金额。
- **Expected Result（预期结果）**：付款方扣减与收款方增加相等；账本平衡，交易参考号对应，无孤立借贷记录。
- **Postconditions（后置条件）**：账务记录可对账。

### 交易处理 Transaction Processing（6 条）

**原始文件：** https://github.com/Adeleke-dev/fintech-digital-banking-qa-lab/blob/main/06-test-cases/transaction-processing-test-cases.md

#### TC-TXN-001 — Unique Transaction Reference Generation

- **Related User Story**：US-TXN-001
- **Related Requirement（原文）**：BR-TXN-001
- **Related Scenario（原文）**：TS-TXN-001
- **Priority / Risk / Test Type**：P1 / Critical / API / Database
- **Preconditions（前置条件）**：客户已登录，交易服务可用。
- **Test Data（测试数据）**：示例：钱包充值 ₦10,000。
- **Test Steps（操作与验证）**：发起一笔金融交易并读取参考号；查询数据库；重复执行多笔交易。
- **Expected Result（预期结果）**：每笔交易参考号唯一，接口与数据库一致；格式遵循系统标准。
- **Postconditions（后置条件）**：生命周期可依据参考号追溯。

#### TC-TXN-002 — Transaction Status Lifecycle

- **Related User Story**：US-TXN-001
- **Related Requirement（原文）**：BR-TXN-002
- **Related Scenario（原文）**：TS-TXN-002
- **Priority / Risk / Test Type**：P1 / Critical / Functional / API / Database
- **Preconditions（前置条件）**：客户发起金融交易。
- **Test Data（测试数据）**：交易额 ₦5,000。
- **Test Steps（操作与验证）**：查看初始状态；模拟服务商确认；读取更新后的交易详情。
- **Expected Result（预期结果）**：状态遵守业务规定的生命周期，例如 PENDING 到 SUCCESSFUL 或 FAILED；UI/API/数据库一致。
- **Postconditions（后置条件）**：最终交易状态正确保存。

#### TC-TXN-003 — Reversed Transaction Restores Wallet Balance

- **Related User Story**：US-TXN-002
- **Related Requirement（原文）**：BR-TXN-003
- **Related Scenario（原文）**：TS-TXN-004
- **Priority / Risk / Test Type**：P1 / Critical / Functional / API / Database
- **Preconditions（前置条件）**：钱包曾被扣款，原交易随后失败。
- **Test Data（测试数据）**：原余额 ₦30,000；被扣 ₦8,000。
- **Test Steps（操作与验证）**：模拟扣款后失败；触发冲正；核查钱包余额和冲正记录。
- **Expected Result（预期结果）**：余额恢复至 ₦30,000；状态 REVERSED；冲正关联原交易，审计记录齐全。
- **Postconditions（后置条件）**：客户资金恢复。

#### TC-TXN-004 — Refund Credits Correct Amount

- **Related User Story**：US-TXN-003
- **Related Requirement（原文）**：BR-TXN-004
- **Related Scenario（原文）**：TS-TXN-005
- **Priority / Risk / Test Type**：P1 / Critical / Functional / API / Database
- **Preconditions（前置条件）**：存在符合退款条件的原交易。
- **Test Data（测试数据）**：原交易金额 ₦12,500。
- **Test Steps（操作与验证）**：发起并成功处理退款；核查钱包余额与退款交易。
- **Expected Result（预期结果）**：退款金额与原交易一致，余额正确增加；退款有记录、状态为 SUCCESSFUL（按人工案例原述）。
- **Postconditions（后置条件）**：退款可用于对账。

#### TC-TXN-005 — Reversal and Refund Are Linked to Original Transaction

- **Related User Story**：US-TXN-002, US-TXN-003
- **Related Requirement（原文）**：BR-TXN-005
- **Related Scenario（原文）**：TS-TXN-006 / TS-TXN-007
- **Priority / Risk / Test Type**：P1 / High / Database / Audit
- **Preconditions（前置条件）**：已经处理过冲正或退款。
- **Test Data（测试数据）**：使用可查证的原交易、冲正或退款记录。
- **Test Steps（操作与验证）**：查询原交易和相应的退款／冲正；校验关联关系。
- **Expected Result（预期结果）**：退款与冲正可追溯到原交易；无无法关联的孤立记录，审计链条完整。
- **Postconditions（后置条件）**：支持完整的财务调查追溯。

#### TC-TXN-006 — Transaction History Displays Accurate Statuses

- **Related User Story**：US-TXN-001
- **Related Requirement（原文）**：BR-TXN-006
- **Related Scenario（原文）**：TS-TXN-009
- **Priority / Risk / Test Type**：P2 / Medium / Functional / Database
- **Preconditions（前置条件）**：客户拥有不同状态的历史交易。
- **Test Data（测试数据）**：状态样本：Pending、Successful、Failed、Reversed、Refunded。
- **Test Steps（操作与验证）**：打开交易历史；对照数据库检查记录。
- **Expected Result（预期结果）**：状态、金额及时间一致；没有漏项或重复交易记录。
- **Postconditions（后置条件）**：历史记录可用于客户支持及对账。

### 安全与反欺诈 Security and Fraud（1 条）

**原始文件：** https://github.com/Adeleke-dev/fintech-digital-banking-qa-lab/blob/main/06-test-cases/security-fraud-test-cases.md

#### TC-SEC-002 — Customer Cannot Access Another Customer's Wallet

- **Related User Story**：US-SEC-002
- **Related Requirement（原文）**：BR-SEC-002
- **Related Scenario（原文）**：TS-SEC-004
- **Priority / Risk / Test Type**：P1 / Critical / Security / API
- **Preconditions（前置条件）**：客户 A、B 都拥有有效钱包。
- **Test Data（测试数据）**：当前认证用户 A；目标资源为客户 B 的钱包。
- **Test Steps（操作与验证）**：以 A 身份登录；尝试读取 B 的钱包信息与历史。
- **Expected Result（预期结果）**：访问被拒绝，不能暴露 B 的资料；原案例建议返回 403 或应用定义的授权失败响应；失败事件被记录。
- **Postconditions（后置条件）**：不同客户金融信息保持隔离。

## 与 AI-UAT 输出的对比建议

1. **Reference Case Recall**：AI 的 Initial / Final 案例分别能覆盖上述 19 个参考测试目标中的多少个（语义匹配，不要求文字一致）。
2. **Acceptance Criteria Coverage**：另行统计输入文件 58 条验收条件的可判定覆盖情况；不要用 19 个详细案例冒充全部验收标准。
3. **Grounding**：从 SRS 无法推出的返回码、UI 路径、数据库表或实现细节，不要求 AI 虚构；原始参考案例的额外具体性不一定意味着正确。
4. **Traceability**：保持一对多、多对一映射；TC-TXN-005 在参考案例总数中只算一次，但可覆盖两个 User Story 的相关目标。
5. **未覆盖与 Gap**：区分 AI 漏测、原需求关键事实缺失（Full/Partial Gap），以及参考集本身未包含的有效新增案例。

## 版权与复核说明

本文件为对公开 GitHub QA 作品集的独立整理与摘要，完整测试案例应通过上方 GitHub 源文件查看。案例 ID 与元数据用于追溯；如与原文存在差异，以原文为准。
