---
name: ok-script-i18n
description: 按明确要求为 ok-nikke 添加、校对、同步或编译 gettext 词条，涵盖应用 UI 的 ok.po 和游戏画面识别的 ocr.po。普通任务开发不自动翻译。
---

# 翻译与编译

按需求确定词条、语种和用途，检查 `i18n/<locale>/LC_MESSAGES/` 的现有文件及 `src/patches/language.py` 支持的语种。

- `ok.po` 用于应用 UI，包括任务名、说明、配置标签、选项、按钮和帮助。只翻译显示文本，保持持久化配置键不变。除非明确要求，不收录纯日志。
- `ocr.po` 用于游戏画面中实际参与匹配的文字。核对目标语种的游戏截图、官网或可靠资料，不猜测专有名词。无法核实的新增 OCR 词条保留空 `msgstr`，避免错误匹配。
- `msgid` 与源码一致。保留占位符、快捷键、必要标点、已有翻译、注释、标志和顺序。仅在请求修订时改已有译文。简体和繁体中文分别处理。

## 术语核对

1. 翻译或校对前先查[四语术语表](../../../i18n/glossary.md)，结合所在玩法和界面语境复用已有译名。OCR 词条须另行核对游戏画面原文，不直接套用应用内简称。
2. 表中缺少的游戏专有名词，分别查繁中、英文和日文的 NIKKE Wiki，确认各语言条目指向同一玩法、角色或物品。资料有冲突时，用对应地区的官方公告或客户端截图交叉核对。无法核实的译名先列为待核实项，不凭直译补表。
3. 核实后在对应分类补齐简中源文、繁中、英文和日文四列，并在该节附上来源链接。同步更新三种语言的 `ok.po`，编译后运行 `.\.venv\Scripts\python.exe -m unittest tests.TestGuiI18n` 检查术语表与词典是否一致。

## 工具

在仓库根目录运行。按需替换任务路径。扫描只能提取部分字面量，常量、动态文本和跨文件引用还需查源码。

```powershell
$helper = '.agents\skills\ok-script-i18n\scripts\task_i18n_helper.py'
.\.venv\Scripts\python.exe $helper scan --task src\tasks\DailyTask.py
.\.venv\Scripts\python.exe $helper check
.\.venv\Scripts\python.exe $helper compile
```

`check` 检查重复 `msgid`。修改 `.po` 后必须运行 `compile`，它遍历两个域的全部词典，拒绝重复键，并为英文词典生成去空格的匹配变体。核对 `.po` 和 `.mo` 的实际改动，在交付时说明未核实的词条。
