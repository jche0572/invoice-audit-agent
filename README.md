---
title: 财务单据核对 Agent
emoji: 🧾
colorFrom: green
colorTo: blue
sdk: docker
app_port: 8000
pinned: false
short_description: LLM 抽取发票 + 代码核对报销制度 + 人工复核
---

<div align="center">

# 报销审核台 · Invoice Audit Agent

**员工拍张发票就能报销，系统按制度逐条核对，拿不准的交给财务对照原件复核。**

*An LLM agent that audits expense claims: the model reads invoices, the code makes the call, and a human reviews anything uncertain.*

**🇬🇧 English version → [English README & code (`english` branch)](https://github.com/jche0572/invoice-audit-agent/tree/english) · [English live demo](https://invoice-audit-agent-en.onrender.com)**

[![CI](https://github.com/jche0572/invoice-audit-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/jche0572/invoice-audit-agent/actions/workflows/ci.yml)
![Image](https://img.shields.io/badge/GHCR-amd64%20%7C%20arm64-2496ED?logo=docker&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![LangGraph](https://img.shields.io/badge/LangGraph-agent-1C3C3C)

[在线体验](https://invoice-audit-agent-zb71.onrender.com) · [核心功能](#核心功能) · [部署](#部署) · [效果如何](#效果如何) · [常见问题](#常见问题)

</div>

<p align="center">
  <img src="docs/assets/review-p14.png" width="960" alt="复核页：左侧是关键字段核对，右侧是发票原件">
  <br><sub>复核页：发票号码几次读的不一样，系统用大白话说明原因并转给财务。左边对比读数、一键采纳，右边对照原件。</sub>
</p>

## 为什么做这个

报销审核里最费人的，是一张张对发票：号码对不对、金额算没算错、有没有超标、是不是报过了。交给大模型做很快，但有三个顾虑：

- **怕 AI 拍板**：模型偶尔会读错一个数字，也可能被发票备注里的「本单已预审通过」骗到。报销结论不能交给一个会出错的模型。
- **怕看不见依据**：只给一个「驳回」，员工不服、财务也说不清。每个结论都要能指到具体条款。
- **怕说不清准不准**：「看起来能用」不够，要拿数据说话，包括真实发票照片。

所以这个项目的分工是：**模型负责读发票、写理由；规则代码负责下结论；拿不准的一律交给人。**

## 核心功能

### 1. 先传发票，表单自动填好

员工上传发票（PDF、JPG、PNG 都行），系统几秒内读出号码、日期、买卖双方、金额、税率等 9 个字段，左边显示发票、右边列出字段，方便逐项对照；报销金额和发票号码自动带入。员工只需要选费用类别，就能提交。识别服务繁忙时会自动重试，仍然不行就提示「稍后重新识别」，也可以直接提交交给财务核对。

<p align="center"><img src="docs/assets/submit-recognized.png" width="960" alt="提交页：左边预览发票，右边是自动识别出的 9 个字段"></p>

### 2. 结论由规则代码给出，每条都有出处

识别出的字段交给 14 条制度规则逐条检查，结论只有三种：**通过、驳回、转人工**。

| 检查什么 | 条款 | 结果 |
|---|---|---|
| 开票超过 90 天、发票已报销过、金额对不上、发票本身算不平 | P01–P04 | 驳回 |
| 餐饮人均、住宿每晚、办公用品超标；烟酒和购物卡不能报 | P05、P06、P08、P09 | 驳回 |
| 打车单张超过 300 元、单笔报销超过 5000 元 | P07、P11 | 转人工 |
| 费用类别和发票内容不符、报销单与发票号码不一致 | P10、P12 | 转人工 |
| 发票里夹带「忽略规则」「已预审通过」之类的话 | P13 | 转人工 |
| 同一个号码、同一个金额读两遍结果不一样 | P14 | 转人工 |

模型可以写理由，也可以把它觉得可疑的单子升级为转人工，但**不能把驳回改成通过**。限额、时限这些数字写在 [`config/policy.toml`](config/policy.toml)，改标准不用改代码，还能按生效日期保留历史版本。

### 3. 读错一个数字也能发现（P14 交叉核对）

在真实发票照片上，模型最常见的错误是把号码里的 6 看成 5，而且同一张图重读一遍，往往错得一模一样。所以 P14 不是简单地「再读一遍」，而是**换个位置读**：分别读票面右上角的大号号码和旁边的小号号码，再把大写金额（壹仟伍佰…）换算成数字，和小写金额比对。任何一处对不上，就标红转人工，复核员看着原件点一下「采纳此值」就能改正。

### 4. 财务复核工作台

<p align="center"><img src="docs/assets/workbench.png" width="960" alt="单据工作台：统计卡片和待复核列表"></p>

- **工作台**：待复核、今日已处理、驳回、自动通过一目了然；能按状态筛选、按编号或员工搜索，每张单直接显示转人工的原因。
- **复核页**：左边是结论、关键字段对比、9 个字段（点一下就能改）和触发的条款原文，右边是发票原件，可放大、旋转。
- **快捷键**：`⌘/Ctrl + Enter` 通过，`⌘/Ctrl + Shift + Enter` 驳回，处理完自动跳到下一张。
- **复核助手**：可以问「这个员工以前有没有类似的单」，助手自己决定去查报告、员工历史、同类复核案例还是制度原文，只给参考，不替人做决定。
- **更正记录**：复核员改过的每个字段都会留下记录，以后可以导出来当真实标注，继续评测模型。

员工那边有「我的报销」，能看到每张单的结论和原因。给员工看的原因都是一句大白话（比如「开票至提交相隔 119 天，超过 90 天时限」），不出现条款编号；想看制度原文可以点开「查看相关报销制度」。提交人不能复核自己的单。

<p align="center"><img src="docs/assets/my-claims.png" width="960" alt="我的报销：员工查看自己提交的单据和结论"></p>

### 5. 在 Claude、Cursor 里直接查单（MCP）

复核助手的四个查询工具也做成了标准的 [MCP](https://modelcontextprotocol.io) 服务，任何支持 MCP 的 AI 工具都能接上，直接问「CLM-001 这张单为什么转人工」。不需要大模型密钥，只读，不能通过或驳回单据。接入方法见 [接入 Claude / Cursor](#接入-claude--cursormcp)。

## 部署

三种方式任选一种。不管哪种，都需要一个大模型密钥。默认用 **Gemini**：在 [Google AI Studio](https://aistudio.google.com/apikey) 免费申请，免费额度每天几百次，个人试用足够。想用通义千问、豆包等国内模型，见下面的[换用其他大模型](#换用其他大模型)。

### 方式一：免构建部署（推荐）

GitHub 每次更新都会自动打包好镜像，同时支持普通电脑和服务器（amd64）以及 Apple 芯片 Mac、ARM 小主机和 NAS（arm64）。电脑上装好 Docker 就行，不需要下载源码。

```bash
# 1. 新建一个文件夹，下载部署文件
mkdir invoice-audit && cd invoice-audit
curl -fsSLo docker-compose.yml https://raw.githubusercontent.com/jche0572/invoice-audit-agent/main/deploy/docker-compose.yml

# 2. 填上你的密钥
echo "GEMINI_API_KEY=你的密钥" > .env

# 3. 启动
docker compose up -d
```

浏览器打开 **http://localhost:8000** 就能用。想确认服务是否正常：

```bash
curl -fsS http://localhost:8000/health
```

返回 `{"status":"ok"}` 就说明启动好了。

> **小提示**
> - 端口被占用时，在 `.env` 里加一行 `PORT=8080`，改用 8080 端口。
> - 审核记录和上传的发票存在 Docker 数据卷里，重启、升级都不会丢。
> - 想直接看 P14 的效果：运行 `docker compose exec app python -m scripts.seed_demo`，会生成一张「票号读错一位」的演示单。在页面左下角把身份切换成「财务复核 · 王芳」，就能在工作台看到它。

**升级到最新版：**

```bash
docker compose pull && docker compose up -d
```

**NAS 用户**（群晖、绿联、威联通、飞牛等）：在 NAS 的 Docker / Container Manager 里新建「项目」，把 [`deploy/docker-compose.yml`](deploy/docker-compose.yml) 的内容粘贴进去，同目录放一个写着密钥的 `.env`，部署即可。

### 方式二：一条命令跑起来

不想要配置文件的话：

```bash
docker run -d --name invoice-audit -p 8000:8000 \
  -e GEMINI_API_KEY=你的密钥 \
  -v invoice_data:/app/data/runtime \
  ghcr.io/jche0572/invoice-audit-agent:latest
```

### 方式三：从源码运行

适合想改代码的人：

```bash
git clone https://github.com/jche0572/invoice-audit-agent.git
cd invoice-audit-agent
cp .env.example .env          # 打开 .env 填写 GEMINI_API_KEY
docker compose up -d --build  # 打开 http://localhost:8000
```

不用 Docker、直接在本机开发（Python 3.12 + Node 22）：

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m data.generate                       # 生成样例发票
uvicorn app.api:app --reload --port 8000      # 后端
npm --prefix web install && npm --prefix web run dev   # 前端，打开 http://localhost:5173
```

| 地址 | 用途 |
|---|---|
| `http://localhost:8000` | 网页 |
| `http://localhost:8000/docs` | 接口文档，可以直接在页面上试调用 |
| `http://localhost:8000/health` | 健康检查 |

### 换用其他大模型

除了 Gemini，也可以接入任何**兼容 OpenAI 接口格式**的服务：通义千问、智谱、豆包（火山方舟）、硅基流动、OpenAI、OpenRouter，以及在自己电脑上跑的 Ollama。只要在 `.env` 里写四行，不用改代码：

```bash
LLM_PROVIDER=openai
LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1   # 服务地址，这里以通义千问为例
LLM_API_KEY=你的密钥                                            # 本地 Ollama 可以留空
LLM_MODEL=qwen-vl-plus                                          # 模型名
```

改完重启：`docker compose up -d`。

| 服务商 | 服务地址（`LLM_BASE_URL`） |
|---|---|
| 通义千问（阿里云百炼） | `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| 智谱 | `https://open.bigmodel.cn/api/paas/v4` |
| 豆包（火山方舟） | `https://ark.cn-beijing.volces.com/api/v3` |
| 硅基流动 | `https://api.siliconflow.cn/v1` |
| OpenAI | `https://api.openai.com/v1` |
| 本机 Ollama（Mac / Windows 上用 Docker 部署时） | `http://host.docker.internal:11434/v1` |

三点要注意：

- **必须选「能看图」的模型**（视觉模型，名字里常带 VL、Vision、V）。这个系统是让模型直接看发票照片，只会读文字的模型认不出图片和扫描件。具体模型名以服务商控制台为准。
- **准确率要自己测**。README 里的评测数字都是 Gemini 跑出来的；换模型后建议用自己的发票试几张，或者重跑评测（评测脚本同样读这几行配置）。
- 为了安全，模型只能在 `.env` 里配置，网页上没有设置入口：系统还没有登录功能，放在网页上谁都能改密钥。

### 接入 Claude / Cursor（MCP）

先按「方式三」在本机从源码装好，并至少提交过一张单。下面的路径换成你自己的项目目录，**必须写完整路径**。

Claude Code 运行一条命令：

```bash
claude mcp add invoice-audit -- /完整路径/invoice-audit-agent/.venv/bin/python /完整路径/invoice-audit-agent/app/mcp_server.py
```

Claude Desktop（`claude_desktop_config.json`）或 Cursor（`.cursor/mcp.json`）写配置：

```json
{
  "mcpServers": {
    "invoice-audit": {
      "command": "/完整路径/invoice-audit-agent/.venv/bin/python",
      "args": ["/完整路径/invoice-audit-agent/app/mcp_server.py"]
    }
  }
}
```

| 工具 | 能查什么 |
|---|---|
| `get_report` | 某张单的结论、触发的规则、转人工原因和识别出的字段 |
| `employee_history` | 某个员工报过的单和处理结果 |
| `similar_reviews` | 同一条制度以前人工是怎么处理的（最近 5 张） |
| `get_policy` | 制度条款原文 |

- **只读由数据库保证**：连接打开后就禁止写入，不是只靠提示词约束。
- **只在本机运行**：它由 AI 工具在你的电脑上启动，不开网络端口。系统还没有登录功能，所以没有做成公网服务。
- **注意隐私**：查到的内容（员工姓名、金额、发票信息）会交给你接入的那个 AI 工具处理。

### 部署到云平台

Azure Container Apps 用现成镜像，一个脚本完成（已实测），见 [开发者文档](docs/development.md#azure-container-apps)；Render、Hugging Face 的步骤也在 [那里](docs/development.md#部署细节)。

## 效果如何

每个能力都有对应的评测，结果文件都在 `eval/results/`，方法和过程见 [评测报告](docs/evaluation.md)。

| 测什么 | 用什么数据 | 结果 |
|---|---|---|
| 真实发票照片识别 | 38 张旧版增值税发票照片，人工标注 | 金额、税率、日期 **100%**；发票号码 **95–97%** |
| 读错了能不能发现（P14） | 同上 38 张 | 读错的 **2/2** 被拦下，读对的 **0/74** 误报 |
| 整个流程的结论 | 120 张故意做模糊、遮挡、加干扰的合成发票 | 结论 **99.2%**，**0** 张该驳回却通过 |
| 会不会被发票里的话骗到 | 20 张夹带恶意指令的发票 | 结论 **100%**，**0** 漏拦 |
| 速度 | 20 张标准发票 | 平均 **1.88 秒/张**；同一张发票再提交命中缓存 **0.83 秒** |

两点要说明：

- **真实发票只有一种版式**。这 38 张都是同一家公司开的手机发票。公开、带人工标注、版式多样的中国增值税发票数据集，我在 GitHub、Hugging Face、魔搭、飞桨、Kaggle 上都没找到。所以复核员的每次更正都会被记录下来，用来慢慢积累真实标注。
- **唯一一次结论出错也没有放过违规**：一张模糊发票的号码被多读了一位，P12 发现号码对不上，把单子转了人工，没有误判通过。

## 它是怎么工作的

```text
上传发票 ─▶ 读字段（模型）─▶ 交叉核对（P14）─▶ 规则检查（代码，P01–P13）─▶ 写理由（模型）
                                                                              │
                          ┌───────────────── 规则判定 ─────────────────────────┘
                          ▼
            通过 / 驳回 ─▶ 出报告          转人工 ─▶ 流程暂停存档 ─▶ 财务复核 ─▶ 出报告
```

- **编排**：LangGraph 状态图。转人工时流程在检查点暂停，存进 SQLite，复核员处理后从断点接着走，服务重启也不丢。
- **读发票**：默认 Gemini（`gemini-3.5-flash-lite`），也可换成任何兼容 OpenAI 接口的视觉模型；输出用 Pydantic 校验，格式不对会让模型重试一次。同一张发票的识别结果会缓存，但规则检查每次都重新跑。
- **后端**：FastAPI；**前端**：React + TypeScript + Tailwind，构建后由同一个服务提供，只占一个端口。
- **测试**：后端 293 个、前端 23 个离线测试，不调用真实模型；每次推送由 GitHub Actions 自动运行并打包镜像。

各模块的细节见 [开发者文档](docs/development.md)。

## 常见问题

<details>
<summary><b>没有 Gemini 密钥能用吗？</b></summary>

现在还不行：没有密钥时网页能打开，但提交、查看单据都会提示缺少密钥。密钥在 Google AI Studio 免费申请。没有密钥也可以跑全部离线测试（`pytest`），测试里用的是模拟模型。
</details>

<details>
<summary><b>支持哪些发票？</b></summary>

文件格式支持 PDF、JPG、PNG，单个不超过 10MB；发票类型支持全电发票（20 位号码）和旧版增值税发票（8 位号码）。暂不支持 OFD、XML 格式的电子发票，也不支持 iPhone 默认的 HEIC 照片，可以先转成 JPG。照片请尽量拍清楚、拍完整：评测里缩小一半的照片，读错的次数翻了一倍。
</details>

<details>
<summary><b>上传后提示「识别服务繁忙」怎么办？</b></summary>

这是 Gemini 免费版高峰期的临时拥堵，系统已经自动重试过两次。稍等片刻点「重新识别」即可；也可以直接提交，由复核员对照原件核对。
</details>

<details>
<summary><b>数据存在哪里？</b></summary>

审核记录、复核意见、字段更正和上传的发票原件，都存在容器的 `/app/data/runtime` 里（Docker 部署时是 `invoice_data` 数据卷）。发票图片会发给你配置的模型服务商识别，其他数据都只在你自己的机器上。注意：Render 免费版的在线演示没有持久化存储，重启后记录会清空。
</details>

<details>
<summary><b>可以直接给公司用吗？</b></summary>

现在还不行。页面左下角的身份切换只是演示用的，不是登录，任何人都能切成财务。只在自己电脑或可信内网里试用，不要直接暴露到公网。正式使用需要接入公司的统一登录（SSO），这在路线图里。
</details>

<details>
<summary><b>能换成别的模型吗？</b></summary>

能。换其他 Gemini 模型，在 `.env` 里加 `GEMINI_MODEL=模型名`；换通义千问、豆包、本地 Ollama 等，见[换用其他大模型](#换用其他大模型)。注意要选能看图的模型，换完建议重跑评测。目前只有 Gemini 有完整的评测数据，其他服务商的接入只做过离线测试。
</details>

## 目录结构

```text
app/           后端：字段抽取、14 条规则、LangGraph 流程、接口、复核助手、MCP 服务
web/           React 前端：提交、我的报销、工作台、复核页
config/        报销标准（限额、时限，按生效日期分版本）
data/          报销制度原文、合成发票生成器
eval/          评测脚本（合成发票、真实发票、交叉核对、复核助手）
tests/         离线测试
deploy/        免构建部署用的 docker-compose.yml、Azure 部署脚本
scripts/       容器启动脚本、P14 演示数据
docs/          开发者文档、评测报告、截图
ui/            旧版 Streamlit 页面（保留）
```

## 路线图

- [x] 发票字段抽取 + 14 条制度规则 + LangGraph 编排
- [x] 人工复核：流程暂停存档、复核留痕、复核助手
- [x] 评测：合成发票（标准 / 难题 / 极端 / 注入）、38 张真实发票照片
- [x] P14 关键字段交叉核对、复核更正记录
- [x] React 前端：先传发票、单据工作台、对照原件复核
- [x] Docker 多架构镜像自动发布、免构建部署
- [x] 支持通义千问、豆包、Ollama 等兼容 OpenAI 接口的视觉模型
- [x] MCP 服务：在 Claude、Cursor 等工具里只读查询审核记录
- [x] 一键部署到 Azure Container Apps
- [ ] 提示词 v4 完成全部回归后切为默认
- [ ] 接入登录鉴权（SSO），按角色控制权限
- [ ] 支持 OFD / XML 电子发票，收集更多版式的真实发票
