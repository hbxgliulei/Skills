# EPUB 修复手册（epub-fixer v1.1 参考）

## 目录

1. [合规最小清单](#1-合规最小清单)
2. [脚本内部逻辑](#2-脚本内部逻辑)
3. [已知坑位与已修复历史坑](#3-已知坑位与已修复历史坑)
4. [校验清单](#4-校验清单)
5. [真实样本](#5-真实样本)
6. [微信读书封面、缓存与传书排障](#6-微信读书封面缓存与传书排障)

---

## 1. 合规最小清单

- `mimetype`：包内**第一个**条目，内容 `application/epub+zip`（20 字节），**不压缩**（`ZIP_STORED`）。
- `META-INF/container.xml` 指向 OPF；manifest 与 spine 中的 href 均**相对 OPF 所在目录**解析；正文 HTML 内部的 `<img src>`、`<link href>`、`<a href>` 则相对**该 HTML 文件自身位置**解析（两套基准不要混用）。
- OPF：`metadata` 里 `dc:title`、`dc:identifier`、`dc:language` 齐备；`dc:date` 合法（`0101-01-01` 是 Calibre 坏默认值；ISO 日期时间如 `2011-05-17T16:00:00+00:00` 也合法）。EPUB3 建议带 `dcterms:modified`（`YYYY-MM-DDTHH:MM:SSZ`），构建时自动刷新。
- `<package unique-identifier="...">` 的值必须等于某个 `<dc:identifier id="...">` 的 `id`。若一书有多个 `dc:identifier`（如 UUID + ISBN），`--refresh-id` 只改 `unique-identifier` 指向的那个。
- manifest 的每个 `item` 都在 zip 内真实存在；spine 每个 `itemref` 都在 manifest 中且不重复。新增 NCX 必须有 `<item ... media-type="application/x-dtbncx+xml">` 且 `<spine toc="该item的id">`（旧版脚本只在 zip 写了 `toc.ncx` 却漏登 manifest，导致 NCX 失效）。
- EPUB2 封面用 `<meta name="cover" content="封面图item id">`；EPUB3 再加 `properties="cover-image"`（OPF2 不要写 `properties` 属性以保持 schema 干净），同时保留 `<guide><reference type="cover" .../></guide>` 与封面页在 spine 首位。
- EPUB3 `nav` 文档（manifest 项 `properties="nav"`）**不必也不应混入正文 spine**（尤其带 `linear="no"` 时，旧脚本仍把它当正文合并，导致目录文字与 `<h1>` 混进正文、产生重复段落和假章节）。本技能把 nav 保留在 manifest 并同步链接，移出 spine；NCX 与 nav 的顶级章目保持一致。
- 每个正文文件必须是良构 XML（`<br>`、`<img>` 自闭合；所有前缀命名空间如 `epub:`、`xlink:` 均已声明）。
- 图片、CSS 的引用路径相对**该 HTML 文件自身位置**；并章、换文件名或平铺目录后必须重写相对路径。`--flat` 把所有 HTML 放到 OPF 同级目录，使 HTML 相对路径与 OPF 相对路径解析结果完全一致，规避部分解析器基准目录取错的 bug。

## 2. 脚本内部逻辑

### `epub_inspect.py`（只读，不改动任何文件）

报告分 `[1]`–`[7]`：

- `[1]` 打包：首条目名、`compress_type`、`mimetype` 内容是否精确。
- `[2]` 结构：spine/manifest/XML 良构/重复 id；nav 是否混入 spine（混入时把 nav 排除出正文统计并单列说明）；OPF 版本与 `dc:title`/`dc:language`/`dc:creator`/`dc:date` 检查；`spine toc` 与 manifest NCX 项一致性；封面 `meta name=cover`、`properties="cover-image"`、spine 首个 HTML 是否含图、封面图是否 base64。
- `[3]` 文字与段落：`全书字数`（`text_of`，去空白与标签，统计非 nav 正文文件）；用 **DOM** 提取真实 `<p>`、不含子 `<p>` 的叶子 `<blockquote>` 和标题元素文本计长（忽略源码换行，不按 `\n` 切碎段落），统计 `len>=16` 段落的完全重复、段内自重复与 `>600字` 分布；另报 `<img>/<image>` 引用数、`data:image` base64 数、独立图片文件数。
- `[4]` 章节结构：识别纯目录页（含 `copyright-page` 的混合页不算纯目录页），结合 NCX 条目数与 h1/h2/h3 分布确定章标题层级 `merge_tag`（`h1`/`h2`/`h3`），只对 `merge_tag` 标题判定是否埋在文件中段（`<h1>` 前无正文文字且无图片/SVG 即为章首，纯 wrapper `<div>` 不影响判定）。
- `[5]` NCX 与 EPUB3 `properties="nav"` 项状态、条目数、纯数字占比、条目/章节比。
- `[6]` `display:none`/`visibility:hidden` CSS 与失效链接（HTML/nav 的 `href`/`src` 及 NCX `content src` 全部检查文件存在性）。
- `[7]` 建议动作：列出**可组合**的参数，并标明互含关系（`--weread` 已含目录重建与 `--drop-toc`）；重复段单独给出“人工确认”提示。

### `epub_build.py`（重排 + 硬自校验）

- **DOM 平衡切分与并章**：解析每个保留正文的 body 为 DOM，按 `--merge-heading` 层级递归切分，给被切开的包裹 `<div>` 克隆外壳（`id` 只留在首个克隆上，杜绝重名 id），每个片段都是闭合平衡的 XML 片段。并章时章节沿用其首个标题来源文件的 `prefix`/`suffix`（各自 `<head>` 不串用），资源路径按每一片段的来源目录重写到输出文件位置。
- **封面自动处理**：默认开启（`--no-cover` 可关）。先找 `cover-page`/`titlepage` 等类或 `epub:type="cover"` 容器（兼容嵌套 div），找不到再看前两个文件中纯 `<img>`/`<svg>`/`<image>` 且无文字的页（忽略空 `<h1>`）。封面独立写成 `cover.xhtml`/`cover.html` 放 spine 首位、不进 NCX；封面 `<img>`/`<image>` 的 base64 **无论是否传 `--extract-images` 都自动提取**为 `Images/cover.<原扩展>`（SHA256 与原字节一致）。封面 `<head>` 沿用原文件并改写 `<link>` 相对路径。
- **切段 `split_long`**：DOM 版（修复了旧正则把空自闭合 `<p class="x"/>` 当开标签、吞掉后面多个段落导致 `cuts=0` 拆不动的 bug）。只处理 `<p>` 与不含子 `<p>` 的叶子 `<blockquote>`；`plain_len` > 阈值时调用原 `scan_cuts`/`split_pieces`（句末 `。！？…` 后，吞紧随收尾引号，维护行内标签栈，`<br>`/`<img>` 等 void 不入栈），`id` 只留首段。整段无句末标点的段落保持原样。
- **目录与链接**：
  - NCX 始终按最终进目录章节重建（扁平、`dtb:depth=1`），章名把 `<br>` 转空格并折叠多余空白，登记进 manifest 并让 `<spine toc>` 指向它。
  - EPUB3（或原书有 nav 项）同步生成 `nav.xhtml`：`properties="nav"`、不进 spine、无 `display:none` 外链 CSS（`landmarks` 用原生 `hidden` 属性），链接按 nav 自身目录正确计算相对路径。
  - `--drop` 在并章与 `--no-merge` 均生效；`--drop-toc`（含于 `--weread`）额外自动剔除纯目录文件与文件内嵌目录块（保留封面、版权页；若传 `--keep-inline-toc` 则把内嵌目录保留为独立章），剔除字数全部单列打印。
  - 跨文件 `<a href>` 按“原文件 zip 路径 → 新文件 zip 路径”映射重定向；落盘前对找不到的 `#fragment` 先尝试重定向到含该 id 的其他输出文件，仍无则去 `#fragment` 保留跳文件，确保文件级链接 0 失效。
  - `guide` 保留有效引用（改指新文件），移除指向已删文件的引用，补齐 `type="cover"` 与 `type="text"`。
  - 不再被任何页面引用的旧 CSS（如已移除 nav 专用的 `sgc-nav.css`）不复制、不登记，消除无意义的 `display:none` 隐患误报。
- **硬自检（不通过则退出码 1 且不交付 dst）**：
  1. 所有输出 `.html/.xhtml/.opf/.ncx/.xml` 通过 `ET.fromstring`；
  2. `new_text == old_text`（最终写入各页 body 的 `text_of` 拼接 == 拆段前保留片段 `text_of` 拼接，既比字数也比序列），打印 `正文校验: 原 N 字 / 新 N 字  一致: True`；
  3. 所有 HTML/nav/NCX 链接及 manifest 资源路径指向真实输出条目；
  4. 打包用字典 `write_map`（键唯一，杜绝 zip 重名条目），`mimetype` 第一且 Stored；落包后复验 `mimetype` 与每张 base64 提取图片的 SHA256。

## 3. 已知坑位与已修复历史坑

**仍需注意（v1.1 保留的注意事项）**：

- **opf 属性顺序与引号不固定**：`<item href="x" id="y"/>` 与 `<item id="y" href="x"/>`、单引号属性都合法；脚本统一用 `parse_attrs` 按属性名解析，不要手写假定顺序的正则。
- **OPF 在 zip 根目录（`base == ""`）**：如 `content.opf` 直接在根目录、`titlepage.xhtml` 也在根目录的书。所有路径拼接用 `posixpath` 辅助函数（`pos_join`/`rel_href`），避免 `os.path.join("", ...)` 产生反斜杠或多余 `./`。
- **多 `dc:identifier` 与 `unique-identifier`**：换 UUID 时只改 `unique-identifier` 对应的那个元素并同步 `id`，不要把 ISBN 标识符也改掉。
- **未闭合 `<span>` 跨句包裹**：`scan_cuts` 维护行内标签栈，只在栈内全是行内标签的句末标点处切，切点补闭合标签、下段重开 `<span class="...">`。`<br>`/`<img>` 等 void 与 `<x/>` 自闭合不入栈。
- **`<blockquote>` 内嵌 `<p>`**：若引用块内已是多个 `<p>` 短段（如《助推》内层 `<p>` 最长 449 字），阅读器按内层 `<p>` 分页，不存在超长段问题——不要对外层 `<blockquote>` 整体强切。只有不含 `<p>` 的叶子 `<blockquote>` 才按阈值拆。
- **整段一句话没有句末标点**：按铁律只在句末切，此类段保留原样并说明（如某书 21 段长段中 20 段可切、剩 1 段 666 字为长单句）。
- **Windows 控制台编码**：脚本启动已 `sys.stdout.reconfigure(encoding="utf-8", errors="replace")`。自写辅助脚本也要照做，并设置 `PYTHONDONTWRITEBYTECODE=1` 避免在技能目录留 `__pycache__`（打包前务必检查清理）。
- **照片截图页**：`Screenshot_*.jpg` 文字印在图上，不要 OCR 改写正文。

**v1.1 已修复的旧版坑（不要再按旧手册绕弯）**：

- ~~`--drop` 只能在 `--no-merge` 下用~~：现在两种模式都生效，且从 `kept` 源阶段排除、字数单列。
- ~~`--title` 在缺 `<dc:title>` 时静默失效~~：现在缺失时插入 `<dc:title>`（不传参也按清理后的文件名自动补并打印提示）；`dc:language` 缺失自动补 `zh-CN`（或 `--language`）。
- ~~合并时 `properties="nav"`/`cover-image` 丢失~~：非 html 项保留 `id`/`media-type`/`properties`（OPF2 自动省略 `properties`）。
- ~~新建 NCX 未进 manifest 或 `<spine toc>` 指向不存在 id~~：NCX 必进 manifest，`toc` 与 item id 严格一致。
- ~~合并用正则切字符串导致 `<div class="content">` 外壳不闭合~~：已改 DOM 递归切分。
- ~~并章/平铺后跨文件 `<a>` 与 `<img>`/`<link>` 404~~：已按来源目录与新旧文件映射全面重写，并做链接自检。
- ~~空 `<p/>` 让 `split_long` 失效~~：已改 DOM 拆段。

## 4. 校验清单

交付前逐项确认：

1. `epub_inspect.py 输出文件` `[1]`：`mimetype` 首条、压缩方式 0、内容正确。
2. `[2]`：`重复 itemref: 无`、`manifest 缺项: 无`、`manifest 中指向不存在文件的项: 无`、`XML 良构失败: 无`、`重复 id: 0 个`；`dc:title`、`dc:language` 非缺失；`spine toc` 指向有效 manifest id。
3. **封面**：`meta name=cover` 显示“有效”（EPUB3 同时有 `cover-image` 属性项），`spine 首个 HTML 含图: 是`，封面图为独立文件（不是 base64）。
4. **字数**：构建脚本 `正文校验: 原 N 字 / 新 N 字  一致: True`，且 `epub_inspect.py` 输出的 `全书字数` 等于 N（因为两者都只统计非 nav、未剔除的保留内容）。若用了 `--drop`/`--drop-toc`，核对“原 N + 剔除目录字数”能对应原包正文总量。
5. **重复**：目录引起的重复组清零；剩余重复组逐条看过上下文，确认是原文引用/套语则保留并在交付中写明，不强求数字为 0。
6. **段长**：`>600字` 为 0（无句末标点的长单句除外，需说明）。
7. **章节与目录**：`需要并章: 否`、章标题全部“章首”；`纯数字条目 0`，`条目/章节比` 接近 1（内嵌目录保留导致略高 0.1–0.2 但远小于 3 属正常）。
8. **图片与链接**：`失效链接: 0`；图片数核对（base64 落地后 `<img>` 引用数 == 独立图片数；未做全量提取时说明正文 base64 与独立图各多少，确认正文图能正常显示）。
9. 视觉抽查：用工具抽出封面图片看一眼是不是该书真实封面（非占位图、非空白）。

## 5. 真实样本

### 样本 A《技术大全》（莱姆，Calibre 5.44 由 mobi 转出，v1.0 处理记录）

- 37 个正文文件 + titlepage；段落 1192 个，`>600字` 120 段、`>1000字` 24 段，最长 2999 字；段落完全重复 0 组。
- 读者看到的“重复”＝超长段落分页重复；“三十年后”章 37 处 blockquote 抄录“幻影学”是**原书引用**，不动。
- 当时处置：`--split-long 600 --target 450`、并章、删末尾英文目录页、guide 与 NCX 同步。正文 360265 字前后一致。

### 样本 B《盐镇》（易小荷，Calibre 3.48 硬切，v1.0 处理记录）

- 101 个 `index-1_split_*` 碎片，章名埋文件中段（压在照片之后）；NCX 112 条中 98 条裸数字；段落最长 407 字、无长段问题。`dc:date = 0101-01-01`。
- 当时处置：`--merge-heading h1` 得 14 章、重建 NCX、`--fix-date 2023-02-01`，正文 196045 字一致，13 张图片有效。
- 注意：新体检对纯 `<img>` 图片排在 `<h1>` 前的判定仍会把 `<h1>` 视为埋在图片后（前置有图片即非章首），与样本 B 场景兼容。

### 样本 C《真事隐：康熙废储与正史虚构》（孙立天，中华书局 2026.1，网页预览 HTML 转 EPUB，v1.1 处理与回归记录）

- 原包 23 条目，OPF `version="3.0"`，OPF 在 `OEBPS/content.opf`。正文 spine 18 项：`TOC.xhtml`（484 字）+ 首文件 `preview.html`（内含 base64 封面 1 张 + 版权页 CIP + 内嵌 `<h1>目　录</h1>` 目录块 477 字）+ 15 个正章文件（`_0001`–`_0015`，各含 1 个章首 `<h1>`）+ `nav.xhtml`（`properties="nav"` 却进了 spine 且 `linear="no"`）。
- 问题清单：
  - OPF `metadata` **没有 `dc:title`、`dc:language`、`dc:date`**，`spine` 无 `toc` 属性，包内无 NCX。
  - **16 张图片全部 base64 内嵌**（封面 PNG 1 张约 763 KB + 正文 JPEG 15 张），包内独立图片文件 0 个；封面 `<div class="cover-page">` 与版权页、内嵌目录挤在首文件里。
  - `nav.xhtml` 混入正文导致目录文字/h1 污染；`TOC.xhtml`、内嵌目录、正文标题三者交叉造成 6 组目录类重复段（另有第 7 组 `臣胤祯等谨请皇父万安。为此具折谨奏。` 是康熙五十九年六月初七与六月二十二两道不同奏折的**原文套语**；段内自重复 1 段也是引文+作者点评重引原句，均属原文不动）。
  - 19 个 `<p>` 超 600 字（最长 1368），`--split-long 600 --target 450` 拆 19 处为 40 段后最长 592、`>600字` 0。
  - 预览版特征：文件名含 `_preview`、`<title>` 含“- 预览”，前言至后记及 4 个附录正文完整，但**缺书末尾注/注释部分**（版权页标 28.2 万字，正文+版权页非空白字符 187,501；差额主要对应未收录尾注）——如实告知用户，不补写。
- 一键处置（已实测通过）：

```bash
python scripts/epub_build.py in.epub out.epub --weread --merge-heading h1 --split-long 600 --target 450 --title "真事隐：康熙废储与正史虚构" --creator "孙立天" --fix-date 2026-01-01
```

- 结果：包内 38 条目，封面 `cover.xhtml` 入 spine 首位且指向独立 `Images/cover.png`，`meta name=cover → cover-image` 有效、`cover-image` 属性在、guide 封面引用在；版权页独立前置页不进 NCX；15 个正章全章首，NCX 15 条（纯数字 0，条目/章节比 1.0），`nav.xhtml` 同步并 `properties="nav"` 移出 spine；正文+版权页 `原 187501 / 新 187501` 一致 True；剔除目录 484+477=961 字单列；16 张图片落包 SHA256 与原 base64 解码逐张一致；base64 内嵌图 0；无隐藏层、失效链接 0、XML 全良构。复检 `[7]` 为“结构正常，未发现问题”，仅剩 1 组已核实的原文奏折套语提示。
- 另测 `--no-merge --weread`（15 章 + 封面 + 版权页，NCX 15）同样通过。

### 回归测试样本（验证不破坏常规 EPUB2/EPUB3）

- 《科学革命的结构》（EPUB 2.0，OPF 在 zip 根目录 `content.opf`，`titlepage.xhtml` 内嵌 `<svg><image xlink:href="cover.jpeg"/></svg>`，图片 `cover.jpeg` 项 `id="cover"`）：
  - 章节标题为 `<h3>`（13 个）加书名页 `<h1>`，原文件一章一个 HTML（18 spine 项）——新体检正确判出 `merge_tag=h3`、`是否需要并章: 否`，不再像旧版那样因 h1=1 误推 `--merge-heading h1`。
  - 真 `<p>` 超 600 字共 21 段（原 HTML 有空 `<p/>` 和源码手工换行），`--merge-heading h3 --split-long 600 --target 450` 拆 21 处为 43 段，`>600字` 0，最长 598；`原 120761 / 新 120761` 一致 True；EPUB2 manifest 不写 `properties`，封面 `meta name=cover → cover` 保持有效。
- 《助推》（EPUB 3.0，`Text/` 目录，封面页带空 `<h1>`，`copyright` 有 `<h1>版权信息</h1>`，长 `<blockquote>` 内嵌多个 `<p>`）：
  - 新体检识别内层 `<p>` 最长 449、整段 `<p>` 最长 568，`>600字` 0（不误报引用块）。`--weread` 并章 `h1` 后正文 `185528` 字一致 True，0 失效链接，`结构正常，未发现问题`；轻量 `--no-merge --rebuild-toc` 也能自动补齐 `properties="cover-image"` 并新建同步 `nav.xhtml`。

## 6. 微信读书封面、缓存与传书排障

### “导入微信读书没有封面 / 书架显示粉色默认占位封面”三步排查法

**第一步：核对用户实际导入的文件（最常见根因，优先做，不要先改代码）**

- 若用户在本机操作，只读查看桌面、`Downloads`、`Documents\Tencent Files`（QQ 接收）或微信接收目录里**最近修改的 `.epub`**：
  - 对比书架截图里的书名与**候选文件名去掉 `.epub`** 是否高度一致。例如书架显示 `真事隐 康熙废储与正史虚构 (孙立天)`，而桌面 17:37 新文件叫 `真事隐  康熙废储与正史虚构 (孙立天) .epub`，基本就是用户直接导了它。
  - 用 Python `zipfile` 读该文件的包内条目数、有无独立 `.png/.jpg` 图片、OPF 是否有 `dc:title` 和 `cover-image`。实测案例：用户导的桌面新文件是 23 条目、0 张独立图、`cover-image=False` 的原版，而我们修好的文件在对话项目目录里根本没被导入（用户甚至重新下载了一份原版到桌面）。此时应直接说明“导的是原版不是优化版”，把优化版**复制一份到桌面**并起明显不同的文件名（如 `书名（微信读书优化版-含封面）.epub`，避免文件名与原版混淆），再用 `present_files` 给主目录文件。
- 若书架书名与优化版文件名/元数据明显对得上，再进入第二步。

**第二步：排查微信读书缓存**

- 微信读书云端/本地可能按 `dc:identifier`（UUID）、ISBN 或书名+作者缓存封面与元数据。若修复前后沿用了同一个 `BookId`（如原版本身无封面，曾被导入打过默认封面标记），仅覆盖重导常不刷新。
- 处置：用 `--refresh-id` 或 `--weread` 生成**新 UUID**，同时脚本自动刷新 `dcterms:modified`。
- 用户侧操作必须明确写清：**先在书架找到旧书 → 彻底删除（删除本地文件与导入记录/云端导入记录），不要只点“移出书架” → 重新导入新文件**。并提醒若在意旧书阅读进度/划线：换 UUID 的旧进度不会自动继承到新书条目上（这也是提供“不换 UUID 细粒度方案”的原因）。

**第三步：排查封面文件本身与路径解析**

- 封面图必须是 zip 内**独立图片文件**（PNG 或 JPEG 均可；灰度 PNG 一般也能用，追求最稳可选 JPEG 并确保 `media-type` 匹配——没有 Pillow 时不要强行改格式或伪造扩展名，直接保留原始解码字节与正确 `media-type` 即可，PNG 完全合规）。
- 封面四重登记缺一不可：`<meta name="cover" content="封面图item的id">`（注意 `content` 填的是 manifest 的 **id 属性值**，不是路径！）+ EPUB3 封面图项 `properties="cover-image"` + `guide` 的 `type="cover"` 指向封面页 + 封面页在 spine 首位（封面页 body 内简洁引用封面图，`<img src="...">`）。
- 封面页 `src` 避免依赖 `../` 跨目录：普通解析器按 HTML 目录解析，个别有 bug 的解析器按 OPF 目录解析。用 `--flat`（含于 `--weread`）把封面页放 OPF 同级、图片在 `Images/cover.*`，引用 `Images/cover.*`，两种基准解析结果完全一致（本技能自检对 HTML 与链接也做了路径校验）。

### 其他微信读书侧现象

- 导入后内容重复有时与导入通道有关：用 App 内“传书”页面上传偶发整段重复，可改在文件管理器里选中 epub「用微信读书打开」重新导入。
- 阅读器按段落（`<p>`）分页，单个 `<p>` 上千字跨页渲染可能重复上一段——这是拆长段的主要动机；纯 `<blockquote>` 包多个短 `<p>` 不在此列。
- 目录被碎片污染（大量 `1/2/3`）会让用户误以为书坏了；`条目/章节比 > 3` 是典型信号。
- 元数据日期非法让书架显示“0101年”；`dc:title`/`dc:language` 缺失时部分阅读器回退用文件名当书名，造成同一本书两次导入显示的书名格式不同。
