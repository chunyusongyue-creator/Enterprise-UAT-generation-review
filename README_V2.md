# Bank AI UAT V2 · 中文快速入口

正式项目说明、完整架构、Agent 能力、验证矩阵、实验限制与故障排查以根目录
[README.md](README.md) 为准。本文件只保留中文快速启动与常用入口，避免与主 README
重复维护两套架构说明。

## 1. 项目定位

Bank AI UAT V2 是银行业务需求到 UAT 测试案例的本地研究/验收平台：

- Python 负责需求身份、结构、证据权威、授权边界、状态转换与最终交付判断。
- LLM 负责语义理解、生成、审核与修复建议，但不能自行授权或伪造证据。
- 生成主流程、Case 工作区修改、独立评分与 Model Comparison 相互分离。
- 原始 `UAT_Final.xlsx` 不可覆盖；所有人工/AI 修改进入 Run 级 Workspace。

## 2. 启动

```powershell
# 首次安装：Python 依赖 + 前端依赖 + 构建
.\start_v2.ps1 -Install

# 日常启动
.\start_v2.ps1
```

- V2 网页：`http://127.0.0.1:8765`
- API 文档：`http://127.0.0.1:8765/api/docs`
- 前端开发模式：`.\start_v2.ps1 -Dev`（Vite `5173`，代理到 `8765`）
- 旧 Streamlit：`.\start_v2.ps1 -WithStreamlit`（`8501`）

环境变量只放在本地 `.env`，不要提交真实 Key：

```dotenv
DEEPSEEK_API_KEY=<your-key>
GINKA_API_KEY=<optional-gateway-key>
```

## 3. 使用流程

1. Workbench 上传需求并运行 Preflight。
2. 填写 Mandatory 问题；Optional 风险问题按需填写。
3. 提交澄清并确认后，点击 Start Generation。
4. Task Centre 查看进度、Stop/Resume；Resume 使用原 Run 和已有 Checkpoint。
5. History / Quality 查看 Final Gate、Coverage、Reviewer、BANK Evidence。
6. Case Management 人工修改、版本保存与整体版本回滚。
7. AI Assistant 选择 Target Run / Target Case 或 All Cases，确认 AI 草稿后保存。
8. Operation Log 查看完整 Before/After、来源、版本和单次 Undo。
9. AI 草稿保存前执行 Test Type 覆盖、重复 Case、业务边界证据与补充事实复核。
10. Case Scoring 对上传结果做独立评分。
11. Model Comparison 上传 2–3 组结果做确定性比较，不调用 LLM。

Demo 使用现有合成数据路径：不调用真实模型、不消耗真实 Token，并明确标记
`demo_mode`，不代表真实实验结果。

## 4. 测试

```powershell
.\run_offline_tests.ps1 -List
.\run_offline_tests.ps1 -File tests/test_governed_repair_core.py
```

测试索引：[docs/OFFLINE_TEST_INDEX.md](docs/OFFLINE_TEST_INDEX.md)  
统一验收台账：[docs/OFFLINE_ACCEPTANCE_MASTER.md](docs/OFFLINE_ACCEPTANCE_MASTER.md)

离线测试使用 Fake SDK/CLI；真实模型与浏览器验收需单独标记，不能把离线 PASS 当作生产
认证。

## 5. 重要边界

- 银行生产认证、并发容量、密钥管理、模型风险审批不在本项目范围。
- 历史实验来自不同日期、模型、Prompt 与评分口径，不能拼接成一次新实验。
- `98.64` 独立评分、Python Quality `100` 与 Final Gate PASS 是不同指标。
- 未执行浏览器自动化的行为应标记 `BROWSER_NOT_TESTED`。
- 详细架构与核心技术说明请阅读 [README.md](README.md)。
