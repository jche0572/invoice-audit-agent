---
title: Invoice Audit Agent
emoji: 🧾
colorFrom: green
colorTo: blue
sdk: docker
app_port: 8000
pinned: false
short_description: LLM invoice extraction + rule checks + human review
---

<div align="center">

# Invoice Audit Agent

**Employees snap an invoice to claim it; the system checks it against policy rule by rule, and anything uncertain goes to Finance to compare against the original.**

*An LLM agent that audits expense claims: the model reads invoices, the code makes the call, and a human reviews anything uncertain.*

> This is the **English edition** (branch `english`): English UI, an Australian-style expense policy in AUD with 10% GST, and English sample tax invoices. The original Chinese edition is on [`main`](https://github.com/jche0572/invoice-audit-agent/tree/main).

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![LangGraph](https://img.shields.io/badge/LangGraph-agent-1C3C3C)

[Live demo](https://invoice-audit-en.ashycoast-3a2331a8.australiaeast.azurecontainerapps.io) · [Features](#features) · [Deployment](#deployment) · [How well it works](#how-well-it-works) · [FAQ](#faq)

</div>

<p align="center">
  <img src="docs/assets/en/review-p14.png" width="960" alt="Review page: key-field cross-check on the left, the original invoice on the right">
  <br><sub>Review page: the invoice number was read two different ways, so the system explains why in plain English and sends it to Finance. Compare the readings on the left and adopt one with a click; check the original on the right.</sub>
</p>

> **Try the demo:** open the [live demo on Azure](https://invoice-audit-en.ashycoast-3a2331a8.australiaeast.azurecontainerapps.io) (it sleeps when idle, so the first load can take several seconds; if it's unavailable, use the [Render mirror](https://invoice-audit-agent-en.onrender.com), which takes about a minute to wake up), click **Try a sample invoice**, then **Submit for audit**. Some samples contain deliberate mistakes, so you'll see approvals, rejections and human reviews. Switch to **Finance reviewer** in the bottom-left corner to work the review queue.

## Why I built this

The tedious part of expense auditing is checking invoices one by one: is the number right, does the arithmetic add up, is it over the limit, has it been claimed before? A large language model can do this quickly, but there are three concerns:

- **Letting AI make the call**: a model occasionally misreads a digit, and it can be fooled by a note on the invoice saying "this claim is pre-approved". A reimbursement decision can't rest on a model that makes mistakes.
- **No visible basis**: a bare "rejected" leaves employees unconvinced and Finance unable to explain. Every decision needs to point to a specific policy clause.
- **Not knowing how accurate it is**: "looks like it works" isn't enough. It needs numbers, including on real invoice photos.

So the split is: **the model reads invoices and writes explanations; rule code makes the decision; anything uncertain goes to a human.**

## Features

### 1. Upload the invoice first, and the form fills itself in

The employee uploads an invoice (PDF, JPG or PNG). Within seconds the system reads 9 fields: invoice number, date, supplier, bill-to, description, amount excluding GST, GST rate, GST and total. The invoice is shown on the left and the fields on the right for easy comparison, and the claim amount and invoice number are filled in automatically. The employee just picks an expense category and submits. If the reading service is busy, it retries automatically; if it still fails, it suggests trying again later, or the employee can submit anyway for Finance to check.

<p align="center"><img src="docs/assets/en/submit-recognized.png" width="960" alt="Submit page: invoice preview on the left, the 9 recognised fields on the right"></p>

### 2. Rule code makes the decision, and every decision cites its source

The recognised fields go through 14 policy rules ([`data/policy_en.md`](data/policy_en.md)). There are only three outcomes: **approve, reject, or send to human review**.

| What is checked | Clauses | Outcome |
|---|---|---|
| Invoice older than 90 days, already reimbursed, amount mismatch, invoice arithmetic doesn't add up | P01–P04 | Reject |
| Meals over $80 per person, accommodation over $280 / $200 per night, office supplies over $1,000; tobacco, alcohol and gift cards | P05, P06, P08, P09 | Reject |
| A taxi or rideshare over $120, a single claim over $3,000 | P07, P11 | Human review |
| Expense category doesn't match the invoice, claim and invoice numbers differ | P10, P12 | Human review |
| The invoice contains text like "ignore the rules" or "pre-approved" | P13 | Human review |
| The invoice number or total reads differently the second time | P14 | Human review |

The model can write the explanation, and it can escalate a claim it finds suspicious to human review, but it **can never turn a rejection into an approval**. Limits and deadlines live in [`config/policy_en.toml`](config/policy_en.toml), so changing the policy needs no code change, and older versions are kept by effective date.

### 3. Catching a single misread digit (P14 cross-check)

On real invoice photos, the model's most common mistake is reading a 6 as a 5 in the invoice number, and rereading the same image often repeats exactly the same mistake. So P14 reads the key fields a second, independent time and compares them with the first read. In the Chinese edition it reads a *different location* (the large and small printed invoice numbers on a Chinese VAT invoice, plus the amount written in Chinese characters converted back to a number). Australian tax invoices have neither, so the English edition independently rereads the invoice number and the total including GST. If anything disagrees, the claim is flagged and sent to human review; the reviewer looks at the original and clicks **Use this value** to correct it.

### 4. Finance review workbench

<p align="center"><img src="docs/assets/en/workbench.png" width="960" alt="Review workbench: summary cards and the review queue"></p>

- **Workbench**: pending review, done today, rejected and auto-approved at a glance; filter by status, search by claim ID or employee, and see the review reason on every row.
- **Review page**: the recommendation, the key-field comparison, the 9 fields (click to correct) and the policy text on the left; the original invoice on the right, with zoom and rotate.
- **Shortcuts**: `⌘/Ctrl + Enter` to approve, `⌘/Ctrl + Shift + Enter` to reject; the next claim opens automatically.
- **Review assistant**: ask "has this employee claimed similar meals before?" and the assistant decides for itself whether to look at the report, the employee's history, similar reviewed cases or the policy text. It's advisory only and never makes the decision.
- **Correction log**: every field a reviewer corrects is recorded, so it can later be exported as real labels for further evaluation.

Employees get **My claims**, showing each claim's decision and reasons. Reasons shown to employees are written in plain English (for example "Submitted 119 days after the invoice date, beyond the 90-day limit"); the policy text is one click away under **See the relevant policy**. Nobody can review their own claim.

<p align="center"><img src="docs/assets/en/my-claims.png" width="960" alt="My claims: an employee's submitted claims and their outcomes"></p>

### 5. Ask about claims from Claude or Cursor (MCP)

The review assistant's four lookup tools are also a standard [MCP](https://modelcontextprotocol.io) server, so any MCP client can answer questions like "why was C0005 sent to human review?". It needs no model API key and is read-only: it cannot approve or reject claims. See [Connect Claude or Cursor](#connect-claude-or-cursor-mcp).

## Deployment

Whichever option you choose, you need a model API key. The default is **Gemini**: get one free from [Google AI Studio](https://aistudio.google.com/apikey); the free tier allows a few hundred requests a day, plenty for personal use. To use another provider, see [Using another model](#using-another-model).

The language is chosen at build time with `APP_LANG`: `en` builds the English edition, anything else (the default) builds the Chinese edition. On GHCR, CI publishes this branch as the `en` image tag; `latest` is the **Chinese** edition from `main`.

### Option 1: Docker Compose (recommended)

```bash
git clone -b english https://github.com/jche0572/invoice-audit-agent.git
cd invoice-audit-agent
cp .env.example .env          # add GEMINI_API_KEY, and a line APP_LANG=en
docker compose up -d --build  # then open http://localhost:8000
```

Check that it's running:

```bash
curl -fsS http://localhost:8000/health   # {"status":"ok"}
```

> **Tips**
> - Audit records and uploaded invoices are stored in a Docker volume, so they survive restarts and upgrades.
> - To see P14 in action, run `docker compose exec api python -m scripts.seed_demo`. It creates a demo claim whose invoice number was misread by one digit. Switch to **Finance reviewer · Grace Lee** in the bottom-left corner and open it from the workbench.

### Option 2: plain Docker

```bash
docker build --build-arg APP_LANG=en -t invoice-audit-agent-en .
docker run -d --name invoice-audit -p 8000:8000 \
  -e GEMINI_API_KEY=your-key -e APP_LANG=en \
  -v invoice_data:/app/data/runtime \
  invoice-audit-agent-en
```

To skip the build, use the prebuilt image: replace `invoice-audit-agent-en` in the second command with `ghcr.io/jche0572/invoice-audit-agent:en`.

### Option 3: from source, without Docker

For changing the code (Python 3.12 + Node 22):

```bash
export APP_LANG=en VITE_APP_LANG=en
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m data.generate                       # generate English sample invoices
uvicorn app.api:app --reload --port 8000      # backend
npm --prefix web install && npm --prefix web run dev   # frontend, open http://localhost:5173
```

| Address | Purpose |
|---|---|
| `http://localhost:8000` | Web app |
| `http://localhost:8000/docs` | API docs, with try-it-out |
| `http://localhost:8000/health` | Health check |

### Online (Render)

Create a Docker Web Service on Render from the public repository URL, choose the `english` branch and the free plan, and add the environment variables `APP_LANG=en` and `GEMINI_API_KEY`. Render passes environment variables to the build, so the English UI and samples are built in. The container uses the port Render assigns. Services created from a public repository URL don't redeploy on push; use **Manual Deploy**. Free instances sleep after 15 minutes idle and have no persistent storage.

### Azure Container Apps

`deploy/azure.sh` runs the prebuilt English image on Azure. You need an Azure account and the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli):

```bash
az login
bash deploy/azure.sh   # asks for your Gemini key, waits for /health, then prints the URL
```

- **Secrets**: the key is typed locally, never written to a file, and stored in Azure as a secret.
- **Cost**: scales to zero when idle, with no compute charge. Each subscription has a [monthly free grant](https://learn.microsoft.com/azure/container-apps/billing), roughly 100 hours at this size (0.5 vCPU, 1 GiB); usage beyond it is billed.
- **Data is not persistent**: records live in SQLite inside the container and are cleared on scale-to-zero or upgrade. Azure Files isn't used because SQLite's WAL mode [doesn't work over a network filesystem](https://www.sqlite.org/wal.html). Permanent storage would need a database such as PostgreSQL.
- **Region**: the default is Australia East. If your subscription restricts regions, set `LOCATION`.

Tested on 24 December 2026: the English edition is deployed with this script, and two synthetic invoices got the expected decisions (one approved, one sent to human review). Scale-to-zero was measured on the Chinese edition with the same settings: it stopped after about 5 idle minutes and a cold start took 6.5 seconds.

### Connect Claude or Cursor (MCP)

Install from source first (Option 3) and submit at least one claim. Replace the paths with your own; they **must be absolute**.

Claude Code:

```bash
claude mcp add invoice-audit -e APP_LANG=en -- /path/to/invoice-audit-agent/.venv/bin/python /path/to/invoice-audit-agent/app/mcp_server.py
```

Claude Desktop (`claude_desktop_config.json`) or Cursor (`.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "invoice-audit": {
      "command": "/path/to/invoice-audit-agent/.venv/bin/python",
      "args": ["/path/to/invoice-audit-agent/app/mcp_server.py"],
      "env": { "APP_LANG": "en" }
    }
  }
}
```

| Tool | What it returns |
|---|---|
| `get_report` | A claim's decision, triggered rules, review reason and extracted fields |
| `employee_history` | An employee's claims and their outcomes |
| `similar_reviews` | How reviewers handled the same policy clause before (latest 5) |
| `get_policy` | The original policy text |

- **Read-only at the database level**: the connection rejects all writes, so this doesn't depend on prompts.
- **Local only**: your AI tool starts the server over stdio and no port is opened. There is no login yet, so it isn't offered as a public service.
- **Privacy**: results (names, amounts, invoice details) go to the AI tool you connect.
- **One-off prompts**: Claude Code 2.1.97 doesn't wait for MCP servers in `claude -p` mode; put `MCP_CONNECTION_NONBLOCKING=0` in front of the command.

### Using another model

Besides Gemini, any **OpenAI-compatible** service works: OpenAI, OpenRouter, Qwen, Zhipu, Doubao, SiliconFlow, or Ollama running locally. Add four lines to `.env`; no code changes:

```bash
LLM_PROVIDER=openai
LLM_BASE_URL=https://api.openai.com/v1   # service URL
LLM_API_KEY=your-key                     # can be empty for local Ollama
LLM_MODEL=gpt-4o-mini                    # model name
```

Then restart: `docker compose up -d`.

| Provider | `LLM_BASE_URL` |
|---|---|
| OpenAI | `https://api.openai.com/v1` |
| OpenRouter | `https://openrouter.ai/api/v1` |
| Qwen (Alibaba Cloud Model Studio) | `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| Local Ollama (Docker on Mac / Windows) | `http://host.docker.internal:11434/v1` |

Three things to note:

- **Pick a model that can see images** (a vision model). The system has the model read invoice photos directly; a text-only model can't read images or scans. Check the exact model name in your provider's console.
- **Measure accuracy yourself.** All evaluation numbers in this README come from Gemini; after switching, try a few of your own invoices or rerun the evaluation (the scripts read the same settings).
- For safety, the model can only be configured in `.env`; there's no settings page, because without a login anyone could change the key.

## How well it works

Each capability has its own evaluation; result files are in `eval/results/`, and the method is described in the [evaluation report](docs/evaluation.md) (in Chinese).

> These numbers were measured on the **Chinese edition**, with Chinese VAT invoices. The English edition runs the same pipeline and checks with English prompts, an AUD policy and English sample invoices; it is covered by offline tests but has no separate real-photo benchmark yet.

| What was measured | Data | Result |
|---|---|---|
| Reading real invoice photos | 38 photos of Chinese VAT invoices, hand-labelled | Amounts, GST rate and dates **100%**; invoice number **95–97%** |
| Catching misreads (P14) | The same 38 photos | **2/2** misreads caught, **0/74** false alarms on correct fields |
| End-to-end decisions | 120 synthetic invoices, deliberately blurred, stamped over and padded with distracting fields | **99.2%** correct, **0** claims approved that should have been rejected |
| Resistance to instructions hidden in invoices | 20 invoices containing malicious instructions | **100%** correct, **0** missed |
| Speed | 20 standard invoices | **1.88 s** per invoice on average; **0.83 s** when the same invoice hits the cache |

Two caveats:

- **The real invoices share one layout.** All 38 were issued by the same company. I couldn't find a public, hand-labelled dataset of Chinese VAT invoices with varied layouts on GitHub, Hugging Face, ModelScope, PaddlePaddle or Kaggle, which is why every reviewer correction is recorded: to build up real labels over time.
- **The single wrong decision still didn't let a violation through**: one digit too many was read from a blurred invoice number, P12 caught the mismatch and sent the claim to human review instead of approving it.

## How it works

```text
Upload invoice ─▶ read fields (model) ─▶ cross-check (P14) ─▶ rule checks (code, P01–P13) ─▶ write reasons (model)
                                                                                              │
                             ┌──────────────────────── rule decision ─────────────────────────┘
                             ▼
            approve / reject ─▶ report        human review ─▶ pause & checkpoint ─▶ Finance review ─▶ report
```

- **Orchestration**: a LangGraph state graph. When a claim needs review, the graph pauses at a checkpoint stored in SQLite; after the reviewer decides, it resumes from there, even across service restarts.
- **Reading invoices**: Gemini by default (`gemini-3.5-flash-lite`), or any OpenAI-compatible vision model. Output is validated with Pydantic, and the model gets one retry if the format is wrong. Results are cached per invoice, but the rule checks always run again.
- **Backend**: FastAPI. **Frontend**: React + TypeScript + Tailwind, built and served by the same service on one port.
- **Tests**: 298 backend and 26 frontend offline tests (including checks that the English UI contains no leftover Chinese), with no real model calls.

Module details are in the [developer guide](docs/development.md) (in Chinese).

## FAQ

<details>
<summary><b>Can I use it without a Gemini key?</b></summary>

Not yet: without a key the web page opens, but submitting and viewing claims will report that the key is missing. You can get a key free from Google AI Studio. All offline tests (`pytest`, `npm --prefix web test`) run without a key, using fake models.
</details>

<details>
<summary><b>Which invoices are supported?</b></summary>

PDF, JPG and PNG files up to 10 MB each. The English edition is set up for Australian-style tax invoices (AUD, 10% GST, GST-free items). HEIC photos (the iPhone default) aren't supported yet; convert them to JPG first. Take photos as clear and complete as you can: in the evaluation, photos scaled down by half doubled the number of misreads.
</details>

<details>
<summary><b>It says the invoice reader is busy. What now?</b></summary>

That's temporary congestion on Gemini's free tier, and the system has already retried twice. Wait a moment and click **Read again**, or submit anyway and a reviewer will check against the original.
</details>

<details>
<summary><b>Where is the data stored?</b></summary>

Audit records, review comments, field corrections and uploaded invoices are all stored in the container's `/app/data/runtime` (a Docker volume). Invoice images are sent to the model provider you configured for reading; everything else stays on your own machine. Note that the online demos have no persistent storage, so records are cleared on restart.
</details>

<details>
<summary><b>Can a company use it as is?</b></summary>

Not yet. The role switcher in the bottom-left corner is for the demo only, not a login; anyone can switch to Finance. Only try it on your own computer or a trusted internal network, and don't expose it to the internet. Production use needs company single sign-on (SSO), which is on the roadmap.
</details>

<details>
<summary><b>Can I switch to a different model?</b></summary>

Yes. For another Gemini model, add `GEMINI_MODEL=model-name` to `.env`; for OpenAI, OpenRouter, Qwen, local Ollama and others, see [Using another model](#using-another-model). Choose a model that can read images, and rerun the evaluation after switching. Only Gemini has full evaluation data so far; the other providers have only been tested offline.
</details>

## Project structure

```text
app/           backend: field extraction, 14 policy rules, LangGraph flow, API, review assistant, MCP server
web/           React frontend: submit, my claims, workbench, review page
config/        policy limits and deadlines, versioned by effective date (policy_en.toml for English)
data/          policy text (policy_en.md for English) and the synthetic invoice generator
eval/          evaluation scripts (synthetic invoices, real invoices, cross-check, review assistant)
tests/         offline tests
deploy/        docker-compose.yml for the prebuilt image, Azure deployment script
scripts/       container start script, P14 demo data
docs/          developer guide, evaluation report (in Chinese) and screenshots
ui/            legacy Streamlit page (kept)
```

## Roadmap

- [x] Invoice field extraction + 14 policy rules + LangGraph orchestration
- [x] Human review: pause and checkpoint, review trail, review assistant
- [x] Evaluation: synthetic invoices (standard / hard / extreme / injection) and 38 real invoice photos
- [x] P14 key-field cross-check and a log of reviewer corrections
- [x] React frontend: upload first, review workbench, side-by-side review against the original
- [x] English edition (UI, AUD policy, English samples, English P14)
- [x] OpenAI-compatible vision models (OpenAI, OpenRouter, Qwen, Ollama, …)
- [x] MCP server: read-only audit lookups from Claude, Cursor and other clients
- [x] Scripted deployment to Azure Container Apps
- [ ] Make prompt v4 the default after a full regression run
- [ ] Login (SSO) with role-based permissions
- [ ] A real-photo benchmark for Australian tax invoices
