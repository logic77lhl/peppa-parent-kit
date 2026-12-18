# -*- coding: utf-8 -*-
"""kid_motifs.py —— 图元库：把 graphic 关键词映射到 emoji 图元。

设计取舍：SCHEMA.md 定义 graphic 指向 kid_motifs 图元库用于配图。
LLM 生成的 graphic key 是开放词（114+ 种，含抽象词），逐个画矢量图不现实。
采用 emoji 作为图元：零体积、彩色、打印清晰、覆盖广。
- MOTIFS：常见词精确映射（尽量贴合词义）
- FALLBACK：未命中时的通用图元（按词长/是否抽象给不同兜底）
- motif(key)：对外唯一入口，永远返回一个 emoji

调用方（渲染器）用它把 beats/words 的 graphic 渲染成小图标。
"""
import re

# 关键词 → emoji（按词义人工整理，覆盖生成数据里的高频 key）
MOTIFS = {
    # 天气 / 自然
    "rain": "🌧️", "snow": "❄️", "snowman": "⛄", "sun": "☀️", "muddy": "🟤",
    "puddle": "💧", "water": "💧", "splash": "💦", "wave": "🌊", "pond": "🪷",
    "rainbow": "🌈", "garden": "🌷", "tree": "🌳", "seed": "🌱", "sprout": "🌱",
    "plant": "🪴", "strawberry": "🍓", "pumpkin": "🎃", "butterfly": "🦋",
    "frog": "🐸", "worm": "🪱", "ducks": "🦆", "flower": "🌸", "grass": "🌿",
    # 动物 / 角色
    "pig": "🐷", "peppa": "🐷", "daddy": "🐗", "family": "👨‍👩‍👧‍👦", "friends": "👫",
    "kids": "🧒", "sheep": "🐑", "parrot": "🦜", "tiger": "🐯", "wasp": "🐝",
    "dinosaur": "🦕", "dino": "🦕", "horse": "🐴", "cat": "🐱", "dog": "🐶",
    "bunny": "🐰", "mouse": "🐭", "cousin": "🧒",
    # 物品 / 玩具
    "toy": "🧸", "ball": "⚽", "balloon": "🎈", "kite": "🪁", "bicycle": "🚲",
    "tricycle": "🛴", "car": "🚗", "box": "📦", "shoes": "👢", "boots": "👢",
    "hat": "🎩", "scarf": "🧣", "gloves": "🧤", "clothes": "👕", "costume": "🎭",
    "buttons": "🔘", "horn": "📯", "drum": "🥁", "violin": "🎻", "accordion": "🎹",
    "music": "🎵", "instruments": "🎼", "telescope": "🔭", "map": "🗺️",
    "compass": "🧭", "camera": "📷", "clock": "🕐", "computer": "💻", "coin": "🪙", "moon": "🌙",
    "footprints": "👣", "park": "🏞️",
    "glass": "🥛", "glasses": "👓", "shovel": "🪏", "tooth": "🦷", "bed": "🛏️",
    "door": "🚪", "window": "🪟", "house": "🏠", "roof": "🏠", "garage": "🏠",
    "castle": "🏰", "tent": "⛺", "telescope2": "🔭",
    # 食物
    "cake": "🎂", "bread": "🍞", "food": "🍽️", "milk": "🥛", "cheese": "🧀",
    "apple": "🍎", "picnic": "🧺",
    # 情绪 / 动作 / 抽象（用能表意的 emoji）
    "happy": "😊", "sad": "😢", "smile": "😄", "heart": "❤️", "love": "❤️",
    "star": "⭐", "sparkle": "✨", "question": "❓", "secret": "🤫", "search": "🔍",
    "hide": "🙈", "seek": "🔎", "help": "🤝", "share": "🤝", "turn": "🔄",
    "group": "👥", "hands": "👐", "talk": "💬", "echo": "🔊", "listen": "👂",
    "eye": "👁️", "eyes": "👀", "face": "😀", "height": "📏", "list": "📋",
    "rules": "📜", "game": "🎲", "play": "🧩", "clue": "🔎", "treasure": "💎",
    "detective": "🕵️", "doctor": "👨‍⚕️", "patient": "🤒", "school": "🏫",
    "crash": "💥", "fix": "🔧", "hiccup": "🤢", "view": "🖼️", "circle": "⭕",
    "line": "➖", "red": "🔴", "magic": "🪄", "fairy": "🧚", "parrot2": "🦜",
}

# 未命中兜底：抽象词优先用通用符号，其余用彩色圆点
FALLBACK_ABSTRACT = {"story", "time", "idea", "day", "fun", "safe", "kind", "brave"}

GENERIC = "🔵"


def motif(key):
    """graphic key → emoji 图元，永远返回一个可打印字符。"""
    if not key:
        return GENERIC
    k = str(key).strip().lower()
    if k in MOTIFS:
        return MOTIFS[k]
    # 尝试词根：复数去 s、常见后缀
    for cand in (k.rstrip("s"), k.replace("ies", "y"), re.sub(r"(ing|ed)$", "", k)):
        if cand in MOTIFS:
            return MOTIFS[cand]
    if k in FALLBACK_ABSTRACT:
        return "💡"
    return GENERIC
