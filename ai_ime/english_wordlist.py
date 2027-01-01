# -*- coding: utf-8 -*-
"""英文词频表加载与前缀匹配

词表格式（UTF-8，Tab 分隔）：
    <单词>\t<词频>

用于中文模式下混输英文时的单词候选。
"""
import bisect
import os


class EnglishWordList:
    """英文单词前缀查询

    内部维护按字母排序的单词列表，前缀查询用二分定位，
    同一前缀内按词频降序（同频按长度、字母序）返回。
    """

    def __init__(self):
        self._words = []   # 按字母序排列的单词
        self._freq = {}    # word -> freq

    def load(self, path):
        """从文件加载词表，失败时保持空表"""
        self._words = []
        self._freq = {}
        if not os.path.isfile(path):
            return

        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                word = parts[0].strip().lower()
                if not word or not word.isascii() or not word.isalpha():
                    continue
                try:
                    freq = int(parts[1]) if len(parts) > 1 else 1
                except ValueError:
                    freq = 1

                if word in self._freq:
                    self._freq[word] = max(self._freq[word], freq)
                else:
                    self._freq[word] = freq
                    self._words.append(word)

        self._words.sort()

    def lookup_prefix(self, prefix, limit=5):
        """返回以 prefix 开头的单词，按词频降序

        Args:
            prefix: 小写字母前缀
            limit: 最多返回数量

        Returns:
            [word, ...]，精确匹配优先
        """
        if not prefix or not self._words:
            return []

        prefix = prefix.lower()
        start = bisect.bisect_left(self._words, prefix)
        end = bisect.bisect_left(self._words, prefix + "\uffff")
        if start >= end:
            return []

        matches = [(w, self._freq[w]) for w in self._words[start:end]]
        matches.sort(key=lambda x: (-x[1], len(x[0]), x[0]))
        return [w for w, _ in matches[:limit]]

    def size(self):
        """词表条目数"""
        return len(self._words)
