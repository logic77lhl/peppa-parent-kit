# -*- coding: utf-8 -*-
"""progress.py —— 一条命令查看项目完成度（只读，随时可跑）。

用法: python tools/progress.py
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    gen = ROOT / "data" / "generated_content.json"
    tv = ROOT / "data" / "tvmaze_peppa_episodes.json"
    pdf = ROOT / "佩奇亲子共读26天.pdf"

    data = json.load(open(gen, encoding="utf-8"))
    eps = data["episodes"]
    n = len(eps)

    seasons = json.load(open(tv, encoding="utf-8"))["seasons"]
    total_raw = sum(len(s["episodes"]) for s in seasons)
    total_with_summary = sum(1 for s in seasons for x in s["episodes"] if x.get("summary"))

    days = [e["day"] for e in eps]
    links = sum(1 for e in eps if e["content"].get("review", {}).get("links_to"))

    print("=" * 46)
    print("  佩奇亲子共读 · 项目进度")
    print("=" * 46)
    print(f"  内容集数        : {n} / 341 集（有摘要的）  [{n/341*100:.1f}%]")
    print(f"  对照全部数据    : {n} / {total_raw} 集")
    print(f"  day 覆盖        : {min(days)} - {max(days)}" if days else "  day 覆盖: -")
    print(f"  复习网络        : {links} / {n} 集已建立 links_to")
    print(f"  四设计完成      : ①日型 ②配图 ③复习网络 已完成 | ④全量内容进行中")
    print(f"  测试            : 16 项")
    if pdf.exists():
        import datetime
        mt = datetime.datetime.fromtimestamp(pdf.stat().st_mtime)
        mb = pdf.stat().st_size / (1024 * 1024)
        stamp = mt.strftime("%m-%d %H:%M")
        print("  PDF 交付件      : 存在（%.1fMB, 更新于 %s）" % (mb, stamp))
    else:
        print("  PDF 交付件      : 未生成")
    print("=" * 46)
    print("  继续生成: python tools/batch_generate.py --limit 40 --model global:hy4flash")
    print("  全量回填: python tools/build_review_links.py")
    print("  重新渲染: python tools/render_daily_cards.py --input data/generated_content.json --out 佩奇亲子共读 --pdf")


if __name__ == "__main__":
    main()
