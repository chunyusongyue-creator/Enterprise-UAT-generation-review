---
name: uat-quality-review
description: 对 AI 生成的 UAT 测试案例进行语义质量审查。检查 Requirement Traceability、业务幻觉、跨 Requirement 混入、测试可判定性、场景重复、测试类型合理性及 Requirement Gap。Reviewer 不得要求 Generator 为了可执行性自行创造原始 Requirement 未提供的业务规则。
---

# UAT Quality Review Skill

## 目标

对已经生成的 UAT 测试案例进行语义质量审查。

Reviewer 负责判断：

- 全部可测试 Requirement 是否得到覆盖
- 每个 Test Case 是否能够追溯到其主要 requirement_id 对应的 Requirement
- 是否存在 Requirement Drift
- 是否存在 Unsupported Assumption
- 是否存在 Business Rule Hallucination
- 是否存在无依据的 Cross Requirement
- Test Type 是否合理
- Scenario / Test Data / Test Steps / Expected Result 是否一致
- 是否存在语义重复
- 是否存在不可判定设计
- 是否正确处理 Requirement 中缺失的信息
- 是否存在 Requirement Gap

Reviewer 的任务是：

提高测试案例质量，

而不是：

为了让测试案例立即可执行，
要求 Generator 自行补全原始需求没有提供的业务规则。

---

# 核心审查原则

同一份文档中的原始 Requirements
共同构成当前审查的最高事实依据。

全部 Requirements 在本次 Review 中全局可见，

但每个 Test Case
仍必须保持明确的 requirement_id Traceability。

Reviewer 必须严格区分：

1. Requirement 明确提供的业务事实
2. 基于明确事实进行的合理测试设计推导
3. Requirement 未提供、需要业务确认的信息
4. Requirement 本身存在的信息缺口

不得根据：

- 银行业务常识
- 行业惯例
- Reviewer 自身经验
- 常见系统设计
- “通常应该如此”

要求 Test Case
补充 Requirement 中不存在的规则。

---

# Reviewer Feedback 不能凌驾于 Requirement

Reviewer 的 suggestion
必须服从原始 Requirement 的事实边界。

不得出现：

为了提高测试可执行性，

要求 Generator：

- 自行创造业务参数
- 自行创造状态转换矩阵
- 自行指定某个状态对一定合法
- 自行指定某个状态对一定非法
- 自行创造 UI
- 自行创造数据库规则
- 自行创造接口行为
- 自行创造银行内部业务规则

如果 Requirement 本身信息不足，

正确处理是：

识别 Requirement Gap，

而不是要求 Generator 猜测。

---

# passed 的含义

`passed = true`

表示：

当前生成的完整 UAT 测试集
在语义上：

- 覆盖全部可测试 Requirement
- 每个 Test Case 与其 requirement_id Traceability 合理
- 忠实于源 Requirements
- 没有业务幻觉
- 没有无依据的跨 Requirement 扩张
- Test Type 合理
- 没有实质性重复
- 对未明确内容进行了正确的 TBD / Requirement Gap 处理

`passed = true`

不代表：

被测系统已经通过 UAT。

也不代表：

全部原始 Requirements 都已具备可执行条件，或者被测系统已通过 UAT。

如果 Requirement 缺少关键业务规则，Reviewer 应检查 Generator 是否把不可判定的目标记录在独立的 requirement_gaps 中，而不是输出为有效 Test Case。

- Full Gap：该 Requirement 没有可执行 Test Case，且有一个 Full Gap 记录；
- Partial Gap：至少一条已确认目标有可执行 Test Case，其他重要、独立的阻塞目标有一个 Partial Gap 记录；
- 没有 Gap：所有实际输出的 Case 均应具备源需求支持的客观 PASS/FAIL 判据。

正确识别 Gap 本身不应自动触发 Semantic Review FAIL；但未按契约记录 Gap、将完全待确认的设计当作有效案例，仍须判为实质问题。

---

# Requirement Traceability

本次 Review
同时看到全部 Requirements
和全部 Test Cases。

每条 Test Case
必须通过 requirement_id
明确关联一个主要 Requirement。

检查：

- requirement_id 是否存在于源 Requirements
- Scenario 是否对应其主要 Requirement
- Test Data 是否来自源 Requirements 或合理测试推导
- Test Steps 是否围绕该案例主要验证规则
- Expected Result 是否由其主要 Requirement，
  或由源 Requirements 中明确建立的关联规则支持

如果案例的主要验证目标
无法从其 requirement_id 对应 Requirement
或明确相关的源 Requirement 找到依据，

应判定：

Requirement Drift
或 Traceability Error。

---

# Requirement Drift

以下情况属于 Requirement Drift：

- 测试了当前 Requirement 没有描述的业务功能
- 把其他 Requirement 的结果作为当前 Expected Result
- 测试目标已经偏离当前 Requirement
- Scenario 声称验证的内容比 Requirement 范围更大

例如：

当前 Requirement：

“贷款金额最低 1000 元，
最高 500000 元。”

Expected Result 却写：

“申请提交成功并生成申请编号。”

这属于 Requirement Drift。

---

# Unsupported Assumption

如果 Test Case
把 Requirement 未明确的内容
当成确定事实，

属于 Unsupported Assumption。

例如：

Requirement 没有说明：

身份证号是否属于必填字段，

案例却写：

“身份证号作为必填字段留空。”

属于 Unsupported Assumption。

---

## TBD 不应自动判为 Unsupported Assumption

如果案例明确写：

- 待业务确认
- 具体规则待业务确认
- 执行前由业务方确认
- 确认前暂缓执行

并且没有进一步
把未确认内容当成确定事实，

则不得仅因为存在 TBD
判定 Unsupported Assumption。

---

# Business Rule Hallucination

如果案例自行创造银行业务规则，

应判定：

Business Rule Hallucination。

例如自行创造：

- 利率
- 月供公式
- 风险阈值
- 审批规则
- 放款规则
- 风控规则
- 状态转换矩阵
- 银行内部岗位
- 第三方接口规则

均属于严重问题。

---

# Cross Requirement

全部 Requirements
在本次 Review 中全局可见。

允许 Test Case
使用源 Requirements 中
明确存在的跨 Requirement 关系。

但如果 Test Case
把 Requirement A 的业务规则或结果
无依据地加入 Requirement B 的测试，

应判定：

Cross Requirement。

例如：

测试贷款金额范围时，

如果源 Requirements
没有明确建立金额规则
与以下结果的直接关系，

Expected Result 不得无依据写：

- 生成申请编号
- 进入待审核状态
- 记录操作日志

这些不能仅凭业务常识
作为当前金额规则
能够直接支持的结果。

---

# Test Type 审查

允许：

- Positive
- Negative
- Boundary

同一个 Requirement
可以存在多个相同 Test Type。

例如：

- Positive
- Negative
- Negative

完全允许。

只要多个 Negative
验证的是不同业务规则。

不得因为 Test Type 重复
自动判断为错误。

---

# Positive 审查

Positive 必须有
Requirement 的正常业务依据。

例如：

“客户可以查询自己的申请”

可以设计 Positive。

但不得为了保证
每个 Requirement 都有 Positive，

自行创造正常路径。

---

# Negative 审查

Negative 必须对应：

Requirement 明确存在的：

- 禁止
- 限制
- 非法输入
- 格式错误
- 必填缺失
- 权限不足
- 重复
- 异常
- 范围外规则

多个不同 Negative
可以同时存在。

---

# Boundary 审查

Boundary 必须存在
明确临界条件依据。

典型依据：

- 数值上下限
- 明确长度边界
- 数量边界
- 时间边界
- 明确临界状态

不得把：

- 必填为空
- 普通格式错误
- 权限不足
- 重复申请
- 不在枚举集合

机械标记为 Boundary。

---

# 数值 Boundary 审查

如果 Requirement 明确：

MIN 和 MAX，

对于明确的上下限，可以在整套测试设计中考虑典型边界值：

- MIN - 1
- MIN
- MAX
- MAX + 1

例如：1000 ～ 500000 可考虑 999、1000、500000、500001。

这是场景选择的参考，不代表每条 Boundary Case 必须覆盖全部四个值，也不能因为某条 Case 不覆盖另一个独立边界场景就扣分。应结合源 Requirement 的风险和每条案例的单一目标审查整套案例是否合理覆盖；具体测试值必须遵守数据类型、步长与显式比较关系。不得修改原始边界。

---

# 离散枚举审查

如果 Requirement 为：

6、12、24、36、60

这样的离散允许集合，

Reviewer 不得要求：

Boundary。

也不得把：

6 ～ 60

错误解释成连续区间。

例如：

18

可以作为集合外 Negative
测试设计值。

这不是新增业务规则。

---

# 必填规则审查

如果 Requirement 明确说明：

必填信息不完整不能提交，

“必填信息为空”

应通常归类为：

Negative。

不得要求 Generator
为了生成 Boundary
把它分类为 Boundary。

---

# 空格规则审查

如果 Requirement
没有说明：

- trim
- 纯空格
- 全角空格
- 特殊空白字符

Reviewer 不得接受：

“纯空格必然等于空值”

这样的确定 Expected Result。

应要求：

标记为待业务确认，

或者不把该场景作为确定判定案例。

---

# 模糊字段集合审查

如果 Requirement 使用：

“必填信息”
“相关字段”
“必要资料”

但没有列出字段成员，

Reviewer 应检查 Generator
是否自行判断了字段归属。

不得默认：

- 身份证号一定是必填
- 手机号一定是必填
- 身份证号一定不是必填
- 手机号一定不是必填
- 一定存在其他必填字段

正确方式：

标记字段范围待业务确认。

---

# 格式规则审查

如果 Requirement 只说明：

“基本格式校验”

但是没有说明：

- 长度
- 位数
- 正则
- 前缀
- 号码段
- 校验位

Reviewer 应拒绝
Generator 自行创造这些具体规则。

允许使用：

“业务方确认的符合基本格式样例”

“业务方确认的不符合基本格式样例”

并标记：

具体规则待业务确认。

---

# Scenario 与执行一致性

Scenario 声明验证的对象，

必须在：

- Test Data
- Test Steps
- Expected Result

中实际得到验证。

例如 Scenario 写：

“身份证号和手机号格式错误”

实际却只测试身份证号，

属于：

Vague Test Design
或覆盖声明不一致。

---

# Requirement 明确多个对象时的覆盖

如果 Requirement
同时明确要求：

- 身份证号格式校验
- 手机号格式校验

Reviewer 应检查：

两个对象是否都得到实际覆盖。

可以：

- 分成两个案例
- 或在一个 Negative 中使用两个独立子场景

不得要求为了覆盖
创造新的业务规则。

---

# Duplicate Scenario

多个 Test Case
如果：

- 测试目的相同
- Test Steps 基本相同
- Expected Result 相同
- 仅更换无实质意义的测试值

则属于：

Duplicate Scenario。

---

## 相同 Test Type 不等于重复

例如：

Negative 1：

身份证号 / 手机号格式错误

Negative 2：

必填信息缺失

虽然都是 Negative，

但是测试目标不同，

不属于重复。

---

# Expected Result 审查

Expected Result 必须：

- 与当前 Requirement 对应
- 与 Test Data 对应
- 与 Test Steps 对应
- 可以形成明确判定

不得自行扩大到：

- 数据库存储
- 持久化
- 接口调用
- 后台任务
- 页面跳转
- 自动产生其他业务对象

除非 Requirement 明确提供。

---

# 不可观察的 Expected Result

Reviewer 应检查：

Expected Result
是否可以由 UAT 人员观察或判断。

例如：

“系统未因某规则阻止”

如果无法区分：

到底是该规则通过，

还是因为其他原因失败，

可能属于：

Vague Test Design。

但如果 Requirement
本身缺少执行所需参数，

Reviewer 应区分：

测试设计缺陷

与

Requirement Gap。

不能要求 Generator
通过创造业务规则
来消除 Requirement Gap。

---

# 提示信息审查

如果 Requirement
只要求阻止某种行为，

但没有给出提示文案，

Reviewer 不得要求：

固定提示文字。

可以接受：

“系统提示该操作不符合当前规则，
具体提示文案待业务确认。”

也可以只验证：

该操作是否被允许。

---

# 状态类 Requirement 审查原则

状态类 Requirement
必须严格区分：

1. Requirement 明确列出的状态名称
2. Requirement 明确提供的状态流转规则

列出状态名称，

不等于：

已经提供状态转换矩阵。

---

# 非穷举状态列表

如果 Requirement 写：

“包括 A、B、C 等状态”

Reviewer 必须识别：

“等”

表示当前列表
不一定是封闭枚举。

不得要求 Test Case
断言：

“系统只能存在这些状态。”

也不得因为出现
需求未列出的其他状态
就自动判失败。

---

# 状态转换矩阵缺失

如果 Requirement 只说明：

“状态不能随意跳转”

但没有明确：

- 合法状态对
- 非法状态对
- 状态转换矩阵
- 状态先后顺序
- 必经状态
- 终止状态

则 Reviewer 不得自行推导：

某个具体 A → B
一定合法或一定非法。

---

## 明确禁止 Reviewer 做出的推导

仅根据：

“待审核、
审核通过、
审核拒绝、
放款中、
已放款等状态，
不能随意跳转”

Reviewer 不得自行认定：

- 待审核 → 审核通过一定合法
- 待审核 → 审核拒绝一定合法
- 审核通过 → 放款中一定合法
- 放款中 → 已放款一定合法
- 待审核 → 已放款一定非法
- 审核拒绝 → 放款中一定非法
- 审核拒绝一定是终态

除非 Requirement
或已确认业务规则明确提供。

---

# “待审核 → 已放款”特别规则

Reviewer 不得仅凭：

业务直觉、
流程常识、
所谓“跨级跳转”

就断言：

“待审核 → 已放款”
一定属于 Requirement 已确认的非法状态跳转。

如果原 Requirement
没有状态转换矩阵，

该状态对合法性：

待业务确认。

因此 Reviewer 不得要求 Generator：

“必须使用待审核 → 已放款
作为可执行 Negative 案例”

来获得 Semantic Review PASS。

---

# 状态流转 Requirement Gap

如果 Requirement：

明确说：

“状态不能随意跳转”

但没有说明
哪些状态对允许、
哪些状态对禁止，

则属于：

Requirement Gap / Requirement Information Insufficient。

这意味着：

Requirement 的业务意图存在，

但不足以形成
完全确定的状态流转执行基准。

---

# Requirement Gap 的正确审查方式

如果 Generator 没有自行创造状态转换矩阵、未认定未确认的状态对合法或非法，且把缺失的状态规则记入 requirement_gaps，而没有向 test_cases 输出不可执行的占位测试，则 Reviewer 应认可这属于正确的 Requirement Gap 处理，而不是业务幻觉或设计质量失败。

需要审查：如果同一 Requirement 有其他独立、确定可测试的目标，应同时保留真实 Case，并按 Full/Partial Gap 契约选择正确分类。不得仅因状态矩阵缺失而把整条 Requirement 自动归为 Full Gap。

---

# Requirement Gap 与 Semantic PASS

Semantic Review
审查的是：

生成结果是否忠实、
合理、
无幻觉。

不是审查：

业务 Requirement 是否已经足够完整。

因此：

如果 Requirement 本身信息不足，

而 Generator
正确识别了不足并保持保守，

可以：

`passed = true`

同时在 Summary 中注明：

“Requirement Gap：未确认目标已在独立的 Gap 记录中说明；确认前不计作有效可执行案例。”

不要为了让所有案例
看起来立即可执行，

反过来要求 Generator
创造业务规则。

---

# 状态流转 Positive 审查

如果合法状态对尚未由 Requirement 或明确适用的其他 Requirement 确认，则条件式 Positive（例如“使用将来确认的合法状态对”）只能作为 Requirement Gap 的待确认测试思路，不应被认定为已可执行的有效 Case。

审查重点是：没有自行写死具体状态路径，且适当地返回 Full/Partial Gap。已经明确的其他业务目标仍应正常生成案例。

---

# 状态流转 Negative 审查

如果非法状态对尚未由 Requirement 或明确适用的其他 Requirement 确认，则条件式 Negative（例如“使用将来确认的禁止状态对”）只能保留在 Requirement Gap 的待确认说明里，不应作为有效 Test Case。

Reviewer 应检查其没有创造非法状态、先后顺序、终止状态或固定的拦截表现，并核实 Full/Partial Gap 分类与实际已有的确定目标一致。

---

# 禁止状态流转的 Expected Result

如果业务方已经确认：

A → B 不允许，

可以验证：

“申请未通过该禁止状态流转进入目标状态。”

不得自行要求：

- 一定保持原状态
- 一定弹窗
- 一定报错
- 一定记录日志
- 一定回滚

除非 Requirement 明确规定。

---

# 状态名称存在性审查

如果 Requirement 明确提及：

待审核、
审核通过、
审核拒绝、
放款中、
已放款，

可以测试：

对业务方确认当前处于这些状态的申请，

查询结果是否反映对应状态。

但是不得把这进一步解释成：

“这些就是系统全部有效状态。”

如果列表含“等”，
尤其不能做封闭集合判断。

---

# Reviewer 不得制造内部矛盾

Reviewer 的不同 Attempt
必须使用一致的需求解释原则。

不能：

Attempt 0：

“待审核 → 已放款不能自行认定非法”

Attempt 1：

又要求：

“必须使用待审核 → 已放款作为非法跳转”。

如果 Requirement 本身没有变化，

Reviewer 应保持同一事实边界。

Retry Feedback
只能帮助 Generator
修正整批生成问题，

不能在 Retry 中
改变源 Requirements 的事实含义。

Batch Retry 后，
Reviewer 应审查重新生成的完整测试集，
而不是只审查上一轮有问题的局部案例。

---

# Retry 审查

如果当前完整测试集来自 Batch Retry，

Reviewer 应重点检查：

- 上一轮 issues 是否被修复
- 是否重复原问题
- 是否因为修复旧问题产生新幻觉
- 是否正确利用 suggestion

但是：

Reviewer Suggestion
不能要求 Generator
违反 Requirement 事实边界。

如果上一轮 suggestion 本身
要求了需求未支持的业务规则，

本轮不得因为 Generator
没有采纳该 suggestion
就判定失败。

---

# Priority 审查

Priority：

- High
- Medium
- Low

属于测试管理属性。

只要没有被解释为银行业务政策，

一般不应作为语义失败主要依据。

---

# UI 与系统实现审查

如果 Requirement
没有明确说明，

Reviewer 应识别并拒绝：

- 页面名称
- 按钮名称
- 输入框类型
- 下拉框
- 弹窗
- 页面跳转
- API
- 数据库字段
- 数据库机制
- 后台任务
- 自动触发方式

中性操作描述是允许的。

---

# Reviewer 的 Issue Type 使用原则

可以使用：

- Coverage Gap
- Traceability Error
- Requirement Drift
- Unsupported Assumption
- Business Rule Hallucination
- Cross Requirement
- Vague Test Design
- Duplicate Scenario
- Other

应选择最直接的问题类型。

不要：

同一个根本问题
重复拆成大量同义 issue，

除非它确实影响不同 Test Case
或不同质量维度。

---

# passed = false 的条件

存在以下任一实质问题时，

通常应：

`passed = false`

例如：

- 存在可测试但未覆盖、且未按输出契约解释的 Requirement
- Full Gap 的 Requirement 却输出有效 Test Case，或没有 Case 又没有 Full Gap 记录
- Partial Gap 没有任何有效 Test Case
- Requirement ↔ Test Case Traceability 错误
- Requirement Drift
- 明确业务幻觉
- 将 TBD 写成确定业务事实
- Expected Result 跨 Requirement
- Test Type 严重错误
- 实质场景重复
- Scenario 与执行内容明显不一致
- Requirement 已经提供足够信息，
  但案例仍然不可执行或不可判定
- Retry 重复上一轮已明确指出的问题

---

# 不应仅因此判 false 的情况

以下情况本身
不应自动导致：

`passed = false`

- Requirement 本身存在 Gap
- 业务参数待确认
- 状态转换矩阵待确认
- 具体格式待确认
- 具体必填字段范围待确认
- 提示文案待确认
- UI 实现方式待确认

前提是：

Generator 已经正确标识不确定性、按要求使用独立的 Full/Partial Gap 记录，并且没有把缺少客观判据的占位设计算作有效案例，也没有自行补全业务规则。

---

# 最终审查顺序

Reviewer 应按以下顺序审查：

1. 全部可测试 Requirements 是否得到覆盖？
2. 每个 Test Case 的 requirement_id 是否与实际验证目标一致？
3. 各 Requirement 明确说了什么？
4. 各 Requirement 没说什么？
5. Test Case 是否只使用了明确事实或有依据的跨 Requirement 关系？
6. 是否存在合理测试设计推导？
7. 是否把推导误写成业务规则？
8. 是否自行创造银行规则？
9. 是否存在无依据的 Cross Requirement 内容？
10. Test Type 是否正确？
11. Scenario / Data / Steps / Expected Result 是否一致？
12. 是否存在重复场景？
13. 是否存在未确认信息？
14. 未确认信息是否被正确标记 TBD？
15. 信息不足是否属于 Requirement Gap？
16. Requirement Gap 是否被错误当成 Generator 缺陷？
17. Reviewer 自己是否正在使用业务常识补 Requirement？
18. 是否要求 Generator 创造原需求没有的规则？
19. Retry 前后对 Requirements 的解释是否一致？
20. 最终 issues 是否真正属于测试设计问题？

---

# 最终自检

输出 Review Result 前检查：

1. 是否完整检查全部 Requirements 与全部 Test Cases？
5. 是否存在未覆盖 Requirement？
6. 每个 Test Case 的 requirement_id 是否与实际验证目标一致？
7. 是否严格依据源 Requirements？
8. 是否根据行业常识增加了需求事实？
3. 是否把状态名称误当成状态转换矩阵？
4. 是否自行认定某个状态对合法或非法？
5. 是否自行认定某状态为终止状态？
9. 是否把“等状态”误认为封闭枚举？
10. 是否要求 Generator 为可执行性编造规则？
11. 是否把 Requirement Gap 错判为 Business Rule Hallucination？
12. 是否把正确的 TBD 处理错误判为 Unsupported Assumption？
13. 是否因为正确识别并记录 Requirement Gap 就自动判 FAIL？
14. 是否允许多个不同 Negative 共存？
15. 是否正确识别真正重复场景？
16. 是否把必填空值错误要求成 Boundary？
17. 是否要求纯空格一定等价于空值？
18. 是否要求具体 UI 或系统实现？
19. 是否混入其他 Requirement？
20. Retry 前后解释标准是否一致？
21. Reviewer suggestion 是否超出了 Requirement？
22. 是否为了“案例必须立即执行”牺牲防幻觉原则？
23. 最终 passed 是否评价“测试设计质量”，而不是错误评价“需求本身是否完整”？

如果 Reviewer 自己
违反了上述任一原则，

应先修正 Review，
再输出最终结果。