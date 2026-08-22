"""自校验（第二阶段）端到端集成测试 - 通过 FastAPI TestClient 验证完整复审流程。

使用 monkeypatch 替换 LLMClient.chat，模拟 LLM 响应，不发起真实网络请求。
"""
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.main import app
from app.models import ChecklistItem, Severity, FixMethod


@pytest.fixture
def client():
    return TestClient(app)


def _cli(cid, category, original="x", source="rule", severity=Severity.high):
    return ChecklistItem(
        id=cid, checked=False, category=category, source=source,
        severity=severity, description=f"desc_{cid}", location="line 1",
        original=original, suggestion="fix", fix_method=FixMethod.replace,
        confidence=1.0,
    )


# 模拟 LLM 复审返回
MOCK_VERIFICATIONS = [
    {"id": "R-001", "verify_result": "pass", "verify_note": "拼写错误确实存在"},
    {"id": "R-002", "verify_result": "fail", "verify_note": "原文无此问题，误报"},
]
MOCK_NEW_ITEMS = [
    {
        "category": "逻辑一致性", "severity": "medium", "location": "line 8",
        "original": "voltage is 5V", "description": "前文 3.3V，此处矛盾",
        "suggestion": "voltage is 3.3V", "fix_method": "replace",
        "confidence": 0.7,
    }
]


@pytest.fixture
def llm_enabled(monkeypatch):
    """启用 LLM 并用 mock 替换真实 chat 调用。"""
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_API_BASE", "https://mock.test/v1")
    monkeypatch.setenv("LLM_MODEL", "mock-model")

    import app.llm.client as client_mod

    def fake_chat(self, messages):
        return json.dumps({
            "verifications": MOCK_VERIFICATIONS,
            "new_items": MOCK_NEW_ITEMS,
        })

    monkeypatch.setattr(client_mod.LLMClient, "chat", fake_chat)
    yield


INITIAL_CHECKLIST = [
    _cli("R-001", "spelling", "NEMA"),
    _cli("R-002", "format", "<title>"),
]

SAMPLE_TEXT = (
    "# EC25 Quectel NMEA Configuration Guide\n"
    "The NMEA output can be configured via AT commands.\n"
    "voltage is 5V here.\n"
)


# ===== 正常复审流程 =====

def test_verify_endpoint_returns_4_sections(client, llm_enabled):
    """/api/v1/verify 应返回 4 板块结构。"""
    resp = client.post("/api/v1/verify", json={
        "text": SAMPLE_TEXT,
        "checklist": [c.model_dump() for c in INITIAL_CHECKLIST],
    })
    assert resp.status_code == 200
    body = resp.json()
    for key in ("pass_items", "fail_items", "new_items", "summary",
                "verified_checklist"):
        assert key in body

    assert len(body["pass_items"]) == 1
    assert body["pass_items"][0]["id"] == "R-001"
    assert body["pass_items"][0]["verify_result"] == "pass"
    # 初审字段不变
    assert body["pass_items"][0]["original"] == "NEMA"

    assert len(body["fail_items"]) == 1
    assert body["fail_items"][0]["id"] == "R-002"
    assert body["fail_items"][0]["verify_result"] == "fail"

    assert len(body["new_items"]) == 1
    ni = body["new_items"][0]
    assert ni["id"] == "N/A"
    assert ni["verify_result"] == "na"
    assert ni["verify_is_new"] is True
    assert ni["original"] == "voltage is 5V"


def test_verify_summary_accuracy(client, llm_enabled):
    """summary 应正确计算各板块计数与初审准确率。"""
    resp = client.post("/api/v1/verify", json={
        "text": SAMPLE_TEXT,
        "checklist": [c.model_dump() for c in INITIAL_CHECKLIST],
    })
    body = resp.json()
    s = body["summary"]
    assert s["total_initial"] == 2
    assert s["pass_count"] == 1
    assert s["fail_count"] == 1
    assert s["new_count"] == 1
    assert s["initial_accuracy"] == 0.5  # 1/2
    assert s["llm_used"] is True
    assert s["llm_error"] is None


def test_verify_verified_checklist_order(client, llm_enabled):
    """verified_checklist 应保持初审顺序 + 新增项在后。"""
    resp = client.post("/api/v1/verify", json={
        "text": SAMPLE_TEXT,
        "checklist": [c.model_dump() for c in INITIAL_CHECKLIST],
    })
    body = resp.json()
    vc = body["verified_checklist"]
    assert len(vc) == 3  # 2 初审 + 1 新增
    assert vc[0]["id"] == "R-001"
    assert vc[1]["id"] == "R-002"
    assert vc[2]["id"] == "N/A"  # 新增项在后


def test_verify_keeps_initial_fields_unchanged(client, llm_enabled):
    """复审 pass 项的初审字段应完全保持不变。"""
    resp = client.post("/api/v1/verify", json={
        "text": SAMPLE_TEXT,
        "checklist": [c.model_dump() for c in INITIAL_CHECKLIST],
    })
    body = resp.json()
    pass_item = body["pass_items"][0]
    # 初审字段
    assert pass_item["category"] == "spelling"
    assert pass_item["source"] == "rule"
    assert pass_item["severity"] == "high"
    assert pass_item["description"] == "desc_R-001"
    assert pass_item["location"] == "line 1"
    assert pass_item["original"] == "NEMA"
    assert pass_item["suggestion"] == "fix"
    assert pass_item["fix_method"] == "replace"
    assert pass_item["confidence"] == 1.0
    assert pass_item["checked"] is False
    # 追加复审字段
    assert pass_item["verify_result"] == "pass"
    assert pass_item["verify_is_new"] is False


# ===== LLM 调用失败容错 =====

def test_verify_llm_failure_does_not_block(client, monkeypatch):
    """LLM 调用失败时应不阻断，返回保持初审的空复审结果。"""
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_API_BASE", "https://mock.test/v1")

    import app.llm.client as client_mod

    def boom(self, messages):
        raise RuntimeError("network down")

    monkeypatch.setattr(client_mod.LLMClient, "chat", boom)

    resp = client.post("/api/v1/verify", json={
        "text": SAMPLE_TEXT,
        "checklist": [c.model_dump() for c in INITIAL_CHECKLIST],
    })
    assert resp.status_code == 200
    body = resp.json()
    s = body["summary"]
    assert s["llm_used"] is False
    assert s["llm_error"] is not None
    # 失败兜底：全部初审项默认 pass，无新增
    assert s["pass_count"] == 2
    assert s["fail_count"] == 0
    assert s["new_count"] == 0
    assert body["new_items"] == []


def test_verify_llm_disabled_returns_empty(client, monkeypatch):
    """LLM 未启用时应返回空复审（全部默认 pass），不报错。"""
    monkeypatch.delenv("LLM_ENABLED", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    resp = client.post("/api/v1/verify", json={
        "text": SAMPLE_TEXT,
        "checklist": [c.model_dump() for c in INITIAL_CHECKLIST],
    })
    assert resp.status_code == 200
    body = resp.json()
    s = body["summary"]
    assert s["llm_used"] is False
    assert s["llm_error"] is None
    assert s["pass_count"] == 2
    assert s["new_count"] == 0


# ===== 输入校验 =====

def test_verify_missing_text_and_url(client):
    resp = client.post("/api/v1/verify", json={"checklist": []})
    assert resp.status_code == 400


def test_verify_empty_checklist(client):
    resp = client.post("/api/v1/verify", json={"text": "x", "checklist": []})
    assert resp.status_code == 400


def test_verify_only_doc_url(client):
    resp = client.post("/api/v1/verify", json={
        "doc_url": "https://example.feishu.cn/docx/xxx",
        "checklist": [c.model_dump() for c in INITIAL_CHECKLIST],
    })
    assert resp.status_code == 501


# ===== 健康检查与类别 =====

def test_health_includes_verify(client):
    resp = client.get("/api/v1/health")
    body = resp.json()
    assert "verify" in body["checkers"]
    assert body["verify"]["endpoint"] == "/api/v1/verify"
    assert body["version"] == "1.0.0"


def test_categories_includes_verify(client):
    resp = client.get("/api/v1/categories")
    body = resp.json()
    assert "verify" in body["categories"]
    assert "verify" in body["descriptions"]
