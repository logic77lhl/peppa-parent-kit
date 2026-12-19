"""一次性修复：把 number=None 特别集遗留的 id 型 ep 编号改为顺延编号。

背景：TVMaze 第 4 季有两集特别集 number=null，旧版 all_summary_episodes() 用
TVMaze id 兜底，生成 "4-975318" / "4-975322"，不匹配 ep 格式 ^[0-9]+-[0-9]{2}$。
tools/batch_generate.py 已改为接在该季最大集号之后顺延（4-53 / 4-54），
本脚本把已生成的 data/generated_content.json 里对应记录的 ep 字段同步过去。

只改 ep 字段，其余内容、day 序号、日期一律不动。
"""
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "generated_content.json"
PAT = re.compile(r"^[0-9]+-[0-9]{2}$")

sys.path.insert(0, str(ROOT / "tools"))
import batch_generate as bg  # noqa: E402


def main():
    doc = json.loads(OUT.read_text(encoding="utf-8"))
    eps = doc["episodes"]

    # 新编号方案：ep -> ep（按 title.en + airdate 精确配对，避免错位）
    pool = bg.all_summary_episodes()
    new_by_key = {(e["raw"]["name"], e["raw"].get("airdate")): e["ep"] for e in pool}

    fixed, skipped = [], []
    for rec in eps:
        if PAT.match(str(rec.get("ep", ""))):
            continue
        key = (rec["title"]["en"], rec.get("airdate"))
        new = new_by_key.get(key)
        if not new:
            skipped.append((rec["ep"], key))
            continue
        fixed.append((rec["ep"], new))
        rec["ep"] = new

    if skipped:
        print("未能配对，跳过（需人工处理）:")
        for old, key in skipped:
            print("  ", old, key)
        sys.exit(1)

    if not fixed:
        print("无需修复，ep 编号全部合法。")
        return

    codes = [r["ep"] for r in eps]
    assert len(codes) == len(set(codes)), "修复后 ep 编号出现重复"
    assert all(PAT.match(c) for c in codes), "修复后仍有非法 ep 编号"

    bak = OUT.with_suffix(".json.pre-epfix.bak")
    shutil.copy2(OUT, bak)
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

    print("备份:", bak)
    print("修复 %d 条:" % len(fixed))
    for old, new in fixed:
        print("   %s -> %s" % (old, new))


if __name__ == "__main__":
    main()
