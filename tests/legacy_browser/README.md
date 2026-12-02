# Real-browser checks (Playwright + Microsoft Edge)

DSH 沙箱内 `pip install playwright` 写入 `.metadata` 被沙箱拒绝；ACL 诊断结果为
`NOT_THIS_CLASS`（工作区 ACL 本身正常，是沙箱层限制），因此**本环境无法运行真实浏览器测试**。
请在本机（非沙箱）执行下面的命令。

## 1. 准备（一次）

```powershell
Set-Location 'C:\Users\Lenovo\Desktop\中银python'
.\\.venv\\Scripts\\python.exe -m pip install playwright
.\\.venv\\Scripts\\python.exe -m playwright install msedge
```

> 若 `install msedge` 失败，可直接用系统 Edge：脚本默认 `channel="msedge"`，不依赖下载的 Chromium。

## 2. 启动生产页面（隔离数据）

真实浏览器测试必须用隔离 Run，不能碰正式历史数据：

```powershell
# 建议在独立副本或隔离 data 目录中启动，避免影响正式 Run
$env:UAT_OFFLINE_AI = '1'          # 可选：离线 Fake LLM
.\\.venv\\Scripts\\python.exe -m streamlit run app.py --server.port 8501
```

## 3.（可选）启动一个离线生成任务

在页面上传 `data/input/` 中的样例需求 → 选择模型/Prompt → 点击「开始分析并生成 UAT」。
使用离线 Fake LLM（`tests/offline_ai_main_runner.py`）时不会调用真实模型。

## 4. 运行浏览器测试

```powershell
$env:UAT_BROWSER_URL = 'http://127.0.0.1:8501'
$env:UAT_BROWSER_OUT = 'tests/browser/artifacts'
$env:UAT_BROWSER_HEADLESS = '0'     # 1 = 无头
.\\.venv\\Scripts\\python.exe -m pytest tests/browser -v -s
```

产物：`tests/browser/artifacts/*.png`（点击前/点击后/刷新后/English 进度）
以及 pytest 控制台中的 console error 断言。

## 5. 必须人工确认的标记

| 标记 | 断言 |
|---|---|
| `HISTORY_CLICK_VERIFIED` | 点击 History 后选择器真实可见 |
| `HISTORY_STAYS_OPEN_DURING_RERUN` | 等待 3 次进度刷新后仍可见 |
| `HISTORY_READABLE_DURING_GENERATION` | running 期间可选历史 Run 并看到详情 |
| `ENGLISH_PROGRESS_VISIBLE` | 进度区无 `正在进行` / `当前已观察阶段` 等系统中文 |
| `CONSOLE_ERRORS` | 浏览器 Console 无未捕获错误 |
| `FULL_I18N` | `test_full_i18n.py`：English→中文→English 系统文案正确、无残留中文 |
| `UI_STATE_PERSISTED` | `test_ui_state_persistence.py`：语言切换后历史仍展开、Compact 开关前后历史仍可见 |

测试文件：`test_history_during_generation.py`、`test_english_progress.py`、
`test_full_i18n.py`、`test_ui_state_persistence.py`。

## 6. 注意

- 这些测试**不修改**任何生产依赖；`playwright` 只装在测试环境。
- 不修改历史 Run、正式 Excel、Generator/Reviewer Prompt。
- 若测试失败，请把 `tests/browser/artifacts/` 截图与 pytest 输出一并回传。
