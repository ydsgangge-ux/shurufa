# -*- coding: utf-8 -*-
"""
AI 输入法 v1.0 - AI 语义推断

核心交互（模仿搜狗输入法）：
1. 输入拼音 → 先展示词库候选
2. AI 异步推断 → 候选追加到末尾（歇后语/古诗文/成语接龙等）
3. 词库无候选时 → AI 兜底生成
4. 翻页 = 看更多候选
5. 翻到底 → 进入分词模式（一个词一个词确认）
6. 回车 → 上屏原始拼音字母
7. ESC → 取消

其他功能：
- Shift 键切换中/英文模式
- Caps Lock 临时切英文/大写
- Ctrl/Alt 组合键透传
- 中文标点全角化
- 用户造词记忆
"""

import os
import re
import shutil
import sys
import time
import datetime
import threading

from textService import TextService

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import config
from pinyin.dict_loader import DictLoader
from pinyin.candidates import get_candidates as get_pinyin_candidates, get_segments, generate_interpretations
from pinyin.parser import best_split
from pinyin.syllables import VALID_SYLLABLES
from english_wordlist import EnglishWordList
from user_memory import UserMemory, BigramMemory
from ai.predictor import get_predictor
from ai.lexicon_expander import LexiconExpander

# 虚拟键码
VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12       # Alt 键
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_CAPITAL = 0x14    # Caps Lock
VK_MULTIPLY = 0x6A   # Numpad *
VK_ADD = 0x6B        # Numpad +
VK_SUBTRACT = 0x6D   # Numpad -
VK_DECIMAL = 0x6E    # Numpad . (小键盘句号)
VK_DIVIDE = 0x6F     # Numpad / (小键盘除号)
VK_OEM_2 = 0xBF      # /? 键
VK_OEM_5 = 0xDC      # \| 键

# 小键盘符号 → 半角原样输出（数学符号，不做中文标点转换，与主流输入法一致）
NUMPAD_SYMBOL_MAP = {
    VK_DIVIDE: "/",
    VK_MULTIPLY: "*",
    VK_ADD: "+",
    VK_SUBTRACT: "-",
    VK_DECIMAL: ".",
}

DEBUG_LOG = True
LOG_DIR = os.path.join(os.environ.get("LOCALAPPDATA", ""), "PIME", "Log")
LOG_FILE = os.path.join(LOG_DIR, "ai_ime_debug.log")

# 最近一次按键时间：后台加载全量词库前先等用户停顿，避免与连续输入抢 GIL
_last_activity_ts = 0.0
FULL_DICT_IDLE_SECONDS = 2.0

# 用户词库热加载：最多每 1 秒检查一次目录变化
USER_DICT_CHECK_INTERVAL = 1.0


def _iter_user_dict_files():
    """列出用户词库目录下的 *.txt 文件（%APPDATA%\\AI_IME\\dicts）"""
    d = config.USER_DICT_DIR
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return []
    return [os.path.join(d, n) for n in names
            if n.lower().endswith(".txt") and not n.startswith(".")]


def _load_user_dict_entries():
    """读取用户词库目录下所有词条

    文件格式（UTF-8 TSV，每行一条）：
        拼音<TAB>词<TAB>词频（词频可省略，默认 5000）
    以 # 开头的行和空行忽略。多个文件按文件名排序后合并。
    """
    entries = []
    for path in _iter_user_dict_files():
        try:
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    parts = line.split("\t")
                    if len(parts) < 2:
                        continue
                    pinyin = parts[0].strip()
                    word = parts[1].strip()
                    if not pinyin or not word:
                        continue
                    freq = 5000
                    if len(parts) >= 3:
                        try:
                            freq = int(parts[2].strip())
                        except ValueError:
                            freq = 5000
                    entries.append((pinyin, word, freq))
        except OSError:
            continue
    return entries


def debug_log(msg):
    if not DEBUG_LOG:
        return
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        timestamp = datetime.datetime.now().isoformat(timespec="milliseconds")
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write("[{}] {}\n".format(timestamp, msg))
    except Exception:
        pass


# AI 生成词的基本校验：1-4 个纯汉字
_HANZI_WORD_RE = re.compile(r"^[\u4e00-\u9fff]{1,4}$")


def _is_hanzi_word(word):
    return bool(word) and bool(_HANZI_WORD_RE.match(word))


class AIIMEService(TextService):
    """AI 输入法服务 v0.8 - 分段确认"""

    _dict_loader = None
    _user_memory = None
    _bigram_memory = None
    _lexicon_expander = None
    _english_words = None
    _shared_ready = False
    _shared_lock = threading.Lock()
    # 用户词库状态（热加载用）
    _user_dict_sig = ()
    _user_dict_applied = set()
    _last_user_dict_check = 0.0

    def __init__(self, client):
        super().__init__(client)
        self.composition = ""  # 原始拼音输入
        # 分页状态（整句候选模式用）
        self._all_candidates = []
        self._page = 0
        self._can_enter_seg_mode = False  # 是否可以进入分词模式
        self._seg_candidates_added = False  # 分词候选是否已追加过
        # 分段确认状态
        self._segments = []        # [(pinyin, word, [candidates]), ...]
        self._seg_idx = 0          # 当前段索引
        self._seg_committed = []   # 已确认的词 [(pinyin, word), ...]
        self._seg_page = 0         # 当前段的翻页
        self._seg_mode = False     # 是否在分段确认模式
        # 中/英文模式
        self._chinese_mode = True
        # Shift 键状态
        self._shift_pressed = False
        self._shift_key_down_time = None
        self._shift_used_other_key = False  # 按住 Shift 期间是否按过其他键（有则不算单击，不切中英文）
        # 引号配对状态
        self._double_quote_open = False  # False=下次输出"（左），True=下次输出"（右）
        self._single_quote_open = False  # False=下次输出'（左），True=下次输出'（右）
        # AI 预测器（"抢空闲"模式：上屏后预测下一个词）
        self._ai_predictor = get_predictor()
        self._ai_suggestions = []  # AI 推荐词（弱匹配时同步生成，放第9位）
        self._prediction_words = set()  # 本次候选里的推荐/AI词（不写入中文词库）
        # V键符号面板（智能ABC风格：v1-v9）
        self._v_panel = None       # 当前 V 面板 key（如 "v1"）
        self._v_panel_syms = []    # 当前面板的符号列表
        self._v_panel_page = 0    # 面板翻页
        # 词序续写（bigram 推荐第7/8位，AI 推荐第9位）
        self._last_committed_word = None  # 上一个上屏的词（用于 bigram 链）
        self._bigram_hint = []            # bigram 续写候选 [(word, count), ...]
        # 英文单词候选（中文模式混输时插入的候选，用于区分提交逻辑）
        self._english_candidates = set()
        # 上屏后联想条（bigram/AI 预测的下一个词，Tab/数字接受）
        self._suggestion_bar = []
        self._bar_needs_reassert = False  # 上屏后客户端结束组合时，是否需要重新显示联想条
        # 加载词库和用户词频（首次调用生效，服务端启动时已预热）
        AIIMEService.ensure_shared_data()
        debug_log("AIIMEService.__init__ called")

    # ===== 用户词库（%APPDATA%\AI_IME\dicts\*.txt）=====

    @classmethod
    def _migrate_legacy_user_data(cls):
        """把旧版放在安装目录 data/ 下的用户记忆迁移到用户目录

        安装到 Program Files 后普通用户没有写权限，旧位置会导致
        user_memory.json / bigram.json 保存失败（异常被静默吞掉）。
        """
        try:
            os.makedirs(config.USER_DATA_DIR, exist_ok=True)
        except OSError:
            return
        for name in ("user_memory.json", "bigram.json"):
            new_path = os.path.join(config.USER_DATA_DIR, name)
            old_path = os.path.join(config.LEGACY_DATA_DIR, name)
            if os.path.isfile(new_path) or not os.path.isfile(old_path):
                continue
            try:
                shutil.copyfile(old_path, new_path)
                debug_log("Migrated user data: {} -> {}".format(old_path, new_path))
            except OSError as e:
                debug_log("Migrate user data failed: {}".format(e))

    @classmethod
    def _user_dict_signature(cls):
        """用户词库目录快照：文件名 + 大小 + 修改时间，用于检测变化"""
        items = []
        for path in _iter_user_dict_files():
            try:
                st = os.stat(path)
                items.append((os.path.basename(path), st.st_size, st.st_mtime_ns))
            except OSError:
                continue
        return tuple(items)

    @classmethod
    def _apply_user_dict(cls, loader):
        """把用户词库全部词条写入 loader（初始化/全量词库加载时用）"""
        applied = set()
        added = 0
        for pinyin, word, freq in _load_user_dict_entries():
            key = (pinyin.replace(" ", ""), word, freq)
            if key in applied:
                continue
            loader.add_entry(pinyin, word, freq)
            applied.add(key)
            added += 1
        cls._user_dict_applied = applied
        cls._user_dict_sig = cls._user_dict_signature()
        return added

    @classmethod
    def _maybe_reload_user_dict(cls):
        """检测用户词库变化并增量加载（热加载，删除的词需重启输入法才移除）"""
        now = time.time()
        if now - cls._last_user_dict_check < USER_DICT_CHECK_INTERVAL:
            return
        cls._last_user_dict_check = now
        sig = cls._user_dict_signature()
        if sig == cls._user_dict_sig:
            return
        added = 0
        with cls._shared_lock:
            loader = cls._dict_loader
            if loader is None:
                return
            for pinyin, word, freq in _load_user_dict_entries():
                key = (pinyin.replace(" ", ""), word, freq)
                if key in cls._user_dict_applied:
                    continue
                loader.add_entry(pinyin, word, freq)
                cls._user_dict_applied.add(key)
                added += 1
            cls._user_dict_sig = cls._user_dict_signature()
        debug_log("User dict hot-reloaded: +{} entries from {}".format(
            added, config.USER_DICT_DIR))

    @classmethod
    def ensure_shared_data(cls):
        """加载词库 / 用户词频 / 英文词表等共享数据

        为什么要单独抽出来：
        32 位 Python 加载 36 万词条约需 2.4 秒，再加上模块导入约 0.5 秒，
        如果放在首次按键时才做，用户会感觉"输入法启动了但半天打不出中文"
        （PIME 服务端是单线程串行处理请求，加载期间所有按键都在排队）。

        策略：先加载 6 万条高频核心词库（约 0.4 秒）保证立刻能打字，
        全量词库随后在后台线程补齐并原子替换。
        """
        if cls._shared_ready:
            return
        full_in_background = False
        with cls._shared_lock:
            if cls._shared_ready:
                return
            cls._migrate_legacy_user_data()
            loader = DictLoader()
            core_path = config.CORE_DICT_PATH
            if os.path.isfile(core_path):
                loader.load(core_path)
                full_in_background = True
                debug_log("Core dict loaded: {} entries (full dict loading in background)".format(
                    loader.size()))
            else:
                loader.load(config.get_dict_path())
                debug_log("Dict loaded: {} entries from {}".format(
                    loader.size(), config.get_dict_path()))
            spoken_path = config.SPOKEN_DICT_PATH
            if os.path.isfile(spoken_path):
                spoken_count = loader.load_additional(spoken_path)
                debug_log("Spoken dict merged: {} entries from {}".format(
                    spoken_count, spoken_path))
            domain_path = config.DOMAIN_DICT_PATH
            if os.path.isfile(domain_path):
                domain_count = loader.load_additional(domain_path)
                debug_log("Domain dict merged: {} entries from {}".format(
                    domain_count, domain_path))
            user_dict_count = cls._apply_user_dict(loader)
            if user_dict_count:
                debug_log("User dict merged: {} entries from {}".format(
                    user_dict_count, config.USER_DICT_DIR))
            cls._dict_loader = loader

            cls._user_memory = UserMemory(config.USER_MEMORY_PATH)
            debug_log("UserMemory loaded: {} freq, {} phrases".format(
                len(cls._user_memory._freq),
                len(cls._user_memory._phrases)))
            for entry in cls._user_memory.get_phrases():
                cls._dict_loader.add_entry(
                    entry["pinyin"], entry["word"], entry["freq"])

            bigram_path = os.path.join(os.path.dirname(config.USER_MEMORY_PATH), "bigram.json")
            cls._bigram_memory = BigramMemory(bigram_path)
            debug_log("BigramMemory loaded: {} prev_words".format(
                len(cls._bigram_memory._data)))

            english_words = EnglishWordList()
            english_words.load(config.ENGLISH_WORDLIST_PATH)
            cls._english_words = english_words
            debug_log("EnglishWordList loaded: {} words from {}".format(
                english_words.size(), config.ENGLISH_WORDLIST_PATH))

            cls._lexicon_expander = LexiconExpander(
                config.USER_MEMORY_PATH, cls._dict_loader)
            debug_log("LexiconExpander initialized")
            cls._shared_ready = True

        if full_in_background:
            threading.Thread(target=cls._load_full_dict_async, daemon=True).start()

    @classmethod
    def _load_full_dict_async(cls):
        """后台加载全量词库并原子替换，加载期间用核心词库正常工作

        全量词库解析要占用 1.5~2 秒 GIL，如果刚切换输入法、用户刚开始打字时
        就立刻执行，按键会被明显拖慢。这里先等用户停顿 FULL_DICT_IDLE_SECONDS
        秒再加载，把这段耗时挪到打字间隙里。
        """
        t0 = time.time()
        try:
            global _last_activity_ts
            _last_activity_ts = time.time()
            while time.time() - _last_activity_ts < FULL_DICT_IDLE_SECONDS:
                time.sleep(0.2)
            loader = DictLoader()
            loader.load(config.get_dict_path())
            for extra in (config.SPOKEN_DICT_PATH, config.DOMAIN_DICT_PATH):
                if os.path.isfile(extra):
                    loader.load_additional(extra)
            for entry in cls._user_memory.get_phrases():
                loader.add_entry(entry["pinyin"], entry["word"], entry["freq"])
            with cls._shared_lock:
                cls._apply_user_dict(loader)
                cls._dict_loader = loader
                cls._lexicon_expander = LexiconExpander(
                    config.USER_MEMORY_PATH, loader)
            debug_log("Full dict ready: {} entries in {:.2f}s".format(
                loader.size(), time.time() - t0))
        except Exception as e:
            debug_log("Full dict load failed: {}".format(e))

    def onActivate(self):
        debug_log("onActivate isKeyboardOpen={}".format(self.keyboardOpen))
        self.isActivated = True
        # PIME/libIME 在仅切换语言 profile（未重新执行 TIP Activate/initKeyboardState）
        # 切回本输入法时，线程键盘开关 GUID_COMPARTMENT_KEYBOARD_OPENCLOSE 可能仍是关闭
        # 状态，导致 C++ OnTestKeyDown 直接放行按键、根本不会调用 Python（只能打英文）。
        # 激活时主动回传 openKeyboard=true 打开线程键盘（C++ 端仅在关闭时才写 compartment）。
        self.setKeyboardOpen(True)
        self.keyboardOpen = True
        self._maybe_reload_user_dict()
        # 焦点切到新的输入位置：清掉残留的引号配对/Shift 状态
        self._double_quote_open = False
        self._single_quote_open = False
        self._shift_pressed = False
        self._shift_key_down_time = None
        self._shift_used_other_key = False
        # 焦点切到新的输入位置时，清掉上一个位置残留的联想条
        if self._suggestion_bar:
            self._hide_suggestion_bar()

    def onDeactivate(self):
        debug_log("onDeactivate")
        self._last_committed_word = None  # 上下文不连续，断链
        # 失焦时复位引号配对与 Shift 跟踪，避免在别的窗口/位置接着用错状态
        self._double_quote_open = False
        self._single_quote_open = False
        self._shift_pressed = False
        self._shift_key_down_time = None
        self._shift_used_other_key = False
        self._hide_suggestion_bar()       # 失焦（点其他窗口/输入框）时关闭联想条
        self._clear_composition()

    def onKeyboardStatusChanged(self, opened):
        self.keyboardOpen = bool(opened)
        debug_log("onKeyboardStatusChanged opened={}".format(opened))

    # ===== 按键过滤 =====

    def filterKeyDown(self, keyEvent):
        code = keyEvent.keyCode
        char_code = keyEvent.charCode

        # 按住 Shift 期间按了其他键 → 这次 Shift 不是"单击切换中英文"
        if self._shift_pressed and code != VK_SHIFT:
            self._shift_used_other_key = True

        # Ctrl/Alt 组合键一律透传
        if keyEvent.isKeyDown(VK_CONTROL) or keyEvent.isKeyDown(VK_MENU):
            return False

        # Shift 键：跟踪按下
        if code == VK_SHIFT:
            return True

        # Caps Lock：拦截
        if code == VK_CAPITAL:
            return True

        # 英文模式：全透传
        if not self._chinese_mode:
            return False

        # 上屏后联想条：Tab/数字接受，ESC 关闭，其他键关闭后继续正常处理
        if self._suggestion_bar and not self.composition:
            if code in (VK_TAB, VK_ESCAPE):
                return True
            if 0x31 <= code <= 0x39:
                if code - 0x31 < len(self._suggestion_bar):
                    return True
                # 超出联想条范围：关闭后让数字正常输入
                self._hide_suggestion_bar()
                return False
            self._hide_suggestion_bar()

        # 正在组合时（包括分段确认模式），处理更多键
        if self.composition:
            if code in (VK_SPACE, VK_RETURN, VK_BACK, VK_ESCAPE):
                return True
            # Shift+数字键 → 标点转换（不选词）
            if keyEvent.isKeyDown(VK_SHIFT) and 0x30 <= code <= 0x39:
                return True
            if 0x30 <= code <= 0x39 or 0x60 <= code <= 0x69:  # 主键盘/小键盘 0-9 选词
                return True
            if code in (config.VK_OEM_MINUS, config.VK_OEM_PLUS):
                return True

        # 字母键 A-Z
        if 0x41 <= code <= 0x5A:
            if keyEvent.isKeyDown(VK_SHIFT):
                return True
            return True

        # 中文标点（用 charCode 匹配）
        if not self.composition and char_code > 0:
            char = chr(char_code)
            if char in config.PUNCTUATION_MAP:
                return True
            # 引号配对
            if char in config.QUOTE_PAIRS:
                return True

        # Shift+数字键 keyCode 兜底（微信/Electron 不传 charCode）
        if not self.composition and keyEvent.isKeyDown(VK_SHIFT) and code in config.SHIFT_NUM_KEY_MAP:
            return True

        # 引号（keyCode 兜底，VK_OEM_7 = Shift+'）
        if not self.composition and code in config.QUOTE_VK_MAP:
            return True

        # / 与 \ 键兜底（部分应用不传 charCode，按 keyCode 拦截输出顿号）
        if not self.composition and code in (VK_OEM_2, VK_OEM_5):
            return True

        # 小键盘符号 → 输出半角 . / * + -（不转全角）
        if code in NUMPAD_SYMBOL_MAP:
            return True

        return False

    def onKeyDown(self, keyEvent):
        global _last_activity_ts
        _last_activity_ts = time.time()
        self._maybe_reload_user_dict()
        code = keyEvent.keyCode
        char_code = keyEvent.charCode

        debug_log("onKeyDown keyCode=0x{:02X} charCode=0x{:02X} comp='{}' seg_mode={} seg_idx={}".format(
            code, char_code, self.composition, self._seg_mode, self._seg_idx))

        # 小键盘数字 0-9 归一化为主键盘数字键码，复用相同的选词/翻页/忽略逻辑
        if 0x60 <= code <= 0x69:
            code = code - 0x60 + 0x30

        # 联想条选择：Tab 取第一个，数字键取对应项
        if self._suggestion_bar and not self.composition:
            if code in (VK_TAB, VK_ESCAPE) or 0x31 <= code <= 0x39:
                if code == VK_ESCAPE:
                    self._hide_suggestion_bar()
                    return True
                idx = 0 if code == VK_TAB else code - 0x31
                if idx < len(self._suggestion_bar):
                    word = self._suggestion_bar[idx]
                    self._hide_suggestion_bar()
                    self._commit_word(word)
                else:
                    self._hide_suggestion_bar()
                return True

        # Shift 键：跟踪按下
        if code == VK_SHIFT:
            if not self._shift_pressed:
                self._shift_pressed = True
                self._shift_key_down_time = datetime.datetime.now()
                self._shift_used_other_key = False
            return True

        # Caps Lock：切换中/英文
        if code == VK_CAPITAL:
            caps_on = keyEvent.isKeyToggled(VK_CAPITAL)
            if caps_on:
                self._chinese_mode = False
                self._clear_composition()
                debug_log("CapsLock ON -> English mode")
            else:
                self._chinese_mode = True
                debug_log("CapsLock OFF -> Chinese mode")
            return True

        # 英文模式：字母直接上屏
        if not self._chinese_mode:
            if 0x41 <= code <= 0x5A:
                if char_code and char_code > 0:
                    char = chr(char_code)
                else:
                    char = chr(code)
                self.setCommitString(char)
                debug_log("English mode: commit '{}'".format(char))
                return True
            return False

        # ===== 以下为中文模式 =====

        # ===== V键符号面板模式拦截 =====
        if self._v_panel:
            # ESC：退出面板
            if code == VK_ESCAPE:
                self._v_panel = None
                self._clear_composition()
                return True
            # 回车：退出面板，保留composition
            if code == VK_RETURN:
                self._v_panel = None
                self._clear_composition()
                return True
            # 退格：退出面板，退回上一字符
            if code == VK_BACK:
                self._v_panel = None
                if self.composition:
                    self.composition = self.composition[:-1]
                    if self.composition:
                        self._update_composition_display()
                    else:
                        self._clear_composition()
                return True
            # 翻页：- 上一页，= 下一页
            if code == config.VK_OEM_MINUS:
                if self._v_panel_page > 0:
                    self._v_panel_page -= 1
                    self._show_v_panel()
                return True
            if code == config.VK_OEM_PLUS:
                total_pages = (len(self._v_panel_syms) + config.PAGE_SIZE - 1) // config.PAGE_SIZE
                if self._v_panel_page < total_pages - 1:
                    self._v_panel_page += 1
                    self._show_v_panel()
                return True
            # 空格：上屏当前页第一个符号
            if code == VK_SPACE:
                page_size = config.PAGE_SIZE
                start = self._v_panel_page * page_size
                page_syms = self._v_panel_syms[start:start + page_size]
                if page_syms:
                    self.setCommitString(page_syms[0])
                    self._v_panel = None
                    self._clear_composition()
                return True
            # 数字键 1-9：选择当前页对应位置的符号上屏
            if 0x31 <= code <= 0x39:
                idx = code - 0x31
                page_size = config.PAGE_SIZE
                start = self._v_panel_page * page_size
                page_syms = self._v_panel_syms[start:start + page_size]
                if idx < len(page_syms):
                    self.setCommitString(page_syms[idx])
                    self._v_panel = None
                    self._clear_composition()
                return True
            # 数字键 0：选择当前页第10个符号
            if code == 0x30:
                page_size = config.PAGE_SIZE
                start = self._v_panel_page * page_size
                page_syms = self._v_panel_syms[start:start + page_size]
                if len(page_syms) >= 10:
                    self.setCommitString(page_syms[9])
                    self._v_panel = None
                    self._clear_composition()
                return True
            # 其他按键：退出面板，继续正常处理
            self._v_panel = None

        # ESC：取消全部
        if code == VK_ESCAPE:
            self._clear_composition()
            return True

        # 退格：分段模式下回退上一段，普通模式删字符
        if code == VK_BACK:
            if self._seg_mode:
                self._seg_backspace()
            else:
                if self.composition:
                    self.composition = self.composition[:-1]
                    if self.composition:
                        self._update_composition_display()
                    else:
                        self._clear_composition()
            return True

        # 翻页键
        if code == config.VK_OEM_MINUS:
            if self._seg_mode:
                if self._seg_page > 0:
                    self._seg_page -= 1
                    self._render_seg_candidates()
                elif self._seg_idx > 0:
                    # 不是第一段 → 回到上一段
                    pass  # 暂不实现回退段
                else:
                    # 分词模式第一页按 - → 退回整句候选模式
                    debug_log("Seg mode - : return to whole sentence mode")
                    self._seg_mode = False
                    self._seg_idx = 0
                    self._seg_committed = []
                    self._seg_page = 0
                    self._page = 0  # 回到整句第一页
                    self.setCompositionString(self.composition)
                    self.setCompositionCursor(len(self.composition))
                    self._render_candidates()
            else:
                if self._page > 0:
                    self._page -= 1
                    self._render_candidates()
            return True
        if code == config.VK_OEM_PLUS:
            if self._seg_mode:
                seg = self._segments[self._seg_idx]
                max_page = max(0, (len(seg[3]) - 1) // config.PAGE_SIZE)
                if self._seg_page < max_page:
                    self._seg_page += 1
                    self._render_seg_candidates()
                elif len(seg[1]) >= 2:
                    # 分词模式翻到底 → 拆分当前段
                    self._seg_split_current()
            else:
                if self._all_candidates:
                    max_page = max(0, (len(self._all_candidates) - 1) // config.PAGE_SIZE)
                    if self._page < max_page:
                        self._page += 1
                        self._render_candidates()
                    elif self._can_enter_seg_mode and not self._seg_candidates_added:
                        # 第一次到底 → 追加不同分词方式的整句候选
                        self._enter_seg_mode_from_composition()
                    elif self._can_enter_seg_mode:
                        # 第二次到底 → 进入逐段确认模式
                        segments = get_segments(self.composition, AIIMEService._dict_loader)
                        if segments:
                            self._enter_seg_mode(segments)
            return True

        # 空格：分段模式确认当前段，普通模式上屏第一候选（与数字1一致）
        if code == VK_SPACE:
            if self.composition:
                if self._seg_mode:
                    self._seg_confirm()
                else:
                    page_items = self._current_page_items()
                    if page_items:
                        self._commit_word(page_items[0])
            return True

        # 回车：上屏原始拼音
        if code == VK_RETURN:
            if self.composition:
                debug_log("Enter: commit raw '{}'".format(self.composition))
                self.setCommitString(self.composition)
                self.setShowCandidates(False)
                self.composition = ""
                self.setCompositionString("")
                self._reset_seg_state()
                self._last_committed_word = None  # 原始拼音上屏，断链
            return True

        # Shift+数字键 → 中文标点（优先于选词，且不论是否在输入拼音）
        if keyEvent.isKeyDown(VK_SHIFT) and not self._v_panel and 0x30 <= code <= 0x39:
            char = config.SHIFT_NUM_KEY_MAP.get(code)
            if char and char in config.PUNCTUATION_MAP:
                full = config.PUNCTUATION_MAP[char]
                debug_log("Shift+num punct {} -> {}".format(char, full))
                # 如果正在输入拼音，先清空
                if self.composition:
                    self._clear_composition()
                self.setCommitString(full)
                if full in ("\u3002", "\uff1f", "\uff01"):
                    self._last_committed_word = None
                return True

        # 数字键 1-9：V面板前缀检测（v1-v9应追加数字而非选词）
        if 0x31 <= code <= 0x39 and self.composition == "v":
            digit = chr(code)
            self.composition += digit
            self._update_composition_display()
            return True

        # 数字键 1-9：分段模式选当前段候选，普通模式选候选
        if 0x31 <= code <= 0x39:
            idx = code - 0x31
            if self._seg_mode:
                seg = self._segments[self._seg_idx]
                cands = seg[3]  # 候选词列表（4元素元组的第4项）
                page_start = self._seg_page * config.PAGE_SIZE
                page_cands = cands[page_start:page_start + config.PAGE_SIZE]
                if idx < len(page_cands):
                    # 用选定词替换默认词
                    self._seg_confirm_word(page_cands[idx])
                return True
            else:
                # 1-9 直接选当前页第1-9位（推荐字在第7/8位、AI在第9位，均按位次选择）
                page_items = self._current_page_items()
                if idx < len(page_items):
                    self._commit_word(page_items[idx])
                    return True
                return False

        # 数字键 0：本输入法每页 9 个候选，0 键无对应候选，忽略
        if code == 0x30:
            return True

        # 字母键 A-Z：追加到组合串
        if 0x41 <= code <= 0x5A:
            if keyEvent.isKeyDown(VK_SHIFT) and not self.composition:
                if char_code and char_code > 0:
                    char = chr(char_code)
                else:
                    char = chr(code)
                self.setCommitString(char)
                debug_log("Shift+letter: commit '{}'".format(char))
                return True
            if char_code and char_code > 0:
                char = chr(char_code).lower()
            else:
                char = chr(code).lower()
            self.composition += char
            self._update_composition_display()
            return True

        # 小键盘符号 → 半角原样输出（不转全角，方便输入数字和算式）
        # 必须放在中文标点处理之前：小键盘符号的 charCode 与主键盘相同，
        # 否则 / 会被 PUNCTUATION_MAP 转成"、"、* 会被转成"＊"。
        if code in NUMPAD_SYMBOL_MAP:
            if self.composition:
                self._clear_composition()
            self.setCommitString(NUMPAD_SYMBOL_MAP[code])
            return True

        # 中文标点
        if not self.composition and char_code > 0:
            char = chr(char_code)
            if char in config.PUNCTUATION_MAP:
                full = config.PUNCTUATION_MAP[char]
                debug_log("punct {} -> {}".format(char, full))
                self.setCommitString(full)
                # 句子结束标点：断链
                if full in ("\u3002", "\uff1f", "\uff01"):  # 。？！
                    self._last_committed_word = None
                return True
            # 引号配对
            if char in config.QUOTE_PAIRS:
                return self._handle_quote(char)

        # / 与 \ 键兜底：部分应用（Electron/微信）不传 charCode，按 keyCode 输出
        if not self.composition and code in (VK_OEM_2, VK_OEM_5):
            if keyEvent.isKeyDown(VK_SHIFT):
                # Shift+/ → ？；Shift+\ → 半角 |（与 charCode 路径一致）
                symbol = "\uff1f" if code == VK_OEM_2 else "|"
            else:
                symbol = "\u3001"
            debug_log("punct keyCode {:#x} -> {}".format(code, symbol))
            self.setCommitString(symbol)
            return True

        # 引号（keyCode 兜底，部分应用不传 charCode）
        if not self.composition and code in config.QUOTE_VK_MAP:
            quote_char = config.QUOTE_VK_MAP[code]
            # VK_OEM_7 不加 Shift 是单引号，加 Shift 才是双引号
            if quote_char == "\"" and not keyEvent.isKeyDown(VK_SHIFT):
                quote_char = "'"
            return self._handle_quote(quote_char)

        return False

    def filterKeyUp(self, keyEvent):
        if keyEvent.keyCode == VK_SHIFT:
            return True
        return False

    def onKeyUp(self, keyEvent):
        if keyEvent.keyCode == VK_SHIFT and self._shift_pressed:
            self._shift_pressed = False
            if self._shift_key_down_time:
                elapsed = (datetime.datetime.now() - self._shift_key_down_time).total_seconds()
                # 只有"纯单击 Shift"才切换中英文；按住 Shift 期间按过其他键（如 Shift+? / Shift+A）不切换
                if config.SHIFT_TAP_TOGGLE and elapsed < 0.3 and not self._shift_used_other_key:
                    self._chinese_mode = not self._chinese_mode
                    mode = "Chinese" if self._chinese_mode else "English"
                    debug_log("Shift toggle -> {} mode".format(mode))
                    self.showMessage("{} mode".format(mode), 1)
                    if not self._chinese_mode:
                        self._clear_composition()
                self._shift_key_down_time = None
                self._shift_used_other_key = False
            return True
        return False

    def onCompositionTerminated(self, forced):
        debug_log("onCompositionTerminated forced={} bar={}".format(
            forced, len(self._suggestion_bar)))
        # 主动上屏后客户端会结束组合，此时保留联想条；强制结束（切窗口等）则关闭
        if self._suggestion_bar and self._bar_needs_reassert and not forced:
            self._bar_needs_reassert = False
            self.setCandidateList(self._suggestion_bar)
            self.setSelKeys(config.SEL_KEYS_NO_AI)
            self.setShowCandidates(True)
            return
        self._clear_composition()

    # ===== 内部方法 =====

    def _reset_seg_state(self):
        """重置分段确认状态"""
        self._segments = []
        self._seg_idx = 0
        self._seg_committed = []
        self._seg_page = 0
        self._seg_mode = False
        self._all_candidates = []
        self._page = 0
        self._can_enter_seg_mode = False
        self._seg_candidates_added = False
        self._english_candidates = set()

    def _show_v_panel(self):
        """显示 V 键符号面板的当前页"""
        if not self._v_panel_syms:
            self.setShowCandidates(False)
            return
        page_size = config.PAGE_SIZE
        start = self._v_panel_page * page_size
        page_syms = self._v_panel_syms[start:start + page_size]
        total_pages = (len(self._v_panel_syms) + page_size - 1) // page_size
        self.setCandidateList(page_syms)
        self.setCandidateCursor(0)
        self.setShowCandidates(True)
        # 在 composition 显示面板信息
        page_info = " {}/{}".format(self._v_panel_page + 1, total_pages) if total_pages > 1 else ""
        self.setCompositionString(self._v_panel + page_info)

    def _current_page_items(self):
        if not self._all_candidates:
            return []
        start = self._page * config.PAGE_SIZE
        return self._all_candidates[start:start + config.PAGE_SIZE]

    def _update_composition_display(self):
        """组合串变化时：显示词库候选 + 推荐字（第7/8位）+ AI 推荐（第9位）

        AI 推荐采用"弱匹配同步"策略：
        - 只有词库候选很少、或首位不是完整匹配时才调用
        - 在本次按键请求内同步算完，所以打完这一击就能看到第9位
        - 正常候选充足时不调用，不产生任何延迟
        """
        self.setCompositionString(self.composition)
        self.setCompositionCursor(len(self.composition))

        # 开始新输入时关闭上屏联想条
        self._suggestion_bar = []
        self._bar_needs_reassert = False

        # 重置分词模式状态
        self._seg_mode = False
        self._english_candidates = set()
        self._prediction_words = set()
        self._ai_suggestions = []  # 新一次输入重建候选，清空上一次的 AI 推荐标记

        # V键符号面板检测（v1-v9）
        if self.composition in config.V_PANELS:
            self._v_panel = self.composition
            self._v_panel_syms = config.V_PANELS[self.composition]
            self._v_panel_page = 0
            self._show_v_panel()
            return

        # 如果后续输入让 v1-v9 变成更长的拼音（如 v1a），退出面板模式
        self._v_panel = None

        # 生成整句候选（多种解释）
        interpretations = generate_interpretations(
            self.composition, AIIMEService._dict_loader)

        # 也加上传统的词库查找结果
        direct_results = get_pinyin_candidates(
            self.composition, AIIMEService._dict_loader,
            config.MAX_TOTAL_CANDIDATES, with_freq=True)

        # 合并去重：词库直接匹配优先，整句解释次之
        all_results = []
        seen = set()
        for word, freq in direct_results:
            if word not in seen and word != self.composition:
                seen.add(word)
                all_results.append((word, freq))
        for word, freq in interpretations:
            if word not in seen and word != self.composition:
                seen.add(word)
                all_results.append((word, freq))

        # 应用用户词频记忆
        all_results = AIIMEService._user_memory.apply_bonus(all_results)

        self._all_candidates = [word for word, freq in all_results]
        self._page = 0

        # 特殊符号匹配（输入拼音匹配特殊符号，如 sheshidu → ℃）
        if self.composition in config.SYMBOL_MAP:
            for sym, desc in config.SYMBOL_MAP[self.composition]:
                if sym not in seen:
                    self._all_candidates.append(sym)
                    seen.add(sym)

        # 也匹配完整拼音中最后一个音节
        syllables = best_split(self.composition)
        if syllables and syllables[-1] in config.SYMBOL_MAP:
            for sym, desc in config.SYMBOL_MAP[syllables[-1]]:
                if sym not in seen:
                    self._all_candidates.append(sym)
                    seen.add(sym)

        pinyin_valid = all(s in VALID_SYLLABLES for s in syllables)

        # 推荐字：bigram 续写词固定放第 7、8 位
        # 必须早于英文/原始输入插入，否则后两者的固定位次会被挤乱
        recs = self._place_bigram_recs()
        if recs:
            debug_log("bigram recs placed at 7/8: '{}'".format("','".join(recs)))

        # 英文单词候选（中文模式下混输英文，如 hello / python）
        # 拼音无法完整切分时（多半是在打英文），英文候选放到最前面；
        # 能完整切分为拼音时（在打中文），英文候选放到第一页末尾，不抢前8位。
        english_words = []
        if (config.ENABLE_ENGLISH_SUGGEST
                and len(self.composition) >= config.MIN_ENGLISH_PREFIX
                and self.composition.isascii()
                and self.composition.isalpha()
                and self.composition.islower()):
            english_words = [
                w for w in AIIMEService._english_words.lookup_prefix(
                    self.composition, config.MAX_ENGLISH_CANDIDATES)
                if w not in seen
            ]
            if english_words:
                # 短纯辅音串（如 nh、dr）更像中文简拼，不抢到最前面
                prepend = (not pinyin_valid
                           and (len(self.composition) >= 3
                                or any(v in self.composition for v in "aeiou")))
                if prepend:
                    self._all_candidates = english_words + self._all_candidates
                else:
                    insert_at = min(len(self._all_candidates), config.PAGE_SIZE - 1)
                    self._all_candidates[insert_at:insert_at] = english_words
                self._english_candidates = set(english_words)
                seen.update(english_words)
                debug_log("English candidates (pinyin_valid={}): '{}'".format(
                    pinyin_valid, "','".join(english_words)))

        # 原始输入保底：既切不出拼音、也没有英文匹配时，把原字母放进第一页末位
        if (not pinyin_valid
                and not english_words
                and self.composition.isascii()
                and self.composition.isalpha()
                and self.composition.islower()
                and self.composition not in seen):
            insert_at = min(len(self._all_candidates), config.PAGE_SIZE - 1)
            self._all_candidates.insert(insert_at, self.composition)
            seen.add(self.composition)
            debug_log("Raw input fallback: '{}'".format(self.composition))

        # 如果有2+音节，记住可以进分词模式（翻到底时触发）
        self._can_enter_seg_mode = len(self._all_candidates) > 0 and len(self.composition) >= 2

        # AI 提前预测（第9位）：第3个字母就后台发起，后续按键读结果
        # 只生成2-4字的词/短句，不生成单字；不阻塞按键
        self._maybe_early_ai(pinyin_valid, syllables)

        debug_log("_update_composition_display comp='{}' cands={} seg_ready={}".format(
            self.composition, len(self._all_candidates), self._can_enter_seg_mode))

        # 显示候选
        self._render_candidates()

    def _maybe_early_ai(self, pinyin_valid, syllables):
        """提前预测：第3个字母时后台发起，后续按键读结果放第9位

        为什么这样做：
        - PIME 是请求/响应架构，结果只能搭在某次按键的响应上
        - 同步等云端返回（0.4-0.6s）会让那一击按键卡住
        - 所以在打到第3个字母时，把"已上屏文字 + 前3个字母"发出去，
          用户继续打剩下字母的过程中结果就绪，最后一击只是读缓存，0 延迟

        只生成 2-4 个汉字的词/短句，不生成单字。
        以下情况不预测：
        - 输入不足 3 个字母（2 个字符时词库直接就能匹配）
        - 还没有已上屏文字（开头没有语境，纯猜）
        - 前文以句末标点结尾（新句子开始，上下文不相关）
        """
        if not pinyin_valid or not syllables:
            return
        if len(self.composition) < 3:
            return
        # 第9位已被英文候选/原始输入占用时不参与
        if self._slot_special_occupied(config.PAGE_SIZE - 1):
            return

        ctx = self._ai_predictor.get_context()
        ctx_stripped = ctx.rstrip()
        # 开头没有已上屏文字 -> 不预测
        if not ctx_stripped:
            return
        # 句号/问号/感叹号等之后 -> 是新句子，不预测
        if ctx_stripped[-1] in "。！？；…!?;":
            return

        frag = self.composition[:3]
        ctx_key = ctx[-2:]

        # 只在恰好打到第3个字母时发起一次（后台线程，不阻塞按键）
        if len(self.composition) == 3:
            self._ai_predictor.request_early_word(frag, ctx_key)

        word = self._ai_predictor.take_early_word(frag, ctx_key)
        if not word:
            return
        if self._place_generated_ai(word, syllables):
            debug_log("AI early placed at 9: '{}' (py='{}')".format(
                word, self.composition))

    def _place_bigram_recs(self):
        """把 bigram 续写推荐词放到第7、8位（索引6、7），最多2个"""
        added = []
        pending = [w for w, c in self._bigram_hint
                   if w and w not in self._all_candidates and w != self.composition]
        for slot in (config.PAGE_SIZE - 3, config.PAGE_SIZE - 2):  # 6, 7
            if not pending:
                break
            w = pending.pop(0)
            idx = min(slot, len(self._all_candidates))
            self._all_candidates.insert(idx, w)
            self._prediction_words.add(w)
            added.append(w)
        return added

    def _place_generated_ai(self, word, syllables):
        """把 AI 预测词放到第9位（索引8）

        预测词可以比已打音节长（打 shu 预测"输入法"），但必须：
        - 2-4 个纯汉字（不显示单字）
        - 开头部分与已打音节逐字对应（每个字都在该音节的词库候选里）
        - 未在第一页出现、第9位未被英文/原始输入占用
        """
        if not _is_hanzi_word(word) or len(word) < 2:
            return False
        if len(word) < len(syllables):
            return False
        if not self._pinyin_consistent(word[:len(syllables)], syllables):
            debug_log("AI predict rejected (pinyin mismatch): '{}' vs {}".format(
                word, " ".join(syllables)))
            return False
        # 候选本身为空时不显示 AI（否则它会成为第1位，空格会直接上屏它）
        if not self._all_candidates:
            return False
        if word in self._all_candidates[:config.PAGE_SIZE]:
            return False
        if self._slot_special_occupied(config.PAGE_SIZE - 1):
            return False
        if word in self._all_candidates:
            self._all_candidates.remove(word)
        idx = min(config.PAGE_SIZE - 1, len(self._all_candidates))
        self._all_candidates.insert(idx, word)
        self._prediction_words.add(word)
        self._ai_suggestions = [word]
        return True

    def _pinyin_consistent(self, word, syllables):
        """校验生成词是否与拼音对应：字数等于音节数，且每个字都在该音节的候选里"""
        if not word or not syllables or len(word) != len(syllables):
            return False
        for ch, syl in zip(word, syllables):
            hits = AIIMEService._dict_loader.lookup(syl)
            if not any(ch in w for w, f in hits):
                return False
        return True

    def _slot_special_occupied(self, slot):
        """判断某位是否被英文候选/原始输入占用（这些候选有固定位次约束）"""
        if slot >= len(self._all_candidates):
            return False
        w = self._all_candidates[slot]
        return w in self._english_candidates or w == self.composition

    def _enter_seg_mode(self, segments):
        """进入分段确认模式"""
        self._seg_mode = True
        self._segments = segments
        self._seg_idx = 0
        self._seg_committed = []
        self._seg_page = 0
        debug_log("_enter_seg_mode: {} segments, first='{}'".format(
            len(segments), segments[0][2]))
        # 显示完整分词结果
        self._render_seg_display()
        self._render_seg_candidates()

    def _enter_seg_mode_from_composition(self):
        """从整句候选翻到底，先展示不同分词方式的整句候选

        流程（3层递进）：
        1. 整句解释候选（已显示完毕）
        2. 不同分词方式的整句候选（本方法追加）
        3. 再翻到底 → 逐段确认模式
        """
        segments = get_segments(self.composition, AIIMEService._dict_loader)
        if not segments:
            debug_log("_enter_seg_mode_from_composition: no segments")
            return

        # 生成不同分词方式的整句候选
        new_cands = []
        seen = set(self._all_candidates)

        # 默认分词的整句
        default_text = "".join(word for _, _, word, _ in segments)
        if default_text not in seen:
            new_cands.append(default_text)
            seen.add(default_text)

        # 拆分多音节段产生不同的分词整句
        from pinyin.candidates import segment_pinyin
        for i, (py, syl, word, cands) in enumerate(segments):
            if len(syl) >= 2:
                # 拆分：首音节单字 + 剩余贪心分词
                first_segs = segment_pinyin([syl[0]], AIIMEService._dict_loader)
                rest_syls = list(syl[1:])
                for j in range(i + 1, len(segments)):
                    rest_syls.extend(segments[j][1])
                rest_segs = segment_pinyin(rest_syls, AIIMEService._dict_loader)

                # 前面的段不变 + 拆分后的段
                prefix = "".join(segments[k][2] for k in range(i))
                split_text = prefix + first_segs[0][2] + "".join(s[2] for s in rest_segs)
                if split_text not in seen:
                    new_cands.append(split_text)
                    seen.add(split_text)

                # 继续拆分rest中的多音节段（更深层的分词）
                for k, (_, r_syl, _, _) in enumerate(rest_segs):
                    if len(r_syl) >= 2:
                        r_first = segment_pinyin([r_syl[0]], AIIMEService._dict_loader)
                        r_rest_syls = list(r_syl[1:])
                        for m in range(k + 1, len(rest_segs)):
                            r_rest_syls.extend(rest_segs[m][1])
                        r_rest = segment_pinyin(r_rest_syls, AIIMEService._dict_loader)
                        deep_text = prefix + first_segs[0][2] + "".join(
                            rest_segs[n][2] for n in range(k)) + r_first[0][2] + "".join(
                            s[2] for s in r_rest)
                        if deep_text not in seen:
                            new_cands.append(deep_text)
                            seen.add(deep_text)

        # 各段候选词替换变体
        if len(segments) <= 5:
            for i, (py, syl, word, cands) in enumerate(segments):
                for alt_word in cands[1:3]:
                    if alt_word == word:
                        continue
                    parts = [segments[k][2] for k in range(len(segments))]
                    parts[i] = alt_word
                    alt_text = "".join(parts)
                    if alt_text not in seen:
                        new_cands.append(alt_text)
                        seen.add(alt_text)

        if new_cands:
            self._all_candidates.extend(new_cands)
            # 翻到新追加的候选页
            self._page = max(0, (len(self._all_candidates) - 1) // config.PAGE_SIZE)
            self._seg_candidates_added = True  # 标记分词候选已追加
            self._can_enter_seg_mode = True  # 还可以再翻到底进逐段模式
            debug_log("_enter_seg_mode_from_composition: appended {} segmentation candidates".format(
                len(new_cands)))
            self._render_candidates()
        else:
            # 没有新的分词候选，直接进逐段确认模式
            self._enter_seg_mode(segments)

    def _render_seg_display(self):
        """渲染分段确认的组合串显示

        全部内容显示在 compositionString 中（不 commit，避免无法回退）。
        compositionCursor 标记当前段和后续段的分界。
        已确认段 + 当前段 在 cursor 左边，后续段在 cursor 右边。
        """
        # 全部内容：已确认 + 当前 + 后续
        committed_text = "".join(word for _, word in self._seg_committed)
        current_and_rest = []
        for i in range(self._seg_idx, len(self._segments)):
            current_and_rest.append(self._segments[i][2])

        full_text = committed_text + "".join(current_and_rest)
        self.setCompositionString(full_text)

        # cursor 位置：已确认部分 + 当前段长度
        # cursor 左边是"已确认+当前段"，右边是"后续段"
        current_word_len = len(self._segments[self._seg_idx][2]) if self._seg_idx < len(self._segments) else 0
        cursor_pos = len(committed_text) + current_word_len
        self.setCompositionCursor(cursor_pos)

        debug_log("_render_seg_display: full='{}' committed='{}' cursor={}".format(
            full_text, committed_text, cursor_pos))

    def _render_seg_candidates(self):
        """渲染当前段的候选列表"""
        if self._seg_idx >= len(self._segments):
            self.setShowCandidates(False)
            return

        seg = self._segments[self._seg_idx]
        cands = seg[3]  # 候选词列表
        page_start = self._seg_page * config.PAGE_SIZE
        page_cands = cands[page_start:page_start + config.PAGE_SIZE]

        if page_cands:
            self.setCandidateList(page_cands)
            self.setShowCandidates(True)
            self.setSelKeys(config.SEL_KEYS)
        else:
            self.setShowCandidates(False)

        debug_log("_render_seg_candidates: seg[{}]='{}' page={} cands={}".format(
            self._seg_idx, seg[2], self._seg_page, page_cands[:5]))

    def _seg_confirm(self):
        """确认当前段（用默认词），移到下一段"""
        if self._seg_idx >= len(self._segments):
            return
        seg = self._segments[self._seg_idx]
        self._seg_confirm_word(seg[2])  # default_word

    def _seg_confirm_word(self, word):
        """确认当前段（用指定词），移到下一段

        如果选中的词只覆盖了段的部分音节（如从 you yi 段选了单字"有"），
        则剩余音节自动重新分词并插入到后续段之前。
        """
        if self._seg_idx >= len(self._segments):
            return

        seg = self._segments[self._seg_idx]
        pinyin = seg[0]
        seg_syllables = seg[1]  # 该段对应的音节列表
        debug_log("_seg_confirm_word: seg[{}] pinyin='{}' word='{}' syllables={}".format(
            self._seg_idx, pinyin, word, seg_syllables))

        # 判断选中的词是否只覆盖了部分音节
        # 单字 = 1 个字 = 对应 1 个音节
        consumed_syllables = len(word) if len(word) <= len(seg_syllables) else len(seg_syllables)
        remaining_syllables = seg_syllables[consumed_syllables:]

        # 记录用户词频和造词
        consumed_pinyin = " ".join(seg_syllables[:consumed_syllables])
        AIIMEService._user_memory.record(word)
        if len(word) >= 2:
            existing = AIIMEService._dict_loader.lookup(consumed_pinyin)
            word_in_dict = any(w == word for w, f in existing)
            if not word_in_dict:
                freq = AIIMEService._user_memory.add_phrase(consumed_pinyin, word)
                AIIMEService._dict_loader.add_entry(consumed_pinyin, word, freq)
                debug_log("User phrase created: {} -> {} (freq={})".format(
                    consumed_pinyin, word, freq))

        # 添加到已确认列表
        self._seg_committed.append((consumed_pinyin, word))

        # 如果有剩余音节，需要收集后续所有段的音节一起重新分词
        if remaining_syllables:
            # 收集当前段剩余 + 后续所有段的音节
            later_syllables = []
            for j in range(self._seg_idx + 1, len(self._segments)):
                later_syllables.extend(self._segments[j][1])
            all_remaining = remaining_syllables + later_syllables

            from pinyin.candidates import segment_pinyin
            new_segments = segment_pinyin(all_remaining, AIIMEService._dict_loader)
            # 替换当前段及之后的所有段
            self._segments = (
                self._segments[:self._seg_idx + 1] +  # 前面的段不变（含当前段）
                new_segments                          # 重新分词的段
            )
            debug_log("Re-segmented remaining {}: {} new segments".format(
                all_remaining, len(new_segments)))
        else:
            # 没有剩余音节，但当前段之后可能还有后续段，无需重组
            pass

        self._seg_idx += 1
        self._seg_page = 0

        if self._seg_idx >= len(self._segments):
            # 所有段确认完毕，上屏完整结果
            full_text = "".join(word for _, word in self._seg_committed)
            full_pinyin = " ".join(syl for py_syl, _ in self._seg_committed for syl in (py_syl.split() if ' ' in py_syl else [py_syl]))
            debug_log("All segments confirmed: '{}' pinyin='{}'".format(full_text, full_pinyin))

            # 对完整结果造词（2+字的词组都记入用户词库）
            if len(full_text) >= 2:
                AIIMEService._user_memory.record(full_text)
                existing = AIIMEService._dict_loader.lookup(full_pinyin)
                word_in_dict = any(w == full_text for w, f in existing)
                if not word_in_dict:
                    freq = AIIMEService._user_memory.add_phrase(full_pinyin, full_text)
                    AIIMEService._dict_loader.add_entry(full_pinyin, full_text, freq)
                    debug_log("Seg phrase created: {} -> {} (freq={})".format(
                        full_pinyin, full_text, freq))

            self.setCommitString(full_text)

            # bigram：记录转移 + 查询续写
            if self._last_committed_word and AIIMEService._bigram_memory:
                AIIMEService._bigram_memory.record(self._last_committed_word, full_text)
            self._last_committed_word = full_text
            self._bigram_hint = []
            if AIIMEService._bigram_memory:
                self._bigram_hint = AIIMEService._bigram_memory.lookup(full_text, top_n=5)

            # 更新 AI 上下文 + 清空本次推荐（下一个词的 AI 推荐在输入拼音时再发起）
            old_ctx = self._ai_predictor.get_context()
            new_ctx = old_ctx + full_text
            self._ai_predictor.set_context(new_ctx)
            self._ai_suggestions = []
            self._ai_predictor.cancel_request()
            self._prediction_words = set()

            self.setShowCandidates(False)
            self.composition = ""
            self.setCompositionString("")
            self._reset_seg_state()
            self._show_suggestion_bar()

            # 词库自动扩充：累积上屏文字
            if AIIMEService._lexicon_expander and len(full_text) >= 2:
                AIIMEService._lexicon_expander.accumulate(full_text)
        else:
            # 还有段未确认，更新显示
            self._render_seg_display()
            self._render_seg_candidates()

    def _seg_backspace(self):
        """分段模式下退格：回退到上一段"""
        if self._seg_committed:
            # 撤销最后确认的段
            self._seg_committed.pop()
            self._seg_idx -= 1
            self._seg_page = 0
            debug_log("_seg_backspace: back to seg[{}]".format(self._seg_idx))
            self._render_seg_display()
            self._render_seg_candidates()
        else:
            # 还没确认过任何段，退出分段模式回到普通编辑
            self._seg_mode = False
            self._update_composition_display()

    def _seg_split_current(self):
        """翻页到底时自动拆分当前段：首音节单字 + 剩余音节（含后续段）重新贪心分词

        例：youyidian 分词为 [you yi | dian]
        → 翻页到底拆分：you（单字）+ [yi dian | ...后续段不变]
        → yi dian 重新贪心 = 一点
        → 结果：[有 | 一点]

        如果"一点"也翻到底：拆成 yi（单字）+ dian（单字）
        → 保底：一个字一个字确认
        """
        if self._seg_idx >= len(self._segments):
            return

        seg = self._segments[self._seg_idx]
        syllables = seg[1]  # 当前段的音节列表

        if len(syllables) < 2:
            debug_log("_seg_split_current: single syllable, nothing to split")
            return

        # 收集当前段剩余 + 后续所有段的音节，一起重新分词
        from pinyin.candidates import segment_pinyin
        first_segs = segment_pinyin([syllables[0]], AIIMEService._dict_loader)  # 首音节单字
        rest_syls = syllables[1:]
        for j in range(self._seg_idx + 1, len(self._segments)):
            rest_syls.extend(self._segments[j][1])
        rest_segs = segment_pinyin(rest_syls, AIIMEService._dict_loader)  # 剩余贪心分词

        # 替换当前段及之后的所有段
        new_segs = first_segs + rest_segs
        self._segments = (
            self._segments[:self._seg_idx] +  # 前面的段不变
            new_segs                           # 拆分后的段（替换当前段+后续段）
        )
        self._seg_page = 0

        debug_log("_seg_split_current: {} -> first={} rest_syls={} new_total={}".format(
            syllables, [s[2] for s in first_segs], rest_syls, len(self._segments)))

        self._render_seg_display()
        self._render_seg_candidates()

    def _render_candidates(self):
        """渲染候选列表

        第一页布局：
        1-6. 词库候选
        7-8. bigram 续写推荐（第7、8位）
        9.   AI 推荐（弱匹配时同步生成，✦ 标记）
        空格/数字1-9 与候选位次一一对应。
        """
        page_items = self._current_page_items()
        if not page_items:
            self.setShowCandidates(False)
            return

        # AI 推荐词加 ✦ 标记（仅用于显示，提交时仍用未标记的 page_items）
        display_items = list(page_items)
        ai_word = self._ai_suggestions[0] if self._ai_suggestions else None
        if ai_word:
            try:
                i = display_items.index(ai_word)
                display_items[i] = "\u2726{}".format(ai_word)
            except ValueError:
                pass

        self.setCandidateList(display_items)
        self.setSelKeys(config.SEL_KEYS_NO_AI)
        self.setShowCandidates(True)
        debug_log("candidates: {}".format("','".join(display_items[:config.PAGE_SIZE])))

    def _commit_word(self, word):
        """普通模式提交词"""
        # 英文候选：直接上屏，不写入中文词库/造词
        if word in self._english_candidates:
            self._commit_english(word)
            return

        debug_log("_commit_word word='{}'".format(word))
        AIIMEService._user_memory.record(word)

        # 记录 bigram 转移：上一个词 → 这个词
        if self._last_committed_word and AIIMEService._bigram_memory:
            AIIMEService._bigram_memory.record(self._last_committed_word, word)
            debug_log("bigram record: '{}' -> '{}'".format(self._last_committed_word, word))

        # 推荐/AI 词不属于当前拼音的真实候选，不写入中文词库（避免污染）
        if (len(word) >= 2 and self.composition and word != self.composition
                and word not in self._prediction_words):
            pinyin_syllables = best_split(self.composition)
            pinyin_key = " ".join(pinyin_syllables)
            existing = AIIMEService._dict_loader.lookup(pinyin_key)
            word_in_dict = any(w == word for w, f in existing)
            if not word_in_dict:
                freq = AIIMEService._user_memory.add_phrase(pinyin_key, word)
                AIIMEService._dict_loader.add_entry(pinyin_key, word, freq)
                debug_log("User phrase created: {} -> {} (freq={})".format(
                    pinyin_key, word, freq))

        self.setCommitString(word)

        # 更新 last_committed_word（维护 bigram 链）
        self._last_committed_word = word

        # 查询 bigram 续写候选（零延迟，纯查表）
        self._bigram_hint = []
        if AIIMEService._bigram_memory:
            self._bigram_hint = AIIMEService._bigram_memory.lookup(word, top_n=5)
            if self._bigram_hint:
                debug_log("bigram hint after '{}': {}".format(
                    word, [(w, c) for w, c in self._bigram_hint]))

        # 更新 AI 上下文（累积历史，保留最近 100 字）
        old_ctx = self._ai_predictor.get_context()
        new_ctx = old_ctx + word
        self._ai_predictor.set_context(new_ctx)

        # 上屏后清空本次 AI 推荐与请求（下一个词的 AI 推荐在输入拼音时再发起）
        self._ai_suggestions = []
        self._ai_predictor.cancel_request()
        self._prediction_words = set()

        self.setShowCandidates(False)
        self.composition = ""
        self.setCompositionString("")
        self._reset_seg_state()

        # 上屏后展示下一个词联想条（有 bigram/AI 建议时）
        self._show_suggestion_bar()

        # 词库自动扩充：累积上屏文字
        if AIIMEService._lexicon_expander and len(word) >= 2:
            AIIMEService._lexicon_expander.accumulate(word)

    def _commit_english(self, word):
        """英文单词上屏：不造词、不写入中文词库，断开中文续写链"""
        debug_log("_commit_english word='{}'".format(word))
        self.setCommitString(word)
        self._last_committed_word = None
        self._bigram_hint = []
        self._ai_suggestions = []
        self._ai_predictor.cancel_request()
        self._prediction_words = set()
        self.setShowCandidates(False)
        self._suggestion_bar = []
        self._bar_needs_reassert = False
        self.composition = ""
        self.setCompositionString("")
        self._reset_seg_state()

    def _show_suggestion_bar(self):
        """不再单独弹出上屏联想窗口

        续写推荐词改为放到下一次输入候选的第7/8位（bigram）和第9位（AI），
        避免出现一个不选就不会消失的独立推荐窗口。
        """
        self._suggestion_bar = []
        self._bar_needs_reassert = False
        if self._bigram_hint:
            debug_log("bigram recs cached for next input: '{}'".format(
                "','".join(w for w, c in self._bigram_hint if w)))

    def _render_suggestion_bar(self):
        """不再刷新独立联想窗口（预测词在下次输入时展示）"""
        return

    def _hide_suggestion_bar(self):
        """关闭联想条"""
        if not self._suggestion_bar:
            return
        self._suggestion_bar = []
        self._bar_needs_reassert = False
        # 同时清空候选列表，确保部分客户端能真正收起候选窗
        self.setCandidateList([])
        self.setShowCandidates(False)

    def _handle_quote(self, char):
        """处理引号配对逻辑

        奇数次按 → 左引号（开），偶数次按 → 右引号（关）
        " → " → " → " → ...
        ' → ' → ' → ' → ...
        """
        left, right = config.QUOTE_PAIRS[char]
        if char == "\"":
            if not self._double_quote_open:
                self.setCommitString(left)
                self._double_quote_open = True
                debug_log("quote: left double \"")
            else:
                self.setCommitString(right)
                self._double_quote_open = False
                debug_log("quote: right double \"")
        elif char == "'":
            if not self._single_quote_open:
                self.setCommitString(left)
                self._single_quote_open = True
                debug_log("quote: left single '")
            else:
                self.setCommitString(right)
                self._single_quote_open = False
                debug_log("quote: right single '")
        return True

    def _clear_composition(self):
        debug_log("_clear_composition")
        self.composition = ""
        self.setCompositionString("")
        self.setShowCandidates(False)
        self._suggestion_bar = []
        self._bar_needs_reassert = False
        self._v_panel = None
        self._v_panel_syms = []
        self._v_panel_page = 0
        self._prediction_words = set()
        self._ai_suggestions = []
        self._reset_seg_state()


def _start_local_llm_later(delay=20):
    """登录后台延迟拉起本地模型服务

    放在开机后延迟执行，避免与系统开机争抢 CPU/磁盘；
    延迟后预热，等用户真正开始打字时服务已经就绪。
    """
    time.sleep(delay)
    try:
        from ai.local_llm_client import get_local_llm
        ok = get_local_llm().is_available()
        debug_log("LocalLLM warmup available={}".format(ok))
    except Exception as e:
        debug_log("LocalLLM warmup failed: {}".format(e))


def warmup():
    """由 PIME 服务端启动时在后台线程调用

    提前加载 36 万条词库等内容，避免"输入法启动了但半天打不出中文"。
    """
    t0 = time.time()
    try:
        AIIMEService.ensure_shared_data()
        debug_log("warmup done in {:.2f}s".format(time.time() - t0))
    except Exception as e:
        debug_log("warmup failed: {}".format(e))
    try:
        threading.Thread(target=_start_local_llm_later, daemon=True).start()
    except Exception:
        pass
