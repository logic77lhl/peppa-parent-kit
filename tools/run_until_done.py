# -*- coding: utf-8 -*-
"""run_until_done.py —— 周末长跑驱动：串行、慢速、退避，直到 341 集全部完成。

为什么需要它：
  batch_generate.py 跑一批就退出，失败的集进失败队列；人工盯着补跑不现实。
  本驱动循环「跑一批 -> 补失败 -> 再跑」，直到没有待生成也没有失败集为止。

用法:
  python tools/run_until_done.py --model global:deepseek-v4.1-flash
  python tools/run_until_done.py --model global:deepseek-v4.1-flash --batch 20 --pace 30

全程单线程，不并发。日志同时写到 data/run.log，便于离开后回看。
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GEN = ROOT / "tools" / "batch_generate.py"
OUT = ROOT / "data" / "generated_content.json"
LOG = ROOT / "data" / "run.log"


def log(msg):
    line = time.strftime("[%Y-%m-%d %H:%M:%S] ") + msg
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def state():
    """返回 (已有集数, 失败集数, 目标集数)。"""
    eps = 0
    if OUT.exists():
        eps = len(json.load(open(OUT, encoding="utf-8"))["episodes"])
    fp = Path(str(OUT) + ".failed.json")
    failed = len(json.load(open(fp, encoding="utf-8"))) if fp.exists() else 0
    return eps, failed, 341


def run(cmd):
    log("RUN " + " ".join(str(c) for c in cmd))
    p = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    tail = (p.stdout or "").strip().splitlines()[-6:]
    for t in tail:
        log("  " + t)
    if p.returncode != 0:
        log("  [exit %d] %s" % (p.returncode, (p.stderr or "").strip()[-300:]))
    return p.returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="global:deepseek-v4.1-flash")
    ap.add_argument("--batch", type=int, default=20, help="每批集数")
    ap.add_argument("--pace", type=float, default=30.0, help="集间隔秒")
    ap.add_argument("--attempts", type=int, default=6, help="单集最大尝试轮数")
    ap.add_argument("--max-rounds", type=int, default=200, help="最多循环轮数")
    ap.add_argument("--gap", type=float, default=120.0, help="批次之间的休息秒数")
    args = ap.parse_args()

    base = [sys.executable, str(GEN), "--model", args.model,
            "--pace", str(args.pace), "--attempts", str(args.attempts)]

    for rnd in range(1, args.max_rounds + 1):
        eps, failed, total = state()
        log("=== 第 %d 轮 | 已有 %d/%d | 失败队列 %d ===" % (rnd, eps, total, failed))
        if eps >= total and failed == 0:
            log("全部完成，退出。")
            return 0
        if failed:
            run(base + ["--retry-failed"])
        eps, failed, total = state()
        if eps < total:
            run(base + ["--start", "1", "--limit", str(args.batch)])
        eps, failed, total = state()
        log("--- 本轮结束 | 已有 %d/%d | 失败队列 %d ---" % (eps, total, failed))
        if eps >= total and failed == 0:
            log("全部完成，退出。")
            return 0
        time.sleep(args.gap)
    log("达到最大轮数，人工介入。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
