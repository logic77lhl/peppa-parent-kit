# -*- coding: utf-8 -*-
"""content_check.py —— 每日内容质量校验器

用法:
    python tools/content_check.py daily_content.json [more.json ...]

校验五类问题:
  1. 结构   —— 必填字段缺失、类型错、枚举值非法（优先用 JSON Schema）
  2. 数量   —— 单词/问题/时间轴拍数是否达下限
  3. 咬合   —— 提问/玩法/金句是否真的提到本集的东西（关键词重合度）
  4. 重复   —— 30 天滑动窗口内，问题/玩法/金句是否与往期雷同
  5. 难度   —— 是否与 day_type + difficulty 档位相符

若安装了 jsonschema，会先用 schema/peppa_daily_content.schema.json 做结构校验，
再执行下面的业务规则；未安装时退化为内置结构检查（核心校验不依赖第三方库）。
"""
import json
import re
import sys
from pathlib import Path

# Windows 控制台中文输出。用 reconfigure 就地改编码，不替换 sys.stdout 对象，
# 否则会破坏 pytest 等工具的捕获（捕获对象的 buffer 被接管后 teardown 会崩溃）。
try:
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "schema" / "peppa_daily_content.schema.json"

DAY_TYPE_SET = {"新剧日", "台词日", "单词日", "动手日", "创作日", "家庭日", "复习日",
                "主题周", "里程碑日", "反转日", "无屏幕日"}
ASK_TYPE_SET = {"回忆", "联系生活", "想象", "情绪", "判断", "预测"}
STAGE_SET = {"开场", "铺垫", "转折", "小冲突", "高潮", "解决", "结尾"}
TIP_KIND_SET = {"发音", "文化", "育儿", "安全"}
PLOT_SOURCE_SET = {"tvmaze", "tmdb", "bilibili_subtitle", "llm"}

# 注意：中文串不能用 split() 分词，必须逐字符建集合。
STOP = set("的了是在有和就都而及与也很不你我他她它们个这那什么怎么样的吗吧啊要会能对从把被给让过还")
# 单字停用词中，部分同时是实词（如「会」「对」「从」），咬合度不剔除它们，
# 仅 norm() 用于重复检测时剔除。保留一份宽松停用集给咬合场景。
STOP_BITE = {"的", "了", "是", "在", "和", "就", "都", "而", "及", "与", "也", "很",
             "不", "吗", "吧", "啊", "着", "过"}


def norm(s, bite=False):
    """归一化文本：去标点、转小写、去停用词。bite=True 时用宽松停用集。"""
    s = str(s).lower()
    s = re.sub(r"[，。！？、；：\"'（）()\[\]…—·,.!?;:]", "", s)
    stops = STOP_BITE if bite else STOP
    return "".join(ch for ch in s if ch not in stops)


def tokens(s):
    """抽取中文 2-gram + 单字 + 英文单词，用于咬合度计算。"""
    n = norm(s, bite=True)
    zh = set(n[i:i + 2] for i in range(len(n) - 1)) if len(n) > 1 else set()
    zh |= set(n)
    en = set(re.findall(r"[a-z]{3,}", str(s).lower()))
    return zh | en


SYN = [
    ("水坑", "泥坑"), ("坑", "泥"), ("雨衣", "雨"), ("鞋", "靴"),
    ("难过", "伤心"), ("开心", "高兴"), ("玩具", "恐龙"), ("找", "寻"),
]


def syn_expand(tk):
    """把命中的同义对另一侧也加入，扩大咬合命中范围。"""
    extra = set()
    for a, b in SYN:
        if a in tk or b in tk:
            extra |= {a, b}
    return tk | extra


def schema_errors(data):
    """用 JSON Schema 做结构校验，返回错误字符串列表；库缺失或 schema 缺失时返回 None。"""
    try:
        import jsonschema
    except ImportError:
        return None
    if not SCHEMA_PATH.exists():
        return None
    with SCHEMA_PATH.open(encoding="utf-8") as f:
        schema = json.load(f)
    validator = jsonschema.Draft202012Validator(schema)
    return ["结构: " + "/".join(str(x) for x in e.absolute_path) + " " + e.message
            for e in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))]


def check_file(path, verbose=True):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    errs, warns = [], []
    se = schema_errors(data)
    if se is not None:
        errs.extend(se)

    eps = data.get("episodes", [])
    if not eps:
        print("[FAIL] {}: episodes 为空".format(path))
        return 1

    seen_days = set()
    hist = []      # 滑动窗口 [{'days': day, 'asks': [], 'play': '', 'lines': []}]
    WINDOW = 30

    for e in eps:
        ep = e.get("ep", "??")
        day = e.get("day")
        c = e.get("content", {})

        # ---------- 1. 结构（内置补充，覆盖 schema 之外的一致性）----------
        for f in ("ep", "day", "title", "day_type", "difficulty", "content"):
            if f not in e:
                errs.append("{}: 缺字段 {}".format(ep, f))
        if not re.match(r"^\d+-\d{2}$", str(ep)):
            errs.append("{}: ep 格式应为 season-episode".format(ep))
        if day in seen_days:
            errs.append("{}: day={} 重复".format(ep, day))
        seen_days.add(day)
        if e.get("day_type") not in DAY_TYPE_SET:
            errs.append("{}: day_type 非法 '{}'".format(ep, e.get("day_type")))
        if e.get("difficulty") not in {"简单", "中等", "挑战"}:
            errs.append("{}: difficulty 非法".format(ep))
        t = e.get("title", {})
        if not t.get("zh") or not t.get("en"):
            errs.append("{}: title 需含 zh 与 en".format(ep))

        # ---------- 2. 数量 ----------
        plot = c.get("plot", {})
        if not plot.get("summary"):
            errs.append("{}: plot.summary 缺失".format(ep))
        else:
            L = len(plot["summary"])
            if L > 160:
                warns.append("{}: plot.summary {} 字，超出建议上限 160".format(ep, L))
            if L < 30:
                warns.append("{}: plot.summary 仅 {} 字，可能过短".format(ep, L))
        if plot.get("source") not in PLOT_SOURCE_SET:
            warns.append("{}: plot.source 未标注或非法".format(ep))

        core = c.get("core", {})
        if not core.get("lesson"):
            errs.append("{}: core.lesson 缺失".format(ep))
        if not (2 <= len(core.get("keywords", [])) <= 4):
            warns.append("{}: core.keywords 应为 2-4 个".format(ep))

        beats = c.get("beats", [])
        if not (3 <= len(beats) <= 6):
            errs.append("{}: beats 应为 3-6 拍，实际 {}".format(ep, len(beats)))
        for i, b in enumerate(beats):
            if b.get("stage") not in STAGE_SET:
                errs.append("{}: beats[{}].stage 非法 '{}'".format(ep, i, b.get("stage")))
            if not b.get("desc"):
                errs.append("{}: beats[{}].desc 缺失".format(ep, i))

        words = c.get("words", [])
        if not (3 <= len(words) <= 6):
            errs.append("{}: words 应为 3-6 个，实际 {}".format(ep, len(words)))
        for i, w in enumerate(words):
            for f in ("en", "ipa", "zh", "level"):
                if f not in w:
                    errs.append("{}: words[{}] 缺 {}".format(ep, i, f))
            lv = w.get("level")
            if lv is not None and not (isinstance(lv, int) and 1 <= lv <= 3):
                errs.append("{}: words[{}].level 应为 1-3 整数".format(ep, i))
        ens = [w.get("en", "").lower() for w in words]
        if len(ens) != len(set(ens)):
            warns.append("{}: words 内部有重复单词".format(ep))

        lines = c.get("lines", [])
        if not (1 <= len(lines) <= 3):
            errs.append("{}: lines 应为 1-3 句".format(ep))
        for i, l in enumerate(lines):
            if not l.get("en") or not l.get("zh"):
                errs.append("{}: lines[{}] 缺 en 或 zh".format(ep, i))

        asks = c.get("ask", [])
        if not (2 <= len(asks) <= 4):
            errs.append("{}: ask 应为 2-4 条，实际 {}".format(ep, len(asks)))
        for i, a in enumerate(asks):
            if a.get("type") not in ASK_TYPE_SET:
                errs.append("{}: ask[{}].type 非法 '{}'".format(ep, i, a.get("type")))
            if not a.get("q"):
                errs.append("{}: ask[{}].q 缺失".format(ep, i))
        atypes = {a.get("type") for a in asks}
        if "回忆" not in atypes:
            warns.append("{}: ask 缺少「回忆」类问题".format(ep))
        if not atypes & {"想象", "判断", "预测"}:
            warns.append("{}: ask 缺少发散类（想象/判断/预测）".format(ep))

        play = c.get("play", {})
        if not play.get("activity"):
            errs.append("{}: play.activity 缺失".format(ep))
        if not isinstance(play.get("duration_min"), int):
            warns.append("{}: play.duration_min 未标注或非整数".format(ep))

        for i, tp in enumerate(c.get("tips", [])):
            if tp.get("kind") not in TIP_KIND_SET:
                warns.append("{}: tips[{}].kind 非法 '{}'".format(ep, i, tp.get("kind")))

        for i, q in enumerate(c.get("quiz", [])):
            opts = q.get("options", [])
            if len(opts) < 2:
                errs.append("{}: quiz[{}] 选项不足".format(ep, i))
            ans = q.get("answer")
            if ans is None:
                warns.append("{}: quiz[{}] 未给 answer".format(ep, i))
            elif not isinstance(ans, int) or not (0 <= ans < len(opts)):
                errs.append("{}: quiz[{}].answer 越界".format(ep, i))

        # ---------- 3. 咬合度 ----------
        ep_tok = syn_expand(tokens(t.get("zh", "") + " " + t.get("en", "") + " " +
                        plot.get("summary", "") + " " +
                        " ".join(b.get("desc", "") for b in beats)))
        for i, a in enumerate(asks):
            overlap = syn_expand(tokens(a.get("q", ""))) & ep_tok
            if len(overlap) == 0:
                warns.append("{}: ask[{}] 与本集内容无明显咬合".format(ep, i))
        play_ov = syn_expand(tokens(play.get("activity", ""))) & ep_tok
        if len(play_ov) == 0:
            warns.append("{}: play 未提及本集任何要素，可能过于泛用".format(ep))

        # ---------- 4. 重复检测（30 天窗口）----------
        cur_asks = [norm(a.get("q", "")) for a in asks]
        cur_play = norm(play.get("activity", ""))
        cur_lines = [norm(l.get("en", "")) for l in lines]
        dup_hit = []

        for h in hist:
            gap = day - h["day"]
            overlap = 0
            for ca in cur_asks:
                if not ca:
                    continue
                for pa in h["asks"]:
                    if pa and (pa == ca or pa in ca or ca in pa):
                        overlap += 1
                        break
            if overlap >= 2:
                dup_hit.append("提问与 {} 天前雷同".format(gap))
            ppl = h["play"]
            if ppl and cur_play and (ppl == cur_play or ppl in cur_play or cur_play in ppl):
                dup_hit.append("玩法与 {} 天前雷同".format(gap))
            for pl in h["lines"]:
                if pl and pl in cur_lines:
                    dup_hit.append("金句与 {} 天前重复".format(gap))
                    break
        if dup_hit:
            warns.append("{}: {}".format(ep, "；".join(dup_hit[:3])))

        hist.append({"day": day, "asks": cur_asks, "play": cur_play, "lines": cur_lines})
        if len(hist) > WINDOW:
            hist.pop(0)

        # ---------- 5. 难度一致性 ----------
        lvl = e.get("difficulty")
        avg_word_lv = sum(w.get("level", 2) for w in words) / max(len(words), 1)
        if lvl == "简单" and avg_word_lv > 2.4:
            warns.append("{}: 标为「简单」但平均单词难度 {:.1f} 偏高".format(ep, avg_word_lv))
        if lvl == "挑战" and avg_word_lv < 1.6:
            warns.append("{}: 标为「挑战」但单词过于简单".format(ep))
        if e.get("day_type") == "复习日" and not c.get("review"):
            warns.append("{}: 复习日缺少 review 排期".format(ep))

    tag = Path(path).name
    print("=== {} ===".format(tag))
    print("集数：{}　错误：{}　警告：{}".format(len(eps), len(errs), len(warns)))
    if errs:
        print("\n[错误]")
        for x in errs[:40]:
            print("  ✗", x)
        if len(errs) > 40:
            print("  ... 另有 {} 条".format(len(errs) - 40))
    if warns and verbose:
        print("\n[警告]")
        for x in warns[:30]:
            print("  !", x)
        if len(warns) > 30:
            print("  ... 另有 {} 条".format(len(warns) - 30))
    if not errs and not warns:
        print("  ✓ 全部通过")
    return len(errs)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    total = sum(check_file(p) for p in sys.argv[1:])
    sys.exit(1 if total else 0)
