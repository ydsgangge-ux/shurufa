# -*- coding: utf-8 -*-
"""本地 LLM 客户端（通过 HTTP 调用 local_llm_server.py）

为什么用 HTTP 而不是内嵌加载？
- PIME 的 Python 是 3.8 32位，无法运行 llama-cpp-python
- 用系统 Python 单独跑 local_llm_server.py，PIME 通过 HTTP 调用
- 比 Ollama 更轻量（没有进程管理开销）

自动启动：
- 检测服务没运行时，自动用系统 Python 拉起 local_llm_server.py
- 无需手动启动
"""

import json
import urllib.request
import urllib.error
import os
import subprocess
import sys
import time
from typing import Optional, List

LOCAL_LLM_HOST = "http://127.0.0.1:11435"
DEFAULT_TIMEOUT = 2.0


def debug_log(msg):
    """写入调试日志"""
    try:
        log_dir = os.path.join(os.environ.get("LOCALAPPDATA", ""), "PIME", "Log")
        os.makedirs(log_dir, exist_ok=True)
        import datetime
        ts = datetime.datetime.now().isoformat(timespec="milliseconds")
        with open(os.path.join(log_dir, "ai_ime_debug.log"), "a", encoding="utf-8") as f:
            f.write("[{}] {}\n".format(ts, msg))
    except Exception:
        pass


_SYSTEM_PYTHON_CACHE = None


def _find_system_python():
    """查找能运行 llama-cpp-python 的系统 64 位 Python

    关键点：
    - PIME 自带的 Python 3.8 是 32 位的，无法运行 llama-cpp-python，必须排除
    - 优先返回已经能 import llama_cpp 的解释器（避免选错解释器导致服务起不来）
    - 返回绝对路径，供 subprocess 直接启动
    """
    global _SYSTEM_PYTHON_CACHE
    if _SYSTEM_PYTHON_CACHE:
        return _SYSTEM_PYTHON_CACHE

    candidates = []
    probes = [["py", "-3"], ["python"], ["python3"]]
    for probe in probes:
        try:
            cmd = list(probe) + ["-c", "import sys; print(sys.executable)"]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=4)
            if result.returncode != 0:
                continue
            lines = [l.strip() for l in result.stdout.splitlines() if l.strip()]
            if not lines:
                continue
            py_path = lines[-1]
            if "PIME" in py_path or py_path in candidates:
                continue
            candidates.append(py_path)
        except Exception:
            pass

    # 补充常见安装位置：与 install_ai_deps.ps1 保持一致，避免 PIMELauncher
    # 未继承用户 PATH 时找不到已安装 llama_cpp 的 Python
    import glob
    extra_dirs = [
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Python"),
        "C:\\",
    ]
    for base in extra_dirs:
        if not base or not os.path.isdir(base):
            continue
        pattern = os.path.join(base, "Python3*", "python.exe") if base != "C:\\" else r"C:\Python3*\python.exe"
        for exe in sorted(glob.glob(pattern)):
            if "PIME" not in exe and exe not in candidates:
                candidates.append(exe)

    def _is_64bit(path):
        try:
            r = subprocess.run([path, "-c", "import sys; print(sys.maxsize > 2**32)"],
                               capture_output=True, text=True, timeout=4)
            return r.returncode == 0 and r.stdout.strip().endswith("True")
        except Exception:
            return False

    def _has_llama(path):
        try:
            r = subprocess.run([path, "-c", "import llama_cpp; print('ok')"],
                               capture_output=True, text=True, timeout=12)
            return r.returncode == 0 and "ok" in r.stdout
        except Exception:
            return False

    # 1. 首选：64 位且已装 llama_cpp
    for path in candidates:
        if _is_64bit(path) and _has_llama(path):
            _SYSTEM_PYTHON_CACHE = path
            return path

    # 2. 其次：仅 64 位（依赖可能稍后由安装脚本补齐）
    for path in candidates:
        if _is_64bit(path):
            _SYSTEM_PYTHON_CACHE = path
            return path

    # 3. 兜底：第一个候选
    if candidates:
        _SYSTEM_PYTHON_CACHE = candidates[0]
        return _SYSTEM_PYTHON_CACHE
    return None


def _find_server_script():
    """查找 local_llm_server.py 脚本路径"""
    # 1. 在项目根目录查找
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    script = os.path.join(base_dir, "local_llm_server.py")
    if os.path.isfile(script):
        return script

    # 2. 在 ai_ime 同级目录查找
    parent = os.path.dirname(base_dir)
    script = os.path.join(parent, "local_llm_server.py")
    if os.path.isfile(script):
        return script

    # 3. 安装态：ai_ime 是 base_dir 的子目录（如 input_methods\ai_ime）
    script = os.path.join(base_dir, "ai_ime", "local_llm_server.py")
    if os.path.isfile(script):
        return script

    return None


def _find_model_path():
    """查找 .gguf 模型文件"""
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ime_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    install_root = os.path.dirname(os.path.dirname(os.path.dirname(ime_dir)))
    home = os.path.expanduser("~")
    search_dirs = [
        base_dir,
        os.path.join(base_dir, "models"),
        # 安装态：download_model.ps1 的下载目标目录
        os.path.join(base_dir, "ai_ime", "models"),
        # 安装根目录下的 models（install_ai_deps.bat 的 MODELS 回退位置）
        os.path.join(install_root, "models"),
        os.path.join(install_root, "python", "input_methods", "ai_ime", "models"),
        home,
        os.path.join(home, "models"),
        # 用户手动下载的模型通常在这里
        os.path.join(home, "Downloads"),
    ]
    for d in search_dirs:
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            if f.endswith(".gguf"):
                return os.path.join(d, f)
        # 下一级
        models_dir = os.path.join(d, "models")
        if os.path.isdir(models_dir):
            for f in os.listdir(models_dir):
                if f.endswith(".gguf"):
                    return os.path.join(models_dir, f)
    return None


class LocalLLMClient:
    """本地 LLM HTTP 客户端（带自动启动）"""

    def __init__(self, host: str = None, timeout: float = None):
        self.host = host or LOCAL_LLM_HOST
        self.timeout = timeout or DEFAULT_TIMEOUT
        self._available = None
        self._server_started = False  # 是否已尝试自动启动
        self._start_time = 0          # 自动启动时间（用于延迟检测）
        self._last_check_time = 0     # 上次 is_available() 探测时间
        self._last_check_result = False  # 上次探测结果（缓存）
        self._last_fast_check_time = 0     # 上次 is_available_fast() 探测时间
        self._last_fast_result = False     # 上次快速探测结果（缓存）

    def _try_auto_start(self):
        """尝试自动启动 local_llm_server.py

        策略：
        1. 查找系统 Python（64位，能跑 llama-cpp-python）
        2. 后台启动服务（不阻塞输入法）
        3. 不等待就绪，后续 is_available() 调用会自动检测
        """
        if self._server_started:
            return

        python = _find_system_python()
        if not python:
            debug_log("LocalLLM: no system Python found for auto-start")
            return

        script = _find_server_script()
        if not script:
            debug_log("LocalLLM: no local_llm_server.py found for auto-start")
            return

        model = _find_model_path()
        if not model:
            debug_log("LocalLLM: no .gguf model found, skip auto-start")
            return

        cmd = [python, script, "--port", "11435", "--gpu", "-1", "--model", model]

        # 服务端输出写入日志，便于排查启动失败
        log_path = ""
        try:
            log_dir = os.path.join(os.environ.get("LOCALAPPDATA", ""), "PIME", "Log")
            os.makedirs(log_dir, exist_ok=True)
            log_path = os.path.join(log_dir, "local_llm_server.log")
        except Exception:
            pass

        try:
            CREATE_NO_WINDOW = 0x08000000
            if log_path:
                logf = open(log_path, "a", encoding="utf-8", buffering=1)
                subprocess.Popen(
                    cmd,
                    creationflags=CREATE_NO_WINDOW,
                    stdout=logf,
                    stderr=logf,
                )
            else:
                subprocess.Popen(
                    cmd,
                    creationflags=CREATE_NO_WINDOW,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            self._server_started = True
            self._start_time = time.time()
            debug_log("LocalLLM: auto-started {} (model={}, log={})".format(
                python, model, log_path or "none"))
        except Exception as e:
            debug_log("LocalLLM: auto-start failed: {}".format(e))

    def chat(self, messages: List[dict], max_tokens: int = 20,
             timeout: float = None) -> Optional[str]:
        """调用本地 LLM chat API

        timeout: 本次请求的超时时间（秒）。同步路径需要严格限制，
                 避免单次按键被模型推理拖住太久。
        """
        # 如果服务不可用且未尝试启动，先尝试自动启动
        if self._available is None:
            self.is_available()

        try:
            url = "{}/api/chat".format(self.host)
            payload = json.dumps({
                "messages": messages,
                "max_tokens": max_tokens,
            }).encode("utf-8")
            req = urllib.request.Request(url, data=payload, headers={
                "Content-Type": "application/json",
            })
            resp = urllib.request.urlopen(req, timeout=timeout or self.timeout)
            data = json.loads(resp.read().decode("utf-8"))
            content = data.get("message", {}).get("content", "")
            self._available = True
            return content.strip() if content else None
        except Exception:
            self._available = False
            return None

    def is_available_fast(self, timeout: float = 0.15) -> bool:
        """快速探测服务是否就绪（不触发自动启动）

        用于按键同步路径：延迟必须极低，服务没起来就直接放弃，
        绝不能在这里拉起进程（会让当次按键卡好几秒）。
        探测结果缓存 5 秒，避免每次按键都发请求。
        """
        now = time.time()
        if now - self._last_fast_check_time < 5.0:
            return self._last_fast_result

        self._last_fast_check_time = now
        ok = False
        try:
            url = "{}/api/health".format(self.host)
            req = urllib.request.Request(url)
            resp = urllib.request.urlopen(req, timeout=timeout)
            data = json.loads(resp.read().decode("utf-8"))
            ok = bool(data.get("model_loaded"))
        except Exception:
            ok = False

        self._last_fast_result = ok
        if ok:
            self._available = True
        return ok

    def is_available(self) -> bool:
        """检查本地 LLM 服务是否可用，不可用则尝试自动启动

        缓存探测结果 5 秒，避免每次按键都做网络请求导致卡顿
        """
        now = time.time()
        # 5 秒内直接返回缓存结果
        if now - self._last_check_time < 5.0:
            return self._last_check_result

        self._last_check_time = now

        # 先快速检查当前状态
        try:
            url = "{}/api/health".format(self.host)
            req = urllib.request.Request(url)
            resp = urllib.request.urlopen(req, timeout=0.5)
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("model_loaded"):
                self._available = True
                self._last_check_result = True
                return True
        except Exception:
            pass

        # 服务没运行，尝试自动启动（只试一次）
        if not self._server_started:
            self._try_auto_start()

        self._last_check_result = self._available or False
        return self._last_check_result


# 全局单例
_local_llm = None

def get_local_llm() -> LocalLLMClient:
    global _local_llm
    if _local_llm is None:
        _local_llm = LocalLLMClient()
    return _local_llm
