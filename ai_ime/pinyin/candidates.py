# -*- coding: utf-8 -*-
"""候选词生成器 v0.9

搜狗式交互流程：
1. 输入拼音 → 先展示完整句子候选（多种整句解释）
2. 翻页看更多完整句子
3. 翻到底 → 进入分词模式（一个词一个词确认）
4. 分词模式翻到底 → 拆分成更小的词/单字（保底）

generate_interpretations(): 生成多种完整句子解释
get_candidates(): 兼容旧接口
segment_pinyin(): 贪心分词（分词模式用）
get_segments(): 生成分词结构
"""
import math

from .parser import best_split, split_pinyin, mixed_split
from .syllables import VALID_SYLLABLES
from . import fuzzy

# Viterbi 整句解码参数
VITERBI_WORD_PENALTY = 16.0   # 每个词的起始惩罚，越大越倾向长词
VITERBI_MAX_SPAN = 4          # 一个词最多覆盖的音节数
VITERBI_MAX_ALTS = 8          # 每个音节跨度最多参与打分的候选词数

# 词频校准（只在整句解码内生效，避免影响普通候选排序）
# (音节, 单字) -> 频次：修正词库里被高频虚词/错误读音压住的正确字
CHAR_FREQ_BOOST = {
    ("xiang", "想"): 90000,
    ("chi", "吃"): 200000,
    ("ma", "吗"): 200000,
    ("ba", "吧"): 150000,
    ("ne", "呢"): 120000,
    ("ya", "呀"): 80000,
    ("ji", "几"): 200000,
}
# (拼音键, 词) -> 频次：修正被低频词压住的常用词
WORD_FREQ_BOOST = {
    ("xing qi", "星期"): 40000,
}
# 句末语气词：句末为单音节时优先输出语气词
END_PARTICLES = {"ba": "吧", "ma": "吗", "ne": "呢", "a": "啊", "ya": "呀", "ou": "哦"}
END_PARTICLE_FREQ = 300000


def _span_candidates(span, dict_loader, is_last, max_alts):
    """取一个音节跨度的候选词，并应用词频校准与句末语气词规则"""
    key = " ".join(span)
    base = dict_loader.lookup(key)
    if not base:
        return []
    result = []
    for word, freq in base:
        boost = WORD_FREQ_BOOST.get((key, word))
        if boost is not None:
            freq = boost
        if len(span) == 1:
            cb = CHAR_FREQ_BOOST.get((span[0], word))
            if cb is not None:
                freq = cb
        result.append((word, freq))
    if len(span) == 1 and is_last:
        particle = END_PARTICLES.get(span[0])
        if particle:
            result = [(w, f) for w, f in result if w != particle]
            result.append((particle, END_PARTICLE_FREQ))
    result.sort(key=lambda x: -x[1])
    return result[:max_alts]


def viterbi_segment(syllables, dict_loader,
                    max_span=VITERBI_MAX_SPAN,
                    penalty=VITERBI_WORD_PENALTY,
                    max_alts=VITERBI_MAX_ALTS):
    """Viterbi/DP 整句解码：在词网格上求最优切分

    与贪心最长匹配不同，这里用词频概率对整句做全局最优：
        score = Σ (log(freq + 1) - penalty)
    这样"我想去北京上学"会胜过贪心得到的"我乡曲北京上学"。
    对词库噪声做了两类校准（见 CHAR_FREQ_BOOST / WORD_FREQ_BOOST），
    并对句末单音节优先语气词（吧/吗/呢…）。

    Args:
        syllables: 音节列表（必须都是合法音节）
        dict_loader: DictLoader 实例
        max_span: 单个词最多覆盖的音节数
        penalty: 每个词的起始惩罚
        max_alts: 每个跨度参与打分的候选数

    Returns:
        [(word, freq), ...] 最优切分；无法切分时返回 None
    """
    n = len(syllables)
    if n == 0:
        return None
    NEG = float("-inf")
    dp = [NEG] * (n + 1)
    back = [None] * (n + 1)
    dp[0] = 0.0
    for i in range(n):
        if dp[i] == NEG:
            continue
        for length in range(1, min(max_span, n - i) + 1):
            span = syllables[i:i + length]
            if not all(s in VALID_SYLLABLES for s in span):
                continue
            cands = _span_candidates(span, dict_loader, i + length == n, max_alts)
            if not cands:
                continue
            for word, freq in cands:
                score = dp[i] + math.log(freq + 1) - penalty
                if score > dp[i + length]:
                    dp[i + length] = score
                    back[i + length] = (i, word, freq)
    if dp[n] == NEG or back[n] is None:
        return None
    segs = []
    pos = n
    while pos > 0:
        prev, word, freq = back[pos]
        segs.append((word, freq))
        pos = prev
    segs.reverse()
    return segs


def viterbi_text(syllables, dict_loader, **kwargs):
    """Viterbi 解码并返回拼接文本（失败返回 None）"""
    segs = viterbi_segment(syllables, dict_loader, **kwargs)
    if not segs:
        return None
    return "".join(word for word, _ in segs)


def segment_pinyin(syllables, dict_loader):
    """贪心分词：从左到右，优先匹配最长词组，然后降级为单字

    Args:
        syllables: 音节列表（可含单字母简拼）
        dict_loader: DictLoader 实例

    Returns:
        [(pinyin_key, syllables_slice, default_word, [word, ...]), ...]
    """
    n = len(syllables)
    if n == 0:
        return []

    segments = []
    i = 0
    while i < n:
        matched = False
        max_len = min(3, n - i)
        for length in range(max_len, 1, -1):  # 3, 2
            seg = syllables[i:i + length]
            if not all(s in VALID_SYLLABLES for s in seg):
                continue
            key = " ".join(seg)
            r = dict_loader.lookup(key)
            if r:
                words = [w for w, f in r]
                segments.append((key, seg, r[0][0], words))
                i += length
                matched = True
                break
        if not matched:
            key = syllables[i]
            if key in VALID_SYLLABLES:
                r = dict_loader.lookup(key)
                if r:
                    words = [w for w, f in r]
                    segments.append((key, [key], r[0][0], words))
                else:
                    segments.append((key, [key], key, [key]))
            else:
                r = dict_loader.lookup_initial(key)
                if r:
                    words = [w for w, f in r]
                    segments.append((key, [key], r[0][0], words))
                else:
                    segments.append((key, [key], key, [key]))
            i += 1

    return segments


def _get_syllables(input_str):
    """获取输入串的音节列表（全拼或混合简拼）"""
    if not input_str or not input_str.isalpha() or not input_str.islower():
        return []
    syllables = best_split(input_str)
    if len(syllables) < 2 or not all(syl in VALID_SYLLABLES for syl in syllables):
        syllables = mixed_split(input_str)
        if len(syllables) < 2:
            return []
    return syllables


def get_segments(input_str, dict_loader):
    """生成分段确认所需的结构化分词结果"""
    syllables = _get_syllables(input_str)
    if not syllables:
        return []
    return segment_pinyin(syllables, dict_loader)


def generate_interpretations(input_str, dict_loader, max_n=30):
    """生成多种完整句子解释（搜狗式候选）

    策略：
    1. 词库直接匹配的整句
    2. 贪心分词拼出的整句（默认分词）
    3. 拆分多音节段后的替代整句（如 youyidian → "有一点"）
    4. 各段候选词替换产生的变体

    Args:
        input_str: 用户输入的拼音串
        dict_loader: DictLoader 实例
        max_n: 最多返回的候选数

    Returns:
        [(text, freq), ...] 完整句子候选，按优先级降序
    """
    if not input_str or not input_str.isalpha() or not input_str.islower():
        return []

    results = []
    seen = set()

    def _add(text, freq):
        if text and text not in seen and text != input_str:
            seen.add(text)
            results.append((text, freq))

    # 1. 词库直接匹配（完整拼音键）
    syllables = best_split(input_str)
    if all(syl in VALID_SYLLABLES for syl in syllables):
        pinyin_key = " ".join(syllables)
        direct = dict_loader.lookup(pinyin_key)
        for word, freq in direct[:5]:
            _add(word, freq)

        # 其他切分匹配
        for split in split_pinyin(input_str):
            if not all(syl in VALID_SYLLABLES for syl in split):
                continue
            key = " ".join(split)
            if key == pinyin_key:
                continue
            alt = dict_loader.lookup(key)
            for word, freq in alt[:3]:
                _add(word, freq)

    # 2. 简拼/混合简拼匹配
    if not results:
        parts = mixed_split(input_str)
        has_full = any(len(p) >= 2 for p in parts)
        if has_full:
            mixed = dict_loader.lookup_mixed(parts)
            for word, freq in mixed[:3]:
                _add(word, freq)
        initials = "".join(p[0] for p in parts) if has_full else input_str
        init_r = dict_loader.lookup_phrase_initial(initials)
        for word, freq in init_r[:3]:
            _add(word, freq)

    # 2.5 Viterbi 整句解码：长输入用全局最优切分，作为首位整句候选
    all_syls = _get_syllables(input_str)
    if all_syls and len(all_syls) >= 3:
        vsegs = viterbi_segment(all_syls, dict_loader)
        if vsegs:
            _add("".join(word for word, _ in vsegs), 1000)

    # 3. 贪心分词拼出的整句（默认解释）
    if all_syls:
        segs = segment_pinyin(all_syls, dict_loader)
        default_text = "".join(word for _, _, word, _ in segs)
        _add(default_text, 500)

        # 4. 拆分多音节段 → 产生不同整句
        #    例：[you yi | dian] → 拆 you yi → [you | yi dian]
        #    → 整句从"友谊点"变成"有一点"
        for i, (py, syl, word, cands) in enumerate(segs):
            if len(syl) >= 2:
                prev_text = "".join(segs[k][2] for k in range(i))
                # 拆分：首音节单字 + 剩余（含后续段）重新分词
                first_segs = segment_pinyin([syl[0]], dict_loader)
                rest_syls = list(syl[1:])
                for j in range(i + 1, len(segs)):
                    rest_syls.extend(segs[j][1])
                rest_segs = segment_pinyin(rest_syls, dict_loader)
                split_text = prev_text + first_segs[0][2] + "".join(s[2] for s in rest_segs)
                _add(split_text, 400 - i * 50)

        # 5. 各段候选词替换产生变体
        #    例：[wo | bu zhi dao] → "wo"候选有"我/握/卧"
        #    → "我不知道" / "握不知道" / "卧不知道"
        if len(segs) <= 5:  # 避免组合爆炸
            for i, (py, syl, word, cands) in enumerate(segs):
                for alt_word in cands[1:4]:  # 前3个替代词
                    if alt_word == word:
                        continue
                    parts = [segs[k][2] for k in range(len(segs))]
                    parts[i] = alt_word
                    alt_text = "".join(parts)
                    _add(alt_text, 300 - i * 30)

    return results[:max_n]


def get_candidates(input_str, dict_loader, max_n=200, with_freq=False):
    """生成候选词列表（兼容旧接口）"""
    if not input_str:
        return []

    input_str = input_str.strip()
    results = []

    if " " in input_str:
        results = dict_loader.lookup(input_str)
    else:
        best = best_split(input_str)
        pinyin_key = " ".join(best)
        if all(syl in VALID_SYLLABLES for syl in best):
            results = dict_loader.lookup(pinyin_key)
            if not results:
                for split in split_pinyin(input_str):
                    if not all(syl in VALID_SYLLABLES for syl in split):
                        continue
                    key = " ".join(split)
                    if key == pinyin_key:
                        continue
                    results = dict_loader.lookup(key)
                    if results:
                        break

            # 模糊音补充（zh/z、n/l、an/ang 等）：
            # 保留前6个精确候选，模糊候选插在后面，保证第一页能看到但不抢精确词
            fuzzy_results = fuzzy.lookup(best, dict_loader)
            if fuzzy_results:
                exact_words = set(word for word, _ in results)
                fuzzy_only = [(w, f) for w, f in fuzzy_results if w not in exact_words][:3]
                if fuzzy_only:
                    results = results[:6] + fuzzy_only + results[6:]

    if not results and input_str.isalpha() and input_str.islower():
        if len(input_str) == 1:
            results = dict_loader.lookup_initial(input_str)
        else:
            parts = mixed_split(input_str)
            has_full_syllable = any(len(p) >= 2 for p in parts)
            if has_full_syllable:
                results = dict_loader.lookup_mixed(parts)
                if not results:
                    initials = "".join(p[0] for p in parts)
                    results = dict_loader.lookup_phrase_initial(initials)
            else:
                results = dict_loader.lookup_phrase_initial(input_str)

    # 整句拼写结果（Viterbi 全局最优，失败回退贪心分词）
    if input_str.isalpha() and input_str.islower() and len(input_str) > 2:
        syllables = best_split(input_str)
        if len(syllables) >= 2 and all(syl in VALID_SYLLABLES for syl in syllables):
            joined = viterbi_text(syllables, dict_loader)
            if not joined:
                segments = segment_pinyin(syllables, dict_loader)
                joined = "".join(word for _, _, word, _ in segments)
            if joined and joined != input_str:
                if not any(word == joined for word, freq in results):
                    if len(syllables) >= 3:
                        # 多音节长句：整句候选放在最前，避免被零散匹配压住
                        results.insert(0, (joined, 1))
                    else:
                        results.append((joined, 1))

    if not results:
        if with_freq:
            return [(input_str, 0)]
        return [input_str]

    if with_freq:
        return results[:max_n]
    return [word for word, freq in results[:max_n]]
