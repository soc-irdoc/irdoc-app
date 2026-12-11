"""File names for reports (#201)."""
from urllib.parse import unquote

import pytest

from app.services.report_filename import build_report_filename, check_pattern, content_disposition


@pytest.mark.parametrize("pattern", [
    "{incident_ref} - {template_name}.pdf",
    "{date} {incident_ref} {incident_title} {severity} {status} v{version}",
    "Report",
    "{{literal braces}} {incident_ref}",
])
def test_usable_patterns(pattern):
    assert check_pattern(pattern) is None


@pytest.mark.parametrize("pattern, problem", [
    ("{sevrity}", "Unknown placeholder {sevrity}"),
    ("{}", "Unknown placeholder {}"),
    ("{0}", "Unknown placeholder {0}"),
    ("{incident_ref.__class__}", "Unknown placeholder"),
    ("{incident_ref[0]}", "Unknown placeholder"),
    ("{incident_ref!r}", "without anything after it"),
    ("{incident_title:>300}", "without anything after it"),
    ("{incident_ref", "Check the braces"),
    ("incident_ref}", "Check the braces"),
    ("x" * 201, "at most 200"),
])
def test_unusable_patterns(pattern, problem):
    assert problem in check_pattern(pattern)


def test_unusable_pattern_falls_back_to_the_default():
    assert build_report_filename("{incident_ref!r}", incident_ref="INC-1", template_name="T") == "INC-1 - T.pdf"


def test_control_characters_never_reach_the_name():
    name = build_report_filename("{incident_title}", incident_title="a\r\nContent-Type: x\tb\x00")
    assert name == "a--Content-Type- x-b-.pdf"


def test_header_keeps_accents_and_has_an_ascii_fallback():
    header = content_disposition("INC-1 - Raport șef «final».pdf")
    plain, _, encoded = header.partition("; filename*=UTF-8''")
    assert plain == 'attachment; filename="INC-1 - Raport sef final.pdf"'
    assert unquote(encoded) == "INC-1 - Raport șef «final».pdf"
    assert all(32 <= ord(c) < 127 for c in header)


def test_header_name_without_any_ascii_letters():
    assert content_disposition("报告.pdf").startswith('attachment; filename="report.pdf"')
