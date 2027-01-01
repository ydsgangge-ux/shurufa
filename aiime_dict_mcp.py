# -*- coding: utf-8 -*-
"""AI IME 词库管理 MCP 服务（stdio，JSON-RPC 2.0，每行一条消息）

把 aiime-dict 的能力暴露为 MCP 工具，供 Agent（WorkBuddy / Claude Code 等）直接调用：
  - expand_lexicon  调用云端 API 扩充某领域词汇到用户词库
  - add_words       添加指定词（支持 "词=拼音"）
  - list_words      查看用户词库
  - remove_words    删除用户词库中的词

启动方式：aiime-dict mcp   （或 python aiime_dict.py mcp）
MCP 客户端配置示例（Windows）：
  command: "C:\\\\Program Files (x86)\\\\AI_IME\\\\aiime-dict.cmd"
  args: ["mcp"]
"""
import json
import os
import sys

def _load_cli_module():
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import aiime_dict
    return aiime_dict

TOOLS = [
    {
        "name": "expand_lexicon",
        "description": (
            "给 AI 输入法扩充指定领域的词汇（调用输入法已配置的云端 API 生成词汇、自动注音并写入用户词库，"
            "输入法 1 秒内热加载生效，无需重启/管理员权限）。"
            "当用户说“帮我给 AI 输入法扩充XX相关的词汇”时优先调用本工具。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "domain": {"type": "string", "description": "领域名称，如 动漫、医学、半导体、线束制造"},
                "count": {"type": "integer", "description": "生成词数，1-500，默认 150", "default": 150},
                "freq": {"type": "integer", "description": "新词词频，默认 5000", "default": 5000},
            },
            "required": ["domain"],
        },
    },
    {
        "name": "add_words",
        "description": (
            "把指定词条写入 AI 输入法用户词库（热加载生效）。词条格式支持 \"词\" 或 \"词=拼音\""
            "（如 \"咒术回战=zhou shu hui zhan\"，多音字/专名建议显式给出空格分隔的小写拼音；省略则自动注音）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "words": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "词条列表，如 [\"鬼灭之刃\", \"咒术回战=zhou shu hui zhan\"]",
                },
                "freq": {"type": "integer", "description": "词频，默认 5000", "default": 5000},
            },
            "required": ["words"],
        },
    },
    {
        "name": "list_words",
        "description": "查看 AI 输入法当前用户词库的全部词条（拼音/词/词频）。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "remove_words",
        "description": "从 AI 输入法用户词库删除指定词（输入法重启后彻底移除）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "words": {"type": "array", "items": {"type": "string"}, "description": "要删除的词列表"},
            },
            "required": ["words"],
        },
    },
]


def _call_tool(cli, name, args):
    args = args or {}
    if name == "expand_lexicon":
        return cli.cmd_expand(args.get("domain", ""), args.get("count", 150), args.get("freq", 5000))
    if name == "add_words":
        return cli.cmd_add(args.get("words") or [], None, args.get("freq", 5000))
    if name == "list_words":
        return cli.cmd_list()
    if name == "remove_words":
        return cli.cmd_remove(args.get("words") or [])
    return {"ok": False, "error": "unknown_tool", "message": "未知工具: {}".format(name)}


def _send(obj):
    data = json.dumps(obj, ensure_ascii=True)
    out = sys.stdout
    try:
        out.write(data + "\n")
        out.flush()
    except Exception:
        pass


def _handle(cli, msg):
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if msg_id is None and method and method.startswith("notifications/"):
        return None

    if method == "initialize":
        result = {
            "protocolVersion": params.get("protocolVersion") or "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "aiime-dict", "version": "1.0.0"},
        }
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        try:
            result = _call_tool(cli, name, arguments)
        except Exception as e:
            result = {"ok": False, "error": "internal_error", "message": str(e)}
        text = json.dumps(result, ensure_ascii=False)
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "content": [{"type": "text", "text": text}],
                "isError": not bool(result.get("ok")),
            },
        }

    if msg_id is None:
        return None
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": "Method not found: {}".format(method)},
    }


def main():
    cli = _load_cli_module()
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            _send({"jsonrpc": "2.0", "id": None,
                   "error": {"code": -32700, "message": "Parse error"}})
            continue
        if not isinstance(msg, dict):
            continue
        resp = _handle(cli, msg)
        if resp is not None:
            _send(resp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
