# Bank AI UAT V2 — Examiner Quick Start

The full English project description, architecture, validation matrix, reproduction instructions and limitations are in [README.md](README.md). This page is a short V2 launch guide.

## Install and launch (Windows)

Use Python 3.12, Node.js 18+ and PowerShell in the repository root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements_v2.txt -r requirements_bank_v1.txt
cd frontend
npm ci --no-audit --no-fund --ignore-scripts
npm run build
cd ..
.\start_v2.ps1
```

- Web interface: http://127.0.0.1:8765
- API documentation: http://127.0.0.1:8765/api/docs
- Legacy interface (optional): ` .\start_v2.ps1 -WithStreamlit` (port 8501).

Demo mode needs no API key. For real generation or scoring, copy `.env.example` to `.env` and supply your own provider credential. Do not publish the resulting `.env` file.

## Reproduction input

Use the English `data/input/复杂requirement/AI_UAT_2_Complex_Requirements.docx` and the associated human reference `data/input/复杂requirement/AI_UAT_2_人工手写案例.xlsx`. Their original paths are retained. Historical generation, evaluation and comparison artifacts are excluded from the submission; generate them locally.

1. Upload the English document in Workbench, select Real / Direct API / H2 and the desired BANK_V1/ReAct settings.
2. Run Preflight, answer relevant mandatory questions, and optionally clarify defined business facts.
3. Start generation and inspect Task Centre, History and Quality.
4. Download the original Excel. Use Case Management and AI Assistant for workspace review and proposal-based editing.
5. Score AI and human case sets using the same requirement JSON and evaluator, then upload the two result groups to Model Comparison.

For details, including example clarification answers and evidence/repair boundaries, see the main README.

## Offline tests

```powershell
.\run_offline_tests.ps1 -ListOnly
.\run_offline_tests.ps1 -File tests/test_governed_repair_core.py
.\run_offline_tests.ps1 -File tests_v2/test_draft_governance.py
```

See [test index](docs/OFFLINE_TEST_INDEX.md) and [acceptance ledger](docs/OFFLINE_ACCEPTANCE_MASTER.md). Existing tests use synthetic data and fake model services where supported. Legacy tests that referenced historical runs need runtime fixtures rather than committed historical outputs. A fresh-checkout test pass must be established by actual execution; old PASS records are not proof of a new run.

Demo, offline engineering tests, real-model experiments and real bank acceptance are separate verification levels. The platform is a local research prototype, not a certified production banking system.
