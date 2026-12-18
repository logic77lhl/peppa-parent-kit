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


def chat(messages, model, temperature=0.7, max_tokens=20000, retries=3):
    """调用 OpenAI 兼容 chat/completions，剥离思考内容，返回 message.content 文本。"""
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
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                obj = json.loads(resp.read().decode("utf-8"))
            msg = obj["choices"][0]["message"]
            content = msg.get("content") or ""
            # 部分模型把正文塞在 reasoning_content 之外的字段；content 为空时兜底
            if not content.strip():
                content = msg.get("reasoning_content") or ""
            return content.strip()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (attempt + 1))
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
    """单集 prompt：schema 锚点 + 本集素材 + 滑窗防重复约束。"""
    gold_ep = json.load(open(GOLD, encoding="utf-8"))["episodes"][0]["content"]
    schema_hint = json.dumps({k: gold_ep[k] for k in CONTENT_KEYS},
                             ensure_ascii=False, indent=1)
    recent_words = sorted({w.lower() for h in hist for w in h["words"]})
    recent_q = [q for h in hist for q in h["asks"]]
    recent_play = [h["play"] for h in hist]

    return [
        {"role": "system", "content": (
            "你是儿童英语启蒙内容编辑。严格输出一个 JSON 对象，不要输出任何解释文字、"
            "不要 markdown 围栏。对象必须恰好包含这些键：" + ",".join(CONTENT_KEYS) + "。"
            "结构、字段类型、取值枚举、字数约束严格参照下面的黄金样例结构。")},
        {"role": "user", "content": (
            "【黄金样例结构（仅学结构与字段，不要照抄内容）】\n" + schema_hint +
            "\n\n【本集信息】\n"
            "ep: %s\n中文剧名: %s\n英文剧名: %s\n英文剧情摘要: %s\n\n"
            "【硬性要求】\n"
            "1. plot.summary 用中文 30-160 字，只写发生了什么，不写评价；"
            "source 填 llm（除非你确认来自 tvmaze）；source_en 原样填入上面的英文摘要。\n"
            "2. beats 3-6 拍，stage 取值仅限 开场/铺垫/转折/小冲突/高潮/解决/结尾，"
            "每拍 desc 中文、en 英文原句（无则留空）。\n"
            "3. words 3-6 个，每个 en/ipa/zh/level(1-3)/example 必填，"
            "example 必须是本集原句；concepts 1-4 个。\n"
            "4. ask 2-4 条，必须含 1 条「回忆」类且至少 1 条发散类"
            "（想象/判断/预测/联系生活/情绪），type 取值仅限 回忆/联系生活/想象/情绪/判断/预测。\n"
            "5. tips 每项 kind 取值仅限 发音/文化/育儿/安全，text 不超过 80 字；"
            "quiz 2-3 题，options 2-3 项，answer 为正确项下标。\n"
            "6. review.review_days 默认 [1,3,7,21]。\n"
            "7. core.emotion 取值仅限 快乐/难过/生气/害怕/骄傲/感动/平静/紧张/失落（注意是「快乐」不是「开心」）。\n"
            "8. words 的 pos 若填，仅限 n/v/adj/adv/num/phrase；quiz.kind 若填，仅限 词汇/剧情/常识/判断。\n"
            "9. ask 必须同时含「回忆」和至少一条发散类（想象/判断/预测）；play.activity 不超过 120 字。\n\n"
            "【防重复：最近 %d 天已经用过的内容，严禁再用】\n"
            "- 已用单词(英文): %s\n"
            "- 已用提问: %s\n"
            "- 已用玩法: %s\n"
            "本集提问/玩法/金句必须咬合本集剧情，且与上面历史明显不同。"
            % (ep["ep"], ep["title"]["zh"], ep["title"]["en"], summary_en,
               len(hist), "、".join(recent_words[:60]) or "（无）",
               " / ".join(recent_q[:20]) or "（无）",
               " / ".join(recent_play[:10]) or "（无）"))}]


DAY_TYPES = ["新剧日", "台词日", "单词日", "动手日", "创作日", "家庭日", "复习日"]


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
    for w in words:
        if w.get("pos") and w["pos"] not in {"n", "v", "adj", "adv", "num", "phrase"}:
            errs.append("words.pos 枚举")
    return errs


def load_flat_episodes():
    """把 TVMaze 9 季数据摊平成 [(season, ep_no, raw)]，按季/集排序。"""
    data = json.load(open(DATA, encoding="utf-8"))
    out = []
    for s in data["seasons"]:
        for x in s["episodes"]:
            out.append((x["season"], x["number"], x))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--start", type=int, default=1, help="从第几集开始（全局序号）")
    ap.add_argument("--end", type=int, default=0, help="到第几集结束（0=全部有摘要的）")
    ap.add_argument("--limit", type=int, default=0, help="本轮最多生成多少集（试点用）")
    ap.add_argument("--temperature", type=float, default=0.7)
    ap.add_argument("--skip-no-summary", action="store_true", default=True)
    args = ap.parse_args(argv)

    eps = load_flat_episodes()
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # 断点续跑：已生成的 ep 集合
    existing = {}
    if out_path.exists():
        existing = {e["ep"]: e for e in json.load(open(out_path, encoding="utf-8"))["episodes"]}
    generated = list(existing.values())

    start_date = json.load(open(GOLD, encoding="utf-8"))["meta"]["start_date"]
    total_days = 446

    # 筛选要处理的集：day = 按“有摘要集”顺序的连续序号（1..N），与是否有摘要无关，
    # 这样全量 341 集 day 连续 1-341，复习网络/30天滑窗才正确。
    candidates = []
    day_no = 0
    for idx, (season, num, raw) in enumerate(eps, start=1):
        summary = (raw.get("summary") or "").strip()
        if args.skip_no_summary and not summary:
            continue
        day_no += 1
        if idx < args.start:
            continue
        if args.end and idx > args.end:
            break
        ep_id = "%d-%02d" % (season, num)
        if ep_id in existing:
            continue
        candidates.append((day_no, ep_id, raw, summary))
        if args.limit and len(candidates) >= args.limit:
            break

    print("待生成: %d 集 | 已有: %d 集 | 模型: %s" %
          (len(candidates), len(existing), args.model), flush=True)

    hist = []  # 滑窗历史（仅本次会话；跨会话续跑时应从 generated 重建，见下）
    # 从已有结果重建历史，保证断点续跑后防重复仍有效
    for e in generated[-WINDOW:]:
        c = e["content"]
        hist.append({
            "words": [w.get("en", "") for w in c.get("words", [])],
            "asks": [a.get("q", "") for a in c.get("ask", [])],
            "play": c.get("play", {}).get("activity", ""),
            "lines": [l.get("en", "") for l in c.get("lines", [])],
        })

    done = 0
    for day, ep_id, raw, summary in candidates:
        ep = {
            "ep": ep_id,
            "title": {"zh": raw.get("name", ""), "en": raw.get("name", "")},
            "day_type": "新剧日", "difficulty": "简单", "airdate": raw.get("airdate"),
        }
        episode = None
        for attempt in range(2):  # 错误重试一次
            try:
                text = chat(build_prompt(ep, summary, hist), args.model, args.temperature)
                content = parse_json(text)
                missing = [k for k in CONTENT_KEYS if k not in content]
                if missing:
                    raise ValueError("缺键: %s" % missing)
                errs = content_errors(content)
                if errs:
                    raise ValueError("业务规则: %s" % errs)
                episode = make_episode_record(ep, content, day, start_date, total_days)
                break
            except Exception as e:  # noqa: BLE001
                print("  [%s] 第 %d 次失败: %s" % (ep_id, attempt + 1, e), flush=True)
                time.sleep(1)
        if episode is None:
            print("  [跳过] %s 两次均失败" % ep_id, flush=True)
            continue

        generated.append(episode)
        existing[ep_id] = episode
        hist.append({
            "words": [w.get("en", "") for w in content.get("words", [])],
            "asks": [a.get("q", "") for a in content.get("ask", [])],
            "play": content.get("play", {}).get("activity", ""),
            "lines": [l.get("en", "") for l in content.get("lines", [])],
        })
        if len(hist) > WINDOW:
            hist.pop(0)
        done += 1
        # 边写边存，断点安全
        out = {
            "version": "1.0.0",
            "meta": {"title": "小猪佩奇 · 每日亲子内容（批量生成）",
                     "total_days": total_days, "start_date": start_date,
                     "generator": "batch_generate.py", "model": args.model},
            "episodes": generated,
        }
        tmp = out_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(out_path)
        print("  [OK] %s (day %d)  已完成 %d 集" % (ep_id, day, done), flush=True)

    print("\n完成，输出: %s（共 %d 集）" % (out_path, len(generated)), flush=True)
    print("下一步: python tools/content_check.py %s" % out_path, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
