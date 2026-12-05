from datetime import date, datetime

import pytest

from reconix.templating import (TemplateRenderError, decode_context, encode_context, java_to_strftime, render,
                                render_native, resolve_variables)


def test_java_format_conversion():
    assert java_to_strftime("yyyy-MM-dd HH:mm:ss") == "%Y-%m-%d %H:%M:%S"
    assert java_to_strftime("dd-MMM-yy") == "%d-%b-%y"
    assert java_to_strftime("yyyy'T'HH") == "%YT%H"


@pytest.mark.parametrize("tpl,expected", [
    ("{{ d | date_format('yyyyMMdd') }}", "20261105"),
    ("{{ d | date_format('dd/MM/yyyy') }}", "05/11/2026"),
    ("{{ d | date_add(1) | date_format('yyyy-MM-dd') }}", "2026-11-06"),
    ("{{ d | add_months(-1) | date_format('yyyy-MM') }}", "2026-10"),
    ("{{ month_end(d) | date_format('dd') }}", "30"),
    ("{{ month_start(d) }}", "2026-11-01"),
    ("{{ concat('A', '_', d | date_format('yyMMdd'), '_', 7) }}", "A_261105_7"),
    ("{{ ['x', \"o'k\"] | sql_in }}", "('x', 'o''k')"),
    ("{{ 'a,b' | sql_in }}", "('a', 'b')"),
    ("{{ 42 | lpad(6) }}", "000042"),
    ("{{ 1234567.891 | number_format(2) }}", "1,234,567.89"),
    ("{{ '2026-11-05' | date_format('dd-MMM-yyyy') | upper }}", "05-NOV-2026"),
])
def test_filters(tpl, expected):
    assert render(tpl, {"d": date(2026, 11, 5)}) == expected


def test_variables_ordering_and_types():
    v = resolve_variables({
        "label": "{{ concat(region, '-', tag) }}",          # forward refs
        "biz": {"value": "{{ run_date }}", "type": "date"},
        "tag": "{{ biz | date_format('yyyyMMdd') }}",
        "region": "NG",
        "n": {"value": "5", "type": "int"},
        "lst": {"value": "a, b", "type": "list"},
        "pretty": {"value": "05/11/2026", "type": "date", "input_format": "dd/MM/yyyy", "format": "yyyy-MM-dd"},
    }, {"run_date": "2026-11-05"})
    assert v["biz"] == date(2026, 11, 5)
    assert v["label"] == "NG-20261105"
    assert v["n"] == 5 and v["lst"] == ["a", "b"] and v["pretty"] == "2026-11-05"


def test_undefined_raises():
    with pytest.raises(TemplateRenderError):
        resolve_variables({"x": "{{ missing }}"}, {})


def test_native_and_context_roundtrip():
    assert render_native("{{ d }}", {"d": date(2026, 1, 2)}) == date(2026, 1, 2)
    ctx = {"a": date(2026, 1, 2), "b": datetime(2026, 1, 2, 3, 4), "c": [1, {"d": date(2020, 1, 1)}]}
    assert decode_context(encode_context(ctx)) == ctx


def test_secret_env(monkeypatch):
    monkeypatch.setenv("DB_PASS", "s3cr3t")
    assert render("{{ secret('DB_PASS') }}", {}) == "s3cr3t"
    assert render("{{ secret('NOPE', 'dflt') }}", {}) == "dflt"


def test_sandbox_blocks_attribute_escape():
    with pytest.raises(Exception):
        render("{{ ''.__class__.__mro__[1].__subclasses__() }}", {})
