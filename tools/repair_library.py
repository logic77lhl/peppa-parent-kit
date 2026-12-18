# -*- coding: utf-8 -*-
"""repair_library.py —— 全库后处理与修复（不调用任何模型，零额度消耗）。

做三件事：
  1. 修复结构损坏：beats 缺 en 键 / 非字符串 → 补空串；quiz.answer 越界 → 修正。
  2. quiz 选项轮换：消除"答案总在 A"（normalize_quiz，幂等）。
  3. quality 回填：全库补齐自检字段（build_quality）。

用法:
  python tools/repair_library.py                 # 原地修复 + 报告
  python tools/repair_library.py --dry-run       # 只报告不改
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from batch_generate import (  # noqa: E402
    BEAT_STAGES, DEFAULT_OUT, QUIZ_KINDS, build_quality, normalize_quiz,
)

BEAT_KEYS = {"stage", "desc", "en"}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=str(DEFAULT_OUT))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    path = Path(args.input)
    doc = json.load(open(path, encoding="utf-8"))
    eps = doc["episodes"]

    fixed_beats = fixed_quiz = bad_stage = bad_kind = 0
    for e in eps:
        c = e.get("content") or {}
        for b in c.get("beats") or []:
            if "en" not in b or not isinstance(b.get("en"), str):
                b["en"] = ""
                fixed_beats += 1
            if b.get("stage") not in BEAT_STAGES:
                bad_stage += 1
        for q in c.get("quiz") or []:
            opts, ans = q.get("options"), q.get("answer")
            if isinstance(opts, list) and opts and (not isinstance(ans, int)
                                                    or not 0 <= ans < len(opts)):
                q["answer"] = 0
                fixed_quiz += 1
            if "kind" in q and q["kind"] not in QUIZ_KINDS:
                q.pop("kind")
                bad_kind += 1

    before = [q.get("answer") for e in eps for q in (e.get("content") or {}).get("quiz", [])]
    prev = []
    for e in eps:
        c = e.get("content") or {}
        normalize_quiz(c, e.get("day", 1))
        e["quality"] = build_quality(c, prev, e.get("difficulty"), e.get("day"))
        prev.append(c)
    after = [q.get("answer") for e in eps for q in (e.get("content") or {}).get("quiz", [])]

    print("集数 %d" % len(eps))
    print("修复 beats 缺/坏 en 键: %d" % fixed_beats)
    print("修复 quiz.answer 越界: %d" % fixed_quiz)
    print("beats.stage 非法枚举: %d（需人工/重生成）" % bad_stage)
    print("quiz.kind 非法枚举(已删): %d" % bad_kind)
    print("quiz 答案位置 前 %s → 后 %s" % (
        {i: before.count(i) for i in sorted(set(before))},
        {i: after.count(i) for i in sorted(set(after))}))
    issues = sum(1 for e in eps if (e.get("quality") or {}).get("issues"))
    print("quality 已回填 %d 集，其中 %d 集有 issues" % (len(eps), issues))

    if args.dry_run:
        print("[dry-run] 未写盘")
        return 0

    shutil.copy2(path, str(path) + ".bak")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    print("已写回 %s（备份 %s.bak）" % (path, path.name))
    return 0


if __name__ == "__main__":
    sys.exit(main())
