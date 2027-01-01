# AI 输入法

基于 PIME 框架的智能拼音输入法，集成 AI 语义预测。

## 功能特点

- **智能拼音**：全拼/简拼/混合拼，36.8 万词库
- **AI 预测**：上屏后预测下一个词，按 1 直接选 AI 预测
- **三引擎 AI**：本地 LLM → 云端 API → Ollama，自动降级
- **符号输入**：拼音输入特殊符号（如 `sheshidu`→℃、`alpha`→α、`pingfang`→²）
- **V键符号面板**：智能ABC风格，输入 `v1`~`v9` 快速选择各类符号/表情
- **标点全角化**：中文模式自动转换标点
- **引号配对**：左/右引号智能交替
- **造词记忆**：用户高频词自动提升优先级
- **词库扩充**：累积 1000 字后 AI 自动扩充词库
- **Agent 扩词**：支持 WorkBuddy / CodeBuddy / Claude Code 一句话扩词，也提供 `aiime-dict` 命令行与 MCP 服务

## 快速安装

### 方式一：安装包（推荐）

1. 前往 [Releases](https://github.com/你的用户名/ai-ime/releases) 下载最新版 `AI输入法_Setup_vX.X.X.exe`
2. 双击运行，按提示安装
3. 安装完成后，在任意应用中按 `Win+空格` 切换到「AI输入法」

安装包已包含：
- PIME 框架（自动下载安装）
- 输入法全部文件 + 词库
- AI 模型（可选勾选）
- Python 依赖（自动安装）

### 方式二：从源码安装

**前提条件：** Windows 10/11
- **PIME 框架**（安装脚本会自动下载，也可[手动安装](https://github.com/EasyIME/PIME/releases)）

### 安装步骤

1. 下载或 clone 本项目
2. 右键 PowerShell → **以管理员身份运行**
3. 执行安装脚本：

```powershell
cd <项目目录>
.\install.ps1
```

4. 安装完成后，在任意应用中按 `Win+空格` 切换到「AI输入法」

### 可选：云端 AI（推荐）

基础输入法无需任何 AI 即可使用。配置云端 API 可获得 AI 预测功能：

```powershell
# 创建配置目录
mkdir "$env:USERPROFILE\.ai_ime"

# 创建配置文件（替换为你的 API key）
@'
{
    "api_key": "sk-你的key",
    "api_base": "https://api.deepseek.com/v1",
    "model": "deepseek-v4-flash",
    "timeout": 5.0
}
'@ | Out-File -Encoding utf8 "$env:USERPROFILE\.ai_ime\api_config.json"
```

支持任何 OpenAI 兼容 API（DeepSeek、OpenAI、硅基流动等）。

**支持 Qwen3/3.5 模型：** 自动关闭思考模式（`/no_think`），避免思考过程消耗 token 导致输出为空。

### 可选：本地 AI

无需网络，但需要下载模型（约 400MB）：

```powershell
.\download_model.ps1
```

需要系统 Python 3.10+ 和 llama-cpp-python（安装脚本会自动安装）。

**模型要求：**

| 要求 | 说明 |
|------|------|
| 格式 | `.gguf` |
| 微调类型 | 必须是 **Instruct/Chat** 版（base 模型无法按 chat 格式回复） |
| 参数量 | 建议 **≤1B**（0.5B/0.6B 最佳，7B+ 推理太慢） |
| 语言 | 必须支持**中文** |
| 量化 | Q4_K_M 或 Q5_K_M（Q2 太差，Q8 没必要） |

**推荐模型：**
- `qwen2.5-0.5b-instruct-q4_k_m.gguf`（默认，400MB）
- `qwen3-0.6b-instruct-q4_k_m.gguf`
- `tinyllama-1.1b-chat-q4_k_m.gguf`

放到 `models/` 目录即可，多个模型时自动选择最佳。

## Agent 词库管理

AI 输入法内置了面向 AI Agent 的词库管理能力：你可以直接对编程助手说一句话扩充词库，也可以用 `aiime-dict` 命令行或 MCP 工具自己管理。

所有操作都只写入**用户级词库目录** `%APPDATA%\AI_IME\dicts\`（默认文件 `user_dict.txt`，也可用环境变量 `AI_IME_USER_DICT_DIR` 改目录）：

- **普通权限即可**：不修改安装目录下的 `base_dict.txt`，不需要管理员权限
- **升级不丢失**：重装/升级输入法不会覆盖用户词库
- **1 秒热加载**：写入后输入法约 1 秒内自动加载新词，下次按键即可候选，无需重启

### 1. 安装 Agent 技能（推荐）

安装包在安装界面默认勾选了 **“Install agent lexicon skill (WorkBuddy / CodeBuddy / Claude Code)”**，安装时会自动以当前普通用户身份执行技能安装。

支持 **WorkBuddy、CodeBuddy、Claude Code**。技能文件为 `skills/ai-ime-lexicon/SKILL.md`，也可手动安装：

```powershell
# 自动检测已安装的 Agent 目录（~/.workbuddy、~/.codebuddy、~/.claude），并备份到 %APPDATA%\AI_IME\skill\
powershell -ExecutionPolicy Bypass -File .\install_agent_skill.ps1

# 或指定任意 Agent 的 skills 目录
powershell -ExecutionPolicy Bypass -File .\install_agent_skill.ps1 -TargetDir "D:\my-skills\ai-ime-lexicon"
```

### 2. 对 Agent 说一句话

技能安装好后，直接在 Agent 对话框里说：

- “帮我给 AI 输入法扩充动漫相关的词汇”
- “给输入法加上‘鬼灭之刃’‘咒术回战’这几个词”
- “看看我给输入法加了哪些词”
- “把‘鬼灭之刃’从输入法词库里删掉”

Agent 会自动定位 `aiime-dict.cmd` 并调用对应命令（带 `--json` 解析结果）。
如果尚未配置云端 API（`cloud_api_not_configured`）或云端生成失败，Agent 会**自己生成 40–100 个该领域词汇并注音**，再调用 `add` 写入，不配置 API 也能扩词。

### 3. 命令行工具 `aiime-dict`

安装后以下两个位置都有启动脚本（`aiime-dict.cmd`）：
- `%APPDATA%\AI_IME\bin\aiime-dict.cmd`
- 安装目录下的 `aiime-dict.cmd`（默认 `C:\Program Files (x86)\AI_IME\aiime-dict.cmd`）

```powershell
# 按领域扩词（默认 150 个，范围 1–500；走已配置的云端 API 生成并自动注音）
aiime-dict expand 动漫 --count 150 --json

# 添加指定词（支持 词=拼音 指定读音；多音字/专有名词建议显式给出，音节小写空格分隔）
aiime-dict add "鬼灭之刃" "咒术回战=zhou shu hui zhan" --json

# 从文件批量导入（每行支持：词 / 词<TAB>拼音 / 拼音<TAB>词<TAB>词频）
aiime-dict add --file words.txt --json

# 查看、删除、状态
aiime-dict list --json
aiime-dict remove 鬼灭之刃 --json
aiime-dict status --json
```

参数与规则说明：
- `--freq`：新词词频，默认 `5000`；`--dict-file`：指定用户词库目录下的文件名（默认 `user_dict.txt`）。
- 词条格式：**2–6 个纯汉字**；省略拼音时自动注音（优先用 `pypinyin`，否则用内置单字拼音表离线注音）。重复词会按较高词频更新。
- `--json` 输出纯 ASCII JSON（中文转义为 `\uXXXX`），任何终端编码下都能稳定解析；`ok` 为 `true` 表示成功，`added`/`updated`/`skipped` 分别是新增、更新、跳过的词条。

### 4. 接入 MCP

`aiime-dict` 自带 MCP stdio 服务，可在支持 MCP 的 Agent（Claude Code、CodeBuddy、WorkBuddy 等）中配置：

```json
{
  "mcpServers": {
    "ai-ime-lexicon": {
      "command": "C:\\Users\\你的用户名\\AppData\\Roaming\\AI_IME\\bin\\aiime-dict.cmd",
      "args": ["mcp"]
    }
  }
}
```

提供 4 个工具：`expand_lexicon`（领域扩词）、`add_words`（添加词条）、`list_words`（查看词库）、`remove_words`（删除词条）。

> **注意**：新增/更新词条约 1 秒内热加载生效；`remove` 会立即从词库文件删除，但已加载进内存的候选需要**重启输入法**后才会彻底消失（可运行安装目录下的 `restart_ime.bat`）。

## 使用方法

| 操作 | 说明 |
|------|------|
| 输入拼音 | 显示候选词 |
| 1-9 | 选择候选词 |
| 1（有✦标记时） | 选择 AI 预测词 |
| 空格 | 选择第一个候选 |
| = | 下一页 |
| - | 上一页 |
| 回车 | 上屏原始拼音 |
| ESC | 取消输入 |
| Shift | 切换中/英文 |
| Caps Lock | 临时英文模式 |

### V键符号面板（智能ABC风格）

输入 `v` + 数字键（1-9）进入符号面板，数字键选择，翻页浏览：

| 面板 | 内容 | 示例 |
|------|------|------|
| v1 | 常用表情 Emoji | 😀😂🥰👍❤️🔥✅❌ |
| v2 | 数字序号 | ①②③ ⅠⅡⅢ ❶❷❸ |
| v3 | 数学符号 | ±×÷ ∫∑√ ∈∪∩ |
| v4 | 希腊字母 | αβγδε…Ω |
| v5 | 单位/货币 | ℃￥€£ ㎡㎏ ㏑ |
| v6 | 箭头/指向 | →←↑↓ ⇒⇐ ➡⬅ |
| v7 | 勾叉/星/图形 | ✓✗ ★☆ ●○ ■□ |
| v8 | 中文标点/特殊 | …— 「」【】 《》 |
| v9 | 制表符/方块 | ─│ ┌┐ └┘ █▌ |

**面板内操作：**

| 按键 | 功能 |
|------|------|
| 1-9, 0 | 选择当前页对应符号上屏 |
| 空格 | 上屏当前页第一个符号 |
| = / - | 下一页 / 上一页 |
| ESC / 回车 | 退出面板 |
| 退格 | 退出面板并退回上一字符 |

### 符号输入

输入拼音即可匹配特殊符号：

| 拼音 | 符号 | 拼音 | 符号 |
|------|------|------|------|
| sheshidu | ℃ | alpha/α尔法 | α |
| pingfang | ² | beta/贝塔 | β |
| cheng | × | dayu | ≥ |
| chu | ÷ | xiaoyu | ≤ |
| pai | π | wuxian | ∞ |
| jiantou | →←↑↓ | dui/cuo | ✓✗ |

支持 120+ 种符号：希腊字母、数学运算、上下标、罗马数字、货币等。

## 项目结构

```
ai_ime/
├── ai_ime_ime.py          # 输入法核心逻辑
├── config.py              # 配置（标点/符号/常量）
├── user_memory.py         # 用户词频记忆
├── ime.json               # PIME 输入法注册信息
├── ai/
│   ├── predictor.py       # AI 预测器（三引擎）
│   ├── cloud_client.py    # 云端 API 客户端
│   ├── local_llm_client.py# 本地 LLM 客户端
│   ├── ollama_client.py   # Ollama 客户端
│   └── lexicon_expander.py# 词库自动扩充
├── pinyin/
│   ├── candidates.py      # 候选词生成
│   ├── dict_loader.py     # 词库加载
│   ├── parser.py          # 拼音切分
│   └── syllables.py       # 音节表
└── data/
    └── base_dict.txt      # 基础词库（36.8万条）

local_llm_server.py        # 本地 LLM HTTP 服务
aiime_dict.py              # 词库管理 CLI 核心（add/expand/list/remove/status）
aiime_dict_mcp.py          # MCP stdio 服务（供 Agent 调用）
aiime-dict.cmd             # aiime-dict 启动脚本
install_agent_skill.ps1    # 安装 Agent 扩词技能（SKILL.md）到各 Agent 目录
skills/ai-ime-lexicon/SKILL.md  # Agent 技能定义
install.ps1                # 一键安装
deploy_v10.ps1             # 开发部署
download_model.ps1         # 下载 AI 模型
```

## 开发

修改代码后，在管理员 PowerShell 运行：

```powershell
.\deploy_v10.ps1
```

日志位置：`%LOCALAPPDATA%\PIME\Log\ai_ime_debug.log`

### 构建安装包

```powershell
# 1. 先把模型放到 models/ 目录（可选）
# 2. 运行构建脚本
.\build_installer.ps1
# 3. 产物在 output/ 目录
```

需要 [Inno Setup 6](https://jrsoftware.org/isdl.php)（构建脚本会自动安装）。

构建完成后，在 GitHub 创建 Release 并上传 EXE 文件即可。

## 技术栈

- **PIME** v1.3.0 — Windows TSF 输入法框架
- **Python** — PIME 内置 3.8 32位 / 系统 Python 3.10+
- **llama-cpp-python** — 本地 LLM 推理
- **jieba** — 中文分词（词库来源）
- **DeepSeek V4 Flash** — 云端 AI（可选）
