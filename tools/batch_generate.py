# -*- coding: utf-8 -*-
"""batch_generate.py —— 用 OpenAI 兼容的本地/自建模型批量生成每日内容。

设计要点（对应本仓库真正瓶颈）：
  1. 以 TVMaze 的英文 summary 作为本集素材（无 summary 的集会跳过并记入报告）。
  2. 维护「前 30 天滑窗」状态：每生成一集，把最近 30 天已用单词/提问/玩法/金句
     注入 prompt —— 这才是防重复的关键，模型本身不知道历史。
  3. 输出严格 JSON（单集对象），生成后立刻用 content_check 的业务规则自检，
     有错误自动重试一次。
  4. 断点续跑：输出文件边生成边写，已有集跳过。
  5. --limit 小批量试点。

接口来自环境变量：
  WB2API_BASE   OpenAI 兼容 base，如 http://127.0.0.1:7863/v1
  WB2API_KEY    或 WORKBUDDY_API_KEY
默认模型可用 --model 覆盖。

用法:
  python tools/batch_generate.py --limit 30
  python tools/batch_generate.py --model cn:deepseek-v4-flash --limit 10 --out data/generated.json
  python tools/batch_generate.py --start 1 --end 60 --concurrency 4
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import content_check as cc  # noqa: E402

DATA = ROOT / "data" / "tvmaze_peppa_episodes.json"
GOLD = ROOT / "samples" / "content_gold.json"
DEFAULT_OUT = ROOT / "data" / "generated_content.json"
DEFAULT_MODEL = os.environ.get("WB_MODEL", "cn:deepseek-v4-flash")
WINDOW = 30

# 13 区块里模型要产出的 content 结构（quality 由校验器回填，不由模型写）
CONTENT_KEYS = ["plot", "core", "concepts", "beats", "roles", "words",
                "lines", "ask", "play", "tips", "quiz", "review"]

# 优化#1：schema 骨架在模块加载时构建一次，不再每集读盘 + 传 5KB 真实样例。
# 只保留结构/类型/枚举/字数约束，去掉黄金样例的真实内容，体积从 ~5KB 降到 ~1.5KB。
# 优化#6：source / source_en / review_days / links_to 由代码回填，模型不必输出
SCHEMA_HINT = """plot={summary(中文30-160字,只写发生了什么)}
core={lesson(<=40字),keywords(2-4个),emotion(快乐|难过|生气|害怕|骄傲|感动|平静|紧张|失落)}
concepts=[1-4个2-4字标签]
beats=[3-6个{stage(开场|铺垫|转折|小冲突|高潮|解决|结尾),desc(<=40字),en(英文原句或空)}]
roles=[{who,emotion_path(如 开心→难过→开心),learned(<=30字),say}]
words=[3-6个{en,ipa,zh,level(1-3),pos(n|v|adj|adv|num|phrase),example(本集原句)}]
lines=[1-3个{en,zh,why(<=50字),grammar,repeat(true/false布尔值)}]
ask=[2-4个{type(回忆|联系生活|想象|情绪|判断|预测),q(<=40字),expect}]
play={activity(<=120字),duration_min(1-20整数),materials(字符串数组),indoor(true/false),lang_en(英文句型字符串)}
tips=[{kind(发音|文化|育儿|安全),text(<=80字)}]
quiz=[2-3个{q(<=30字),options[2-3项],answer(正确下标),kind(词汇|剧情|常识|判断)}]
review={recall_prompt(<=40字,复习提问)}"""


def health_check(model, timeout=15):
    """优化#5：启动前极小请求探活。返回 (ok, 说明)。"""
    try:
        text = chat(
            [{"role": "user", "content": "reply OK"}], model,
            max_tokens=32, retries=1, timeout=timeout, timeout_total=timeout + 5)
        return (True, "ok") if text.strip() else (False, "空响应")
    except Exception as e:  # noqa: BLE001
        return (False, str(e)[:80])


def chat(messages, model, temperature=0.7, max_tokens=12000,
         retries=6, timeout=120, timeout_total=900):
    """调用 OpenAI 兼容 chat/completions，剥离思考内容，返回 message.content 文本。

    超时保护：单次 socket 超时 timeout 秒，重试 retries 次，总预算 timeout_total 秒。
    任一请求挂起都不会拖垮整批——超时抛异常，由上层跳过该集继续。
    """
    base = os.environ.get("WB2API_BASE", "").rstrip("/")
    key = (os.environ.get("WB2API_KEY") or os.environ.get("WORKBUDDY_API_KEY") or "")
    if not base or not key:
        raise RuntimeError("请先设置 WB2API_BASE 与 WB2API_KEY 环境变量")
    # hy4flash 等思考模型会把大量 token 花在 reasoning 上；max_tokens 必须给正文留足，
    # 否则 finish_reason=length、JSON 被截断。实测 20000 可稳定容纳完整一集。
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        base + "/chat/completions", data=body,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST",
    )
    last = None
    started = time.monotonic()
    for attempt in range(retries):
        if time.monotonic() - started > timeout_total:
            raise RuntimeError("模型调用总超时（%.0fs）" % timeout_total)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                obj = json.loads(resp.read().decode("utf-8"))
            choice = obj["choices"][0]
            # 优化#3：截断直接判失败，不必等 JSON 解析报错、也不必白等一次重试
            if choice.get("finish_reason") == "length":
                raise RuntimeError("输出被截断(finish_reason=length)")
            msg = choice["message"]
            content = msg.get("content") or ""
            # 部分模型把正文塞在 reasoning_content 之外的字段；content 为空时兜底
            if not content.strip():
                content = msg.get("reasoning_content") or ""
            if not content.strip():
                raise RuntimeError("模型返回空内容（可能思考预算耗尽）")
            return content.strip()
        except urllib.error.HTTPError as e:
            last = e
            # 429/503 是上游风控，不是内容问题：必须按 Retry-After 退避，
            # 硬顶 sleep(1) 只会把账号推进更长的软冷却（soft_rate 指数退避）。
            retry_after = 0
            try:
                retry_after = int(e.headers.get("Retry-After") or 0)
            except (TypeError, ValueError):
                retry_after = 0
            wait = max(retry_after, min(600, 30 * (2 ** attempt)))
            print("    [重试 %d/%d] HTTP %s 限流，退避 %ds" %
                  (attempt + 1, retries, e.code, wait), flush=True)
            if attempt + 1 < retries:
                time.sleep(wait)
        except Exception as e:  # noqa: BLE001
            last = e
            wait = min(300, 15 * (2 ** attempt))
            print("    [重试 %d/%d] %s，退避 %ds" %
                  (attempt + 1, retries, str(e)[:80], wait), flush=True)
            if attempt + 1 < retries:
                time.sleep(wait)
    raise RuntimeError("模型调用失败: %s" % last)


def parse_json(text):
    """从模型输出里稳健地抽 JSON 对象（容忍 ```json 围栏与前后废话）。"""
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    else:
        first, last = text.find("{"), text.rfind("}")
        if first >= 0 and last > first:
            text = text[first:last + 1]

    def repair(s):
        """修复常见 LLM JSON 毛病：尾随逗号、被截断的尾段、缺右括号。"""
        s = re.sub(r",\s*([}\]])", r"\1", s)  # 尾随逗号
        return s

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # 截断修复：从后往前找最后一个完整对象的闭合位置
    fixed = repair(text)
    try:
        return json.loads(fixed)
    except json.JSONDecodeError:
        pass
    # 若因末尾截断缺少 }，尝试补齐
    stripped = fixed.rstrip()
    if stripped.startswith("{") and not stripped.endswith("}"):
        # 截掉最后一个不完整的键/值片段，补 } —— 仅在缺失字段不致命时有效
        for cut in range(len(stripped) - 1, 0, -1):
            cand = stripped[:cut].rstrip().rstrip(",")
            try:
                obj = json.loads(cand + "}")
                return obj
            except json.JSONDecodeError:
                continue
    return json.loads(fixed)  # 抛出原始异常供重试



def build_prompt(ep, summary_en, hist):
    """单集 prompt：紧凑 schema 骨架 + 本集素材 + 精简的防重复约束。

    优化#1：用 SCHEMA_HINT 骨架替代 5KB 真实样例。
    优化#2：防重复历史限量——单词去重取最近40、提问取最近12、玩法取最近6，
            并对每条截断，避免线性膨胀拖慢模型。
    """
    recent_words = sorted({w.lower() for h in hist[-15:] for w in h["words"]})[:40]
    recent_q = [q[:30] for h in hist[-12:] for q in h["asks"]][:12]
    recent_play = [p[:40] for p in (h["play"] for h in hist[-6:]) if p][:6]
    recent_quiz = [q[:30] for h in hist[-20:] for q in h.get("quiz", [])][:20]

    return [
        {"role": "system", "content": (
            "你是儿童英语启蒙内容编辑。严格只输出一个 JSON 对象，不要解释文字、不要 markdown 围栏。"
            "对象必须恰好包含这些键：" + ",".join(CONTENT_KEYS) + "。"
            "字段结构/类型/枚举/字数严格参照下面的骨架。")},
        {"role": "user", "content": (
            "【字段骨架】\n" + SCHEMA_HINT +
            "\n【本集】ep=%s | 中文名=%s | 英文名=%s\n英文剧情摘要：%s\n\n"
            "【硬性要求】\n"
            "1. plot.summary 30-160字只写发生了什么。\n"
            "2. words 的 example、beats 的 en、lines 的 en 必须是本集原句，不得杜撰剧情。\n"
            "3. ask 必须含1条「回忆」+至少1条发散类（想象/判断/预测）；play.activity<=120字。\n"
            "4. core.emotion 注意是「快乐」不是「开心」。\n"
            "5. 输出单行紧凑 JSON：不要换行、不要缩进、不要空格美化、不要任何多余文字。\n"
            "6. beats 的每一段都必须带 en 键（没有对应原句就写空字符串 \"\"，不许省略这个键）。\n"
            "7. quiz 每题 2-3 个选项，answer 是正确项下标；正确项不要总放在第一个。\n\n"
            "【防重复·最近%d天已用，严禁再用】\n"
            "单词: %s\n提问: %s\n玩法: %s\n测验题: %s\n"
            "本集提问/玩法/金句须咬合本集剧情且与上面明显不同。"
            % (ep["ep"], ep["title"]["zh"], ep["title"]["en"], summary_en,
               len(hist), "、".join(recent_words) or "无",
               " / ".join(recent_q) or "无",
               " / ".join(recent_play) or "无",
               " / ".join(recent_quiz) or "无"))}]


DAY_TYPES = ["新剧日", "台词日", "单词日", "动手日", "创作日", "家庭日", "复习日"]


def fill_fixed(content, summary_en):
    """优化#6：代码回填模型不必写的固定字段——省输出 token，也消除一类出错点。"""
    if not isinstance(content, dict):
        raise ValueError("模型输出不是 JSON 对象")
    plot = content.get("plot")
    if not isinstance(plot, dict):
        plot = {}
        content["plot"] = plot
    plot["source"] = "llm"
    plot["source_en"] = summary_en
    review = content.get("review")
    if not isinstance(review, dict):
        review = {}
        content["review"] = review
    review["review_days"] = [1, 3, 7, 21]
    review["links_to"] = []
    return content


BEAT_STAGES = {"开场", "铺垫", "转折", "小冲突", "高潮", "解决", "结尾"}
QUIZ_KINDS = {"词汇", "剧情", "常识", "判断"}


def normalize_quiz(content, day):
    """把每道 quiz 的正确项轮换到固定位置，避免模型总把答案放在 A。

    目标位置 = (day + 题序) % 选项数，幂等：已经到位就跳过。
    """
    for i, q in enumerate(content.get("quiz") or []):
        opts, ans = q.get("options"), q.get("answer")
        if not isinstance(opts, list) or not isinstance(ans, int):
            continue
        if not (0 <= ans < len(opts)):
            continue
        target = (day + i) % len(opts)
        if target == ans:
            continue
        correct = opts[ans]
        rest = [o for j, o in enumerate(opts) if j != ans]
        q["options"] = rest[:target] + [correct] + rest[target:]
        q["answer"] = target


def build_quality(content, prev_contents, difficulty=None, day=None):
    """回填 quality 自检字段：只做能机械判定的项，不确定的不硬判。

    注意：本项目没有字幕源，lines 是否为"该集原句"只能对着英文摘要/节拍/例句
    做命中检查，命中不了不等于杜撰，故 issue 文案写"无法核验"而非"杜撰"。
    单词重复属于间隔复习的正常设计，不计入 no_repeat_30d（schema 原文只管提问/玩法）。
    """
    words = content.get("words", [])
    lines = [str(l.get("en", "")).strip() for l in content.get("lines", [])]
    pool = {str(b.get("en", "")).strip() for b in content.get("beats", [])}
    pool |= {str(w.get("example", "")).strip() for w in words}
    pool.discard("")
    se = str(content.get("plot", {}).get("source_en", "")).strip()
    line_ok = bool(lines) and all(l in pool or (se and l in se) for l in lines)

    asks = {a.get("q", "") for a in content.get("ask", [])}
    play = content.get("play", {}).get("activity", "")
    dup = False
    for p in prev_contents[-30:]:
        if asks & {a.get("q", "") for a in p.get("ask", [])}:
            dup = True
        if play and play == p.get("play", {}).get("activity", ""):
            dup = True

    issues = []
    if not line_ok:
        issues.append("金句未在节拍/例句/英文摘要中命中，无字幕源无法核验")
    if dup:
        issues.append("与前30天存在重复提问或玩法")
    diff_ok = True
    if difficulty is not None and day is not None:
        diff_ok = difficulty == schedule(day)[1]
        if not diff_ok:
            issues.append("难度与日程不符")
    return {"word_count_ok": 3 <= len(words) <= 6,
            "line_from_episode": line_ok,
            "no_repeat_30d": not dup,
            "difficulty_match": diff_ok,
            "issues": issues}


def finalize_library(episodes):
    """写盘前统一后处理：quiz 选项轮换 + quality 回填。幂等，可反复调用。"""
    prev = []
    for e in episodes:
        c = e.get("content") or {}
        normalize_quiz(c, e.get("day", 1))
        e["quality"] = build_quality(c, prev, e.get("difficulty"), e.get("day"))
        prev.append(c)


def err_keys(errs):
    """从错误描述里抽出涉及的一级字段，用于增量修补（只重出这些字段）。"""
    keys = []
    for e in errs:
        s = str(e).strip()
        m = re.match(r"^缺键\s*([\w,\s]+)$", s)
        cands = ([k.strip() for k in m.group(1).split(",")] if m
                 else [re.split(r"[ .:：]", s)[0]])
        for k in cands:
            if k in CONTENT_KEYS and k not in keys:
                keys.append(k)
    return keys or ["words", "ask"]


def repair_messages(messages, bad_text, errs, keys):
    """优化#5：把不合规 JSON + 错误清单发回，只要它重出错的字段（省 90% token）。"""
    return list(messages) + [
        {"role": "assistant", "content": bad_text},
        {"role": "user", "content": (
            "上一版不合规：%s。\n只输出需要修正的字段（%s）组成的紧凑 JSON 对象，"
            "单行、无换行缩进、不要其他字段、不要解释。" % ("；".join(errs), ",".join(keys)))},
    ]


def schedule(day):
    """按 day 决定日型与难度，贯彻 README 的 calibration（模型不负责这两项）。"""
    day_type = DAY_TYPES[(day - 1) % 7]
    if day <= 90:
        difficulty = "简单"
    elif day <= 270:
        difficulty = "中等"
    else:
        difficulty = "挑战"
    return day_type, difficulty


def make_episode_record(ep, content, day, start_date, total_days):
    """把模型产出的 content 包成符合 schema 的 episode。"""
    import datetime
    d = datetime.date.fromisoformat(start_date) + datetime.timedelta(days=day - 1)
    dt, diff = schedule(day)
    return {
        "ep": ep["ep"], "day": day, "date": d.isoformat(),
        "title": ep["title"], "day_type": dt,
        "difficulty": diff, "airdate": ep.get("airdate"),
        "content": content,
    }


def content_errors(content):
    """只跑业务规则（数量/咬合/难度），结构交由生成时约束 + 事后 content_check。"""
    tmp = {"version": "1.0.0", "episodes": [
        {"ep": "0-00", "day": 1, "title": {"zh": "x", "en": "x"},
         "day_type": "新剧日", "difficulty": "简单", "content": content}]}
    errs = []
    beats = content.get("beats", [])
    if not (3 <= len(beats) <= 6):
        errs.append("beats 数量")
    words = content.get("words", [])
    if not (3 <= len(words) <= 6):
        errs.append("words 数量")
    asks = content.get("ask", [])
    if not (2 <= len(asks) <= 4):
        errs.append("ask 数量")
    if not any(a.get("type") == "回忆" for a in asks):
        errs.append("ask 缺回忆类")
    plot = content.get("plot", {}).get("summary", "")
    if not (30 <= len(plot) <= 160):
        errs.append("plot 字数")
    emo = content.get("core", {}).get("emotion")
    if emo is not None and emo not in {"快乐", "难过", "生气", "害怕", "骄傲", "感动", "平静", "紧张", "失落"}:
        errs.append("core.emotion 枚举")
    for a in asks:
        if a.get("type") not in {"回忆", "联系生活", "想象", "情绪", "判断", "预测"}:
            errs.append("ask.type 枚举")
    if not any(a.get("type") in {"想象", "判断", "预测"} for a in asks):
        errs.append("ask 缺发散类")
    act = content.get("play", {}).get("activity", "")
    if len(act) > 120:
        errs.append("play.activity 超长")
    for q in content.get("quiz", []):
        if len(q.get("q", "")) > 30:
            errs.append("quiz.q 超长")
    for tp in content.get("tips", []):
        if len(tp.get("text", "")) > 80:
            errs.append("tips.text 超长")
    for l in content.get("lines", []):
        if not str(l.get("en", "")).strip() or not str(l.get("zh", "")).strip():
            errs.append("lines 缺 en 或 zh")
        if len(l.get("why", "")) > 50:
            errs.append("lines.why 超长")
        if "repeat" in l and not isinstance(l["repeat"], bool):
            errs.append("lines.repeat 非布尔")
    play = content.get("play", {})
    if "indoor" in play and not isinstance(play["indoor"], bool):
        errs.append("play.indoor 非布尔")
    if "lang_en" in play and not isinstance(play["lang_en"], str):
        errs.append("play.lang_en 非字符串")
    if "materials" in play and not isinstance(play["materials"], list):
        errs.append("play.materials 非数组")
    for a in asks:
        if len(a.get("q", "")) > 40:
            errs.append("ask.q 超长")
    for b in beats:
        if len(b.get("desc", "")) > 40:
            errs.append("beat.desc 超长")
    if len(content.get("core", {}).get("lesson", "")) > 40:
        errs.append("core.lesson 超长")
    for w in words:
        if w.get("pos") and w["pos"] not in {"n", "v", "adj", "adv", "num", "phrase"}:
            errs.append("words.pos 枚举")
        # schema 只要求字段存在，空字符串能过——这里补上内容非空检查
        for f in ("en", "ipa", "zh"):
            if not str(w.get(f, "")).strip():
                errs.append("words 缺 " + f)
    for b in beats:
        if not str(b.get("stage", "")).strip() or not str(b.get("desc", "")).strip():
            errs.append("beats 缺 stage 或 desc")
        if "en" not in b:
            errs.append("beats 缺 en 键")
        elif not isinstance(b.get("en"), str):
            errs.append("beats.en 非字符串")
        if str(b.get("stage", "")).strip() and b.get("stage") not in BEAT_STAGES:
            errs.append("beats.stage 枚举")
    for q in content.get("quiz", []):
        opts, ans = q.get("options"), q.get("answer")
        if not isinstance(opts, list) or not (2 <= len(opts) <= 3):
            errs.append("quiz.options 数量")
        elif not isinstance(ans, int) or not (0 <= ans < len(opts)):
            errs.append("quiz.answer 越界")
        if "kind" in q and q["kind"] not in QUIZ_KINDS:
            errs.append("quiz.kind 枚举")
    return errs


def load_flat_episodes():
    """把 TVMaze 9 季数据摊平成 [(season, ep_no, raw)]，按季/集排序。"""
    data = json.load(open(DATA, encoding="utf-8"))
    out = []
    for s in data["seasons"]:
        for x in s["episodes"]:
            out.append((x["season"], x["number"], x))
    out.sort(key=lambda t: (t[0] if isinstance(t[0], int) else 0,
                            t[1] if isinstance(t[1], int) else 0))
    return out


def all_summary_episodes():
    """全部有摘要的集，带稳定序号（按 ep 排序的连续序号 1..N）。
    优化#4：day 用稳定序号，不受中断/跳过/无摘要集影响。"""
    out = []
    # 少数集 number=None（TVMaze 特别集脏数据）。原先用 id 兜底，会生成
    # "4-975318" 这种不合 ep 格式的编号；改为接在该季最大集号之后顺延。
    max_num = {}
    for season, num, raw in load_flat_episodes():
        if isinstance(num, int):
            max_num[season] = max(max_num.get(season, 0), num)
    extra = {}
    for season, num, raw in load_flat_episodes():
        summary = (raw.get("summary") or "").strip()
        if not summary:
            continue
        if isinstance(num, int):
            ep_num = num
        else:
            extra[season] = extra.get(season, 0) + 1
            ep_num = max_num.get(season, 0) + extra[season]
        out.append({
            "ep": "%d-%02d" % (season or 0, ep_num),
            "season": season or 0, "num": num, "raw": raw,
            "summary": summary,
        })
    for i, e in enumerate(out, start=1):
        e["day"] = i
    return out


def load_failed(path):
    p = Path(str(path) + ".failed.json")
    if p.exists():
        return set(json.load(open(p, encoding="utf-8")))
    return set()


def save_failed(path, failed):
    p = Path(str(path) + ".failed.json")
    p.write_text(json.dumps(sorted(failed), ensure_ascii=False), encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--start", type=int, default=1, help="从稳定序号第几集开始")
    ap.add_argument("--end", type=int, default=0, help="到稳定序号第几集结束（0=全部）")
    ap.add_argument("--limit", type=int, default=0, help="本轮最多生成多少集")
    ap.add_argument("--temperature", type=float, default=0.7)
    ap.add_argument("--pace", type=float, default=20.0,
                    help="每集之间的固定间隔秒数（降低上游风控概率，0=不间隔）")
    ap.add_argument("--attempts", type=int, default=6,
                    help="单集最大尝试轮数（默认 6，宁慢勿漏）")
    ap.add_argument("--retry-failed", action="store_true", help="只补跑上次失败的集")
    ap.add_argument("--no-health", action="store_true", help="跳过启动探活")
    args = ap.parse_args(argv)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # 优化#5：启动探活，接口不通就早退，不空跑几十集全超时。
    if not args.no_health:
        ok, why = health_check(args.model)
        if not ok:
            print("[FATAL] 模型 %s 探活失败：%s\n请检查 WB2API_BASE / 模型名 / 接口状态。" %
                  (args.model, why), flush=True)
            return 3
        print("[health] %s 探活正常" % args.model, flush=True)

    # 优化#4：用稳定序号选集，不再依赖“有摘要集顺序”这种脆弱逻辑。
    pool = all_summary_episodes()

    # 断点续跑：已生成的 ep 集合
    existing = {}
    if out_path.exists():
        existing = {e["ep"]: e for e in json.load(open(out_path, encoding="utf-8"))["episodes"]}
    generated = list(existing.values())

    # 优化#3：失败队列
    failed = load_failed(out_path)

    if args.retry_failed:
        candidates = [e for e in pool if e["ep"] in failed]
    else:
        candidates = []
        for e in pool:
            if e["day"] < args.start:
                continue
            if args.end and e["day"] > args.end:
                continue
            if e["ep"] in existing:
                continue
            candidates.append(e)
            if args.limit and len(candidates) >= args.limit:
                break

    print("待生成: %d 集 | 已有: %d 集 | 失败待补: %d | 模型: %s" %
          (len(candidates), len(existing), len(failed), args.model), flush=True)

    start_date = json.load(open(GOLD, encoding="utf-8"))["meta"]["start_date"]
    total_days = 446

    hist = []  # 30 天滑窗
    for e in generated[-WINDOW:]:
        c = e["content"]
        hist.append({
            "words": [w.get("en", "") for w in c.get("words", [])],
            "asks": [a.get("q", "") for a in c.get("ask", [])],
            "play": c.get("play", {}).get("activity", ""),
            "lines": [l.get("en", "") for l in c.get("lines", [])],
            "quiz": [q.get("q", "") for q in c.get("quiz", [])],
        })

    done = 0
    for item in candidates:
        day, ep_id, summary, raw = item["day"], item["ep"], item["summary"], item["raw"]
        ep = {
            "ep": ep_id,
            "title": {"zh": raw.get("name", ""), "en": raw.get("name", "")},
            "airdate": raw.get("airdate"),
        }
        episode = None
        content = None
        bad_text = ""
        errs = []
        messages = build_prompt(ep, summary, hist)
        for attempt in range(args.attempts):
            try:
                if attempt == 1 and content is not None and errs:
                    # 优化#5：只让模型重出错的字段，成本约为整集重生成的 1/10
                    keys = err_keys(errs)
                    text = chat(repair_messages(messages, bad_text, errs, keys),
                                args.model, args.temperature)
                    patch = parse_json(text)
                    if not isinstance(patch, dict):
                        raise ValueError("修补输出不是 JSON 对象")
                    for k in keys:
                        if k in patch:
                            content[k] = patch[k]
                else:
                    text = chat(messages, args.model, args.temperature)
                    content = parse_json(text)
                fill_fixed(content, summary)
                missing = [k for k in CONTENT_KEYS if k not in content]
                errs = (["缺键 " + ",".join(missing)] if missing else []) + content_errors(content)
                if not errs:
                    normalize_quiz(content, day)
                    episode = make_episode_record(ep, content, day, start_date, total_days)
                    break
                bad_text = text
                print("  [%s] 第 %d 次不合规: %s" % (ep_id, attempt + 1, "；".join(errs)),
                      flush=True)
            except Exception as e:  # noqa: BLE001
                print("  [%s] 第 %d 次失败: %s" % (ep_id, attempt + 1, str(e)[:120]), flush=True)
                errs = []
                bad_text = ""
            if attempt + 1 < args.attempts:
                time.sleep(min(300, 20 * (2 ** attempt)))
        if episode is None:
            failed.add(ep_id)
            save_failed(out_path, failed)
            print("  [跳过·已记入失败队列] %s" % ep_id, flush=True)
            continue

        failed.discard(ep_id)
        generated.append(episode)
        existing[ep_id] = episode
        hist.append({
            "words": [w.get("en", "") for w in content.get("words", [])],
            "asks": [a.get("q", "") for a in content.get("ask", [])],
            "play": content.get("play", {}).get("activity", ""),
            "lines": [l.get("en", "") for l in content.get("lines", [])],
            "quiz": [q.get("q", "") for q in content.get("quiz", [])],
        })
        if len(hist) > WINDOW:
            hist.pop(0)
        done += 1
        out = {
            "version": "1.0.0",
            "meta": {"title": "小猪佩奇 · 每日亲子内容（批量生成）",
                     "total_days": total_days, "start_date": start_date,
                     "generator": "batch_generate.py", "model": args.model},
            "episodes": generated,
        }
        finalize_library(generated)
        tmp = out_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(out_path)
        if done % 5 == 0 or done == len(candidates):
            save_failed(out_path, failed)
        print("  [OK] %s (day %d)  已完成 %d 集" % (ep_id, day, done), flush=True)
        if args.pace > 0:
            time.sleep(args.pace)

    save_failed(out_path, failed)
    print("\n完成，输出: %s（共 %d 集，本轮 %d 集，失败待补 %d）" %
          (out_path, len(generated), done, len(failed)), flush=True)
    if failed:
        print("补跑失败集: python tools/batch_generate.py --retry-failed --model %s" % args.model,
              flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
