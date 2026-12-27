# 国际化待办

- 基准语种：简体中文（源码直接写中文，其它语言一律进 `i18n/<locale>/LC_MESSAGES/` 翻译）。
- 支持语言：`zh_CN` / `zh_TW` / `en_US` / `ja_JP`（与 `src/patches/language.py` 的 `supported_locales()` 一致）。
- 词条：`ok.po` 翻应用 UI，`ocr.po` 翻游戏画面文字；改完 `.po` 必须编译 `.mo`：
  `.\.venv\Scripts\python.exe .agents\skills\ok-script-i18n\scripts\task_i18n_helper.py compile`

## 已完成

- [x] 四语言词条目录；模板任务 `MyOneTimeTask` 源串中文化、测试同步
- [x] `ocr.po` 骨架 + 已实证条目（英文 16 条、日文 10 条、繁中 3 条）
- [x] OCR 匹配容错：`src/screens.py` 关键词与各任务 pattern 统一为忽略大小写的正则
- [x] 语言下拉与 debug 词条生成只保留支持语言（`src/patches/language.py`）
- [x] 词条编译统一由 `ok-script-i18n` 技能脚本负责（删除临时脚本）

## 待办

### 1. 正式任务与应用界面

- [x] 工作台、任务、日常设置、软件设置、关于页和相关弹窗、启动提示、活动提醒，以及正式任务的名称、说明、选项和商品清单。
- [x] [四语术语表](glossary.md)列出项目原值、显示译名和参考资料。游戏专有名词变更时同步维护。
- [x] 对已登记的界面文本检查占位符及编译结果，验证多语言下原始配置值不变。
- [ ] 用对应语言的客户端截图复核部分繁中礼品和活动限定商品全称。运行日志、外部错误、活动原名和历史更新日志按原文保留。

在项目根目录运行下列命令，每个测试模块独立启动。

```powershell
$helper = '.agents\skills\ok-script-i18n\scripts\task_i18n_helper.py'
.\.venv\Scripts\python.exe $helper check
.\.venv\Scripts\python.exe $helper compile
.\.venv\Scripts\python.exe -m unittest tests.TestGuiI18n
.\.venv\Scripts\python.exe -m unittest tests.TestGuiWorkbench
```

### 2. `ocr.po` 缺口（要客户端文案，不接受自译）

- [ ] `赛季已结束`：英文待截图
- [ ] 提示语（`确认` / `全部领取` / `点击领取奖励` / `点击任意处` / `点击进行` / `资金不足`）：
      日文、繁中缺失（英文已补）
- [ ] 日文：`百货商店` / `付费商店` / `免费` / `每日` / `每周` / `每月` 及上述提示语
- [ ] 繁中：商店五类（百货/付费/普通/竞技场/废铁）、`招募队员` / `拦截战` / `方舟` /
      `派遣公告栏` / `免费` / `每日` / `每周` / `每月` 及上述提示语
      （繁中资料来源少，现有条目来自巴哈姆特、GameVika 繁中、萌娘百科）

### 3. 打包与发布

- [x] 便携包 / Release 含 `i18n/**`（尤其 `.mo`）：`build.yml` 用 `git archive` 打包，git 跟踪文件全量进包

### 4. 实机验证（非中文客户端）

- [ ] `screens.py` 关键词从「字符串全等」改为「正则部分匹配」后，确认无误命中（如 `咨询`）
- [ ] 各任务 OCR pattern 在目标语言画面下是否命中

### 5. 技术债

- [ ] 技能脚本的去空格变体也会作用于英文 UI 词典。评估与框架的兼容性后再调整。
- [x] OCR 结果无需反向归一化，以免与 pattern 翻译冲突。
