# epub-fixer（EPUB 电子书体检与修复）

针对微信读书等阅读器“导入后排版异常”的 EPUB 诊断与无损重排工具。**只调结构，不改一个字**：输出前强制打印正文字数原/新全等校验，不一致或结构自检失败直接拒绝交付。

## 解决什么

- 段落/章节在微信读书里反复重复显示（实际是超长 `<p>` 跨页重绘，并非文字重复）
- 章节被切成碎片、章名埋在文件中段
- 目录只剩数字条目、NCX 缺失、EPUB3 `nav` 混入正文流
- 导入后书架没有封面 / 显示默认占位封面；base64 内嵌插图不显示
- `dc:date` 为 `0101-01-01`、书名/语言元数据缺失

## 两个脚本

| 脚本 | 用途 |
| --- | --- |
| `scripts/epub_inspect.py` | 只读体检：打包合规、spine/manifest 结构、字数与段落分布、插图、章标题层级、NCX/nav 目录、隐患与建议动作 |
| `scripts/epub_build.py` | 按参数重排：并章、拆长段、重建目录与 nav、封面独立成页与多重登记、base64 图片落地、元数据修补、EPUB2/3 双写；内置字数全等与 XML/链接自检 |

依赖：Python 3.9+ 标准库；`--cover-jpg` 可选依赖 Pillow。

## 用法

```bash
# 体检（只读）
python scripts/epub_inspect.py 书.epub

# 微信读书兼容一键方案（换 UUID、平铺、摘内嵌目录、落地 base64 图、封面多重登记）
python scripts/epub_build.py in.epub out.epub --weread --split-long 600 --target 450

# 精细控制（不换 UUID、不并章）
python scripts/epub_build.py in.epub out.epub --no-merge --drop-toc --extract-images --split-long 600 --target 450
```

## 约束（铁律）

1. 正文一个字不增删改，拆长段只把同一串字拆进多个 `<p>`。
2. `mimetype` 恒定为首条且 `ZIP_STORED`，内容 20 字节 `application/epub+zip`。
3. 交付必须带 `正文校验: 原 N 字 / 新 N 字  一致: True` 与 `自检通过`。
4. 不覆盖原书；封面与插图完整保留；原书中合法的引用式重复不删。

详细判定流程与排障见 `SKILL.md`，实现细节与样本记录见 `references/epub-fix-playbook.md`。

## 版本

- v1.1.0：封面丢失/占位封面救援、base64 插图落地与 SHA256 校验、EPUB3 nav 混入 spine 清理、书名/语言元数据补全
- v1.0.0：超长段拆分、并章、目录重建、日期修复
