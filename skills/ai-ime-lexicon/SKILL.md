---
name: ai-ime-lexicon
description: 给 AI 输入法扩充或管理词库。当用户说“帮我给 AI 输入法扩充××相关的词汇”“给输入法加词/加个词库”“把某些词加到 AI 输入法”“删除输入法里的词”“看看输入法加了哪些词”时使用。通过 aiime-dict 写入用户词库（%APPDATA%\AI_IME\dicts），普通权限即可，无需重启输入法。
---

# AI 输入法扩词 / 词库管理

AI 输入法（AI IME）自带命令行工具 `aiime-dict`，用于把词汇写入**用户级词库**。
写入后输入法会在 1 秒内自动热加载，下一次按键即可候选，不需要管理员权限、不需要重启。

## 第 1 步：定位 `aiime-dict`

按顺序尝试，找到可用的即可：

1. 直接运行 `aiime-dict --help`（若安装器已加入 PATH）。
2. 检查以下固定位置（存在就用完整路径调用）：
   - `%APPDATA%\AI_IME\bin\aiime-dict.cmd`
   - `%ProgramFiles(x86)%\AI_IME\aiime-dict.cmd`
   - `%ProgramFiles%\AI_IME\aiime-dict.cmd`
3. 还没找到就从注册表查安装目录（Inno Setup 安装记录）：

```powershell
$p = (Get-ItemProperty 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\AI IME_is1' -ErrorAction SilentlyContinue).InstallLocation
if (-not $p) { $p = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\AI IME_is1' -ErrorAction SilentlyContinue).InstallLocation }
if ($p) { Join-Path $p 'aiime-dict.cmd' }
```

都找不到就告诉用户：未检测到 AI 输入法安装，或安装目录下缺少 `aiime-dict.cmd`。

> 路径里有空格，调用时务必整体加引号。下面示例统一用 `<AIIME_DICT>` 代表 `aiime-dict.cmd` 的完整路径，实际执行时替换成第 1 步找到的真实路径。

## 第 2 步：按用户意图选命令（始终加 `--json`）

### A. 扩充某个领域的词汇（最常用）

用户说“给输入法扩充动漫相关的词汇”时：

```
<AIIME_DICT> expand "动漫" --count 150 --json
```

- `--count` 默认 150（范围 1–500）；词太长可以改成 60–100。
- 返回 JSON 的 `ok: true` 表示成功：`added` 是新增词条（含自动标注的拼音），`skipped` 是跳过的（重复/注音失败），`file` 是写入文件。
- 如果返回 `ok: false` 且 `error` 是 `cloud_api_not_configured`（用户没配云端 API key）：
  1. 不要直接放弃，也不需要让用户去改配置；
  2. 由你自己生成该领域的 **40–100 个** 2–6 字中文词汇（加少量高价值短语即可，不要凑数），每个词给出准确拼音（多音字/专有名词务必确认，音节用空格分隔、小写），写成文本文件（每行 `词=拼音`），然后调用下面的 `add --file`；
  3. 最后告诉用户：输入法未配置云端 API，本次词汇由我生成并写入；若想自动大批量扩词，可在 `%USERPROFILE%\.ai_ime\api_config.json` 配置 `api_key`。
- 如果返回 `generation_failed`，同样可降级到自己出词 + `add`。

### B. 添加指定的词

```
<AIIME_DICT> add "咒术回战=zhou shu hui zhan" "鬼灭之刃" --json
```

- 每个参数是一个词；省略 `=拼音` 时代工具会自动注音（内置单字拼音表，装了 pypinyin 时优先用它）。
- 建议对**多音字、作品名、专有名词、人名**显式写 `词=拼音`：
  - 拼音小写，音节用空格分隔，如 `zhou shu hui zhan`；
  - 音节数必须与汉字字数一致，且每个音节是合法拼音；
  - 不确定读音时宁可不写拼音，让工具自动注音。
- 词必须是 2–6 个纯汉字（单字不用加，词库已有）；重名会按较高词频更新。
- 批量：把词写成文件后 `add --file words.txt --json`，文件每行支持：
  - `词`
  - `词<TAB>拼音`
  - `拼音<TAB>词<TAB>词频`
- 若 `skipped` 里有 `invalid_pinyin` / `pinyin_failed` / `invalid_word`，按 `message` 修正后重试一次。

### C. 查看 / 删除 / 状态

```
<AIIME_DICT> list --json
<AIIME_DICT> remove "鬼灭之刃" --json
<AIIME_DICT> status --json
```

- `remove` 立即从词库文件移除，但输入法进程要重启后才会彻底不再提示该词。
- `status` 可看词库目录、文件、条数、云端 API 是否已配置（不会显示 key）。

## 第 3 步：回复用户

- 用一两句话汇报：新增了多少条（以及更新/跳过数）、写入文件路径、是否需要重启。
- 生效说明：**不需要重启输入法**，输入法会在约 1 秒内热加载用户词库，下次按键时新词就会出现在候选里。
- 如果新增为 0（全是重复/被拒），说明原因并询问用户是否换领域或补词。
- 不要粘贴整份 JSON，也不要列出全部新增词（最多举几个例子）。

## 注意事项（必须遵守）

- **不要**直接编辑 `Program Files` 安装目录下的 `base_dict.txt` / `domain_dict.txt` 等文件，也不要用管理员身份运行脚本；所有增删都只走 `aiime-dict` 写入用户词库。
- **不要**读取或打印 `%USERPROFILE%\.ai_ime\api_config.json` 的内容（里面有 API key）。
- 不要把拼音里塞入多音字猜测之外的内容；不合法拼音会被拒绝并在 `skipped` 中说明。
- 工具以 `--json` 输出纯 ASCII JSON（中文是 `\uXXXX` 转义），解析时按普通 JSON 解码即可。
