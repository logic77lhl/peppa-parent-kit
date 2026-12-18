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
import kid_motifs  # noqa: E402
import build_review_links  # noqa: E402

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


# ---------- 图元库 kid_motifs ----------

def test_motif_known_key():
    assert kid_motifs.motif("puddle") == "💧"
    assert kid_motifs.motif("rain") == "🌧️"
    assert kid_motifs.motif("dinosaur") == "🦕"


def test_motif_fallback_never_empty():
    """任何 key（含空/未知）都必须返回一个可打印图元。"""
    for k in ("", None, "完全没见过的抽象词xyz", "PLURALs"):
        out = kid_motifs.motif(k)
        assert isinstance(out, str) and len(out) >= 1


def test_renderer_shows_motif(gold):
    doc, _ = render_daily_cards.build_html(gold)
    # 黄金样例 beats 带 graphic=rain/sun/boots 等，应渲染出图元图标 span
    assert 'class="wm"' in doc


# ---------- 日型视觉重心 ----------

def test_all_day_types_have_focus(gold):
    """11 种日型都能解析出重点区块，且重点 key 合法。"""
    for dt in render_daily_cards.DAY_TYPES:
        focus = render_daily_cards.DAY_TYPES[dt][2]
        assert focus in render_daily_cards.FOCUS_KEYS, (dt, focus)


def test_renderer_focus_class_and_badge(gold):
    gold["episodes"][0]["day_type"] = "台词日"
    doc, _ = render_daily_cards.build_html(gold)
    assert "focus-lines" in doc
    assert "今日重点" in doc


# ---------- 复习网络 links_to ----------

def test_build_review_links():
    data = {"episodes": [
        {"ep": "1-%02d" % d, "day": d, "content": {"review": {"review_days": [1, 3, 7, 21]}}}
        for d in range(1, 30)
    ]}
    n = build_review_links.build(data)
    assert n == 28  # 仅 day1 无往期可链（day2 可链 day1）
    by_ep = {e["ep"]: e for e in data["episodes"]}
    assert by_ep["1-04"]["content"]["review"]["links_to"] == ["1-03", "1-01"]
    assert by_ep["1-01"]["content"]["review"]["links_to"] == []


def test_build_review_links_is_idempotent():
    data = {"episodes": [
        {"ep": "1-01", "day": 1, "content": {"review": {"review_days": [1, 3]}}},
        {"ep": "1-02", "day": 2, "content": {"review": {"review_days": [1, 3]}}},
    ]}
    build_review_links.build(data)
    first = [e["content"]["review"]["links_to"] for e in data["episodes"]]
    build_review_links.build(data)
    second = [e["content"]["review"]["links_to"] for e in data["episodes"]]
    assert first == second  # 重复运行不累加

# ---------- batch_generate 纯函数（优化后的回填/修补逻辑）----------

import batch_generate  # noqa: E402


def test_fill_fixed_injects_code_owned_fields():
    """source/source_en/review_days/links_to 由代码回填，不依赖模型输出。"""
    content = {"plot": {"summary": "猪爸爸的车没油了"}, "review": {"recall_prompt": "车怎么了"}}
    out = batch_generate.fill_fixed(content, "The car ran out of petrol.")
    assert out["plot"]["source"] == "llm"
    assert out["plot"]["source_en"] == "The car ran out of petrol."
    assert out["review"]["review_days"] == [1, 3, 7, 21]
    assert out["review"]["links_to"] == []
    assert out["review"]["recall_prompt"] == "车怎么了"  # 模型内容不被覆盖


def test_fill_fixed_creates_missing_blocks():
    out = batch_generate.fill_fixed({}, "EN")
    assert out["plot"]["source_en"] == "EN"
    assert out["review"]["review_days"] == [1, 3, 7, 21]


def test_err_keys_maps_errors_to_top_level_keys():
    errs = ["beats 数量", "lines.why 超长", "缺键 quiz", "play.indoor 非布尔"]
    assert batch_generate.err_keys(errs) == ["beats", "lines", "quiz", "play"]
    assert batch_generate.err_keys(["某些未知错误"]) == ["words", "ask"]  # 兜底


def test_repair_messages_asks_only_for_failed_keys():
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    out = batch_generate.repair_messages(msgs, '{"words":[]}', ["words 数量"], ["words"])
    assert [m["role"] for m in out] == ["system", "user", "assistant", "user"]
    assert out[2]["content"] == '{"words":[]}'          # 带上坏版本
    assert "words" in out[3]["content"]                 # 只要求补这些字段
    assert msgs == [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]  # 不改原列表


def test_prompt_is_compact_and_requests_single_line():
    ep = {"ep": "2-27", "title": {"zh": "x", "en": "y"}, "airdate": None}
    msgs = batch_generate.build_prompt(ep, "summary", [])
    text = "".join(m["content"] for m in msgs)
    assert len(text) < 1500                    # 优化后 ~1177，防止再次膨胀
    assert "单行紧凑" in text
    assert "source_en" not in text             # 已改为代码回填


def test_content_errors_catches_empty_text_fields(gold):
    """schema 允许空字符串，自检必须拦住（minimax 曾漏出空 en 金句）。"""
    c = copy.deepcopy(gold["episodes"][0]["content"])
    c["lines"][0]["en"] = ""
    assert any("lines" in e for e in batch_generate.content_errors(c))

    c = copy.deepcopy(gold["episodes"][0]["content"])
    c["words"][0]["zh"] = ""
    assert any("words" in e for e in batch_generate.content_errors(c))

    c = copy.deepcopy(gold["episodes"][0]["content"])
    c["beats"][0]["desc"] = ""
    assert any("beats" in e for e in batch_generate.content_errors(c))
