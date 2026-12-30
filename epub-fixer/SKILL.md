---
name: epub-fixer
display_name: EPUB 电子书体检与修复
display_name_en: EPUB Inspector & Fixer
description: 体检并修复 EPUB 电子书在微信读书等阅读器里的段落重复、超长段落跨页重复、章节被切碎、章名埋在文件中段、目录只剩数字、日期或书名元数据缺失、封面丢失（书架显示默认占位封面）、base64 内嵌插图不显示、EPUB3 nav 混入正文流等问题，只调结构不改文字。当用户上传 epub 并说“微信读书里段落重复/章节乱了/目录是数字/导入微信读书没有封面/封面丢了/保留封面/插图不显示/帮我检查这本书”或要求给 epub 做体检、并章、拆长段、重建目录、修封面时使用。
description_zh: 体检并修复 EPUB 电子书在微信读书等阅读器里的段落重复、超长段落跨页重复、章节被切碎、章名埋在文件中段、目录只剩数字、日期/书名元数据缺失、封面丢失或书架显示默认封面、base64 内嵌图片不显示、EPUB3 nav 混入正文等问题。只调结构不改文字，封面与插图完整保留（支持 base64 转独立图片与封面多重登记），输出带正文字数全等校验结论的合规 epub。
description_en: Inspects and repairs EPUB files that misbehave in WeRead and similar readers, covering duplicated paragraphs, long-paragraph page-break repetition, split or buried chapters, numeric-only TOCs, invalid date or missing title/language metadata, missing bookshelf covers or default placeholder covers, base64-embedded images failing to render, and EPUB3 nav documents mixed into the spine. Restructures the package without altering body text, preserves covers and images losslessly (including base64 extraction and multi-entry cover registration), and reports a verified character-count equality check.
version: 1.1.0
agent_created: true
---

# EPUB 微信读书体检与修复

用两个脚本完成工作：`scripts/epub_inspect.py` 只读体检，`scripts/epub_build.py` 按参数重排并做硬性自校验。

## 铁律

1. **正文一个字都不许增删改**。只动结构：并章、切段、封面独立成页、目录、图片封装、元数据。拆长段把同一串字拆成多个 `<p>`，标点与字序完全不变。缺正文章节或尾注时如实告知用户，**不补写、不编造文字**。
2. **mimetype 必须是压缩包第一个条目且 `ZIP_STORED`**，内容恰为 `application/epub+zip`（20 字节）。
3. **交付前必须有字数全等结论**：构建脚本打印 `正文校验: 原 N 字 / 新 N 字  一致: True`（仅统计保留的正文与前置页文字；`--drop`/`--drop-toc` 剔除的目录文字单列“合计 N 字，已不计入正文校验”）。不一致或 XML 不良构、链接失效时脚本自动报错退出且不交付。
4. **不覆盖用户原书**。输出 `<书名>（微信读书优化版）.epub` 到主项目目录；若用户桌面已有同名/近名原版文件，提醒核对文件名，防止再次导错。
5. **原书合法的重复不是 bug，不许删**。整章 `blockquote` 引用、历史奏折套语、作者引文后紧接点评重引原句等，核对上下文确认是原文后保留，并在交付时说明；**不为凑“0 组重复”删原文**。
6. **封面与图片信息完整保留**：
   - 识别并单列封面页（兼容 `<img>` 与 SVG `<image>`、封面页空 `<h1>`、`cover-page` 类容器或 base64 内嵌封面）；封面 base64 图**自动**提取为独立图片文件，无需额外参数。
   - 封面多重登记：封面页入 spine 首位（默认不进 NCX 章目）+ EPUB3 `properties="cover-image"`（EPUB2 自动只写 `meta name="cover"`）+ `<meta name="cover" content="图片项id">` + `<guide>` `type="cover"` 引用。
   - 正文插图默认原样保留；base64 内嵌插图用 `--extract-images`（或 `--weread`）转为独立图片文件并登记 manifest，落包逐张 SHA256 与解码原图一致。
7. **先排除“用户导错文件”，再怀疑封面声明或缓存**。用户反馈“导入微信读书没有封面/还是默认封面”时，按 `references/epub-fix-playbook.md` 第 6 节做三步核查：
   1. 在电脑上找用户最近导入的 `.epub`（桌面/下载/微信或QQ接收目录，按修改时间排），对比其**文件名去后缀**与书架显示书名是否一致、大小与包内条目数是否等于原版。若用户导的是原版（base64 封面、无 `cover-image` 项），直接指出并给出优化版准确路径或桌面副本，不要反复改封面标签。
   2. 确认导的是优化版仍无封面：检查是否命中微信读书旧缓存（保留原 `dc:identifier` 时常见）。使用 `--refresh-id` 或 `--weread` 换新 UUID，并提醒用户**先在书架彻底删除旧书（删除本地文件与导入记录，不只是“移出书架”）再重新导入**。
   3. 检查封面是否独立文件（非 base64）与路径是否含易被错误解析的 `../`（`--flat` 平铺到 OPF 同级目录可消除该差异）。

## 流程

1. **体检**（只读）：

```bash
python scripts/epub_inspect.py 书.epub
```

2. **取参数**：看报告 `[7] 建议动作`（参数可在同一条命令中组合）并按决策表判断。注意 `--weread` 已内置 `--drop-toc`、`--extract-images`、`--flat`、`--refresh-id` 和封面多重登记，不要重复叠加同义参数，除非明确要用细粒度替代。
3. **构建**：运行 `epub_build.py`，检查退出码为 0 且打印 `正文校验 ... 一致: True` 与 `自检通过`。
4. **复检**：对新文件再跑一次 `epub_inspect.py`，确认：
   - `[7]` 结构类建议为“结构正常，未发现问题”（若只剩 `人工确认重复段落`，逐组核对是否为原文引用/套语并在交付中说明）；
   - `>600字` 为 0（整段无句末标点实在切不动的个别段除外，需说明）；`失效链接` 0、`重复 id` 0、`XML 良构失败` 无；
   - 封面 `meta name=cover` 有效、封面图独立文件；图片引用数与独立图片数符合预期（base64 落地场景）。
5. **交付**：新 epub 放主项目目录，用 `present_files` 给出（同一交付物只交付一次）。附校验结论：正文字数原/新、章节数、NCX 与 nav 目录条目数、图片有效数（含原 base64 图 SHA256 一致结论）、封面登记方式、剔除目录字数说明（如有）、原文合法重复保留说明（如有）。

## 决策表

| 体检报告现象 | 判定 | 处置参数 |
| --- | --- | --- |
| `>600字` 段落若干 | 超长 `<p>` 跨页分页重复 | `--split-long 600 --target 450` |
| `段落完全重复` >0 组，跨不同章节或同章重复 | 先核对上下文：转码冗余 vs 原文引用/套语 | 确认冗余才 `--drop`；原文引用不动并说明 |
| `需要并章: 是`、章标题埋在中间 | 一个 HTML 被硬切成碎片（章标题按 `<merge_tag>` 判定） | `--merge-heading h1`（或报告给定的 `h2`/`h3`） |
| 章名已各在章首、章节数≈文件数，仅目录页被单独标出 | 已是整章，无需并章 | 不叠加 `--merge-heading`（避免误把 `<h3>` 书的小标题或文件名当章并乱） |
| `纯数字条目` 多、`条目/章节比 > 3`、NCX 缺失、`spine toc` 无效、EPUB3 缺 `nav` | 目录污染或目录登记缺失 | `--rebuild-toc`（构建始终按最终章节重建 NCX 并同步 nav） |
| 纯目录页多余（`toc.xhtml` 等） | 重复目录页 | `--drop a.html,b.html` 或 `--drop-toc`（与并章可同用） |
| 同一文件混有封面/版权文字和内嵌 `<h1>目录</h1>` 块 | 内嵌目录块与版权页挤在一起、目录文字重复 | `--drop-toc`（只摘内嵌目录块、保留封面与版权页）；想保留内嵌目录页加 `--keep-inline-toc` |
| `内嵌 base64 图片` >0（正文插图） | 阅读器对 base64 `data:image` 支持差、插图易不显示 | `--extract-images`（封面 base64 总是自动落地） |
| 封面 `meta name=cover` 未设/无效、无独立封面页、封面 base64、`nav` 混入 spine，或用户要求“保留封面” | 封面丢失/封装不利微信读书识别 | `--weread`（全套兼容预设）；不换 UUID 用 `--drop-toc --extract-images` |
| 导入后仍是旧默认封面、怀疑缓存 | 阅读器按旧 UUID/书名缓存了封面或元数据 | `--refresh-id`（含于 `--weread`）+ 彻底删旧书后重导 |
| `dc:date` 为 `0101-01-01`、缺失或非法 | Calibre 坏默认值或缺字段 | `--fix-date YYYY-MM-DD`（从版权页版次取） |
| `dc:title` 缺失 / `dc:language` 缺失 / 补作者 | 元数据不全 | `--title "书名"`、`--language zh-CN`（缺失时构建也会补 `zh-CN`）、`--creator 作者` |
| 重复 `itemref` / `manifest` 指向不存在文件 / 正文 XML 非良构 | 真实损坏 | 先修 XML 与资源引用，再重排（脚本遇非良构 XML 会拒绝处理） |
| 含 `display:none` CSS | 常见于 nav `landmarks` 隐藏样式或藏字层 | 检查是否仅服务于目录/nav（不再引用的 CSS 构建会自动清理），勿盲删正文块 |

## 常用命令

```bash
# 1. 典型长段重复型（正文完整、只是段落太长；自动保留封面页）
python scripts/epub_build.py in.epub out.epub --split-long 600 --target 450

# 2. 切块碎章型（按指定层级并章、拆长段、修日期与书名）
python scripts/epub_build.py in.epub out.epub --merge-heading h1 --split-long 600 --target 450 --fix-date 2026-01-01 --title "书名"

# 3. 封面丢失 / 书架默认封面 / base64 图片 / EPUB3 nav 混入 spine 的一键方案
python scripts/epub_build.py in.epub out.epub --weread --split-long 600 --target 450 --title "书名" --creator "作者" --fix-date 2026-01-01

# 4. 不换 UUID 且不并章的细粒度方案（保留原 BookId，自动单列封面、落地 base64 图、摘内嵌目录、同步目录）
python scripts/epub_build.py in.epub out.epub --no-merge --drop-toc --extract-images --split-long 600 --target 450

# 5. 只删指定的多余页，其余不动
python scripts/epub_build.py in.epub out.epub --no-merge --drop toc-en.html
```

关键参数说明：

- `--merge-heading h1|h2|h3`：DOM 平衡切分并章，自动把首个章标题之前的封面独立成封面页、其余无标题前置文字（如版权页）单列且不进 NCX；每个章节沿用其标题来源文件的 `<head>`（并自动改写 `<link>` CSS 相对路径），跨文件 `<a>` 链接自动重定向到新文件。
- `--no-merge`：不并章，保留原文件名（`--flat` 时平铺命名）；有非空 `<h1>`–`<h3>` 标题的文件进 NCX，无标题前置页不进 NCX。
- `--weread` 预设展开：`--extract-images --flat --refresh-id --drop-toc` + 封面多重登记。**注意两点取舍**：换新 UUID 会让旧导入的阅读进度不继承；平铺模式把生成 HTML 放到 OPF 同级目录（CSS/图片相对路径已自动改写）。若用户重视保留进度或内嵌目录，选细粒度参数。
- `--drop`：按文件名或 href 匹配，合并与 `--no-merge` 模式均可用；剔除文件字数单列，不计入 `正文校验`。
- `--cover-jpg`：把封面转 RGB JPEG，需本机有 Pillow；未安装 Pillow 时自动跳过并保留原封面格式（PNG/JPEG 均可），不中断构建。

## 判读要点

- 用户说“段落重复”，先看 `段落完全重复` 与 `段落长度分布`：完全重复为 0 而长段很多，就是分页重复，不是文本重复。脚本按 DOM 真实 `<p>` 与叶子 `<blockquote>` 计长；`<blockquote>` 内已分多个 `<p>` 时按内层 `<p>` 长度判定，不把外层引用框误当超长段。整段一句话没有 `。！？…` 而拆不动的，保留原文不硬切并说明。
- 书内 `<p/>` 空标签不影响新脚本（DOM 拆段已解决旧正则把 `<p/>` 当开标签吞后文的坑）。
- 章名用 `<h3>` 的书（如部分网页转换书）体检会按 `merge_tag` 判定 `h3` 章节数，不要只因 `<h1>` 只有 1 个就强行 `--merge-heading h1`。
- 文件名含 `preview`、页面 `<title>` 含“预览”、正文完整但缺书末“注释/尾注”、版权页标称字数明显大于正文字数时：很可能是预览版（正文全、尾注被裁）。按原样修复并**明确提醒用户尾注在原文件中即缺失**，不要谎称全本，也不代为生成注释。
- 图片若是整页照片截图（如 `Screenshot_*`），文字印在图上无法转为可检索正文，告知用户换更好版本，不要 OCR 改写正文。

## 参考手册

合规清单、脚本内部逻辑、已修复坑位说明、封面排障流程与真实样本诊断处置记录见 `references/epub-fix-playbook.md`。遇到脚本报错、切段切不动、href/封面识别异常时先读该文件再改脚本。
