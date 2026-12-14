<div align="center">

<img src="https://capsule-render.vercel.app/api?type=waving&height=220&color=0:0F766E,50:0EA5E9,100:1E3A8A&text=Hospital%20Digital%20Twin&fontColor=FFFFFF&fontSize=48&fontAlignY=38&animation=fadeIn&desc=ZAWolf%20%C2%B7%20Hospital%20operations%2C%20made%20explorable&descAlignY=58&descSize=16" alt="Hospital Digital Twin" width="100%">

<a href="#-features"><img src="https://readme-typing-svg.demolab.com?font=Fira+Code&weight=600&size=24&duration=3000&pause=800&color=0EA5E9&center=true&vCenter=true&width=620&lines=%F0%9F%8F%A5+Hospital+Digital+Twin;Observe+%E2%86%92+Analyze+%E2%86%92+Simulate+%E2%86%92+Decide;English+%2B+%D8%A7%D9%84%D8%B9%D8%B1%D8%A8%D9%8A%D8%A9;Safe+%C2%B7+Auditable+%C2%B7+Transparent" alt="Typing animation"></a>

**Observe → Analyze → Simulate → Decide**

Explore operational hospital data, run transparent what-if scenarios, and route every decision through an auditable, role-enforced workflow — in **English** or **العربية**.

<p>
  <img src="https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white" alt="Python 3.13">
  <img src="https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/UI-React%20%2B%20TypeScript-3178C6?logo=typescript&logoColor=white" alt="React + TypeScript">
  <img src="https://img.shields.io/badge/Storage-Neon_PostgreSQL_%2F_SQLite-336791?logo=postgresql&logoColor=white" alt="Neon PostgreSQL and offline SQLite">
  <img src="https://img.shields.io/badge/Tests-Vitest%20%2B%20pytest-6E9F18?logo=vitest&logoColor=white" alt="Tests">
  <img src="https://img.shields.io/badge/i18n-EN%20%7C%20AR%20(RTL)-2EA44F" alt="Bilingual">
  <img src="https://img.shields.io/badge/Data-synthetic-orange" alt="Synthetic data">
</p>

<table>
  <tr>
    <td align="center"><h3>42</h3>CSV-backed tables</td>
    <td align="center"><h3>678,013</h3>synthetic source rows</td>
    <td align="center"><h3>4</h3>server-enforced roles</td>
    <td align="center"><a href="https://github.com/morad-elnahla/hospital-digital-twin/actions/workflows/ci.yml"><img src="https://github.com/morad-elnahla/hospital-digital-twin/actions/workflows/ci.yml/badge.svg?branch=master" alt="Release verification on master"></a></td>
    <td align="center"><h3>EN · ع</h3>bilingual + RTL</td>
  </tr>
</table>

[🚀 Quick start](#-quick-start) · [✨ Features](#-features) · [🧭 Architecture](#-architecture) · [👥 Roles](#-roles--permissions) · [🧪 Testing](#-testing) · [📚 Project guide](#-project-guide) · [⚠️ Limits](#️-verification--limits)

> [!WARNING]
> **Synthetic-data engineering prototype.** This is not a live hospital system and not a clinically validated decision aid. Never use its outputs for patient care or real operational decisions.

</div>

---

## 📑 Table of contents

- [✨ Features](#-features)
- [🛡️ Safety by design](#️-safety-by-design)
- [🧭 Architecture](#-architecture)
- [🔄 Decision lifecycle](#-decision-lifecycle)
- [👥 Roles & permissions](#-roles--permissions)
- [🚀 Quick start](#-quick-start)
- [⚙️ Configuration](#️-configuration)
- [🧪 Testing](#-testing)
- [📚 Project guide](#-project-guide)
- [⚠️ Verification & limits](#️-verification--limits)
- [📖 Further documentation](#-further-documentation)
- [🇸🇦 ملخص بالعربية](#-ملخص-بالعربية)

---

## ✨ Features

| Area | What you get |
|---|---|
| 📊 **Operational views** | Overview, beds & capacity, staff, operating rooms, forecasts, alerts, decisions, and full audit history. |
| 🤖 **Agent recommendations** | Every recommendation shows its evidence — and agents **abstain** when a demand baseline or validated model is missing. |
| 🧪 **Scenario Lab** | Preview bounded interventions against an `as_of` snapshot, compare before/after values, inspect assumptions & warnings, save drafts for review. |
| **Transfer comparison** | Compare holding capacity with each feasible transfer size. Inspect department waits, queues, shortages and uncertainty. Agents can withhold a recommendation when one department gains at another’s expense. A manager choosing such a transfer must acknowledge its risks before applying it in the Sandbox. |
| **AI Assistant** | Ask about the active scenario, transfer alternatives, applied decisions or rollback in English or Arabic. The Assistant can explain a decision or preview demand. Applying a change requires the decision workflow. |
| ✅ **Safe decision workflow** | `NO_ACTION` is kept separate from `ESCALATE`. Escalations show the residual and require a manager acknowledgement note — they can never be approved or applied. |
| 🧰 **Sandbox** | Eligible approved actions can be applied and rolled back, with the full lifecycle recorded. |
| 🌍 **Bilingual UI** | English and Arabic layouts with proper RTL behavior, from the maintained source in `lovable_src/`. |
| 🔐 **Server-enforced RBAC** | Permissions checked on the server and tested with real requests against every OpenAPI route. |
| 📜 **Audit trail** | Every decision, escalation, apply, and rollback is logged for review. |

---

## 🛡️ Safety by design

The system prefers **saying "I don't know"** over a confident wrong answer.

| Agent / model | Status | Behavior |
|---|:---:|---|
| ER arrivals, waiting and OR utilization | Depends on replay date | Historical error metrics require completed observations before the selected date. |
| ER, ICU and ward beds | Per unit and horizon | Transfers require a supported demand forecast and available capacity after reserving occupied beds and forecast demand. |
| Nurses | Per shift | A roster and an approved staffing policy are required to verify bed transfers. An assumed staffing need is labelled separately. |
| Doctor & resource demand | ⛔ Abstains | No matching demand baseline available |

- Scenario estimates may use the weekday-mean baseline **only** when labelled **“assumption: unvalidated baseline forecast.”**
- The source pack has roster headcounts but **no case-level OR team/provider assignments** — OR moves that need an unverifiable team **fail closed**.
- Added beds remain **assumptions** unless staffing and equipment can be verified.

### Rehearse a manager review

1. Check **Decisions → Sandbox** for already applied transfers. The operational views show historical observations, while previews start with the current Sandbox capacity.
2. Set **14 October 2026, 08:00** in replay time, choose **Ward**, set the horizon to **1 day** and demand to **×1.5**. Run a preview. Compare zero beds with each available alternative. The set depends on approved policies, the roster and previous decisions.
3. Open **Assistant** from the preview and ask “What do we gain from this transfer?” followed by “What if we move no beds?” Check the date, waits and remaining shortage against the preview. Changing the replay time requires a fresh preview.
4. Repeat with a seven-day horizon. If a shortage remains and no action passes the constraints, **Record escalation** saves it for review. No transfer is applied by recording an escalation.

For a separate exercise, choose **Staff change or absence** and select **Absence (%)**. The preview reports the change in whole people or a rejection. **Close operating room** accepts multiple dates and reports affected calendar slots. Closing a slot does not cancel a booking. **Clinic** runs a separate appointment scheduling preview.

📎 Details: [Data reconciliation](docs/RECONCILIATION.md) · [Data changes](docs/DATA_CHANGES.md) · [Forecast / RAG notes](docs/RAG_EVAL.md)

---

## 🧭 Architecture

```mermaid
flowchart LR
    CSV[📁 CSV source pack] --> BUILD[🛠️ Schema + DB build]
    BUILD --> DB[(🗄️ SQLite · 42 tables)]
    DB -->|Offline mode| API[⚡ FastAPI service]
    DB -->|Verified snapshot migration| PG[(Neon PostgreSQL)]
    PG -->|Pooled connection| API
    API --> UI[🖥️ React dashboard]
    UI --> SC[🧪 Scenario preview]
    SC --> DEC{⚖️ Decision / escalation}
    DEC --> AUDIT[📜 Audit log]
    DEC --> SB[🧰 Sandbox apply / rollback]
```

| Layer | Location | Notes |
|---|---|---|
| Frontend source | `lovable_src/hdt-ui` | React + TypeScript, Vitest |
| Packaged UI | `ui/` | Static build served by FastAPI at `/` |
| API | `app.py` | FastAPI routes, OpenAPI at `/docs` |
| Domain & agents | `hospital_agents/` | Agent and service logic |
| Data tooling | `db/` | Schema generation, build, evaluation, validation |

---

## 🔄 Decision lifecycle

```mermaid
stateDiagram-v2
    [*] --> Preview: Run scenario
    Preview --> Pending: Create actionable decision
    Preview --> Escalated: Create escalation
    Pending --> Applied: Manager approves and applies in Sandbox
    Pending --> Rejected: Manager rejects
    Escalated --> Acknowledged: Manager note (required)
    Applied --> RolledBack: Rollback
    Rejected --> [*]
    Acknowledged --> [*]
    RolledBack --> [*]
```

> Escalations can be **acknowledged only** — never approved or applied.

---

## 👥 Roles & permissions

| Role | Read | Preview scenarios | Run agents | Save drafts | Approve / reject / rollback | Edit policies |
|---|:---:|:---:|:---:|:---:|:---:|:---:|
| `viewer` | ✅ | — | — | — | — | — |
| `clinician` | ✅ | ✅ | — | ✅ | — | — |
| `analyst` | ✅ | ✅ | ✅ | ✅ | — | — |
| `operations_manager` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |

Full route-by-role matrix: [`docs/ROLE_MATRIX.md`](docs/ROLE_MATRIX.md)

---

## 🚀 Quick start

### Prerequisites

- **Python 3.13** for the API and database tools
- **Node.js 24** for frontend development and tests. The API serves the included dashboard build.

### 1 · Backend & database (PowerShell)

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

For a fresh offline installation, set `HDT_MANAGER_PASSWORD` in `.env` to a unique password of at least eight characters and leave `DATABASE_URL` empty. Then build the synthetic replay database and sign in as `manager`.

```powershell
python -m db.build_db
python -m db.evaluate_forecasts
python -m db.validate_data
python app.py
```

| URL | What |
|---|---|
| http://127.0.0.1:8000 | Dashboard |
| http://127.0.0.1:8000/docs | Interactive API docs |

### 2 · Rebuild the dashboard (optional)

```powershell
cd lovable_src\hdt-ui
npm ci
npm test
npm run build
node scripts/package_app_py.mjs ..\..\ui
```

Restart the Python server to serve the rebuilt `ui/` assets.

<details>
<summary>🐧 macOS / Linux equivalent</summary>

```bash
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
test -e .env || cp .env.example .env
# Set HDT_MANAGER_PASSWORD in .env before the first launch.
python3.13 -m db.build_db
python3.13 -m db.evaluate_forecasts
python3.13 -m db.validate_data
python3.13 app.py
```

</details>

---

## ⚙️ Configuration

The Phase 2 configuration uses one Render Free web instance and pooled Neon PostgreSQL. No persistent Render disk is required. The checked-in SQLite backend remains available to offline installations. PostgreSQL holds the migrated manager hashes, sessions, policies, decision records, approval evidence, audit history, forecasts and simulation runs. See [Neon operations and rollback](docs/operations/neon-phase2.md) and the [migration verification](docs/acceptance/neon-migration-verification.json).

Local accounts are bootstrapped on first run. Configure them in an ignored `.env` file:

| Variable | Purpose |
|---|---|
| `HDT_*_PASSWORD` | Password per local role account |
| `DATABASE_URL` | Pooled, TLS-enabled Neon URL for a migrated database. Leave empty for offline SQLite. |
| `HDT_REQUIRE_POSTGRES` | The Render blueprint sets this to `1` so a misconfigured service fails startup. |
| `GROQ_API_KEY` | Optional server-side credential for Groq inference. Grounded local answers are available without it. |

The [Render blueprint](render.yaml) installs the pinned Python dependencies, starts `python app.py`, serves the committed `ui/` assets and checks readiness at `/readyz`. Provision the database separately using the [Phase 2 migration guide](docs/operations/neon-phase2.md).

> [!CAUTION]
> Never commit `.env`.

---

## 🧪 Testing

[Release verification](https://github.com/morad-elnahla/hospital-digital-twin/actions/workflows/ci.yml) runs two jobs on Ubuntu. The release job checks dependencies, lint, TypeScript, Vitest, the UI build, data validation, backend tests, Chromium and packaging. The PostgreSQL job seeds a disposable PostgreSQL 17 service, verifies the migration-backed workflow and runs the Chromium suite against it.

To run the suites locally, use a separate offline checkout, activate its Python environment and build its database as in Quick start. From the repository root in PowerShell:

```powershell
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
$env:HDT_REQUIRE_CHROMIUM = "1"
python -m pytest tests --ignore=tests/test_browser.py -q
python -m pytest tests/test_browser.py -q

Push-Location lovable_src/hdt-ui
npm ci
npm run lint
npx --no-install tsc --noEmit
npm test
npm run build
Pop-Location
```

For PostgreSQL testing, use a fresh loopback cluster with `HDT_QA_POSTGRES_URL` and follow the seed, verification and Chromium steps in the [workflow](.github/workflows/ci.yml). Each workflow verification and browser suite creates its own database clone. See the [QA installation guide](START_HERE.md) for the isolated release runner.

---

## 📚 Project guide

```text
.
├── app.py                 # FastAPI entry point & HTTP routes
├── hospital_agents/       # Agent & application service logic
├── db/                    # Schema, build, evaluation & validation tools
├── data/                  # Synthetic source dataset
├── data_contracts/        # Table contracts
├── runtime/               # Local DB & session state (git-ignored)
├── lovable_src/hdt-ui/    # Editable frontend source & UI tests
├── ui/                    # Packaged frontend served by the app
├── tests/                 # Backend, API contract, role, safety & scenario tests
├── scripts/               # Test runner & helpers
└── docs/                  # Status, caveats, reconciliation, role matrix, evaluations
```

---

## ⚠️ Verification & limits

The [workflow runs on master](https://github.com/morad-elnahla/hospital-digital-twin/actions/workflows/ci.yml?query=branch%3Amaster) report the checks for each revision. CI exercises Chromium on SQLite and PostgreSQL. A live Render deployment and clinical validation are outside those checks.

> [!IMPORTANT]
> All dataset values are **synthetic**. Reports, forecasts, and scenario outputs do not represent real hospital outcomes.

Phase history, per-file timings, remaining gaps, and resource/latency figures: [`docs/STATUS.md`](docs/STATUS.md)

---

## 📖 Further documentation

| Document | Contents |
|---|---|
| [`docs/STATUS.md`](docs/STATUS.md) | Build output, test results, timings, gaps |
| [`docs/ROLE_MATRIX.md`](docs/ROLE_MATRIX.md) | Route-by-role permission table |
| [`docs/RECONCILIATION.md`](docs/RECONCILIATION.md) | Data reconciliation |
| [`docs/DATA_CHANGES.md`](docs/DATA_CHANGES.md) | Data changes log |
| [`docs/RAG_EVAL.md`](docs/RAG_EVAL.md) | Forecast & RAG evaluation notes |

---

## 🇸🇦 ملخص بالعربية

<div dir="rtl">

**التوأم الرقمي للمستشفى** نموذج أولي لاستكشاف بيانات تشغيل المستشفى ومحاكاة سيناريوهات "ماذا لو" بشفافية، مع سير قرارات آمن وقابل للتدقيق.

- 📊 لوحات للأسرّة، الطاقم، غرف العمليات، التنبؤات، التنبيهات والقرارات.
- 🤖 وكلاء يعرضون الأدلة ويمتنعون عن التوصية عند غياب نموذج موثوق.
- 🧪 مختبر سيناريوهات بمقارنة قبل/بعد وحفظ مسودات.
- عند مراجعة نقل الأسرّة، يعرض النظام أثر كل بديل على الانتظار والطوابير والعجز في القسمين. إذا تحسّن القسم الداخلي وزاد انتظار الطوارئ، يظهر التعارض للمدير وقد يمتنع الوكلاء عن التوصية.
- يستخدم التشغيل المحلي دون اتصال قاعدة SQLite. يستخدم إعداد Render قاعدة Neon PostgreSQL بعد ترحيل البيانات، ويعمل المساعد بإجابات محلية عند غياب مفتاح Groq.
- 🔐 أربعة أدوار تُفرض صلاحياتها من الخادم.
- 🌍 واجهة بالعربية والإنجليزية مع دعم كامل لاتجاه RTL.

> ⚠️ البيانات اصطناعية بالكامل، ولا يجوز استخدام النتائج في رعاية المرضى أو قرارات تشغيلية حقيقية.

</div>

---

<div align="center">

**Built as an auditable hospital operations prototype**
English + العربية · Synthetic data only

<sub>Made with ❤️ by ZAWolf</sub>

<img src="https://capsule-render.vercel.app/api?type=waving&height=120&section=footer&color=0:1E3A8A,50:0EA5E9,100:0F766E" width="100%">

</div>

## Operational bed-flow model

Scenario previews use a paired discrete-event replay of ER beds and standard ward beds. Each run draws historical days from the previous eight weeks, matched by weekday. Both arms use the same seed, arrivals and sampled service times for a capacity transfer. Beds stay unavailable during cleaning. Existing patients finish sampled residual stays conditional on time already spent in bed. The model counts departures, occupancy, peak additional bed queues and time to a bed. Waits extending beyond the horizon are censored at the horizon.

The ward arm uses admission requests with a recorded ward destination. Where the request timestamp is unavailable, the recorded standard-bed start is the earliest supported demand observation. Isolation beds remain a separate pool. ER and ward cohorts are replayed independently. Adding standard ward capacity assumes suitable space, equipment and staffing through the horizon. The transfer gate checks the actual simulation policy, occupancy, forecast reserve and staff roster at the selected hour. No individual patient or physical bed changes rooms.

Inspect the three earlier holdouts in the result details for each available cohort. They cover a weekday, a weekend and a high-volume day. Only prior completed stays train each simulation. The displayed range spans the 10th to 90th percentiles across paired runs. It measures sampling variation. Historical accuracy and transfer-effect uncertainty are different quantities; these synthetic data do not validate a causal effect of transferring beds. Clinician waiting times, individual triage decisions, future staffing responses and realized revenue remain unavailable.

On the local loopback demo, the server reads the Groq key from the local environment file for each request to the official endpoint. Render uses its environment secret. The system page distinguishes a configured key from successful inference. A chat demand preview leaves the decision queue and Sandbox untouched.
