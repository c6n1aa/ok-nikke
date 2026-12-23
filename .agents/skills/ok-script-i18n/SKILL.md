---
name: ok-script-i18n
description: 按明确要求为 ok-nikke 添加、校对、同步或编译 gettext 词条，涵盖应用 UI 的 ok.po 和游戏画面识别的 ocr.po。普通任务开发不自动翻译。
---

# 翻译与编译

按需求确定词条、语种和用途，检查 `i18n/<locale>/LC_MESSAGES/` 的现有文件及 `src/patches/language.py` 支持的语种。

- `ok.po` 用于应用 UI，包括任务名、说明、配置标签、选项、按钮和帮助。只翻译显示文本，保持持久化配置键不变。除非明确要求，不收录纯日志。
- `ocr.po` 用于游戏画面中实际参与匹配的文字。核对目标语种的游戏截图、官网或可靠资料，不猜测专有名词。无法核实的新增 OCR 词条保留空 `msgstr`，避免错误匹配。
- `msgid` 与源码一致。保留占位符、快捷键、必要标点、已有翻译、注释、标志和顺序。仅在请求修订时改已有译文。简体和繁体中文分别处理。

## 工具

在仓库根目录运行。按需替换任务路径。扫描只能提取部分字面量，常量、动态文本和跨文件引用还需查源码。

```powershell
$helper = '.agents\skills\ok-script-i18n\scripts\task_i18n_helper.py'
.\.venv\Scripts\python.exe $helper scan --task src\tasks\DailyTask.py
.\.venv\Scripts\python.exe $helper check
.\.venv\Scripts\python.exe $helper compile
```

`check` 检查重复 `msgid`。修改 `.po` 后必须运行 `compile`，它遍历两个域的全部词典，拒绝重复键，并为英文词典生成去空格的匹配变体。核对 `.po` 和 `.mo` 的实际改动，在交付时说明未核实的词条。
