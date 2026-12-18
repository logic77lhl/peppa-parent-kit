# -*- coding: utf-8 -*-
"""render_daily_cards.py —— 把内容 JSON 渲染成 A4 双栏打印版学习单。

输入遵循 schema/peppa_daily_content.schema.json（见 samples/content_gold.json）。
默认输出 HTML；加 --pdf 时调用本机 Edge 无头模式打印成 PDF。

用法:
    python tools/render_daily_cards.py
    python tools/render_daily_cards.py --input samples/content_gold.json --out my_cards
    python tools/render_daily_cards.py --pdf          # 额外生成 PDF（需要 Edge）
"""
import argparse
import datetime
import html
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import kid_motifs  # noqa: E402
DEFAULT_INPUT = ROOT / "samples" / "content_gold.json"

# 11 种日型 → (序号, 显示名, 重点区块class, 重点名)。
# 重点区块用 box-shadow inset 高亮，不占布局高度（避免打印溢出）。
DAY_TYPES = {
    "新剧日": (0, "📺 新剧日", "plot", "剧情"),
    "台词日": (1, "🗣 台词日", "lines", "跟读金句"),
    "单词日": (2, "🔤 单词日", "words", "今日单词"),
    "动手日": (3, "✋ 动手日", "play", "玩一玩"),
    "创作日": (4, "🎨 创作日", "play", "玩一玩"),
    "家庭日": (5, "👨‍👩‍👧 家庭日", "play", "玩一玩"),
    "复习日": (6, "🔁 复习日", "review", "间隔复习"),
    "主题周": (7, "🗓 主题周", "plot", "剧情"),
    "里程碑日": (8, "🏁 里程碑日", "core", "核心道理"),
    "反转日": (9, "🔄 反转日", "askbox", "问一问"),
    "无屏幕日": (10, "🚫 无屏幕日", "play", "玩一玩"),
}
FOCUS_KEYS = ("plot", "core", "lines", "words", "play", "askbox", "review")

TIP_KIND = {"发音": "🔊", "文化": "🌍", "育儿": "💡", "安全": "🛡"}
WD = ["一", "二", "三", "四", "五", "六", "日"]


def esc(s):
    """转义为安全 HTML 文本。"""
    return html.escape("" if s is None else str(s), quote=True)


def resolve_date(ep, start_date):
    """优先用 ep.date，否则由 start_date + day 推导。"""
    if ep.get("date"):
        try:
            return datetime.date.fromisoformat(ep["date"])
        except ValueError:
            pass
    if start_date:
        try:
            return datetime.date.fromisoformat(start_date) + datetime.timedelta(days=ep["day"] - 1)
        except (ValueError, TypeError, KeyError):
            pass
    return None


def render_episode(ep, start_date):
    c = ep.get("content", {})
    title = ep.get("title", {})
    d = resolve_date(ep, start_date)
    wd = WD[d.weekday()] if d else ""
    dt = DAY_TYPES.get(ep.get("day_type"))
    if dt is None:
        dti, dty, focus, focus_name = 0, ep.get("day_type", ""), "plot", "剧情"
    else:
        dti, dty, focus, focus_name = dt

    plot = c.get("plot", {})
    core = c.get("core", {})
    play = c.get("play", {})
    review = c.get("review", {}) or {}

    beats_html = "".join(
        '<li class="beat"><span class="bt">{t}</span><span class="bd">{m} {d}</span></li>'.format(
            t=esc(b.get("stage")), m=kid_motifs.motif(b.get("graphic")),
            d=esc(b.get("desc")))
        for b in c.get("beats", []))

    roles_html = "".join(
        '<tr><td class="who">{who}</td><td class="mood">{mood}</td>'
        '<td class="learn">{learn}</td><td class="say">{say}</td></tr>'.format(
            who=esc(r.get("who")), mood=esc(r.get("emotion_path")),
            learn=esc(r.get("learned")), say=esc(r.get("say")))
        for r in c.get("roles", []))

    words_html = "".join(
        '<div class="word L{lv}"><div class="w1"><span class="wm">{m}</span>'
        '<span class="w-en">{en}</span>'
        '<span class="w-ipa">{ipa}</span><span class="w-lv">L{lv}</span>'
        '<span class="w-pos">{pos}</span></div><span class="w-zh">{zh}</span>'
        '<span class="w-ex">{ex}</span></div>'.format(
            m=kid_motifs.motif(w.get("graphic")),
            en=esc(w.get("en")), ipa=esc(w.get("ipa")), zh=esc(w.get("zh")),
            lv=esc(w.get("level", 2)), pos=esc(w.get("pos", "")),
            ex=esc(w.get("example")))
        for w in c.get("words", []))

    lines_html = "".join(
        '<div class="line"><p class="le">{en}</p><p class="lz">{zh}</p>'
        '<p class="lw">💡 {why}</p></div>'.format(
            en=esc(l.get("en")), zh=esc(l.get("zh")), why=esc(l.get("why")))
        for l in c.get("lines", []))

    asks_html = "".join(
        '<div class="ask a-{i}"><span class="atag">{t}</span><span class="aq">{q}</span>'
        '<span class="ae">{e}</span></div>'.format(
            i=min(i, 2), t=esc(a.get("type")), q=esc(a.get("q")),
            e=("（" + esc(a.get("expect")) + "）") if a.get("expect") else "")
        for i, a in enumerate(c.get("ask", [])))

    mats_html = "".join('<span class="mat">{}</span>'.format(esc(m))
                        for m in play.get("materials", []))

    quiz_html = "".join(
        '<div class="qitem"><span class="qn">Q{i}</span><span class="qq">{q}</span>'
        '<span class="qopts">{opts}</span></div>'.format(
            i=i + 1, q=esc(q.get("q")),
            opts="　".join(("✓ " if j == q.get("answer") else "□ ") + esc(o)
                          for j, o in enumerate(q.get("options", []))))
        for i, q in enumerate(c.get("quiz", [])))

    tips_html = "".join(
        '<div class="tip"><span class="th">{h} {k}</span><p>{t}</p></div>'.format(
            h=TIP_KIND.get(tp.get("kind"), "•"), k=esc(tp.get("kind")),
            t=esc(tp.get("text")))
        for tp in c.get("tips", []))

    concepts = "".join('<span class="chip">{}</span>'.format(esc(x))
                       for x in c.get("concepts", []))
    keywords = "、".join(esc(x) for x in core.get("keywords", []))
    review_days = "、".join(str(x) for x in review.get("review_days", []))
    links = review.get("links_to") or []
    links_str = ("联动复习：" + "、".join(esc(x) for x in links)) if links else ""

    date_str = "{} 星期{}".format(d.isoformat(), wd) if d else "（未标日期）"

    return """
<section class="card dt{dti} focus-{focus}">
  <header>
    <div class="date">第 {day} 天 · {date}</div>
    <div class="dtype">{dty}</div>
  </header>
  <h1><span class="epno">{ep}</span>{zh} <span class="en">{en}</span></h1>
  <div class="chips">{concepts}<span class="focus-tag">★ 今日重点：{focus_name}</span></div>
  <div class="cols">
  <div class="col">
    <section class="blk plot"><h2>剧情</h2><p>{plot}</p>
      </section>
    <section class="blk core"><h2>核心 · {emotion}</h2><p>{core}</p>
      <p class="kw">关键词：{keywords}</p></section>
    <section class="blk beats"><h2>场景时间轴</h2><ol class="timeline">{beats}</ol></section>
    <section class="blk roles"><h2>角色与情绪</h2>
      <table class="rtable"><tr><th>角色</th><th>情绪变化</th><th>这集学到</th><th>代表台词</th></tr>{roles}</table></section>
    <section class="blk play"><h2>玩一玩 · {dur} 分钟</h2><p>{play}</p>
      <p class="lang">英文句型：{lang_en}</p>
      <div class="mats"><b>需要准备：</b>{mats}</div></section>
  </div>
  <div class="col">
    <section class="blk words"><h2>今日单词</h2>{words}</section>
    <section class="blk lines"><h2>跟读金句</h2>{lines}</section>
    <section class="blk askbox"><h2>问一问</h2>{asks}</section>
    <section class="blk tips"><h2>家长提示</h2>{tips}</section>
    <section class="blk quiz"><h2>小测验</h2>{quiz}</section>
    <section class="blk review"><h2>间隔复习</h2><p>第 {rd} 天回看 · {prompt}</p>
      {links_str}</section>
  </div>
  </div>
  <footer><span class="chk">☐ 完成情况：____________</span><span class="stamp">今日打卡 ⬜</span></footer>
</section>""".format(
        dti=dti % 7, day=esc(ep.get("day")), date=esc(date_str), dty=esc(dty),
        focus=focus, focus_name=esc(focus_name),
        ep=esc(ep.get("ep")), zh=esc(title.get("zh")), en=esc(title.get("en")),
        concepts=concepts, plot=esc(plot.get("summary")),
        emotion=esc(core.get("emotion", "")), core=esc(core.get("lesson")),
        keywords=keywords, beats=beats_html, roles=roles_html,
        dur=esc(play.get("duration_min", "?")), play=esc(play.get("activity")),
        lang_en=esc(play.get("lang_en")), mats=mats_html, words=words_html,
        lines=lines_html, asks=asks_html, tips=tips_html, quiz=quiz_html,
        rd=esc(review_days), prompt=esc(review.get("recall_prompt", "")),
        links_str=('<p class="links">{ls}</p>'.format(ls=links_str) if links_str else ""),
    )


CSS = """
@page{size:A4 portrait;margin:6mm}
*{box-sizing:border-box;margin:0}
body{font-family:"Microsoft YaHei","PingFang SC",sans-serif;background:#efe7da;
  padding:10px;-webkit-print-color-adjust:exact;print-color-adjust:exact}
.card{width:190mm;min-height:272mm;margin:0 auto 8mm;background:#fffdf8;
  border-radius:5mm;padding:8mm 9mm 7mm;box-shadow:0 2px 9px rgba(0,0,0,.16);
  page-break-after:always;display:flex;flex-direction:column;gap:2.6mm}
.card header{display:flex;justify-content:space-between;align-items:center}
.date{font-size:9pt;color:#8a7a63}
.dtype{font-size:10pt;font-weight:bold;color:#fff;background:#e8843c;
  padding:1mm 3mm;border-radius:4mm}
.dt1 .dtype{background:#4c9f70}.dt2 .dtype{background:#4a90d9}
.dt3 .dtype{background:#c9564c}.dt4 .dtype{background:#8e6cb8}
.dt5 .dtype{background:#d98c3f}.dt6 .dtype{background:#4c9f70}
h1{font-size:14pt;color:#4a3728;line-height:1.25}
.epno{font-size:9.5pt;color:#b09a7c;margin-right:2mm}
h1 .en{font-size:10pt;color:#9a8570;font-weight:normal;margin-left:2mm}
.chips{display:flex;gap:1.4mm;flex-wrap:wrap;margin-top:-1mm}
.chip{font-size:7.5pt;background:#f3e8d7;color:#7a6248;
  padding:.6mm 2mm;border-radius:3mm}
.focus-tag{font-size:7.5pt;background:#c9564c;color:#fff;
  padding:.6mm 2mm;border-radius:3mm;font-weight:bold}
/* 日型重点区块：inset 描边高亮，不占布局高度 */
.focus-plot .plot,.focus-core .core,.focus-lines .lines,.focus-words .words,
.focus-play .play,.focus-askbox .askbox,.focus-review .review{
  box-shadow:inset 0 0 0 0.8mm #e8843c;
  outline:none}
.focus-lines .lines,.focus-askbox .askbox{box-shadow:inset 0 0 0 .8mm #4a90d9}
.focus-words .words{box-shadow:inset 0 0 0 .8mm #4c9f70}
.focus-review .review{box-shadow:inset 0 0 0 .8mm #8e6cb8}
.focus-play .play{box-shadow:inset 0 0 0 .8mm #c9564c}
.focus-core .core{box-shadow:inset 0 0 0 .8mm #d98c3f}
.focus-plot .plot{box-shadow:inset 0 0 0 .8mm #e8843c}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:5mm;align-items:start}
.col{display:flex;flex-direction:column;gap:2.4mm;min-width:0}
.blk h2{font-size:9.5pt;color:#c9564c;margin-bottom:.8mm;
  border-left:2.2mm solid #e8843c;padding-left:1.6mm}
.blk p{font-size:10.5pt;line-height:1.5;color:#4a3728}
.plot p{font-size:11pt}.src-en{font-size:8pt!important;color:#9a8570;
  font-style:italic;margin-top:.8mm}
.core{background:#eff6f0;border-radius:2.2mm;padding:1.4mm 2.2mm}
.core h2{color:#4c9f70;border-color:#4c9f70}
.core p{font-size:9pt;font-weight:bold;color:#3d7a52}
.core .kw{font-size:8pt!important;font-weight:normal;color:#7a6248;margin-top:.5mm}
.timeline{list-style:none}
.beat{display:grid;grid-template-columns:13mm 1fr;gap:.6mm 1.6mm;
  padding:.7mm 0;border-bottom:1px dashed #eee2cf}
.bt{font-size:8pt;font-weight:bold;color:#e8843c}
.bd{font-size:9.5pt;color:#4a3728;line-height:1.32}
.be{grid-column:2;font-size:8.5pt;color:#7c6a55;font-style:italic}
.rtable{width:100%;border-collapse:collapse;font-size:8.5pt}
.rtable th{background:#f3e8d7;color:#7a6248;font-size:7pt;
  text-align:left;padding:.7mm 1.2mm}
.rtable td{border-bottom:1px dashed #eee2cf;padding:.8mm 1.2mm;
  color:#4a3728;line-height:1.3}
.rtable .who{font-weight:bold;color:#b0682f;white-space:nowrap}
.rtable .mood{color:#7c6a55}.rtable .say{font-style:italic;color:#4a90d9;font-size:8pt}
.word{display:flex;flex-wrap:wrap;align-items:baseline;gap:1.4mm;
  padding:.6mm 0;border-bottom:1px dashed #eee2cf}
.w1{display:flex;align-items:baseline;gap:1.4mm;min-width:56mm}
.wm{font-size:9pt;flex:0 0 auto}
.w-en{font-weight:bold;color:#4a90d9;font-size:10pt}
.w-ipa{color:#9a8570;font-size:7.5pt}
.w-lv{font-size:6.5pt;color:#b09a7c;border:1px solid #e3d5bf;
  border-radius:1.4mm;padding:0 1mm}
.w-pos{font-size:7pt;color:#a08050}
.w-zh{font-size:9.5pt;color:#4a3728;min-width:26mm}
.w-ex{font-size:9pt;color:#4c9f70;font-style:italic;flex:1}
.lines .line{background:#f0f5f0;border-radius:2.2mm;padding:1.3mm 2mm;margin-bottom:.8mm}
.le{font-size:10pt!important;font-weight:bold;color:#2f6b45}
.lz{font-size:9.5pt!important;color:#556;margin-top:.3mm}
.lw{font-size:8.3pt!important;color:#a08050;margin-top:.4mm}
.askbox .ask{display:flex;gap:1.6mm;align-items:baseline;padding:.6mm 0}
.atag{flex:0 0 auto;font-size:7pt;color:#fff;background:#4a90d9;
  border-radius:1.8mm;padding:.3mm 1.6mm}
.a1 .atag{background:#4c9f70}.a2 .atag{background:#8e6cb8}
.aq{font-size:10.2pt;color:#4a3728;line-height:1.38}
.ae{font-size:8pt;color:#9a8570}
.play{background:#fdf3e3;border-radius:2.2mm;padding:1.4mm 2.2mm}
.play h2{color:#b0682f;border-color:#e8a34c}
.lang{font-size:8.5pt!important;color:#4a90d9;margin-top:.6mm}
.mats{margin-top:1.2mm;font-size:8.8pt;color:#8a7a63}
.mats b{color:#b0682f;font-weight:bold}
.mat{display:inline-block;background:#fff;border:1px solid #ecd9bd;
  border-radius:2mm;padding:.2mm 1.6mm;margin:0 1mm .6mm 0}
.tip{display:flex;gap:1.6mm;align-items:baseline;padding:.5mm 0}
.th{flex:0 0 auto;font-size:7.5pt;font-weight:bold;color:#fff;
  background:#8e6cb8;border-radius:2mm;padding:.3mm 1.6mm}
.tip p{font-size:9.5pt;line-height:1.38}
.qitem{display:flex;align-items:baseline;gap:1.4mm;padding:.7mm 0;
  font-size:9.5pt;line-height:1.38}
.qn{font-size:7pt;font-weight:bold;color:#fff;background:#e8843c;
  border-radius:50%;padding:.2mm 1.2mm;flex:0 0 auto}
.qq{color:#4a3728;font-weight:bold;flex:0 0 auto}
.qopts{color:#7c6a55;font-size:9pt}
.review{background:#f7f7f2;border-radius:2.2mm;padding:1.2mm 2.2mm}
.review h2{color:#7a9a6b;border-color:#9bbf8a}
.review p{font-size:8.5pt!important;color:#7a6248}
.review .links{font-size:7.5pt!important;color:#8e6cb8;margin-top:.4mm}
footer{margin-top:auto;display:flex;justify-content:space-between;
  align-items:center;padding-top:1.4mm;border-top:2px dashed #e8d9c0}
.chk{font-size:9pt;color:#7a6248}
.stamp{font-size:9.5pt;color:#c9564c;font-weight:bold}
@media print{
  @page{size:A4 portrait;margin:6mm}
  html,body{margin:0;padding:0;width:auto;background:#fff}
  body{-webkit-print-color-adjust:exact;print-color-adjust:exact}
  /* 保持双栏；小幅缩字号让每集完整落在一页（不裁切，靠自然流验证） */
  .cols{grid-template-columns:1fr 1fr;gap:3mm}
  .card header{font-size:8pt}
  .blk h2{font-size:8pt;margin-bottom:.6mm}
  .blk p{font-size:7.5pt!important;line-height:1.2}
  .col{gap:.8mm}
  .beat{padding:.2mm 0}.bd{font-size:7.5pt!important;line-height:1.15}
  .word{padding:.2mm 0}.w-en{font-size:8pt!important}.w-zh{font-size:7.5pt!important}
  .w-ex{font-size:7pt!important}
  .askbox .ask{padding:.2mm 0}.aq{font-size:8pt!important;line-height:1.2}
  .tip{padding:.15mm 0}.tip p{font-size:7.5pt!important;line-height:1.15}
  .qitem{padding:.2mm 0;font-size:7.5pt!important;line-height:1.15}
  .le{font-size:8pt!important}.lz{font-size:7.5pt!important}.lw{font-size:6.5pt!important}
  .rtable{font-size:6.5pt}.rtable td{padding:.3mm .8mm;line-height:1.1}
  .rtable .say{font-size:6pt!important}
  .core p{font-size:7.5pt!important}
  h1{font-size:10.5pt}
  footer{margin-top:1mm}
}
"""


def build_html(data):
    meta = data.get("meta", {})
    start = meta.get("start_date")
    cards = [render_episode(ep, start) for ep in data.get("episodes", [])]
    title = esc(meta.get("title", "小猪佩奇 · 每日亲子学习单"))
    return ("<!DOCTYPE html><html lang=\"zh\"><head><meta charset=\"utf-8\">"
            "<title>{}</title><style>{}</style></head><body>{}</body></html>"
            .format(title, CSS, "".join(cards))), len(cards)


def find_edge():
    candidates = [
        os.environ.get("EDGE_PATH"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files (x86)\Microsoft\EdgeWebView\Application\msedgewebview2.exe",
        "/usr/bin/microsoft-edge", "/usr/bin/msedge",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ]
    for p in candidates:
        if p and Path(p).exists():
            return p
    return shutil.which("msedge") or shutil.which("microsoft-edge")


def to_pdf(html_path, pdf_path):
    edge = find_edge()
    if not edge:
        return False, "未找到 Edge 浏览器；已生成 HTML，可用浏览器另存为 PDF。"
    cmd = [edge, "--headless=new", "--disable-gpu", "--no-sandbox",
           "--print-to-pdf={}".format(pdf_path),
           "--no-pdf-header-footer", html_path.resolve().as_uri()]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if Path(pdf_path).exists() and Path(pdf_path).stat().st_size > 0:
            return True, "PDF 已生成：{}".format(pdf_path)
        return False, "Edge 打印失败：{}".format((r.stderr or r.stdout).strip()[:300])
    except Exception as e:  # noqa: BLE001
        return False, "Edge 打印异常：{}".format(e)


def main(argv=None):
    p = argparse.ArgumentParser(description="内容 JSON → A4 双栏打印版学习单")
    p.add_argument("--input", default=str(DEFAULT_INPUT), help="输入内容 JSON")
    p.add_argument("--out", default=None, help="输出文件名（不含扩展名），默认取输入文件名")
    p.add_argument("--pdf", action="store_true", help="额外用 Edge 打印成 PDF")
    args = p.parse_args(argv)

    inp = Path(args.input)
    if not inp.exists():
        print("[FAIL] 输入文件不存在：{}".format(inp))
        return 2
    with inp.open(encoding="utf-8") as f:
        import json
        data = json.load(f)
    if not data.get("episodes"):
        print("[FAIL] episodes 为空：{}".format(inp))
        return 1

    html_doc, n = build_html(data)
    out_base = Path(args.out) if args.out else ROOT / "samples" / inp.stem
    out_base = out_base.resolve()
    out_base.parent.mkdir(parents=True, exist_ok=True)
    html_path = out_base.with_suffix(".html")
    html_path.write_text(html_doc, encoding="utf-8")
    print("已生成 {}（{} 张卡片，{} 字节）".format(html_path, n, len(html_doc)))

    if args.pdf:
        ok, msg = to_pdf(html_path, out_base.with_suffix(".pdf"))
        print(msg)
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
