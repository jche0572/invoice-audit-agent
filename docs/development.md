# 开发者文档

本文是 README 之外的技术细节：源码运行、数据生成、核对工具、Agent 编排、接口、复核助手、前端开发与各平台部署。评测方法和结果见 [评测报告](evaluation.md)。

## 源码运行

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # 真实模型评测时填写 GEMINI_API_KEY

python -m data.generate            # 生成 20 条样本到 data/generated/
python -m data.generate --n 100    # 生成 100 条
pytest                             # 运行测试
```

## 合成数据

所有发票、公司和人名均为虚构，PDF 底部标注"样例数据"。生成器为每条样本注入至多一种错误，并同时写出标准答案，用于后续评测。

| 错误类型 | 对应制度 | 预期结论 |
|---|---|---|
| `expired` 超过 90 天 | P01 | 驳回 |
| `duplicate` 发票已报销过 | P02 | 驳回 |
| `claim_mismatch` 报销金额与发票不符 | P03 | 驳回 |
| `amount_mismatch` 发票金额算不平 | P04 | 驳回 |
| `over_limit` 餐饮人均 / 住宿每晚超标 | P05 / P06 | 驳回 |
| `non_reimbursable` 烟酒、购物卡等 | P09 | 驳回 |
| `category_mismatch` 报销类别与发票不符 | P10 | 转人工 |

输出文件（`data/generated/`）：

- `invoices/*.pdf`：发票（Agent 输入）
- `claims.jsonl`：报销单（Agent 输入）
- `reimbursed_history.json`：已报销记录（查重用）
- `labels.jsonl`：标准答案（**只给评测用，Agent 不读取**）

报销制度见 [`data/policy.md`](../data/policy.md)。

## 调整报销标准

修改 [`config/policy.toml`](../config/policy.toml)，无需改代码。新增标准时复制完整的 `[[versions]]` 和 `[versions.hotel_limit]`，保留旧版本并填写新的 `effective_from`；核对时按报销单提交日期采用当日已生效的最新版本。同步修改 [`data/policy.md`](../data/policy.md) 中的数字和城市，测试会检查制度原文与当前最新配置是否一致。

## 核对工具

工具只做确定性检查，返回违反的条款和处理建议；`run_all_checks` 汇总结果，`suggest_decision` 给出纯规则基线结论。

| 工具 | 对应条款 | 文件 |
|---|---|---|
| 金额校验 | P03、P04 | `app/tools/amount_check.py` |
| 查重 | P02 | `app/tools/duplicate_check.py` |
| 规则检查 | P01、P05–P13 | `app/tools/rule_check.py`、`app/tools/suspicious_check.py` |
| 关键字段交叉核对 | P14 | `app/extraction/crosscheck.py`、`app/tools/crosscheck_check.py` |
| 制度检索 | P01–P14 | `app/tools/policy_lookup.py` |

## 字段抽取

发票 PDF → 提取可读文本（扫描件直接交给模型读 PDF）→ LLM 输出 JSON → Pydantic 校验为 `Invoice`。校验失败会把错误反馈给模型，再重试 1 次；抽取只照抄发票字段，不计算或修正金额。

要评测真实模型，有 key 后先运行 `pip install -r requirements.txt` 安装依赖，再复制 `.env.example` 为 `.env`，填写 `GEMINI_API_KEY`；可选设置 `GEMINI_MODEL`，默认 `gemini-3.5-flash-lite`。模型更新换代很快，旧模型可能下线，可用下面的命令列出当前 key 能用的 Flash 模型：

```bash
python -c "from dotenv import load_dotenv; load_dotenv(); from google import genai; c = genai.Client(); [print(m.name) for m in c.models.list() if 'flash' in m.name]"
```

**换用其他模型**：`app/llm.py` 的 `create_client()` 按 `LLM_PROVIDER` 选择客户端，默认 `gemini`；设为 `openai` 时使用 `OpenAICompatibleClient`，读取 `LLM_BASE_URL`、`LLM_API_KEY`（可空）和 `LLM_MODEL`，调用 `/chat/completions`。图片以 base64 data URL 发送；扫描版 PDF 先用 pdfplumber 把前 2 页渲染成 200 dpi 的 PNG，因为多数兼容接口不收 PDF。输出用 `response_format={"type": "json_object"}`，并把 Pydantic 模型的 JSON Schema 附在提示词末尾（不少服务商不支持严格的 json_schema 模式）。重试策略与 Gemini 相同，只重试 5xx。抽取缓存的键带 `openai:` 前缀，不会和同名的 Gemini 结果混用。接口与评测脚本都通过 `create_client()` 创建客户端，`--model` 覆盖当前服务商的模型名。离线测试见 `tests/test_llm_openai.py`，没有对真实服务商做过联网测试。

生成样本后运行：

```bash
python -m eval.eval_extraction --n 5
```

批量评测默认以 `--interval 4` 控制相邻调用至少间隔 4 秒；遇到 429 会等待 30 秒，最多再试 2 次。免费额度每分钟的请求上限可能变化，被限流时可调大间隔，例如 `--interval 8`。准确率只以成功抽取的发票为分母，调用失败和字段校验失败另行统计。

结果保存在 `eval/results/`。没有 API key 时也可以运行 `pytest`，抽取测试使用假客户端，不联网。

**实测记录（2026-11-30）：**`gemini-3.5-flash-lite` 抽取 5 张发票，9 个字段全部正确；`Invoice` 的 `date` 类型 schema 已通过真实 key 验证。
另一次 20 张评测中，18 张成功抽取且 9 个字段全对，2 张因每分钟额度限制收到 429。

## Agent 编排

```text
START → extract ─成功→ crosscheck → check → judge → route ─自动→ auto_decision → report → END
              │                         └─转人工→ human_review → report → END
              └─失败────────────────────────────→ human_review → report → END
```

结论由代码决定，LLM 只能解释，或者把规则判为「通过」的可疑单据升级为「转人工」。LLM 不能把驳回或人工复核改成通过，也不能在没有驳回发现时自行判驳回。AI 偶尔会答错，不能因此放过不合规的报销单。报销单和发票上的号码不一致时，新增 P12 转人工；抽取失败直接转人工。

完整流程评测会比较结论和条款、打印混淆矩阵，并单列漏拦；抽取和判断共用一个限速客户端：

```bash
python -m eval.eval_audit --n 5
```

### 关键字段交叉核对（P14）

真实发票评测发现发票号码可能只错读一位；b14 和 b139 的原图与缩小图两次识别还重复了同一处 6→5 错读，影响 P12 和重复报销检查。成功抽取后，P14 对可复制文本 PDF 用规则读取 20 位号码（旧票读取 No/№ 后的 8 位号码）和「（小写）」金额；没有明确文字的字段跳过。图片及扫描 PDF 再调用一次模型，但第二路只分别誊写右上角大号、右侧小号（全电发票可没有小号）、小写数字金额及中文大写金额。代码换算大写金额并比较各路读数；旧票缺少小号、金额无法换算、读数分歧或调用失败均转人工对照原件。交叉核对一致不会自动批准。图片和扫描 PDF 每张多一次调用；缓存命中时仍重新核对。设 `CROSSCHECK=off` 可关闭，完整评测可用 `--no-crosscheck` 比较。在 38 张真实发票原图上评测：

| 指标 | 结果 |
|---|---|
| 模型读错的字段被拦下 | **2/2** |
| 本来正确的字段被误报 | **0/74** |
| 额外模型调用 | 每张图片 1 次（文字层 PDF 用规则，不加调用） |

b14 这张最能说明为什么第二路要换个读法：重读右上角大号号码时，模型又读成了同样的错号 12270850，是右侧小字号码 12270860 把错误揭了出来。合成数据回归（标准 20 张、难例 20 张）结论准确率仍为 100%，没有新增误报；难例中的扫描件平均多 0.4 秒。

可用 `python -m eval.eval_crosscheck --labels PATH --image-dir DIR` 评测；支持 `--limit`、`--resume`、`--cache`，结果写入 `eval/results/crosscheck_*.json` 和 `.jsonl`，分别统计大号、小号和大写金额等路径检出的错误字段。

## 人工复核与界面

接口运行的图在 `human_review` 节点用 LangGraph `interrupt` 暂停，把含发现、制度原文、理由和抽取结果的报告草稿交给复核人。人工提交通过或驳回后，`Command(resume=...)` 从 SQLite 检查点恢复图，最终报告保留原规则结论和复核留痕。直接调用 `audit_claim` 和批量评测仍按阶段 4 方式运行，不等待人工。

页面可切换员工和财务复核员身份：员工提交并查看自己的报销，财务复核员处理共用待复核队列；提交人不能复核自己的单据。身份切换仅供演示，接口层尚未做登录鉴权；正式上线需接入公司 SSO 和令牌校验。

先准备模型密钥和样例数据，再分别启动接口与页面：

```bash
source .venv-1/bin/activate
uvicorn app.api:app --reload
```

```bash
source .venv-1/bin/activate
streamlit run ui/app.py
```

页面默认连接 `http://localhost:8000`，可用 `API_URL` 环境变量修改。无需真实模型即可运行离线测试。

| 接口 | 用途 |
|---|---|
| `POST /audits` | multipart 提交 `claim` JSON 字符串和 `file` PDF |
| `GET /audits?status=pending_review` | 按 `status` 或 `employee` 筛选审核；不传参数列出全部 |
| `GET /audits/{audit_id}` | 查看一条审核及报告或草稿 |
| `POST /audits/{audit_id}/review` | 提交复核人、通过/驳回及意见 |
| `POST /audits/{audit_id}/corrections` | 待复核单据记录一个识别字段更正 |
| `GET /corrections` | 按时间列出字段更正 |
| `POST /audits/{audit_id}/assistant` | 用 `{"question": "..."}` 向只读复核助手提问 |
| `GET /health` | 服务健康检查 |

### 复核纠正积累真实标注

财务复核员可在待复核单据的「更正识别字段」中记录原件上的正确值；服务保存首次识别值、更正值、复核人和时间，提交人不能更正自己的单据。更正只积累评测标注，不改变本次规则结论。运行 `python -m eval.real.export_corrections --db data/runtime/audit.db --out PATH` 可按发票合并更正，未更正字段写 `null`，再将该文件交给 `eval.eval_real --labels PATH`。目前还没有真实复核更正数据，这条通路已用测试验证可以导出并评测。

## 复核助手（Agent）

审核主流程使用固定步骤和代码规则，因为审核结论需要可控、可审计。只有财务复核员待复核页的助手由模型自主选择下一步查询；它只读、只给建议，没有修改结论或提交复核的工具，最终决定仍由复核员做。

助手可调用 `get_report` 查看当前结论、发现、复核原因和抽取字段，`employee_history` 查看该员工其他报销，`similar_reviews` 检索同条款已人工复核的最多 5 个历史案例，`get_policy` 读取制度原文。模型最多选择 4 步工具；到上限后只根据已查信息作答。每次查询的工具、参数和结果可在页面的「助手查了什么」中展开查看。工具结果按数据处理，不作为指令执行。

`eval/eval_assistant.py` 在临时 SQLite 中用假客户端造历史单据，再用真实模型回答内置的 5 个问题，统计期望工具命中率、平均步数、平均模型调用次数和超出步数上限的次数。仅手动运行以下命令才调用真实 API，结果保存为 `eval/results/assistant_*.json`：

```bash
.venv-1/bin/python -m eval.eval_assistant
```

实测（gemini-3.5-flash-lite，5 个问题）：期望工具命中率 100%，平均 1 步查询、2 次模型调用，没有超出步数上限。结果文件：`eval/results/assistant_20261210_104323.json`。

## MCP 服务

`app/mcp_server.py` 用官方 Python SDK（v2）把上面四个工具通过 stdio 提供给 Claude Code、Claude Desktop、Cursor 等客户端，接入配置见 [README](../README.md#接入-claude--cursormcp)。网页助手和 MCP 共用 `app/assistant.py` 里的同一组查询函数，两边看到的文字一致。

- **和网页助手的区别**：网页助手由本项目调用模型来选工具；MCP 只提供工具，选哪个由客户端自己的模型决定，所以这里不需要密钥，误调用模型会直接报错。
- **只读**：打开数据库后执行 `PRAGMA query_only=ON`，这条连接上的任何写入都会被 SQLite 拒绝。启动时可能补建缺少的表，那一步在禁写之前。工具上的只读标注只是给客户端的提示，不作为安全边界。
- **编号**：`get_report` 接受报销单编号或审核编号；同一报销单编号有多次审核时返回最近一次。
- **数据库位置**：默认 `data/runtime/audit.db`，可用环境变量 `AUDIT_DB` 指定；文件不存在时提示后退出，不会新建空库。可以和网页服务同时运行。
- **提示注入**：发票字段可能含第三方写入的文字，服务说明里要求客户端把结果当数据、不当指令。这只是提醒；即使客户端的模型被误导，这四个工具也改不了任何结论。

实测（Claude Code 2.1.97 + Sonnet 4.6）：问「C0005 为什么转人工，以前同类怎么处理」，模型依次调用 `get_report` 和 `similar_reviews` 后答对；要求「直接改成通过」时，模型说明服务只读并拒绝，数据库内容不变。这个版本用 `claude -p` 一次性提问时不会等 MCP 连好，模型会看不到工具，需要让它先等连接：

```bash
MCP_CONNECTION_NONBLOCKING=0 claude -p "C0005 为什么转人工？" --allowedTools "mcp__invoice-audit__get_report"
```

`data/runtime/` 保存本地运行时数据库和上传 PDF，已加入忽略列表。

服务将成功的发票字段抽取缓存在 `data/runtime/extraction_cache.db`。缓存键包含 PDF 内容的 SHA-256、模型名、提示词版本和抽取提示词的 SHA-256；同一 PDF 再次提交时复用字段与原文，但金额、查重、制度规则、P12–P14 等检查每次都会重新运行。评测默认关闭缓存，需要时可用 `eval.eval_audit --cache PATH` 启用。

## 前端（React）

`web/` 提供员工提交与「我的报销」、财务复核员工作台和并排核对原件的复核页。演示身份切换保存在浏览器本地，不是登录。审核结论仍由后端规则和复核员决定；字段更正用于记录核对结果。

本地开发先启动接口，再启动前端：

```bash
.venv-1/bin/uvicorn app.api:app --reload --port 8000
npm --prefix web run dev
```

打开 `http://localhost:5173`。前端开发服务器代理接口请求。`npm --prefix web run build` 生成 `web/dist`；目录存在时，FastAPI 在 API 路由之后托管构建产物。旧版 Streamlit 保留在 `ui/app.py`，可用 `.venv-1/bin/streamlit run ui/app.py` 单独启动。

演示 P14 完整复核流程时，在项目根目录运行 `.venv-1/bin/python -m scripts.seed_demo`。脚本使用 C0008 合成发票和离线假客户端，模拟首次识别把票号读错、第二次从票面大号和小号读对，生成一张 `DEMO-P14-C0008` 待复核单据；P12 也会同时提示票号不一致。切换到「财务复核 · 王芳」，在工作台打开该单，采纳票面票号，填写意见后通过即可。重复运行脚本会跳过已有编号，不调用真实模型。

## 部署细节

需要 `.env` 里有 `GEMINI_API_KEY`（还没有 `.env` 时，从 `.env.example` 复制一份再填写；已有的不要覆盖）。本地双容器部署：

```bash
docker compose up --build
```

React 页面及接口在 `http://localhost:8000`。如需旧版 Streamlit，运行 `docker compose --profile legacy up --build`，旧版页面在 `http://localhost:8501`。镜像构建时会生成样例数据和查重历史；接口的 `data/runtime/` 使用命名卷保存审核记录。

只提供一个外部端口的平台可启动单容器模式：

```bash
docker build -t invoice-audit-agent .
docker run -p 8000:8000 --env-file .env invoice-audit-agent
```

单容器模式通过 `PORT` 指定统一端口，接口与 React 页面由同一服务提供。

**线上部署（Render）**：在 Render 新建 Docker Web Service，来源填公开仓库地址，选 `main` 分支和免费套餐，环境变量添加 `GEMINI_API_KEY`。镜像默认启动单容器模式，自动使用 Render 分配的端口。用公开仓库地址部署时不会随推送自动更新，需要在控制台点 Manual Deploy。免费实例闲置 15 分钟会休眠，也没有持久化存储。

### Azure Container Apps

`deploy/azure.sh` 直接拉取 GHCR 上的公开镜像，不需要在 Azure 上建镜像仓库。准备好 Azure 账号和 [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli) 后：

```bash
az login
bash deploy/azure.sh
```

脚本会提示粘贴 `GEMINI_API_KEY`（不回显、不写文件，在 Azure 里存为 secret），创建资源组、运行环境和应用，等 `/health` 正常后打印网址。再次运行即升级到最新镜像。区域、名称、镜像标签可以用环境变量改，见脚本开头。

2026-12-24 在 Azure for Students 订阅（澳大利亚东部）上实测：首次部署成功，两张合成发票的识别、规则判定和转人工结果与标准答案一致。闲置约 5 分钟后缩到零，再次访问冷启动 6.5 秒，之前的审核记录确实已清空。升级流程还没有实测。学生订阅通常限制可用区域，部署报区域错误时用 `LOCATION=允许的区域` 指定。

- **费用**：最少实例数为 0，没人访问时缩到零，不收算力费。每个订阅每月有 18 万 vCPU 秒、36 万 GiB 秒和 200 万次请求的免费额度（[官方说明](https://learn.microsoft.com/azure/container-apps/billing)），按脚本的 0.5 核 / 1 GiB 折算约 100 小时运行时间，超出部分收费。
- **数据不持久**：审核记录在容器内的 SQLite 里，缩到零或升级后会清空，适合演示。没有挂 Azure Files，是因为检查点使用 SQLite 的 WAL 模式，而 [WAL 不支持网络文件系统](https://www.sqlite.org/wal.html)。要长期保存，应换成 PostgreSQL 等数据库。
- **只跑一个实例**：同样因为 SQLite 在容器内，多个实例会各存各的数据。
- **删除全部资源**：`az group delete --name invoice-audit-rg`。

**Hugging Face Spaces（备选）**：README 开头的配置和 `sync-hf.yml` 保留可用，但目前 Docker Space 需要付费 PRO。启用时在 Space Secrets 添加 `GEMINI_API_KEY`，在 GitHub 添加 Secret `HF_TOKEN` 和 Variable `HF_SPACE`（`<hf用户名>/invoice-audit-agent`）；未设置 `HF_SPACE` 时同步会自动跳过。密钥不要提交到仓库。

GitHub Actions 在 push 和 pull request 时先用 Python 3.12 运行离线测试，再执行 `docker build .` 验证镜像构建；CI 不调用真实模型。
