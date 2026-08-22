"""端到端集成测试 - 通过 FastAPI TestClient 验证完整审核流程。

使用 monkeypatch 替换 LLMClient.chat，模拟 LLM 响应，不发起真实网络请求。
"""
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.main import app


@pytest.fixture
def client():
    return TestClient(app)


# 模拟 LLM 返回的问题
MOCK_LLM_ISSUES = [
    {
        "category": "术语准确性",
        "severity": "high",
        "location": "line 1",
        "original": "GPS module",
        "description": "应为 GNSS module",
        "suggestion": "GNSS module",
        "fix_method": "replace",
        "confidence": 0.9,
    },
    {
        "category": "逻辑一致性",
        "severity": "medium",
        "location": "line 3",
        "original": "voltage is 5V",
        "description": "前文写 3.3V，此处矛盾",
        "suggestion": "voltage is 3.3V",
        "fix_method": "replace",
        "confidence": 0.7,
    },
]


@pytest.fixture
def llm_enabled(monkeypatch):
    """启用 LLM 并用 mock 替换真实 chat 调用。"""
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_API_BASE", "https://mock.test/v1")
    monkeypatch.setenv("LLM_MODEL", "mock-model")

    # 替换 LLMClient.chat，返回固定 JSON
    import app.llm.client as client_mod

    def fake_chat(self, messages):
        return json.dumps({"issues": MOCK_LLM_ISSUES})

    monkeypatch.setattr(client_mod.LLMClient, "chat", fake_chat)
    yield


SAMPLE_TEXT = (
    "# EC25 Quectel NMEA Configuration Guide\n"
    "The NMEA output can be configured via AT commands.\n"
    "The module is based Qualcomm chipset.\n"
    "The GPS module provides positioning.\n"
)


# ===== 不带 LLM 的流程 =====

def test_review_rule_only_checklist(client):
    """纯规则审核应输出 checklist 且无 llm 项。"""
    resp = client.post("/api/v1/review", json={
        "text": SAMPLE_TEXT,
        "output_format": "checklist",
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["llm_used"] is False
    assert body["by_source"]["llm"] == 0
    assert body["by_source"]["rule"] > 0
    assert all(c["source"] == "rule" for c in body["checklist"])
    assert all(c["checked"] is False for c in body["checklist"])


def test_review_legacy_format_compat(client):
    """legacy 格式应只输出 annotations，无 checklist。"""
    resp = client.post("/api/v1/review", json={
        "text": SAMPLE_TEXT,
        "output_format": "legacy",
    })
    body = resp.json()
    assert len(body["annotations"]) > 0
    assert body["checklist"] == []


def test_review_all_format(client):
    """all 格式应同时输出 annotations 和 checklist，且数量一致。"""
    resp = client.post("/api/v1/review", json={
        "text": SAMPLE_TEXT,
        "output_format": "all",
    })
    body = resp.json()
    assert len(body["annotations"]) == len(body["checklist"])
    assert body["total_issues"] == len(body["annotations"])


# ===== 带 LLM 的流程 =====

def test_review_with_llm_mocked(client, llm_enabled):
    """include_llm=true 应调用 LLM 并把 llm 项并入 checklist。"""
    resp = client.post("/api/v1/review", json={
        "text": SAMPLE_TEXT,
        "include_llm": True,
        "output_format": "all",
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["llm_used"] is True
    assert body["by_source"]["llm"] == len(MOCK_LLM_ISSUES)
    # checklist 中应有 source=llm 的项
    llm_items = [c for c in body["checklist"] if c["source"] == "llm"]
    assert len(llm_items) == len(MOCK_LLM_ISSUES)
    assert any(c["category"] == "terminology_accuracy" for c in llm_items)
    assert any(c["category"] == "logical_consistency" for c in llm_items)
    # llm 项 id 以 L- 开头
    assert all(c["id"].startswith("L-") for c in llm_items)
    # 规则项 id 以 R- 开头
    rule_items = [c for c in body["checklist"] if c["source"] == "rule"]
    assert all(c["id"].startswith("R-") for c in rule_items)


def test_review_llm_dedup_not_repeating_rules(client, llm_enabled):
    """LLM 返回的项与规则检出项原文相同时应去重。

    本测试中 MOCK_LLM_ISSUES 的 original 与规则检出项不重复，
    故全部保留；验证 llm_issues 计数 = mock 数量。
    """
    resp = client.post("/api/v1/review", json={
        "text": "Configure the NEMA port.\nGPS module here.\n",
        "include_llm": True,
        "output_format": "all",
    })
    body = resp.json()
    assert body["by_source"]["llm"] == len(MOCK_LLM_ISSUES)


def test_review_llm_single_endpoint(client, llm_enabled):
    """/api/v1/review/llm 先跑全部规则再跑 LLM，返回 checklist。"""
    resp = client.post("/api/v1/review/llm", json={"text": SAMPLE_TEXT})
    assert resp.status_code == 200
    body = resp.json()
    assert body["checker"] == "llm"
    assert body["llm_used"] is True
    assert body["rule_issues"] > 0
    assert body["llm_issues"] == len(MOCK_LLM_ISSUES)
    assert len(body["checklist"]) == body["rule_issues"] + body["llm_issues"]


# ===== LLM 调用失败容错 =====

def test_review_llm_failure_does_not_block_rules(client, monkeypatch):
    """LLM 调用失败时规则结果仍应正常输出，llm_used=False。"""
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_API_BASE", "https://mock.test/v1")

    import app.llm.client as client_mod

    def boom(self, messages):
        raise RuntimeError("network down")

    monkeypatch.setattr(client_mod.LLMClient, "chat", boom)

    resp = client.post("/api/v1/review", json={
        "text": SAMPLE_TEXT,
        "include_llm": True,
        "output_format": "all",
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["llm_used"] is False
    assert body["by_source"]["rule"] > 0
    assert body["by_source"]["llm"] == 0
    assert body["llm_error"] is not None
    # checklist 仍有规则项
    assert len(body["checklist"]) == body["by_source"]["rule"]


# ===== 健康检查 =====

def test_health_shows_llm_status(client):
    resp = client.get("/api/v1/health")
    body = resp.json()
    assert "llm" in body["checkers"]
    assert body["llm"]["enabled"] in (True, False)
    assert body["llm"]["model"]


def test_categories_includes_llm(client):
    resp = client.get("/api/v1/categories")
    body = resp.json()
    assert "llm" in body["categories"]
    assert "llm" in body["descriptions"]


# ===== 输入校验 =====

def test_review_missing_text_and_url(client):
    resp = client.post("/api/v1/review", json={})
    assert resp.status_code == 400


def test_review_unknown_checker(client):
    resp = client.post("/api/v1/review", json={
        "text": "x", "categories": ["nonexistent"],
    })
    assert resp.status_code == 400
