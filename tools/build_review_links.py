# -*- coding: utf-8 -*-
"""build_review_links.py —— 自动生成复习网络 links_to。

算法：每集的 review.review_days 定义相对复习间隔（如 [1,3,7,21]）。
对每条间隔 d，找到 day = 本集day - d 的那一集，作为"该在何时回看本集"的锚点，
并把它写入本集的 links_to（用 ep 号）。同时在被链接集的 review 里不动，
只建立"本集 → 往期集"的单向复习线索，渲染成"第 X 天回看时联动复习某集"。

这样做让 links_to 从空数组变成可追溯、可渲染的真实复习网络。
幂等：重复运行会覆盖旧的 links_to，不会累加。
"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def build(data):
    eps = sorted(data["episodes"], key=lambda e: e["day"])
    by_day = {e["day"]: e["ep"] for e in eps}
    linked = 0
    for e in eps:
        review = e["content"].setdefault("review", {})
        days = review.get("review_days") or [1, 3, 7, 21]
        links = []
        for step in days:
            target_day = e["day"] - step
            if target_day in by_day:
                links.append(by_day[target_day])
        review["links_to"] = links
        if links:
            linked += 1
    return linked


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=str(ROOT / "data" / "generated_content.json"))
    args = ap.parse_args()
    p = Path(args.input)
    data = json.load(open(p, encoding="utf-8"))
    n = build(data)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print("已为 %d 集建立复习网络 links_to（共 %d 集）" % (n, len(data["episodes"])))
    # 抽查
    for e in data["episodes"][:5]:
        print("  %s day%-3d links_to=%s" % (
            e["ep"], e["day"], e["content"]["review"].get("links_to")))


if __name__ == "__main__":
    main()
