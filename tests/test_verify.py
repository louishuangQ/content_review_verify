"""自校验（第二阶段）单元测试 - 使用注入的 mock callable，不发起真实网络请求。"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.verify import VerifyChecker, build_verify_prompt, parse_verify_json
from app.models import (
    ChecklistItem,
    Severity,
    FixMethod,
    VerifyResult,
)


# ===== Prompt 构建测试 =====

def test_prompt_includes_checklist_items():
    """复审 prompt 必须包含初审 checklist 项，供 LLM 逐条复核。"""
    items = [_cli("R-001", "spelling", "NEMA")]
    msgs = build_verify_prompt("some doc text", [it.model_dump() for it in items])
    user_text = msgs[1]["content"]
    assert "R-001" in user_text
    assert "NEMA" in user_text
    assert "复审" in user_text


def test_prompt_requires_verdict_for_every_id():
    """prompt 必须明确要求对每条 id 给出结论，不得遗漏。"""
    items = [_cli("R-001", "spelling", "NEMA"), _cli("L-001", "llm", "GPS")]
    msgs = build_verify_prompt("text", [it.model_dump() for it in items])
    user_text = msgs[1]["content"]
    assert "R-001" in user_text and "L-001" in user_text
    assert "每一条" in user_text or "不得遗漏" in user_text


def test_prompt_truncates_long_text():
    """超长文档应被截断并提示。"""
    long_text = "x" * 20000
    items = [_cli("R-001", "spelling", "x")]
    msgs = build_verify_prompt(long_text, [it.model_dump() for it in items])
    assert "被截断" in msgs[1]["content"]


def test_prompt_defines_pass_fail_semantics():
    """prompt 必须定义 pass/fail 语义。"""
    msgs = build_verify_prompt("text", [])
    user_text = msgs[1]["content"]
    assert "verify_result=pass" in user_text
    assert "verify_result=fail" in user_text
    assert "new_items" in user_text


# ===== JSON 解析测试 =====

def test_parse_verify_json_plain():
    raw = json.dumps({
        "verifications": [
            {"id": "R-001", "verify_result": "pass", "verify_note": "问题存在"}
        ],
        "new_items": [
            {"category": "语法", "severity": "high", "location": "line 5",
             "original": "x", "description": "d", "suggestion": "s",
             "fix_method": "manual", "confidence": 0.8}
        ],
    })
    vs, ns = parse_verify_json(raw)
    assert len(vs) == 1
    assert vs[0]["id"] == "R-001"
    assert len(ns) == 1
    assert ns[0]["category"] == "语法"


def test_parse_verify_json_fenced():
    """LLM 可能用 ```json 包裹，必须能剥离。"""
    raw = '```json\n{"verifications": [{"id": "R-001", "verify_result": "fail", "verify_note": "误报"}], "new_items": []}\n```'
    vs, ns = parse_verify_json(raw)
    assert len(vs) == 1
    assert vs[0]["verify_result"] == "fail"
    assert ns == []


def test_parse_verify_json_empty():
    assert parse_verify_json('{"verifications": [], "new_items": []}') == ([], [])
    assert parse_verify_json('') == ([], [])


def test_parse_verify_json_malformed():
    """格式异常时返回 ([], []) 而非抛异常。"""
    assert parse_verify_json("not json at all") == ([], [])
    assert parse_verify_json("{broken") == ([], [])


# ===== VerifyChecker 测试（注入 mock callable） =====

def _mock_response(verifications, new_items=None):
    return json.dumps({
        "verifications": verifications,
        "new_items": new_items or [],
    })


def _cli(cid, category, original="x", source="rule", severity=Severity.high):
    """构造 ChecklistItem。"""
    return ChecklistItem(
        id=cid, checked=False, category=category, source=source,
        severity=severity, description=f"desc_{cid}", location="line 1",
        original=original, suggestion="fix", fix_method=FixMethod.replace,
        confidence=1.0,
    )


def test_verify_pass_item_keeps_initial_fields():
    """复审 pass 的项应保持初审全部字段不变，仅追加复审字段。"""
    items = [_cli("R-001", "spelling", "NEMA")]
    mock = _mock_response([{"id": "R-001", "verify_result": "pass",
                            "verify_note": "拼写错误确实存在"}])
    checker = VerifyChecker(llm_callable=lambda m: mock)
    by_id, new_items = checker.verify("NEMA is wrong", items)
    assert "R-001" in by_id
    assert by_id["R-001"]["verify_result"] == VerifyResult.passed

    verified = VerifyChecker.to_verified_checklist(items, by_id, new_items)
    assert len(verified) == 1
    it = verified[0]
    # 初审字段不变
    assert it.id == "R-001"
    assert it.category == "spelling"
    assert it.original == "NEMA"
    assert it.source == "rule"
    # 追加复审字段
    assert it.verify_result == VerifyResult.passed
    assert it.verify_is_new is False
    assert "拼写错误确实存在" in it.verify_note


def test_verify_fail_item_marks_false_positive():
    """复审 fail 的项应标记为误报。"""
    items = [_cli("R-001", "spelling", "NEMA")]
    mock = _mock_response([{"id": "R-001", "verify_result": "fail",
                            "verify_note": "原文无此问题"}])
    checker = VerifyChecker(llm_callable=lambda m: mock)
    by_id, new_items = checker.verify("no such issue here", items)
    verified = VerifyChecker.to_verified_checklist(items, by_id, new_items)
    assert verified[0].verify_result == VerifyResult.failed
    assert verified[0].verify_is_new is False


def test_verify_new_item_marked_na_and_n_a_id():
    """新增项应标记 verify_result=na、id=N/A、verify_is_new=True。"""
    items = [_cli("R-001", "spelling", "NEMA")]
    new = [{"category": "逻辑一致性", "severity": "medium", "location": "line 8",
            "original": "voltage is 5V", "description": "应为 3.3V",
            "suggestion": "voltage is 3.3V", "fix_method": "replace",
            "confidence": 0.7}]
    mock = _mock_response([{"id": "R-001", "verify_result": "pass",
                            "verify_note": "ok"}], new)
    checker = VerifyChecker(llm_callable=lambda m: mock)
    by_id, new_items = checker.verify("text", items)
    verified = VerifyChecker.to_verified_checklist(items, by_id, new_items)
    assert len(verified) == 2
    new_item = [v for v in verified if v.verify_is_new]
    assert len(new_item) == 1
    ni = new_item[0]
    assert ni.id == "N/A"
    assert ni.verify_result == VerifyResult.not_applicable
    assert ni.source == "llm"
    assert ni.original == "voltage is 5V"
    assert ni.category == "logical_consistency"


def test_verify_uncovered_item_defaults_pass():
    """LLM 未给出结论的项应默认 pass（保持初审结果）。"""
    items = [_cli("R-001", "spelling", "NEMA"), _cli("R-002", "format", "<title>")]
    # 只复核了 R-001，漏了 R-002
    mock = _mock_response([{"id": "R-001", "verify_result": "pass", "verify_note": "ok"}])
    checker = VerifyChecker(llm_callable=lambda m: mock)
    by_id, new_items = checker.verify("text", items)
    verified = VerifyChecker.to_verified_checklist(items, by_id, new_items)
    r002 = [v for v in verified if v.id == "R-002"][0]
    assert r002.verify_result == VerifyResult.passed
    assert "默认保持初审结果" in r002.verify_note


def test_verify_disabled_returns_empty():
    """未启用时（无 callable、走真实路径）应返回空复核，不抛异常。"""
    env_backup = {k: os.environ.pop(k, None) for k in [
        "LLM_ENABLED", "LLM_API_KEY"]}
    try:
        checker = VerifyChecker()
        by_id, new_items = checker.verify("text", [_cli("R-001", "spelling")])
        assert by_id == {}
        assert new_items == []
    finally:
        for k, v in env_backup.items():
            if v is not None:
                os.environ[k] = v


def test_verify_call_failure_propagates():
    """LLM 调用抛异常时向上传播，由上层（main.py）捕获并记录错误。"""
    def boom(messages):
        raise RuntimeError("network down")
    checker = VerifyChecker(llm_callable=boom)
    with pytest.raises(RuntimeError):
        checker.verify("text", [_cli("R-001", "spelling")])


def test_verify_normalizes_invalid_result():
    """非法 verify_result 应归一化为 pass（保持初审）。"""
    items = [_cli("R-001", "spelling", "NEMA")]
    mock = _mock_response([{"id": "R-001", "verify_result": "nonsense",
                            "verify_note": "x"}])
    checker = VerifyChecker(llm_callable=lambda m: mock)
    by_id, new_items = checker.verify("text", items)
    assert by_id["R-001"]["verify_result"] == VerifyResult.passed


def test_verify_empty_checklist():
    """空 checklist 应正常调用并返回空。"""
    mock = _mock_response([], [])
    checker = VerifyChecker(llm_callable=lambda m: mock)
    by_id, new_items = checker.verify("text", [])
    assert by_id == {}
    verified = VerifyChecker.to_verified_checklist([], by_id, new_items)
    assert verified == []
