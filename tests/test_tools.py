# -*- coding: utf-8 -*-
"""content_check.py / render_daily_cards.py 的行为测试。

运行：pytest -q
"""
import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import content_check  # noqa: E402
import render_daily_cards  # noqa: E402

GOLD = ROOT / "samples" / "content_gold.json"


@pytest.fixture
def gold():
    return json.loads(GOLD.read_text(encoding="utf-8"))


def write_tmp(tmp_path, data):
    p = tmp_path / "content.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


# ---------- 校验器 ----------

def test_gold_sample_passes():
    """黄金样例应 0 错 0 警。"""
    assert content_check.check_file(str(GOLD)) == 0


def test_detects_required_field_missing(gold, tmp_path):
    del gold["episodes"][0]["content"]["beats"]
    p = write_tmp(tmp_path, gold)
    assert content_check.check_file(str(p)) >= 1


def test_detects_invalid_day_type(gold, tmp_path):
    gold["episodes"][0]["day_type"] = "乱码日"
    p = write_tmp(tmp_path, gold)
    assert content_check.check_file(str(p)) >= 1


def test_detects_quiz_answer_out_of_range(gold, tmp_path):
    gold["episodes"][0]["content"]["quiz"][0]["answer"] = 99
    p = write_tmp(tmp_path, gold)
    assert content_check.check_file(str(p)) >= 1


def test_detects_duplicate_day(gold, tmp_path):
    gold["episodes"][1]["day"] = gold["episodes"][0]["day"]
    p = write_tmp(tmp_path, gold)
    assert content_check.check_file(str(p)) >= 1


def test_stop_words_are_characters_not_one_string():
    """回归：STOP 必须是单字集合，不能是 split() 出来的长串。"""
    assert "的" in content_check.STOP
    assert "了" in content_check.STOP
    assert len(content_check.STOP) > 20
    assert norm_has_no_stop("的了的了吗")


def norm_has_no_stop(s):
    return content_check.norm(s) == ""


def test_norm_bite_keeps_content_words():
    """咬合场景不应误删「跳」「泥坑」等实词。"""
    out = content_check.norm("跳进泥坑", bite=True)
    assert "跳" in out and "泥坑" in out


# ---------- 渲染器 ----------

def test_renderer_reads_schema_fields(gold):
    doc, n = render_daily_cards.build_html(gold)
    assert n == 3
    for token in ("泥坑", "Muddy Puddles", "场景时间轴", "角色与情绪",
                  "puddle", "must wear your boots", "间隔复习", "第 1 天"):
        assert token in doc, token


def test_renderer_escapes_html(gold):
    gold["episodes"][0]["title"]["zh"] = "<script>alert(1)</script>"
    doc, _ = render_daily_cards.build_html(gold)
    assert "<script>" not in doc
    assert "&lt;script&gt;" in doc
