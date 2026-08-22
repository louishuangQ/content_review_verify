"""LLM 检查器单元测试 - 使用注入的 mock callable，不发起真实网络请求。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.llm import (
    LLMChecker,
    LLMConfig,
    build_review_prompt,
    parse_llm_json,
)
from app.checklist import to_checklist
from app.models import Severity, FixMethod


# ===== Prompt 构建测试 =====

def test_prompt_includes_rule_findings():
    """LLM prompt 必须包含规则已检出项，以避免重复。"""
    rule_findings = [
        {"category": "spelling", "location": "line 2, col 12",
         "original": "is based Qualcomm", "suggestion": "is based on Qualcomm"},
    ]
    msgs = build_review_prompt("some doc text", rule_findings)
    user_text = msgs[1]["content"]
    assert "is based Qualcomm" in user_text
    assert "规则检查器已检出" in user_text


def test_prompt_includes_all_dimensions():
    """prompt 必须覆盖 8 个审核维度。"""
    msgs = build_review_prompt("text", [])
    user_text = msgs[1]["content"]
    for cn in ["拼写", "语法", "格式", "结构", "内容完整性",
               "逻辑一致性", "术语准确性", "敏感信息"]:
        assert cn in user_text, f"维度 {cn} 未出现在 prompt"


def test_prompt_truncates_long_text():
    """超长文档应被截断并提示。"""
    long_text = "x" * 20000
    msgs = build_review_prompt(long_text, [])
    assert "被截断" in msgs[1]["content"]


# ===== JSON 解析测试 =====

def test_parse_llm_json_plain():
    raw = json.dumps({"issues": [
        {"category": "逻辑一致性", "severity": "high",
         "location": "line 5", "original": "矛盾句",
         "description": "前后矛盾", "suggestion": "修正",
         "fix_method": "manual", "confidence": 0.8}
    ]})
    items = parse_llm_json(raw)
    assert len(items) == 1
    assert items[0]["category"] == "逻辑一致性"


def test_parse_llm_json_fenced():
    """LLM 可能用 ```json 包裹，必须能剥离。"""
    raw = '```json\n{"issues": [{"category":"拼写","severity":"medium","location":"l1","original":"Quetel","description":"拼写错","suggestion":"Quectel","fix_method":"replace","confidence":0.9}]}\n```'
    items = parse_llm_json(raw)
    assert len(items) == 1
    assert items[0]["original"] == "Quetel"


def test_parse_llm_json_empty_issues():
    assert parse_llm_json('{"issues": []}') == []
    assert parse_llm_json('') == []


def test_parse_llm_json_malformed():
    """格式异常时返回空列表而非抛异常。"""
    assert parse_llm_json("not json at all") == []
    assert parse_llm_json("{broken") == []


# ===== LLMChecker 测试（注入 mock callable） =====

def _mock_response(issues):
    return json.dumps({"issues": issues})


def test_llm_checker_with_mock_returns_items():
    issues = [{"category": "术语准确性", "severity": "high",
               "location": "line 3", "original": "the GPS module",
               "description": "应为 GNSS", "suggestion": "the GNSS module",
               "fix_method": "replace", "confidence": 0.9}]
    checker = LLMChecker(llm_callable=lambda m: _mock_response(issues))
    items = checker.check("the GPS module works", [])
    assert len(items) == 1
    assert items[0].checker == "llm"
    assert items[0].type == "terminology_accuracy"
    assert items[0].severity == Severity.high
    assert items[0].confidence == 0.9


def test_llm_checker_dedup_against_rule_findings():
    """LLM 输出的项若与规则检出项 original 相同，应被去重。"""
    rule_findings = [
        {"category": "spelling", "location": "line 2, col 12",
         "original": "is based Qualcomm", "suggestion": "is based on Qualcomm"},
    ]
    issues = [
        # 与规则重复 → 应过滤
        {"category": "语法", "severity": "high", "location": "line 2",
         "original": "is based Qualcomm", "description": "重复项",
         "suggestion": "x", "fix_method": "manual", "confidence": 0.5},
        # 新问题 → 应保留
        {"category": "逻辑一致性", "severity": "medium", "location": "line 8",
         "original": "voltage is 5V", "description": "应为 3.3V",
         "suggestion": "voltage is 3.3V", "fix_method": "replace",
         "confidence": 0.7},
    ]
    checker = LLMChecker(llm_callable=lambda m: _mock_response(issues))
    items = checker.check("text", rule_findings)
    assert len(items) == 1
    assert items[0].original == "voltage is 5V"


def test_llm_checker_disabled_returns_empty():
    """未启用时（无 callable、走真实路径）应返回空，不抛异常。"""
    # 临时清空环境变量，确保 config.enabled=False
    env_backup = {k: os.environ.pop(k, None) for k in [
        "LLM_ENABLED", "LLM_API_KEY"]}
    try:
        checker = LLMChecker()  # 无 callable，走真实路径
        items = checker.check("text", [])
        assert items == []
    finally:
        for k, v in env_backup.items():
            if v is not None:
                os.environ[k] = v


def test_llm_checker_call_failure_propagates():
    """LLM 调用抛异常时向上传播，由上层（_run_llm）捕获并记录错误。"""
    import pytest

    def boom(messages):
        raise RuntimeError("network down")

    checker = LLMChecker(llm_callable=boom)
    with pytest.raises(RuntimeError):
        checker.check("text", [])


def test_llm_checker_normalizes_fields():
    """非法 category/severity/fix_method/confidence 应被归一化而非报错。"""
    issues = [{"category": "未知类别XYZ", "severity": "nonsense",
               "location": "", "original": "x", "description": "d",
               "suggestion": "s", "fix_method": "什么方法",
               "confidence": "not-a-number"}]
    checker = LLMChecker(llm_callable=lambda m: _mock_response(issues))
    items = checker.check("text", [])
    assert len(items) == 1
    assert items[0].severity == Severity.medium  # 非法→默认 medium
    assert items[0].fix_method == FixMethod.manual  # 非法→默认 manual
    assert items[0].confidence == 0.5  # 非法→默认 0.5


def test_llm_checker_empty_issues():
    checker = LLMChecker(llm_callable=lambda m: '{"issues": []}')
    items = checker.check("text", [])
    assert items == []


# ===== Checklist 转换器测试 =====

def _ann(checker, rid, ctype, original="x"):
    from app.models import AnnotationItem
    return AnnotationItem(
        checker=checker, rule_id=rid, rule_name=f"rule_{rid}",
        type=ctype, location="line 1", original=original,
        suggestion="fix", severity=Severity.high,
        fix_method=FixMethod.replace, confidence=1.0, needs_llm_review=False,
    )


def test_checklist_ids_and_sources():
    rule_items = [_ann("spelling", "SP001", "spelling", "NEMA"),
                  _ann("format", "FMT001", "format", "<title>")]
    llm_items = [_ann("llm", "LLM-001", "terminology_accuracy", "GPS")]
    cl = to_checklist(rule_items, llm_items)
    assert cl[0].id == "R-001"
    assert cl[0].source == "rule"
    assert cl[1].id == "R-002"
    assert cl[2].id == "L-001"
    assert cl[2].source == "llm"
    # 规则在前、LLM 在后
    assert cl[2].category == "terminology_accuracy"


def test_checklist_checked_default_false():
    cl = to_checklist([_ann("spelling", "SP001", "spelling")], None)
    assert cl[0].checked is False


def test_checklist_no_llm_items():
    cl = to_checklist([_ann("spelling", "SP001", "spelling")], None)
    assert len(cl) == 1
    assert all(c.source == "rule" for c in cl)


def test_checklist_description_includes_rule_id():
    cl = to_checklist([_ann("spelling", "SP001", "spelling")], None)
    assert "SP001" in cl[0].description
