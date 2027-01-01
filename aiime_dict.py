# -*- coding: utf-8 -*-
"""AI IME 词库管理命令行（aiime-dict）

面向用户和 Agent 的本地扩词工具：
  aiime-dict expand 动漫 --count 150 --json
  aiime-dict add "咒术回战=zhou shu hui zhan" "鬼灭之刃" --json
  aiime-dict add --file words.txt
  aiime-dict list --json
  aiime-dict remove 鬼灭之刃 --json
  aiime-dict status --json
  aiime-dict mcp            # 作为 MCP stdio 服务运行（供 Agent 直接调用）

设计目标：
- 普通用户权限即可运行：只写 %APPDATA%\\AI_IME\\dicts\\user_dict.txt，不碰安装目录
- 不依赖第三方库：内置单字拼音表离线注音；装了 pypinyin 时优先用 pypinyin（多音字更准）
- --json 输出纯 ASCII JSON（\\uXXXX 转义），任何终端编码都能被 Agent 正确解析
- 写入后输入法 1 秒内热加载生效，无需重启、无需管理员
"""
import argparse
import io
import json
import os
import re
import sys

DEFAULT_FREQ = 5000
DEFAULT_DICT_FILE = "user_dict.txt"
_WORD_RE = re.compile(r"^[\u4e00-\u9fff]{2,6}$")
_SKIP_RE = re.compile(r"^[\d\u2460-\u2473]+[.\u3001)\uff09]?\s*")

_pkg_dir = None
_valid_syllables = None
_best_split = None
_hanzi_table = None


# ===== 路径定位 =====

def find_package_dir():
    """定位已安装/开发态的 ai_ime 包目录（含 config.py）"""
    global _pkg_dir
    if _pkg_dir is not None:
        return _pkg_dir
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [
        os.path.join(here, "python", "input_methods", "ai_ime"),  # 安装目录 {app}
        os.path.join(here, "ai_ime"),                              # 开发目录
        here,                                                      # 直接放在 ai_ime 内
    ]
    try:
        import winreg
        for sub in (
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\AI IME_is1",
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\AI IME_is1",
        ):
            try:
                k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, sub)
                loc, _ = winreg.QueryValueEx(k, "InstallLocation")
                winreg.CloseKey(k)
                if loc:
                    base = loc.rstrip("\\")
                    cands.append(os.path.join(base, "python", "input_methods", "ai_ime"))
                    cands.append(os.path.join(base, "ai_ime"))
            except OSError:
                pass
    except ImportError:
        pass
    for env_name in ("ProgramFiles(x86)", "ProgramFiles"):
        pf = os.environ.get(env_name)
        if pf:
            cands.append(os.path.join(pf, "AI_IME", "python", "input_methods", "ai_ime"))
            cands.append(os.path.join(pf, "AI_IME", "ai_ime"))
    for d in cands:
        if d and os.path.isfile(os.path.join(d, "config.py")):
            _pkg_dir = d
            return d
    return None


def _ensure_pkg_path():
    d = find_package_dir()
    if d and d not in sys.path:
        sys.path.insert(0, d)
    return d


def user_dict_dir():
    env = os.environ.get("AI_IME_USER_DICT_DIR")
    if env:
        return env
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "AI_IME", "dicts")


def user_dict_path(dict_file=None):
    name = os.path.basename(dict_file or DEFAULT_DICT_FILE)
    if not name:
        name = DEFAULT_DICT_FILE
    if not name.lower().endswith(".txt"):
        name += ".txt"
    return os.path.join(user_dict_dir(), name)


# ===== 拼音能力 =====

def _get_syllables():
    global _valid_syllables, _best_split
    if _valid_syllables is None:
        _ensure_pkg_path()
        try:
            from pinyin.syllables import VALID_SYLLABLES
            from pinyin.parser import best_split
            _valid_syllables = VALID_SYLLABLES
            _best_split = best_split
        except Exception:
            _valid_syllables = set()
            _best_split = None
    return _valid_syllables, _best_split


def _get_hanzi_table():
    global _hanzi_table
    if _hanzi_table is None:
        _hanzi_table = {}
        d = find_package_dir()
        if d:
            path = os.path.join(d, "data", "hanzi_pinyin.txt")
            try:
                with io.open(path, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line or line.startswith("#"):
                            continue
                        parts = line.split("\t")
                        if len(parts) >= 2 and parts[0]:
                            _hanzi_table[parts[0]] = parts[1].strip().lower()
            except OSError:
                pass
    return _hanzi_table


def generate_pinyin(word):
    """为词生成空格分隔拼音，返回 (pinyin 或 None, 来源)"""
    valid, _ = _get_syllables()
    # 1) pypinyin（如果环境里装了，词组/多音字更准）
    try:
        from pypinyin import pinyin as _py_pinyin, Style
        parts = _py_pinyin(word, style=Style.NORMAL)
        syls = [p[0].strip().lower() for p in parts if p and p[0]]
        if len(syls) == len(word) and all((not valid) or s in valid for s in syls):
            return " ".join(syls), "pypinyin"
    except Exception:
        pass
    # 2) 内置单字拼音表（离线兜底）
    table = _get_hanzi_table()
    syls = [table.get(ch) for ch in word]
    if syls and all(syls) and all((not valid) or s in valid for s in syls):
        return " ".join(syls), "table"
    return None, "failed"


def normalize_pinyin(py, expected_len=None):
    """校验并规范化用户/Agent 提供的拼音（支持连写自动切分）"""
    if not py:
        return None
    py = py.strip().lower()
    py = py.replace("\u00fc", "v").replace("\u2019", " ").replace("'", " ").replace("-", " ")
    py = " ".join(py.split())
    if not py:
        return None
    valid, best_split = _get_syllables()
    parts = py.split(" ")
    if len(parts) == 1 and len(parts[0]) > 1 and best_split:
        try:
            parts = best_split(parts[0])
        except Exception:
            parts = [parts[0]]
    if not all(re.match(r"^[a-z]+$", p) for p in parts):
        return None
    if valid and not all(p in valid for p in parts):
        return None
    if expected_len is not None and len(parts) != expected_len:
        return None
    return " ".join(parts)


# ===== 用户词库读写 =====

def _key(pinyin, word):
    return (pinyin.replace(" ", ""), word)


def _upsert(entries, index, pinyin, word, freq):
    key = _key(pinyin, word)
    pos = index.get(key)
    if pos is None:
        index[key] = len(entries)
        entries.append({"pinyin": pinyin, "word": word, "freq": int(freq)})
        return "added"
    old = entries[pos]
    if freq > old["freq"]:
        old["freq"] = int(freq)
        old["pinyin"] = pinyin
        return "updated"
    return None


def read_user_dict(path):
    entries = []
    index = {}
    if not os.path.isfile(path):
        return entries
    try:
        with io.open(path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) < 2:
                    continue
                pinyin = " ".join(parts[0].strip().split())
                word = parts[1].strip()
                if not pinyin or not word:
                    continue
                freq = DEFAULT_FREQ
                if len(parts) >= 3:
                    try:
                        freq = int(parts[2].strip())
                    except ValueError:
                        freq = DEFAULT_FREQ
                _upsert(entries, index, pinyin, word, freq)
    except OSError:
        pass
    return entries


def write_user_dict(path, entries):
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    tmp = path + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write("# AI IME 用户词库（由 aiime-dict 维护，UTF-8）\n")
        f.write("# 格式：拼音<TAB>词<TAB>词频，拼音音节用空格分隔\n")
        for e in sorted(entries, key=lambda x: (x["pinyin"], -x["freq"], x["word"])):
            f.write("{}\t{}\t{}\n".format(e["pinyin"], e["word"], int(e["freq"])))
    os.replace(tmp, path)


# ===== 输入解析 =====

def _parse_token(text):
    """解析单个词：\"词\" 或 \"词=拼音\" """
    text = text.strip()
    if "=" in text:
        word, py = text.split("=", 1)
        return text, word.strip(), (py.strip() or None), None
    return text, text, None, None


def _parse_file_items(path):
    items = []
    with io.open(path, "r", encoding="utf-8-sig") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            word, py, freq = line, None, None
            if "\t" in line:
                parts = [p.strip() for p in line.split("\t")]
                if len(parts) >= 3:
                    py, word = parts[0], parts[1]
                    try:
                        freq = int(parts[2])
                    except ValueError:
                        freq = None
                elif len(parts) == 2:
                    a, b = parts[0], parts[1]
                    if _WORD_RE.match(a) and not _WORD_RE.match(b):
                        word, py = a, b
                    elif _WORD_RE.match(b) and not _WORD_RE.match(a):
                        word, py = b, a
                    else:
                        word, py = a, b
            elif "=" in line:
                word, py = line.split("=", 1)
                word, py = word.strip(), py.strip()
            items.append((line, word, py, freq))
    return items


def _add_items(path, items, default_freq):
    entries = read_user_dict(path)
    index = {}
    for i, e in enumerate(entries):
        index[_key(e["pinyin"], e["word"])] = i
    added, updated, skipped = [], [], []
    for raw, word, py, freq in items:
        word = (word or "").strip()
        target_freq = int(freq or default_freq or DEFAULT_FREQ)
        if not word or len(word) < 2 or len(word) > 6 or not _WORD_RE.match(word):
            skipped.append({"input": raw, "reason": "invalid_word",
                            "message": "词必须是 2-6 个纯汉字"})
            continue
        if py:
            norm = normalize_pinyin(py, len(word))
            if not norm:
                skipped.append({"input": raw, "reason": "invalid_pinyin",
                                "message": "拼音不合法或音节数与字数不一致"})
                continue
            source = "explicit"
        else:
            norm, source = generate_pinyin(word)
            if not norm:
                skipped.append({"input": raw, "reason": "pinyin_failed",
                                "message": "无法自动注音，请用 \"词=拼音\" 显式提供"})
                continue
        res = _upsert(entries, index, norm, word, target_freq)
        record = {"pinyin": norm, "word": word, "freq": target_freq, "source": source}
        if res == "added":
            added.append(record)
        elif res == "updated":
            updated.append(record)
        else:
            skipped.append({"input": raw, "reason": "duplicate",
                            "message": "词库中已存在且词频不低于本次"})
    if added or updated:
        write_user_dict(path, entries)
    return entries, added, updated, skipped


# ===== 扩词（调用已配置的云端 API）=====

def _expand_words(domain, count, batch_size=30):
    _ensure_pkg_path()
    from ai.cloud_client import get_cloud_client
    cloud = get_cloud_client()
    if not cloud.is_available():
        return None, "cloud_api_not_configured"
    words = []
    seen = set()
    batches = 0
    stale = 0
    max_batches = (count + batch_size - 1) // batch_size
    for _ in range(max_batches):
        if len(words) >= count:
            break
        n = min(batch_size, count - len(words))
        messages = [
            {"role": "system", "content": "根据领域生成专业词汇列表。只输出词汇用逗号分隔，不要编号解释。"},
            {"role": "user", "content": "领域：医学，生成5个"},
            {"role": "assistant", "content": "听诊器,心电图,抗生素,核磁共振,病理切片"},
            {"role": "user", "content": "领域：金融，生成5个"},
            {"role": "assistant", "content": "对冲基金,市盈率,量化交易,信用评级,资产证券化"},
            {"role": "user", "content": "领域：{}，生成{}个".format(domain, n)},
        ]
        try:
            result = cloud.chat(messages, max_tokens=500)
        except Exception:
            result = None
        batches += 1
        if not result:
            stale += 1
            if stale >= 2:
                break
            continue
        new_in_batch = 0
        for p in re.split(r"[,，、\n\s]+", result.strip()):
            p = p.strip()
            p = _SKIP_RE.sub("", p)
            p = p.strip("\"'“”‘’[]【】()（）.")
            if not _WORD_RE.match(p):
                continue
            if p in seen:
                continue
            seen.add(p)
            words.append(p)
            new_in_batch += 1
        if new_in_batch == 0:
            stale += 1
            if stale >= 2:
                break
        else:
            stale = 0
    return {"words": words[:count], "batches": batches}, None


# ===== 命令实现（返回 dict，供 CLI 和 MCP 共用）=====

def cmd_add(words=None, file_path=None, freq=DEFAULT_FREQ, dict_file=None):
    items = [_parse_token(w) for w in (words or []) if w and w.strip()]
    if file_path:
        try:
            items.extend(_parse_file_items(file_path))
        except OSError as e:
            return {"ok": False, "error": "file_not_found", "message": str(e)}
    if not items:
        return {"ok": False, "error": "no_input",
                "message": "没有要添加的词。用法：aiime-dict add \"词\" [\"词=拼音\"] [--file words.txt]"}
    path = user_dict_path(dict_file)
    entries, added, updated, skipped = _add_items(path, items, freq)
    return {
        "ok": True, "command": "add", "file": path, "dict_dir": user_dict_dir(),
        "added": added, "updated": updated, "skipped": skipped,
        "total": len(entries),
        "message": "新增 {} 条，更新 {} 条，跳过 {} 条（共 {} 条）".format(
            len(added), len(updated), len(skipped), len(entries)),
    }


def cmd_expand(domain, count=150, freq=DEFAULT_FREQ, dict_file=None):
    domain = (domain or "").strip()
    if not domain:
        return {"ok": False, "error": "missing_domain", "message": "缺少领域名称"}
    try:
        count = int(count)
    except (TypeError, ValueError):
        count = 150
    count = max(1, min(count, 500))
    try:
        gen, err = _expand_words(domain, count)
    except Exception as e:
        return {"ok": False, "error": "cloud_error", "message": str(e)}
    if err:
        return {"ok": False, "error": err,
                "message": "云端 API 未配置（%USERPROFILE%\\.ai_ime\\api_config.json 缺少 api_key）。"
                           "请配置后重试，或由 Agent 直接生成词表后用 `aiime-dict add` 写入。"}
    if not gen or not gen["words"]:
        return {"ok": False, "error": "generation_failed",
                "message": "云端模型没有返回可用词汇，请稍后重试或改用 add 手动写入。"}
    items = [(w, w, None, freq) for w in gen["words"]]
    path = user_dict_path(dict_file)
    entries, added, updated, skipped = _add_items(path, items, freq)
    return {
        "ok": True, "command": "expand", "domain": domain,
        "generated": len(gen["words"]), "batches": gen["batches"],
        "file": path, "dict_dir": user_dict_dir(),
        "added": added, "updated": updated, "skipped": skipped,
        "total": len(entries),
        "message": "领域「{}」生成 {} 个词：新增 {} 条，更新 {} 条，跳过 {} 条（共 {} 条）".format(
            domain, len(gen["words"]), len(added), len(updated), len(skipped), len(entries)),
    }


def cmd_list(dict_file=None):
    path = user_dict_path(dict_file)
    entries = read_user_dict(path)
    return {"ok": True, "command": "list", "file": path, "dict_dir": user_dict_dir(),
            "entries": entries, "total": len(entries)}


def cmd_remove(words, dict_file=None):
    targets = set(w.strip() for w in (words or []) if w and w.strip())
    if not targets:
        return {"ok": False, "error": "no_input", "message": "没有要删除的词"}
    path = user_dict_path(dict_file)
    entries = read_user_dict(path)
    removed, keep = [], []
    found = set()
    for e in entries:
        if e["word"] in targets:
            removed.append(e)
            found.add(e["word"])
        else:
            keep.append(e)
    not_found = sorted(t for t in targets if t not in found)
    if removed:
        write_user_dict(path, keep)
    return {"ok": True, "command": "remove", "file": path, "dict_dir": user_dict_dir(),
            "removed": removed, "not_found": not_found, "total": len(keep),
            "message": "删除 {} 条，未找到 {} 条（删除后需重启输入法才彻底移除）".format(
                len(removed), len(not_found))}


def cmd_status():
    d = user_dict_dir()
    files = []
    total = 0
    try:
        names = sorted(os.listdir(d))
    except OSError:
        names = []
    for n in names:
        if n.startswith(".") or not n.lower().endswith(".txt"):
            continue
        p = os.path.join(d, n)
        cnt = len(read_user_dict(p))
        total += cnt
        try:
            st = os.stat(p)
            size, mtime = st.st_size, int(st.st_mtime)
        except OSError:
            size, mtime = 0, 0
        files.append({"name": n, "entries": cnt, "size": size, "mtime": mtime})
    cloud_ready = False
    try:
        _ensure_pkg_path()
        from ai.cloud_client import get_cloud_client
        cloud_ready = bool(get_cloud_client().is_available())
    except Exception:
        pass
    return {"ok": True, "command": "status", "dict_dir": d, "files": files, "total": total,
            "default_file": os.path.join(d, DEFAULT_DICT_FILE),
            "ai_ime_package": find_package_dir(),
            "cloud_api_configured": cloud_ready}


# ===== CLI =====

def _safe_print(text):
    try:
        print(text)
    except UnicodeEncodeError:
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
        try:
            print(text.encode("utf-8", "replace").decode("utf-8"))
        except Exception:
            pass


def _print_result(result, as_json):
    if as_json:
        # 纯 ASCII JSON（\uXXXX 转义），不受终端编码影响
        print(json.dumps(result, ensure_ascii=True))
    else:
        _safe_print(result.get("message") or json.dumps(result, ensure_ascii=False, indent=2))


def build_parser():
    parser = argparse.ArgumentParser(
        prog="aiime-dict",
        description="AI IME 词库管理工具：扩词 / 加词 / 列表 / 删除 / 状态（写入用户词库，热加载生效）")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("add", help="添加指定词到用户词库")
    p.add_argument("words", nargs="*", help='词；支持 "词=拼音" 指定读音，如 "咒术回战=zhou shu hui zhan"')
    p.add_argument("--file", "-f", help="从文件批量导入（每行：词 / 词<TAB>拼音 / 拼音<TAB>词<TAB>词频）")
    p.add_argument("--freq", type=int, default=DEFAULT_FREQ, help="词频，默认 %(default)s")
    p.add_argument("--dict-file", default=None, help="词库文件名，默认 %s" % DEFAULT_DICT_FILE)
    p.add_argument("--json", action="store_true", help="输出 JSON")

    p = sub.add_parser("expand", help="调用已配置的云端 AI 扩充某领域词汇")
    p.add_argument("domain", help="领域名称，如 动漫 / 医学 / 半导体")
    p.add_argument("--count", type=int, default=150, help="生成词数（1-500），默认 %(default)s")
    p.add_argument("--freq", type=int, default=DEFAULT_FREQ, help="词频，默认 %(default)s")
    p.add_argument("--dict-file", default=None, help="词库文件名，默认 %s" % DEFAULT_DICT_FILE)
    p.add_argument("--json", action="store_true", help="输出 JSON")

    p = sub.add_parser("list", help="列出用户词库内容")
    p.add_argument("--dict-file", default=None, help="词库文件名，默认 %s" % DEFAULT_DICT_FILE)
    p.add_argument("--json", action="store_true", help="输出 JSON")

    p = sub.add_parser("remove", help="从用户词库删除指定词")
    p.add_argument("words", nargs="+", help="要删除的词")
    p.add_argument("--dict-file", default=None, help="词库文件名，默认 %s" % DEFAULT_DICT_FILE)
    p.add_argument("--json", action="store_true", help="输出 JSON")

    p = sub.add_parser("status", help="查看词库目录与配置状态")
    p.add_argument("--json", action="store_true", help="输出 JSON")

    sub.add_parser("mcp", help="以 MCP stdio 服务方式运行（供 Agent 调用）")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    cmd = getattr(args, "command", None)

    if cmd == "mcp":
        try:
            import aiime_dict_mcp
        except ImportError:
            here = os.path.dirname(os.path.abspath(__file__))
            if here not in sys.path:
                sys.path.insert(0, here)
            import aiime_dict_mcp
        return aiime_dict_mcp.main()

    if not cmd:
        parser.print_help()
        return 0

    as_json = bool(getattr(args, "json", False))
    if cmd == "add":
        result = cmd_add(args.words, getattr(args, "file", None), args.freq, args.dict_file)
    elif cmd == "expand":
        result = cmd_expand(args.domain, args.count, args.freq, args.dict_file)
    elif cmd == "list":
        result = cmd_list(args.dict_file)
        if not as_json and result.get("ok"):
            for e in result["entries"]:
                _safe_print("{}\t{}\t{}".format(e["pinyin"], e["word"], e["freq"]))
            _safe_print("共 {} 条（{}）".format(result["total"], result["file"]))
            return 0
    elif cmd == "remove":
        result = cmd_remove(args.words, args.dict_file)
    elif cmd == "status":
        result = cmd_status()
        if not as_json and result.get("ok"):
            _safe_print("用户词库目录: {}（共 {} 条）".format(result["dict_dir"], result["total"]))
            for f in result["files"]:
                _safe_print("  {}  {} 条".format(f["name"], f["entries"]))
            _safe_print("AI 输入法目录: {}".format(result["ai_ime_package"] or "未找到"))
            _safe_print("云端 API: {}".format(
                "已配置" if result["cloud_api_configured"] else "未配置（expand 不可用，可用 add）"))
            return 0
    else:
        parser.print_help()
        return 1

    _print_result(result, as_json)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
