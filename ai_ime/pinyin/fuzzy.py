# -*- coding: utf-8 -*-
"""模糊音（拼音容错）查询

支持常见模糊音：
    声母：zh/z、ch/c、sh/s、n/l、f/h
    韵母：an/ang、en/eng、in/ing、ian/iang、uan/uang

做法：把音节拆成声母 + 韵母，对声母和韵母分别生成等价变体，
组合后（有上限）查词库并合并去重。只做补充，不改变精确匹配优先级。
"""
try:
    import config
except ImportError:  # 以 ai_ime.pinyin.fuzzy 包方式导入时
    from ai_ime import config

# 声母表，多字母的必须排在前面
INITIALS = (
    "zh", "ch", "sh",
    "b", "p", "m", "f", "d", "t", "n", "l",
    "g", "k", "h", "j", "q", "x", "r", "z", "c", "s", "y", "w",
)

# 声母等价
INITIAL_EQUIVALENTS = {
    "zh": ("z",), "ch": ("c",), "sh": ("s",),
    "z": ("zh",), "c": ("ch",), "s": ("sh",),
    "n": ("l",), "l": ("n",),
    "f": ("h",), "h": ("f",),
}

# 韵母等价
FINAL_EQUIVALENTS = {
    "an": ("ang",), "ang": ("an",),
    "en": ("eng",), "eng": ("en",),
    "in": ("ing",), "ing": ("in",),
    "ian": ("iang",), "iang": ("ian",),
    "uan": ("uang",), "uang": ("uan",),
}


def split_syllable(syllable):
    """拆成 (声母, 韵母)，无声母时返回 ('', 音节)"""
    for initial in INITIALS:
        if syllable.startswith(initial) and len(syllable) > len(initial):
            return initial, syllable[len(initial):]
    return "", syllable


def syllable_variants(syllable):
    """返回单个音节的等价音节列表（含自身）"""
    initial, final = split_syllable(syllable)
    initials = [initial] + [x for x in INITIAL_EQUIVALENTS.get(initial, ()) if x != initial]
    finals = [final] + [x for x in FINAL_EQUIVALENTS.get(final, ()) if x != final]

    variants = []
    for ini in initials:
        for fin in finals:
            candidate = ini + fin
            if candidate and candidate not in variants:
                variants.append(candidate)
    return variants


def variant_keys(syllables, max_variants=8):
    """生成整串拼音的等价键（排除原串本身）

    Args:
        syllables: 音节列表，如 ['ni', 'hao']
        max_variants: 变体上限，防止组合爆炸

    Returns:
        ["li hao", "ni hao", ...]（不含原始键）
    """
    base = tuple(syllables)
    combos = [()]
    for syllable in syllables:
        options = syllable_variants(syllable)
        next_combos = []
        for combo in combos:
            for option in options:
                next_combos.append(combo + (option,))
                if len(next_combos) >= max_variants:
                    break
            if len(next_combos) >= max_variants:
                break
        combos = next_combos

    keys = []
    for combo in combos:
        if combo == base:
            continue
        keys.append(" ".join(combo))
    return keys


def lookup(syllables, dict_loader, max_variants=8):
    """模糊音查询，返回合并去重后的候选

    Args:
        syllables: 完整可切分的音节列表
        dict_loader: DictLoader 实例
        max_variants: 变体上限

    Returns:
        [(word, freq), ...] 按词频降序
    """
    if not config.FUZZY_PINYIN_ENABLED or not syllables:
        return []

    factor = getattr(config, "FUZZY_FREQ_FACTOR", 0.1)
    scored = {}
    for key in variant_keys(syllables, max_variants):
        for word, freq in dict_loader.lookup(key):
            score = max(1, int(freq * factor))
            if word not in scored or score > scored[word]:
                scored[word] = score
    return sorted(scored.items(), key=lambda x: -x[1])
