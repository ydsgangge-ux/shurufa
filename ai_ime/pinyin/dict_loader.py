# -*- coding: utf-8 -*-
"""词库加载器

词库格式（UTF-8, Tab 分隔, 每行一条）：
    <拼音>\t<汉字>\t<词频>

拼音列支持两种写法，加载时同时索引：
    空格分隔多音节：ni hao
    连写：nihao

查找时 lookup() 接受任意一种形式均可命中。

简拼支持：
    lookup_initial(initial) - 单字母简拼（n → 你/倪/...）
    lookup_phrase_initial(initials) - 词组简拼（nh → 你好/女孩/...）
"""
import os
import sys
import marshal
import hashlib


class DictLoader:
    """词库加载与查找

    索引结构：
        _index: {pinyin_key: [(word, freq), ...]}
            pinyin_key 同时存"空格分隔"和"连写"两种形式
        _initial_index: {单字母: [(单字, freq), ...]}
            仅收录单字（len(word)==1），键为拼音首字母
        _phrase_initial_index: {首字母序列: [(词组, freq), ...]}
            仅收录词组（len(word)>=2），键为各音节首字母连写（如 'nh'）
            仅对空格分隔拼音列构建（连写无法可靠切分）
    """

    def __init__(self):
        self._index = {}  # pinyin_key(去空格) -> list of (word, freq)
        self._initial_index = {}  # 单字母 -> list of (单字, freq)
        self._phrase_initial_index = {}  # 首字母序列 -> list of (词组, freq)
        self._word_pinyin_index = {}  # word -> 空格分隔拼音(str) 或 list（用于混合简拼反查）
        self._entry_count = 0
        self._loaded = False

    def load(self, path):
        """从文件加载词库

        Args:
            path: 词库文件路径（UTF-8, Tab 分隔）
        """
        self._index.clear()
        self._initial_index.clear()
        self._phrase_initial_index.clear()
        self._word_pinyin_index.clear()
        self._entry_count = 0

        if not os.path.isfile(path):
            self._loaded = False
            return

        # 优先读二进制缓存：32 位 Python 解析 36 万行文本约需 2.4 秒，
        # 改用 marshal 缓存后约 0.4 秒，显著缩短首次打字的等待
        if self._load_cache(path):
            self._loaded = True
            return

        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n").rstrip("\r")
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) < 2:
                    continue
                pinyin = parts[0].strip()
                word = parts[1].strip()
                if not pinyin or not word:
                    continue
                freq = 0
                if len(parts) >= 3:
                    try:
                        freq = int(parts[2].strip())
                    except ValueError:
                        freq = 0

                # 标准化：去空格后作为唯一索引键（查询时也统一去空格）
                pinyin_no_space = pinyin.replace(" ", "")
                self._index.setdefault(pinyin_no_space, []).append((word, freq))

                # 构建简拼索引
                if len(word) == 1:
                    # 单字：取拼音首字母
                    initial = pinyin_no_space[0] if pinyin_no_space else ""
                    if initial:
                        self._initial_index.setdefault(initial, []).append((word, freq))
                else:
                    # 词组：仅对空格分隔拼音列构建首字母序列（连写无法可靠切分）
                    if " " in pinyin:
                        syllables = pinyin.split()
                        initials = "".join(s[0] for s in syllables if s)
                        if initials:
                            self._phrase_initial_index.setdefault(initials, []).append((word, freq))
                        # 反向索引：word -> 空格分隔拼音（多数词只有一个读音，存 str 省内存）
                        prev = self._word_pinyin_index.get(word)
                        if prev is None:
                            self._word_pinyin_index[word] = pinyin
                        elif prev != pinyin:
                            if isinstance(prev, list):
                                if pinyin not in prev:
                                    prev.append(pinyin)
                            else:
                                self._word_pinyin_index[word] = [prev, pinyin]

                self._entry_count += 1

        # 对每个键的候选按词频降序排序
        for key in self._index:
            self._index[key].sort(key=lambda x: -x[1])
        for key in self._initial_index:
            self._initial_index[key].sort(key=lambda x: -x[1])
        for key in self._phrase_initial_index:
            self._phrase_initial_index[key].sort(key=lambda x: -x[1])

        self._loaded = True
        self._save_cache(path)

    def _cache_path(self, src):
        """生成缓存文件路径

        文件名包含：源文件绝对路径哈希 + 大小 + 修改时间 + Python 版本，
        任意一项变化都会自动失效，避免读到过期缓存。
        """
        try:
            base = os.path.join(
                os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
                "PIME", "cache")
            st = os.stat(src)
            key = hashlib.md5(os.path.abspath(src).lower().encode("utf-8")).hexdigest()[:12]
            ver = "{}{}".format(sys.version_info[0], sys.version_info[1])
            return os.path.join(base, "dict_v2_{}_py{}_{}_{}.marshal".format(
                key, ver, st.st_size, int(st.st_mtime)))
        except Exception:
            return None

    def _load_cache(self, src):
        """读取二进制缓存，失败返回 False（回退到文本解析）"""
        path = self._cache_path(src)
        if not path or not os.path.isfile(path):
            return False
        try:
            with open(path, "rb") as f:
                data = marshal.load(f)
            (self._index, self._initial_index, self._phrase_initial_index,
             self._word_pinyin_index, self._entry_count) = data
            return True
        except Exception:
            return False

    def _save_cache(self, src):
        """写入二进制缓存（失败不影响功能，例如无写权限）"""
        path = self._cache_path(src)
        if not path:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                marshal.dump((self._index, self._initial_index,
                              self._phrase_initial_index,
                              self._word_pinyin_index,
                              self._entry_count), f)
            os.replace(tmp, path)
        except Exception:
            pass

    def load_additional(self, path):
        """追加加载一个词库文件（不清空已有索引）

        用于在基础词库之上叠加口语词库等补充词表。
        复用 add_entry() 的索引更新逻辑，保证与 load() 行为一致。

        Args:
            path: 词库文件路径（UTF-8, Tab 分隔）

        Returns:
            成功追加的词条数
        """
        if not os.path.isfile(path):
            return 0

        added = 0
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n").rstrip("\r")
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) < 2:
                    continue
                pinyin = parts[0].strip()
                word = parts[1].strip()
                if not pinyin or not word:
                    continue
                freq = 0
                if len(parts) >= 3:
                    try:
                        freq = int(parts[2].strip())
                    except ValueError:
                        freq = 0
                self.add_entry(pinyin, word, freq)
                added += 1
        return added

    def lookup(self, pinyin_str):
        """查找候选词

        Args:
            pinyin_str: 拼音串（空格分隔或连写均可）

        Returns:
            [(word, freq), ...] 按词频降序，相同 word 已去重保留最高词频；无命中返回 []
        """
        if not pinyin_str:
            return []
        key = pinyin_str.strip().replace(" ", "")
        raw = self._index.get(key)
        if not raw:
            return []
        # 去重：相同 word 只保留词频最高的（防止词库重复词条）
        seen = {}
        for word, freq in raw:
            if word not in seen or freq > seen[word]:
                seen[word] = freq
        return sorted(seen.items(), key=lambda x: -x[1])

    def lookup_initial(self, initial):
        """单字母简拼查找

        Args:
            initial: 单字母（如 'n'）

        Returns:
            [(word, freq), ...] 按词频降序，所有以该字母开头的单字；
            无命中返回 []。
        """
        if not initial:
            return []
        raw = self._initial_index.get(initial)
        if not raw:
            return []
        # 去重（同一字可能因多音字出现多次）
        seen = {}
        for word, freq in raw:
            if word not in seen or freq > seen[word]:
                seen[word] = freq
        return sorted(seen.items(), key=lambda x: -x[1])

    def lookup_phrase_initial(self, initials_str):
        """词组首字母序列简拼查找

        Args:
            initials_str: 首字母序列连写（如 'nh'）

        Returns:
            [(word, freq), ...] 按词频降序，所有匹配首字母序列的词组；
            无命中返回 []。
        """
        if not initials_str:
            return []
        raw = self._phrase_initial_index.get(initials_str)
        if not raw:
            return []
        # 去重
        seen = {}
        for word, freq in raw:
            if word not in seen or freq > seen[word]:
                seen[word] = freq
        return sorted(seen.items(), key=lambda x: -x[1])

    def lookup_mixed(self, parts):
        """混合简拼查找（全拼音节 + 单字母首字母组合）

        支持如 'changy' → ['chang', 'y'] 这种切分：
        - 'chang' 是完整音节，必须精确匹配词组对应位置的音节
        - 'y' 是单字母，匹配词组对应位置音节的首字母

        匹配策略（优化版，用反向索引）：
        1. 用首字母序列索引过滤候选（快速缩小范围）
        2. 对每个候选 word，用 _word_pinyin_index 反查其所有拼音键
        3. 验证完整音节部分是否精确匹配

        Args:
            parts: mixed_split 的结果，如 ['chang', 'y']

        Returns:
            [(word, freq), ...] 按词频降序；无命中返回 []。
        """
        if not parts:
            return []

        # 只对含至少一个完整音节（len>=2）的混合切分查询
        has_full_syllable = any(len(p) >= 2 for p in parts)
        if not has_full_syllable:
            return []

        # 构建首字母序列（用于索引过滤）
        initials = "".join(p[0] for p in parts)
        candidates = self._phrase_initial_index.get(initials, [])

        # 对每个候选 word，反查其拼音键并验证
        results = []
        for word, freq in candidates:
            py_value = self._word_pinyin_index.get(word)
            if not py_value:
                continue
            pinyin_keys = py_value if isinstance(py_value, list) else (py_value,)
            for key in pinyin_keys:
                syllables = key.split()
                if len(syllables) != len(parts):
                    continue
                # 验证每个位置：完整音节必须精确匹配，单字母部分已由首字母索引保证
                ok = True
                for syll, part in zip(syllables, parts):
                    if len(part) >= 2 and syll != part:
                        ok = False
                        break
                if ok:
                    results.append((word, freq))
                    break  # 一个 word 匹配一次即可

        if not results:
            return []
        # 去重并按词频降序
        seen = {}
        for word, freq in results:
            if word not in seen or freq > seen[word]:
                seen[word] = freq
        return sorted(seen.items(), key=lambda x: -x[1])

    def add_entry(self, pinyin, word, freq):
        """动态添加词条（用户造词时调用）

        同时更新主索引、简拼索引、首字母索引，与 load() 一致。
        添加后对受影响的键重新排序。

        Args:
            pinyin: 空格分隔拼音（如 "song huo dan"）
            word: 汉字（如 "送货单"）
            freq: 词频
        """
        pinyin_no_space = pinyin.replace(" ", "")

        # 主索引（单键：去空格）
        self._index.setdefault(pinyin_no_space, []).append((word, freq))

        # 简拼索引
        if len(word) == 1:
            initial = pinyin_no_space[0] if pinyin_no_space else ""
            if initial:
                self._initial_index.setdefault(initial, []).append((word, freq))
        else:
            if " " in pinyin:
                syllables = pinyin.split()
                initials = "".join(s[0] for s in syllables if s)
                if initials:
                    self._phrase_initial_index.setdefault(initials, []).append((word, freq))
                prev = self._word_pinyin_index.get(word)
                if prev is None:
                    self._word_pinyin_index[word] = pinyin
                elif prev != pinyin:
                    if isinstance(prev, list):
                        if pinyin not in prev:
                            prev.append(pinyin)
                    else:
                        self._word_pinyin_index[word] = [prev, pinyin]

        self._entry_count += 1

        # 重新排序受影响的键
        self._index[pinyin_no_space].sort(key=lambda x: -x[1])
        if len(word) == 1:
            initial = pinyin_no_space[0] if pinyin_no_space else ""
            if initial and initial in self._initial_index:
                self._initial_index[initial].sort(key=lambda x: -x[1])
        elif " " in pinyin:
            syllables = pinyin.split()
            initials = "".join(s[0] for s in syllables if s)
            if initials and initials in self._phrase_initial_index:
                self._phrase_initial_index[initials].sort(key=lambda x: -x[1])

    def is_loaded(self):
        return self._loaded

    def size(self):
        """返回词条总数"""
        return self._entry_count
