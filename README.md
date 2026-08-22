# Content Review Verify API

> 版本：v1.0.0 · 独立工程

飞书知识库技术文档内容审核 — 规则引擎 + LLM 查漏补缺 + LLM 自校验（第二阶段）。

## 概述

本工程在「规则引擎（5 个规则化检查器、75 条规则）+ LLM 查漏补缺」基础上，新增 **LLM 自校验（第二阶段）**：针对第一阶段 content-review 输出的 checklist，由 LLM 逐条复核每条审核项描述的问题是否真实存在，并可补充初审遗漏的新增审核项。

- **5 个规则检查器保持不变**（spelling/format/desensitization/structure/grammar）
- **LLM 在规则检查器全部跑完后介入**，把文档原文 + 规则检出结果一并发给 LLM，找出规则未覆盖的问题
- **统一 checklist 输出**：每个审核项作为待确认项（`checked=false`），用户可逐条打勾授权修改
- **LLM 配置由用户掌控**：`config/llm.json` 或环境变量指定 provider/model/api_key/api_base，支持 OpenAI 兼容 API，不硬编码任何密钥
- **向后兼容**：保留 v1 逐项分类输出格式（`output_format=legacy`）

## 架构

```
请求 (text, include_llm, output_format)
    │
    ▼
① 规则检查器全部跑完（5 个，可全选/自选）
    │   └─ 汇总规则检出项 (AnnotationItem 列表)
    ▼
② LLM 查漏补缺（include_llm=true 时）
    │   ├─ build_review_prompt(原文 + 规则检出项)  ← 告知已检出项，避免重复
    │   ├─ LLMClient.chat()  ← OpenAI 兼容接口
    │   └─ parse_llm_json() → 去重规则项 → LLM 新发现项
    ▼
③ 统一 checklist 转换 (to_checklist)
    │   规则项 source=rule (R-001…) + LLM 项 source=llm (L-001…)
    ▼
输出 (按 output_format 裁剪: legacy / checklist / all)
```

## 检查器

| 检查器 | 来源 | 规则数 | 覆盖内容 |
|--------|------|--------|----------|
| spelling | 规则 | 30 | 术语表驱动拼写（NEMA→NMEA, untill→until, Quetel→Quectel 等）|
| format | 规则 | 16 | HTML标签残留、PDF页码、全角引号、AT命令未代码块化 等 |
| desensitization | 规则 | 10 | 客户名/手机号/邮箱/密钥/IP/设备ID 模式匹配 |
| structure | 规则 | 12 | 多H1、跳级、空章节、伪标题、编号段落 等 |
| grammar | 规则 | 7 | 缺be动词、主谓一致、中式英语、冗余表达 等 |
| llm | LLM | — | 查漏补缺：内容完整性/逻辑一致性/术语准确性/敏感信息等规则未覆盖项 |

## 快速开始

> 要求 Python 3.9+（推荐 3.10+，代码用到了 `str | None`、`Literal`、`list[str]` 等现代注解）。

```bash
# 安装依赖
pip install -r requirements.txt

# 启动服务（默认 0.0.0.0:8900）
python run.py

# 运行测试
python run.py --test
```

## LLM 配置

两种方式，**环境变量优先于配置文件**，均不硬编码密钥。

### 方式一：配置文件 `app/config/llm.json`

```json
{
  "enabled": true,
  "provider": "openai",
  "model": "gpt-4o-mini",
  "api_key": "sk-xxxxxxxx",
  "api_base": "https://api.openai.com/v1",
  "max_tokens": 4096,
  "temperature": 0.1,
  "timeout": 60
}
```

### 方式二：环境变量（或 `.env`）

```bash
export LLM_ENABLED=true
export LLM_API_BASE=https://api.openai.com/v1
export LLM_MODEL=gpt-4o-mini
export LLM_API_KEY=sk-xxxxxxxx
export LLM_MAX_TOKENS=4096
export LLM_TEMPERATURE=0.1
export LLM_TIMEOUT=60
```

> ⚠️ 切勿将真实密钥提交到版本库。`config/llm.json` 默认 `enabled=false`、`api_key=""`。

支持任何 OpenAI 兼容接口（如 Azure OpenAI、DeepSeek、Moonshot 等），只需设置 `api_base` 指向对应 `/v1` 根地址。

## API 接口

### 1. 综合审核 `POST /api/v1/review`

```json
// Request
{
  "text": "# EC200A Guide\nThe module is based Qualcomm chipset.",
  "categories": ["spelling", "format", "desensitization", "structure", "grammar"],
  "include_llm": true,
  "output_format": "all"
}
```

| 参数 | 类型 | 必填 | 说明 |
|-|-|-|-|
| text | string | 与 doc_url 二选一 | 待审核的 Markdown/纯文本 |
| doc_url | string | 与 text 二选一 | 飞书文档 URL（记录不自动拉取） |
| categories | string[] | 否 | 启用的规则检查器，默认全部 |
| include_llm | bool | 否 | 是否追加 LLM 查漏补缺，默认 false |
| output_format | enum | 否 | `legacy`/`checklist`/`all`，默认 `all` |

```json
// Response (output_format=all)
{
  "total_issues": 6,
  "by_category": {"spelling": 2, "grammar": 1, "terminology_accuracy": 1, ...},
  "by_severity": {"high": 3, "medium": 3},
  "by_source": {"rule": 4, "llm": 2},
  "annotations": [ ... ],            // v1 逐项标注（legacy/all）
  "checklist": [                      // 统一 checklist（checklist/all）
    {
      "id": "R-001",
      "checked": false,
      "category": "spelling",
      "source": "rule",
      "severity": "high",
      "description": "[SP001] nema_to_nmea",
      "location": "line 1, col 5",
      "original": "NEMA",
      "suggestion": "NMEA",
      "fix_method": "replace",
      "confidence": 1.0
    },
    {
      "id": "L-001",
      "checked": false,
      "category": "terminology_accuracy",
      "source": "llm",
      "severity": "high",
      "description": "应为 GNSS module",
      "location": "line 3",
      "original": "GPS module",
      "suggestion": "GNSS module",
      "fix_method": "replace",
      "confidence": 0.9
    }
  ],
  "checked_categories": ["spelling", "format", "desensitization", "structure", "grammar", "llm"],
  "text_length": 350,
  "elapsed_ms": 120,
  "llm_used": true,
  "llm_error": null
}
```

### 2. 单独调用检查器 `POST /api/v1/review/{checker_name}`

- `spelling` / `format` / `desensitization` / `structure` / `grammar`：单独跑该规则检查器
- `llm`：先跑全部规则检查器，再用 LLM 查漏补缺，返回统一 checklist

### 3. 健康检查 `GET /api/v1/health`

返回检查器列表、规则数、LLM 配置状态（enabled/model/api_base/configured）。

### 4. 检查器列表 `GET /api/v1/categories`

### 5. 交互文档 `GET /docs`（Swagger UI）

## Checklist 待确认项字段

| 字段 | 类型 | 说明 |
|------|------|------|
| id | string | R-001（规则）/ L-001（LLM）|
| checked | bool | 是否已确认，默认 false 待用户授权 |
| category | string | 问题类别 |
| source | enum | rule / llm |
| severity | enum | critical / high / medium / low |
| description | string | 问题说明 |
| location | string | 问题位置 |
| original | string | 原始文本片段 |
| suggestion | string | 修正建议 |
| fix_method | enum | replace / delete / wrap_codeblock / manual / none |
| confidence | float | 置信度 0.0-1.0 |

## LLM Prompt 设计要点

1. **告知已检出项**：把规则检查器检出的问题列表（category/location/original/suggestion）拼进 prompt，明确要求 LLM「不要重复报告这些」
2. **输出同构 JSON**：要求 LLM 输出与规则检查器相同的 issue 结构（category/severity/location/original/description/suggestion/fix_method/confidence），便于合并去重
3. **指定审核维度**：拼写、语法、格式、结构、内容完整性、逻辑一致性、术语准确性、敏感信息
4. **去重**：LLM 返回项若 original 与规则检出项相同则过滤
5. **容错**：LLM 调用失败不阻断规则结果输出，`llm_used=false`、`llm_error` 记录错误

## 项目结构

```
content_review_api/
├── run.py
├── requirements.txt
├── .env.example
├── app/
│   ├── __init__.py
│   ├── main.py                # FastAPI 路由（含 LLM 编排）
│   ├── models.py              # Pydantic 模型（含 ChecklistItem）
│   ├── checklist.py           # 统一 checklist 转换器
│   ├── checkers/              # 5 个规则检查器（v1 不变）
│   │   ├── __init__.py
│   │   ├── base.py
│   │   ├── spelling_checker.py
│   │   ├── format_checker.py
│   │   ├── desensitization_checker.py
│   │   ├── structure_checker.py
│   │   └── grammar_checker.py
│   ├── llm/                   # LLM 查漏补缺
│   │   ├── __init__.py
│   │   ├── config.py          # LLMConfig（配置文件 + 环境变量）
│   │   ├── client.py          # OpenAI 兼容 Chat Completions 客户端
│   │   ├── prompts.py         # prompt 构建 + JSON 解析
│   │   └── checker.py         # LLMChecker（查漏补缺 + 去重）
│   └── config/                # 规则配置（JSON）+ llm.json
│       ├── spelling_rules.json
│       ├── format_rules.json
│       ├── desensitization_rules.json
│       ├── structure_rules.json
│       ├── grammar_rules.json
│       └── llm.json            # LLM 配置（密钥留空，走环境变量）
└── tests/
    ├── test_all.py            # v1 规则测试（32 用例）
    ├── test_llm.py            # LLM 单元测试（mock callable）
    └── test_integration.py    # 端到端集成测试（mock LLMClient.chat）
```

## 测试

```bash
python run.py --test
# 或
python3 -m pytest tests/ -v
```

- **v1 规则测试**（test_all.py）：32 用例，真实标注项验证
- **LLM 单元测试**（test_llm.py）：prompt 构建、JSON 解析、LLMChecker 注入 mock callable、去重、归一化、checklist 转换
- **集成测试**（test_integration.py）：FastAPI TestClient 端到端，monkeypatch `LLMClient.chat` 模拟 LLM 响应，验证 checklist 输出、去重、失败容错

## 性能

- 纯规则审核：<5ms（300 字符样本，5 检查器全开）
- LLM 审核：取决于 LLM 接口响应时间（timeout 默认 60s）



---

# 第二阶段：LLM 自校验

针对第一阶段 content-review 的结构化 checklist 输出，启动**自校验程序**：由 LLM 逐条复核每条审核项描述的问题是否真实存在，确保初审判断正确，并可补充初审遗漏的新增审核项。

**使用场景**：当用户对 AI 审核结果有疑虑时，对第一阶段输出的初审结果逐条复核。

## 设计原则

1. **保持初审结果不变**：仅追加复审字段（`verify_result` / `verify_note` / `verify_is_new`），不改动任何初审字段
2. **LLM 逐条对照原文**：判断审核项描述的问题是否真实存在（pass=问题存在/初审正确；fail=问题不存在/误报）
3. **可新增审核项**：LLM 发现初审遗漏的问题，作为新增项输出（初审字段以 `N/A` 标注）
4. **复用 LLM 配置**：同源 `config/llm.json` 或环境变量，OpenAI 兼容接口，不硬编码密钥
5. **容错不阻断**：LLM 调用失败时记录错误，返回保持初审的空复审结果（全部默认 pass）

## 复审架构

```
请求 (text + 第一阶段 checklist)
    │
    ▼
① VerifyChecker.verify(原文, checklist)
    │   ├─ build_verify_prompt(原文 + 初审项清单)  ← 要求逐条给出 pass/fail
    │   ├─ LLMClient.chat()  ← OpenAI 兼容接口
    │   └─ parse_verify_json() → (verifications_by_id, new_items)
    ▼
② to_verified_checklist(初审项, 复核结论, 新增项)
    │   ├─ 初审项：保持全部字段不变，追加 verify_result/verify_note
    │   ├─ LLM 未覆盖的项：默认 pass + 注明"保持初审结果"
    │   └─ 新增项：初审字段 id=N/A，source=llm，verify_result=na，verify_is_new=True
    ▼
③ 分 4 板块输出
    pass_items / fail_items / new_items / summary
```

## API 接口

### `POST /api/v1/verify` — 自校验

**请求体**：

```json
{
  "text": "# EC25 Quectel NMEA Guide\nThe NMEA output...",
  "doc_url": "https://xxx.feishu.cn/docx/xxx",
  "checklist": [
    {
      "id": "R-001",
      "checked": false,
      "category": "spelling",
      "source": "rule",
      "severity": "high",
      "description": "[SP001] nema_to_nmea",
      "location": "line 1, col 5",
      "original": "NEMA",
      "suggestion": "NMEA",
      "fix_method": "replace",
      "confidence": 1.0
    }
  ]
}
```

- `text`：待复核文档原文（与第一阶段审核同一文档）；`text` 与 `doc_url` 至少提供一个
- `doc_url`：飞书文档 URL（仅作上下文记录，不自动拉取，需预取后用 `text` 传入）
- `checklist`：第一阶段 `/api/v1/review` 输出的 checklist（初审结果）

**响应体**（4 板块）：

```json
{
  "pass_items": [
    {
      "id": "R-001", "checked": false, "category": "spelling",
      "source": "rule", "severity": "high",
      "description": "[SP001] nema_to_nmea", "location": "line 1, col 5",
      "original": "NEMA", "suggestion": "NMEA",
      "fix_method": "replace", "confidence": 1.0,
      "verify_result": "pass",
      "verify_note": "拼写错误确实存在",
      "verify_is_new": false
    }
  ],
  "fail_items": [
    {
      "id": "R-002", "...初审字段不变...",
      "verify_result": "fail",
      "verify_note": "原文无此问题，初审误报",
      "verify_is_new": false
    }
  ],
  "new_items": [
    {
      "id": "N/A", "checked": false, "category": "logical_consistency",
      "source": "llm", "severity": "medium",
      "description": "前文 3.3V，此处矛盾", "location": "line 8",
      "original": "voltage is 5V", "suggestion": "voltage is 3.3V",
      "fix_method": "replace", "confidence": 0.7,
      "verify_result": "na",
      "verify_note": "复审新发现的遗漏问题",
      "verify_is_new": true
    }
  ],
  "summary": {
    "total_initial": 2,
    "pass_count": 1,
    "fail_count": 1,
    "new_count": 1,
    "initial_accuracy": 0.5,
    "llm_used": true,
    "llm_error": null
  },
  "verified_checklist": [ /* pass+fail+new 全部复审项合并清单 */ ],
  "elapsed_ms": 850
}
```

## 复审结果语义

| verify_result | 含义 | 适用项 | 初审字段处理 |
|---------------|------|--------|--------------|
| `pass` | 复审确认问题真实存在（初审正确） | 初审项 | 保持不变 |
| `fail` | 复审确认问题不存在（初审误报） | 初审项 | 保持不变 |
| `na` | 新增项——初审未检出，复审新发现 | 新增项 | 以 `N/A` 标注（id=N/A） |

- `initial_accuracy` = `pass_count` / `total_initial`，衡量第一阶段审核准确率
- LLM 未给出结论的初审项默认 `pass`（保持初审结果）并注明

## 复审 Checklist 字段

继承第一阶段 ChecklistItem 全部字段，追加：

| 字段 | 类型 | 说明 |
|------|------|------|
| verify_result | enum | pass / fail / na |
| verify_note | string | 复审说明 |
| verify_is_new | bool | 是否为复审新增项 |

## 目录结构（自校验新增部分）

```
app/
├── verify/                   # LLM 自校验（第二阶段）
│   ├── __init__.py
│   ├── prompts.py            # 复审 prompt 构建 + JSON 解析
│   └── checker.py            # VerifyChecker（逐条复核 + 新增项 + 合并）
└── ...
tests/
├── test_verify.py            # 自校验单元测试（mock callable）
└── test_verify_integration.py # 自校验端到端集成测试（mock LLMClient.chat）
```

## 测试（自校验新增）

- **自校验单元测试**（test_verify.py，14 用例）：prompt 构建、JSON 解析、VerifyChecker 注入 mock callable、pass/fail/new 分流、未覆盖项默认 pass、归一化、容错
- **自校验集成测试**（test_verify_integration.py，13 用例）：FastAPI TestClient 端到端，monkeypatch `LLMClient.chat`，验证 4 板块输出、初审字段不变、准确率计算、LLM 失败容错、输入校验、健康检查

```bash
python3 -m pytest tests/ -v   # 全部 87 用例通过（v1 32 + LLM 18 + 集成 10 + verify 14 + verify 集成 13）
```
