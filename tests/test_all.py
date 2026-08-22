"""测试用例 - 使用真实标注项验证"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.checkers import (
    SpellingChecker,
    FormatChecker,
    DesensitizationChecker,
    StructureChecker,
    GrammarChecker,
)

# ===== 真实标注项测试数据（来自 1141 条标注项提炼）=====

SAMPLE_TEXT_SPELLING = """\
# EC25 Quectel NMEA Configuration Guide

The NMEA output can be configured via AT commands.
The module is based Qualcomm chipset.
You can cretae a connection using the attch command.
This exampole shows how to use the Secue connection.
The Ploicy file defines access control.
"""

SAMPLE_TEXT_FORMAT = """\
<title>EC200A SDK Guide</title>

## Introduction

### —— 第1页 ——

The AT+QNVFW command sets the NVRAM parameter.
The log shows "AT+QGNSSRD=\"$GPGGA\" output.
The device IP is 192.168.1.1  and port is 8080.

2. . Check the module status.

Note: Please ensure the SIM card is inserted.
"""

SAMPLE_TEXT_DESENSITIZATION = """\
The customer huaqin requested support for the module.
Contact: 张士宽, phone: 13812345678
Server: 112.31.84.164:8310
Password: GJbMlzZB65
DeviceSecret: xsZyt7mCfZIw9bvnqLpIQDQfJCPtozeG
Customer 思普瑞特 reported an issue.
"""

SAMPLE_TEXT_STRUCTURE = """\
# Document Title

## Section 1

### Subsection 1.1

##### Level 5 heading

## Section 2

# 附件：test.pdf

# Q: How to configure NMEA?
"""

SAMPLE_TEXT_GRAMMAR = """\
The module is based Qualcomm chipset.
which including the following features.
not try to use this command.
Here we recommend you use the AT command.
The configuration,however,does not support this.
"""


# ===== SpellingChecker Tests =====

def test_spelling_nema_to_nmea():
    checker = SpellingChecker()
    results = checker.check("Configure the NEMA port for output.")
    assert any(r.rule_id == "SP001" for r in results), f"NEMA\u2192NMEA not detected: {results}"


def test_spelling_untill_to_until():
    checker = SpellingChecker()
    results = checker.check("Wait untill the module responds.")
    assert any(r.rule_id == "SP002" for r in results), f"untill→until not detected: {results}"


def test_spelling_cretae_to_create():
    checker = SpellingChecker()
    results = checker.check("cretae a new connection")
    assert any(r.rule_id == "SP007" for r in results)


def test_spelling_chinese_typo():
    checker = SpellingChecker()
    results = checker.check("请参靠用户手册")
    assert any(r.rule_id == "SP013" for r in results)


def test_spelling_quetel_to_quectel():
    checker = SpellingChecker()
    results = checker.check("Quetel module")
    assert any(r.rule_id == "SP010" for r in results)


def test_spelling_gnsss_to_gnss():
    checker = SpellingChecker()
    results = checker.check("Enable GNSSS port")
    assert any(r.rule_id == "SP011" for r in results)


def test_spelling_whitelist_aws():
    """测试 AWS 白名单：$aws/things/ 中的 aws 不应被标注"""
    checker = SpellingChecker()
    results = checker.check("Subscribe to $aws/things/thing1")
    # aws 在 $aws/ 上下文中不应被标注
    aws_hits = [r for r in results if r.rule_id == "SP024"]
    assert len(aws_hits) == 0, f"aws in MQTT topic was falsely flagged: {aws_hits}"


def test_spelling_multiple_in_text():
    checker = SpellingChecker()
    results = checker.check(SAMPLE_TEXT_SPELLING)
    # 应至少检测到 5 个拼写问题
    assert len(results) >= 5, f"Expected >=5 spelling issues, got {len(results)}"


# ===== FormatChecker Tests =====

def test_format_html_title_tag():
    checker = FormatChecker()
    results = checker.check("<title>Test Document</title>")
    assert any(r.rule_id == "FMT001" for r in results)


def test_format_pdf_page_marker():
    checker = FormatChecker()
    results = checker.check("### —— 第1页 ——")
    assert any(r.rule_id == "FMT002" for r in results)


def test_format_attachment_h1():
    checker = FormatChecker()
    results = checker.check("# 附件：test.pdf")
    assert any(r.rule_id == "FMT003" for r in results)


def test_format_fullwidth_quote_in_code():
    checker = FormatChecker()
    # 使用 Unicode 全角引号 \u201c \u201d
    results = checker.check("Run `AT+QGNSSRD=\u201c$GPGGA\u201d` command")
    assert any(r.rule_id == "FMT004" for r in results), f"Fullwidth quote not detected: {results}"


def test_format_double_space():
    checker = FormatChecker()
    results = checker.check("The IP is 192.168.1.1  and port")
    assert any(r.rule_id == "FMT007" for r in results)


def test_format_note_not_blockquote():
    checker = FormatChecker()
    results = checker.check("Note: Please ensure the SIM card is inserted.")
    note_hits = [r for r in results if r.rule_id == "FMT_S03"]
    assert len(note_hits) > 0, f"Note not detected as blockquote issue: {results}"


# ===== DesensitizationChecker Tests =====

def test_desens_company_name():
    checker = DesensitizationChecker()
    results = checker.check("Customer huaqin requested support")
    assert any(r.rule_id == "DES001" for r in results)


def test_desens_personal_name():
    checker = DesensitizationChecker()
    results = checker.check("Author: 张士宽")
    assert any(r.rule_id == "DES002" for r in results)


def test_desens_phone_number():
    checker = DesensitizationChecker()
    results = checker.check("Phone: 13812345678")
    assert any(r.rule_id == "DES003" for r in results)


def test_desens_password():
    checker = DesensitizationChecker()
    results = checker.check("Password: GJbMlzZB65")
    assert any(r.rule_id == "DES005" for r in results)


def test_desens_ip_address():
    checker = DesensitizationChecker()
    results = checker.check("Server: 112.31.84.164:8310")
    assert any(r.rule_id == "DES006" for r in results)


def test_desens_ip_whitelist():
    checker = DesensitizationChecker()
    results = checker.check("Listen on 127.0.0.1")
    assert len(results) == 0, f"127.0.0.1 should be whitelisted: {results}"


def test_desens_device_secret():
    checker = DesensitizationChecker()
    results = checker.check("DeviceSecret: xsZyt7mCfZIw9bvnqLpIQDQfJCPtozeG")
    assert any(r.rule_id == "DES005" for r in results)


# ===== StructureChecker Tests =====

def test_structure_multiple_h1():
    checker = StructureChecker()
    text = "# Title 1\n\nContent\n\n# Title 2\n\nMore content"
    results = checker.check(text)
    assert any(r.rule_id == "STR001" for r in results)


def test_structure_skip_level():
    checker = StructureChecker()
    text = "# Title\n\n### Skipped H2"
    results = checker.check(text)
    assert any(r.rule_id == "STR002" for r in results)


def test_structure_faq_h1():
    checker = StructureChecker()
    results = checker.check("# Q: How to configure NMEA?")
    assert any(r.rule_id == "STR004" for r in results)


def test_structure_pseudo_page_marker():
    checker = StructureChecker()
    results = checker.check("### —— 第1页 ——")
    assert any(r.rule_id == "STR006" for r in results)


def test_structure_missing_h1():
    checker = StructureChecker()
    text = "This is just plain text\nNo headings here"
    results = checker.check(text)
    assert any(r.rule_id == "STR012" for r in results)


def test_structure_no_toc():
    checker = StructureChecker()
    text = "# Title\n\n## A\n\n## B\n\n## C\n\ncontent"
    results = checker.check(text)
    assert any(r.rule_id == "STR005" for r in results)


# ===== GrammarChecker Tests =====

def test_grammar_missing_be_verb():
    checker = GrammarChecker()
    results = checker.check("The module is based Qualcomm chipset")
    assert any(r.rule_id == "GRM001" for r in results)


def test_grammar_chinglish():
    checker = GrammarChecker()
    results = checker.check("not try to use this command")
    assert any(r.rule_id == "GRM002" for r in results)


def test_grammar_redundant():
    checker = GrammarChecker()
    results = checker.check("in order to configure")
    assert any(r.rule_id == "GRM003" for r in results)


def test_grammar_colloquial():
    checker = GrammarChecker()
    results = checker.check("查看吐出的log")
    assert any(r.rule_id == "GRM005" for r in results)


def test_grammar_punctuation_spacing():
    checker = GrammarChecker()
    results = checker.check("The configuration,however,does not support")
    assert any(r.rule_id == "GRM006" for r in results)
