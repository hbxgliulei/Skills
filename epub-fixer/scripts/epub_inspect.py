#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EPUB 体检：结构、封面、元数据、base64 图片、重复、段落长度、章节与目录问题一次性列清。

用法：
    python epub_inspect.py <book.epub>
"""
import os
import posixpath
import re
import sys
import html
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict, Counter
from urllib.parse import unquote

VOID = {"br", "img", "hr", "wbr", "area", "base", "col", "embed", "input",
        "link", "meta", "param", "source", "track"}


def opf_path(z):
    c = z.read("META-INF/container.xml").decode("utf-8")
    m = re.search(r'full-path="([^"]+)"', c)
    return m.group(1)


def parse_attrs(tag):
    out = {}
    for m in re.finditer(r'([A-Za-z_:][\w:.-]*)\s*=\s*("([^"]*)"|\'([^\']*)\')', tag):
        val = m.group(3) if m.group(3) is not None else m.group(4)
        out[m.group(1).lower()] = html.unescape(val)
    return out


def resolver(opf):
    base = posixpath.dirname(opf)

    def res(href):
        h = unquote(href).split("#")[0]
        if h.startswith("/"):
            return posixpath.normpath(h.lstrip("/"))
        return posixpath.normpath(posixpath.join(base, h)) if base else posixpath.normpath(h)
    return res


def parse_opf(text):
    items = {}
    for m in re.finditer(r"<item\b[^>]*>", text):
        attrs = parse_attrs(m.group(0))
        if "href" in attrs and "id" in attrs:
            items[attrs["id"]] = {
                "href": attrs["href"],
                "media-type": attrs.get("media-type", ""),
                "properties": attrs.get("properties", ""),
            }
    spine = [m.group(1) for m in re.finditer(r'<itemref[^>]*idref="([^"]+)"', text)]
    # 兼容单引号 idref
    if not spine:
        spine = [parse_attrs(m.group(0))["idref"] for m in re.finditer(r"<itemref\b[^>]*>", text)
                 if "idref" in parse_attrs(m.group(0))]
    return items, spine


def body_of(raw):
    m = re.search(r"<body[^>]*>", raw)
    e = raw.rfind("</body>")
    if not m or e < 0:
        return raw
    return raw[m.end():e]


def text_of(s):
    s = re.sub(r"<br[^>]*>", "", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", "", html.unescape(s).replace("\u00a0", " "))


def heading_text(h_inner):
    s = re.sub(r"<br[^>]*>", " ", h_inner, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def is_toc_title(s):
    return re.sub(r"\s+", "", s or "").lower() in ("目录", "目录页", "tableofcontents", "contents")


def looks_like_toc_page(zp, b, guide_toc_zps):
    """纯目录页判定（含版权页/封面文字的混合前置页不算纯目录页，避免 --drop 误删版权页）。"""
    bn = posixpath.basename(zp).lower()
    if bn in ("toc.xhtml", "toc.html", "toc-en.html"):
        return True
    if "copyright-page" in b:
        return False
    if "sgc-toc-title" in b:
        return True
    n_a = len(re.findall(r"<a\b", b))
    tlen = len(text_of(b))
    if zp in guide_toc_zps and n_a >= 4 and tlen < 20000:
        return True
    hm = re.search(r"<h[12]\b[^>]*>(.*?)</h[12]>", b, re.S | re.I)
    if hm and is_toc_title(heading_text(hm.group(1))):
        a_text = "".join(text_of(x) for x in re.findall(r"<a\b[^>]*>(.*?)</a>", b, re.S | re.I))
        total_t = text_of(b)
        if n_a >= 2 and len(total_t) > 0 and len(a_text) >= 0.6 * len(total_t):
            return True
        if "toc-h" in b and n_a >= 2:
            return True
    return False


def has_inline_toc_in_mixed_page(b):
    """文件内既有目录标题又有非目录正文/版权文字（混合前置页）。"""
    toc_m = None
    for m in re.finditer(r"<h[12]\b[^>]*>(.*?)</h[12]>", b, re.S | re.I):
        if is_toc_title(heading_text(m.group(1))):
            toc_m = m
            break
    if toc_m is None:
        return False
    before = b[:toc_m.start()]
    after = b[toc_m.end():]
    if "copyright-page" in before:
        return True
    n_a = len(re.findall(r"<a\b", after))
    return n_a >= 2 and len(text_of(before)) >= 20


def valid_date_str(d):
    if not d:
        return False
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}(?:[T ][0-9:.+-]+Z?)?$", d.strip())) and not d.strip().startswith(("0000-", "0101-", "0001-"))


def main(src):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    z = zipfile.ZipFile(src)
    infos = z.infolist()
    names = [i.filename for i in infos]
    names_set = set(names)
    print("=" * 60)
    print("EPUB 体检报告：%s" % os.path.basename(src))
    print("=" * 60)

    first = infos[0]
    print("\n[1] 打包")
    print("  首条目: %s（应为 mimetype）  压缩方式: %s（0=Stored 合规）" % (first.filename, first.compress_type))
    print("  条目数: %d   mimetype 内容正确: %s" % (len(infos), z.read("mimetype") == b"application/epub+zip"))

    opf = opf_path(z)
    opf_text = z.read(opf).decode("utf-8")
    base = posixpath.dirname(opf)
    items, spine = parse_opf(opf_text)
    res = resolver(opf)

    pm = re.search(r"<package\b[^>]*>", opf_text)
    pkg_attrs = parse_attrs(pm.group(0)) if pm else {}
    pkg_ver = pkg_attrs.get("version", "?")

    spine_html = [res(items[i]["href"]) for i in spine
                  if i in items and items[i]["href"].lower().endswith((".html", ".xhtml", ".htm"))]
    nav_ids = {iid for iid, it in items.items() if "nav" in set(it["properties"].split())}
    nav_in_spine = [zp for iid, zp in zip([i for i in spine if i in items and items[i]["href"].lower().endswith((".html", ".xhtml", ".htm"))], spine_html)
                    if iid in nav_ids]

    # 非 nav 的正文统计文件（保留顺序）
    htmls = []
    for iid, zp in zip([i for i in spine if i in items and items[i]["href"].lower().endswith((".html", ".xhtml", ".htm"))], spine_html):
        if iid not in nav_ids:
            htmls.append(zp)

    dirs = {posixpath.dirname(h) for h in htmls}

    print("\n[2] 结构")
    print("  spine 条目: %d   spine 内容 HTML: %d   正文统计文件: %d   正文所在目录: %s"
          % (len(spine), len(spine_html), len(htmls), [d or "." for d in sorted(dirs)] or "."))
    dup_spine = [k for k, v in Counter(spine).items() if v > 1]
    missing_manifest = [items[i]["href"] for i in spine if i not in items]
    missing_file = [h for h in spine_html if h not in names_set]
    print("  重复 itemref: %s" % (dup_spine or "无"))
    print("  manifest 缺项: %s" % (missing_manifest or "无"))
    print("  引用了但文件不存在: %s" % (missing_file or "无"))
    # manifest 内非 html 项缺文件检查
    man_missing_res = [it["href"] for it in items.values() if res(it["href"]) not in names_set]
    print("  manifest 中指向不存在文件的项: %s" % (man_missing_res[:8] or "无"))

    bad_xml = []
    for n in names:
        if n.lower().endswith((".html", ".xhtml", ".opf", ".ncx", ".xml")):
            try:
                ET.fromstring(z.read(n).decode("utf-8"))
            except Exception as e:
                bad_xml.append((n, str(e)[:60]))
    print("  XML 良构失败: %s" % (bad_xml if bad_xml else "无"))

    ids = Counter()
    for n in htmls:
        if n in names_set:
            ids.update(re.findall(r'id="([^"]+)"', z.read(n).decode("utf-8")))
    dup_ids = {k: v for k, v in ids.items() if v > 1}
    print("  重复 id: %d 个 %s" % (len(dup_ids), list(dup_ids.items())[:5]))

    if nav_in_spine:
        print("  EPUB3 nav 文档混入 spine（目录文字/h1 会污染正文与重复统计）: %s" % nav_in_spine)

    # 元数据检查
    dc_title_m = re.search(r"<dc:title\b[^>]*>(.*?)</dc:title>", opf_text, re.S)
    dc_lang_m = re.search(r"<dc:language\b[^>]*>(.*?)</dc:language>", opf_text, re.S)
    dc_date_m = re.search(r"<dc:date\b[^>]*>(.*?)</dc:date>", opf_text, re.S)
    dc_cr_m = re.search(r"<dc:creator\b[^>]*>(.*?)</dc:creator>", opf_text, re.S)
    dc_title = html.unescape(dc_title_m.group(1).strip()) if dc_title_m else ""
    dc_lang = dc_lang_m.group(1).strip() if dc_lang_m else ""
    dc_date = dc_date_m.group(1).strip() if dc_date_m else ""
    dc_creator = html.unescape(dc_cr_m.group(1).strip()) if dc_cr_m else ""
    print("  OPF 版本: %s   dc:title: %s   dc:language: %s   dc:creator: %s   dc:date: %s" % (
        pkg_ver, dc_title or "【缺失】", dc_lang or "【缺失】", dc_creator or "（无）",
        (dc_date or "【缺失】") + ("" if valid_date_str(dc_date) else "【日期缺失或非法】")))

    # spine toc / NCX manifest 一致性
    sm = re.search(r"<spine\b[^>]*>", opf_text)
    spine_tag_attrs = parse_attrs(sm.group(0)) if sm else {}
    spine_toc_attr = spine_tag_attrs.get("toc", "")
    ncx_item_ids = [iid for iid, it in items.items() if it["href"].lower().endswith(".ncx") or it["media-type"] == "application/x-dtbncx+xml"]
    ncx_id_in_manifest = (spine_toc_attr in items) if spine_toc_attr else False
    print("  spine toc 属性: %s   manifest 中 NCX 项: %s   spine toc 指向有效 manifest id: %s" % (
        spine_toc_attr or "【未设置】", ("有（" + ", ".join(ncx_item_ids) + "）") if ncx_item_ids else "【无】",
        ("是" if ncx_id_in_manifest else ("未设置 toc" if not spine_toc_attr else "【否：toc 指向不存在的 id】"))))

    # 封面检查
    meta_cover_m = re.search(r'<meta\b[^>]*name="cover"[^>]*>', opf_text, re.I)
    if not meta_cover_m:
        meta_cover_m = next((re.search(r"<meta\b[^>]*>", tag) and tag
                             for tag in re.findall(r"<meta\b[^>]*>", opf_text)
                             if parse_attrs(tag).get("name") == "cover"), None)
    meta_cover_content = ""
    if meta_cover_m:
        tag_s = meta_cover_m if isinstance(meta_cover_m, str) else meta_cover_m.group(0)
        meta_cover_content = parse_attrs(tag_s).get("content", "")
    cover_image_props_ids = [iid for iid, it in items.items() if "cover-image" in it["properties"].split()]
    meta_cover_ok = bool(meta_cover_content and meta_cover_content in items and
                         res(items[meta_cover_content]["href"]) in names_set)
    first_body_raw = z.read(htmls[0]).decode("utf-8", "replace") if htmls and htmls[0] in names_set else ""
    first_spine_has_img = bool(re.search(r"<img\b|<svg\b|<image\b", body_of(first_body_raw), re.I))
    all_bodies_raw = {h: z.read(h).decode("utf-8", "replace") for h in htmls if h in names_set}
    b64_imgs_total = sum(len(re.findall(r'src=["\']data:image/', s, re.I)) for s in all_bodies_raw.values())
    img_tags_total = sum(len(re.findall(r"<img\b", body_of(s), re.I)) + len(re.findall(r"<image\b", body_of(s), re.I))
                         for s in all_bodies_raw.values())
    cover_img_kind = "独立文件或SVG"
    if first_body_raw and "data:image/" in body_of(first_body_raw):
        cover_img_kind = "【封面图 base64 内嵌】"
    cover_needs_weread = (not meta_cover_ok) or (not first_spine_has_img) or (cover_img_kind != "独立文件或SVG")
    print("  封面: meta name=cover → %s（%s）   cover-image 属性项: %s   spine 首个 HTML 含图: %s   %s%s" % (
        meta_cover_content or "【未设置】", "有效" if meta_cover_ok else ("无对应文件/无此 meta" if not meta_cover_content else "【指向无效】"),
        cover_image_props_ids or ("无（构建会自动补）" if pkg_ver.startswith("3") else "EPUB2无需"),
        "是" if first_spine_has_img else "否", cover_img_kind,
        "" if (cover_image_props_ids or not pkg_ver.startswith("3")) else ""))

    # 独立图片文件数（包内）
    standalone_imgs = [n for n in names if n.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"))]

    # ---- 读取正文 bodies（非 nav） ----
    guide_toc_zps = set()
    gm = re.search(r"<guide\b.*?</guide>", opf_text, re.S)
    if gm:
        for rm in re.finditer(r"<reference\b[^>]*>", gm.group(0)):
            ra = parse_attrs(rm.group(0))
            if ra.get("type") == "toc" and ra.get("href"):
                guide_toc_zps.add(res(ra["href"]))

    print("\n[3] 文字与段落")
    bodies = {}
    for h in htmls:
        if h in names_set:
            bodies[h] = body_of(z.read(h).decode("utf-8"))
    total = sum(len(text_of(b)) for b in bodies.values())
    print("  全书字数: %d%s" % (total, ("（另有 %d 个 nav 导航文件未计入正文统计）" % len(nav_in_spine)) if nav_in_spine else ""))

    toc_pages = [h for h, b in bodies.items() if looks_like_toc_page(h, b, guide_toc_zps)]
    non_toc_bodies = {h: b for h, b in bodies.items() if h not in toc_pages}

    allp = []
    for h, b in bodies.items():
        for i, t in enumerate(extract_paragraph_texts(b)):
            if len(t) >= 16:
                allp.append((t, h, i))
    grp = defaultdict(list)
    for t, h, i in allp:
        grp[t].append((h, i))
    dup_para = {k: v for k, v in grp.items() if len(v) > 1}
    print("  段落完全重复: %d 组" % len(dup_para))
    for k, v in list(dup_para.items())[:8]:
        print("    x%d [%d字] %s ...  位置: %s" % (len(v), len(k), k[:40], [posixpath.basename(x[0]) for x in v][:4]))

    self_dup = 0
    for t, h, i in allp:
        if len(t) < 60:
            continue
        seen = {}
        for p in range(len(t) - 19):
            g = t[p:p + 20]
            if g in seen and p - seen[g] >= 20:
                self_dup += 1
                break
            seen[g] = p
    print("  段内自我重复: %d 段（若为引文与点评重引原文，属正常）" % self_dup)

    lens = [len(t) for t, _, _ in allp]
    if lens:
        print("  段落数: %d   最长: %d   >600字: %d   >1000字: %d   平均: %d"
              % (len(lens), max(lens), sum(1 for x in lens if x > 600),
                 sum(1 for x in lens if x > 1000), sum(lens) // len(lens)))

    print("  图片: 正文 <img>/<image> 引用 %d 处   内嵌 base64 图片 %d 张   包内独立图片文件 %d 张" % (
        img_tags_total, b64_imgs_total, len(standalone_imgs)))

    # 先定位 NCX 以辅助判断章节标题层级
    ncx_path = None
    for iid, it in items.items():
        if it["href"].lower().endswith(".ncx"):
            ncx_path = res(it["href"])
            break
    if not ncx_path and ncx_item_ids:
        ncx_path = res(items[ncx_item_ids[0]]["href"])

    ncx_labels, ncx_digits = [], []
    if ncx_path and ncx_path in names_set:
        ncx_txt = z.read(ncx_path).decode("utf-8", "replace")
        ncx_labels = re.findall(r"<navLabel>\s*<text>(.*?)</text>", ncx_txt, re.S)
        ncx_digits = [l for l in ncx_labels if re.fullmatch(r"\d+|[一二三四五六七八九十]+", l.strip())]

    print("\n[4] 章节结构")
    h_level_counts = Counter()
    for b in non_toc_bodies.values():
        for lv in ("h1", "h2", "h3"):
            h_level_counts[lv] += len(re.findall(r"<" + lv + r"\b", b))

    non_cover_files = [h for h, b in non_toc_bodies.items()
                       if not (text_of(b) == "" and re.search(r"<img\b|<svg\b", b))]
    cand_counts = {}
    for lv in ("h1", "h2", "h3"):
        cnt = 0
        for h in non_cover_files:
            for m in re.finditer(r"<" + lv + r"\b[^>]*>(.*?)</" + lv + ">", non_toc_bodies[h], re.S | re.I):
                if heading_text(m.group(1)):
                    cnt += 1
                    break
        cand_counts[lv] = cnt

    merge_tag = "h1"
    if ncx_labels and len(ncx_labels) >= 3:
        best = min(("h1", "h2", "h3"), key=lambda lv: abs(cand_counts[lv] - len(ncx_labels)))
        if abs(cand_counts[best] - len(ncx_labels)) <= abs(cand_counts["h1"] - len(ncx_labels)) and cand_counts[best] >= 3:
            merge_tag = best
    elif cand_counts["h1"] < 3 and h_level_counts["h3"] >= 3:
        merge_tag = "h3"
    elif cand_counts["h1"] < 3 and h_level_counts["h2"] >= 3:
        merge_tag = "h2"

    chapter_heads = []
    for h, b in non_toc_bodies.items():
        for m in re.finditer(r"<" + merge_tag + r"\b[^>]*>(.*?)</" + merge_tag + ">", b, re.S | re.I):
            title = text_of(m.group(1)).strip()
            if not title or is_toc_title(title):
                continue
            prefix_raw = b[:m.start()]
            head_blank = (len(text_of(prefix_raw)) == 0 and
                          not re.search(r"<img\b|<image\b|<svg\b", prefix_raw, re.I))
            chapter_heads.append((h, title, head_blank))

    print("  章标题层级判定: %s（有效章标题 %d 个；h1/h2/h3 计数 = %d/%d/%d；非目录文件 %d）" % (
        merge_tag, len(chapter_heads), h_level_counts["h1"], h_level_counts["h2"], h_level_counts["h3"],
        len(non_toc_bodies)))
    if toc_pages:
        print("  识别出的目录页（标题不计入埋标题误判）: %s" % [posixpath.basename(x) for x in toc_pages])
    buried = [x for x in chapter_heads if not x[2]]
    for h, title, ok in chapter_heads[:20]:
        print("    %-30s %s  %s" % (posixpath.basename(h), title[:16], "章首" if ok else "★埋在文件中间"))
    if len(chapter_heads) > 20:
        print("    ...共 %d 个" % len(chapter_heads))

    need_merge = bool(buried) or (len(non_cover_files) > max(1, len(chapter_heads)) * 1.5 and len(chapter_heads) > 0)
    print("  是否需要并章: %s" % ("是" if need_merge else "否"))

    print("\n[5] 目录（NCX 与 EPUB3 nav）")
    ch_for_ratio = max(1, len(chapter_heads))
    if ncx_path and ncx_path in names_set:
        print("  NCX 文件: %s   条目数: %d   纯数字条目: %d（占 %.0f%%）"
              % (ncx_path, len(ncx_labels), len(ncx_digits), 100.0 * len(ncx_digits) / max(1, len(ncx_labels))))
        print("  条目/章节比: %.1f（>3 说明目录被切块污染）" % (len(ncx_labels) / ch_for_ratio))
    else:
        print("  目录（NCX）: 缺失或未在 zip 内")
    nav_items_present = [it["href"] for it in items.values() if "nav" in it["properties"].split()]
    if pkg_ver.startswith("3"):
        print("  EPUB3 nav（properties=\"nav\"）: %s" % (nav_items_present or "【缺失】"))

    print("\n[6] 隐患")
    hidden = []
    for n in names:
        if n.lower().endswith((".html", ".xhtml", ".css")):
            raw = z.read(n).decode("utf-8", "replace")
            if re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", raw, re.I):
                hidden.append(n)
    print("  含隐藏层（display:none / visibility:hidden）: %s（若为已废弃 nav CSS 可由构建自动清理）" % (hidden or "无"))

    broken = []
    for n in htmls + ([res(nav_items_present[0])] if nav_items_present and res(nav_items_present[0]) in names_set and res(nav_items_present[0]) not in htmls else []):
        if n not in names_set:
            continue
        raw = z.read(n).decode("utf-8")
        for h in re.findall(r'href="([^"]+)"', raw) + re.findall(r'src="([^"]+)"', raw):
            if not h or h.startswith(("http", "mailto:", "data:")):
                continue
            t = h.split("#")[0]
            if not t:
                continue
            p = posixpath.normpath(posixpath.join(posixpath.dirname(n), unquote(t)))
            if p not in names_set:
                broken.append((posixpath.basename(n), h))
    if ncx_path and ncx_path in names_set:
        ncx_txt = z.read(ncx_path).decode("utf-8", "replace")
        for src_h in re.findall(r'<content\b[^>]*src="([^"]+)"', ncx_txt):
            p = posixpath.normpath(posixpath.join(posixpath.dirname(ncx_path), unquote(src_h.split("#")[0])))
            if p not in names_set:
                broken.append(("NCX", src_h))
    print("  失效链接（含 HTML/nav/NCX src）: %d %s" % (len(broken), broken[:5]))

    print("\n[7] 建议动作")
    acts = []
    if lens and max(lens) > 600:
        acts.append("--split-long 600 --target 450  （拆长段，消除微信读书按段分页重复）")
    if need_merge:
        acts.append("--merge-heading %s  （按 %s 标题把碎文件并回整章，并自动拆分封面/版权前置页）" % (merge_tag, merge_tag))

    need_toc_fix = (not (ncx_path and ncx_path in names_set)) or (not ncx_id_in_manifest) or (not spine_toc_attr) or \
                   (ncx_digits and len(ncx_digits) > max(3, len(ncx_labels) // 3)) or (pkg_ver.startswith("3") and not nav_items_present)
    if need_toc_fix:
        acts.append("--rebuild-toc  （重建并正确登记 NCX，同步 EPUB3 nav.xhtml）")

    nav_mixed = bool(nav_in_spine)
    meta_bad = not dc_title or not dc_lang
    if b64_imgs_total > 0 or cover_needs_weread or nav_mixed:
        acts.append("--weread  （微信读书兼容一键加固：封面独立页+四重登记、base64 图转独立文件、剔除重复目录并同步 NCX/nav、平铺 OEBPS 路径、换新 UUID 防旧缓存）")

    mixed_toc_files = [h for h, b in bodies.items() if h not in toc_pages and has_inline_toc_in_mixed_page(b)]
    if toc_pages and not (b64_imgs_total > 0 or cover_needs_weread or nav_mixed):
        names_csv = ",".join(posixpath.basename(t) for t in toc_pages[:4])
        acts.append("--drop %s  （纯目录页；确认多余再执行，或用 --drop-toc 自动识别，剔除字数单独列出）" % names_csv)
    if mixed_toc_files:
        acts.append("--drop-toc  （文件混有内嵌目录块与非目录文字如版权页：只摘内嵌目录块、保留版权页并重建目录）")

    if not dc_title:
        acts.append('--title "按版权页填写书名"  （原书 dc:title 缺失）')
    if not dc_lang:
        acts.append("--language zh-CN  （原书 dc:language 缺失；构建也会自动补）")
    if not valid_date_str(dc_date):
        acts.append("--fix-date YYYY-MM-DD  （从版权页版次取，如 2026-01-01）")

    # 去重并保持顺序（--weread 已含目录重建与 drop-toc，避免重复列出内置项）
    has_weread = any(x.startswith("--weread") for x in acts)
    seen_a = set()
    uniq_acts = []
    for x in acts:
        k = x.split()[0]
        if has_weread and k in ("--rebuild-toc", "--drop-toc"):
            continue
        if k in seen_a and k.startswith("--"):
            continue
        seen_a.add(k)
        uniq_acts.append(x)

    if uniq_acts:
        print("  以下参数可在同一次 epub_build.py 命令中组合使用：")
        for a_s in uniq_acts:
            print("    " + a_s)
        if any(x.startswith("--weread") for x in uniq_acts):
            print("  提示：--weread 已内置目录重建与 --drop-toc，可与其余拆段/并章/元数据参数直接组合。")
            print("        若希望保留原 UUID/不并章/保留内嵌目录，可单独用 --drop-toc --extract-images --keep-inline-toc 等细粒度参数。")
    else:
        print("  结构正常，未发现问题")

    if dup_para:
        print("  人工确认重复段落：核对上下文是否为原文引用/套语（原书合法的重复引用按铁律保留，不为凑 0 删字）")
    print()


def extract_paragraph_texts(b, html_open="<html>"):
    """用 DOM 提取真实段落文本：<p>、不含子 <p> 的叶子 <blockquote>，以及各级标题文本；按整段去空白计长，不受源码换行影响。"""
    decls = {}
    for m in re.finditer(r'xmlns:([A-Za-z0-9_-]+)\s*=\s*"([^"]+)"', html_open or ""):
        decls[m.group(1)] = m.group(2)
    decls.setdefault("epub", "http://www.idpf.org/2007/ops")
    decls.setdefault("xlink", "http://www.w3.org/1999/xlink")
    ns_str = " ".join('xmlns:%s="%s"' % (k, v) for k, v in decls.items())
    try:
        root = ET.fromstring("<body %s>%s</body>" % (ns_str, b))
    except ET.ParseError:
        # 非良构文件兜底：退回按 </p> 切分（不按源码 \n 切碎）
        parts = re.split(r"</p\s*>|</blockquote\s*>|</h[1-6]\s*>", b, flags=re.I)
        return [re.sub(r"\s+", "", html.unescape(re.sub(r"<[^>]+>", "", p))) for p in parts
                if re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", p))]
    out = []
    for el in root.iter():
        ln = el.tag.lower() if isinstance(el.tag, str) else ""
        if ln == "p":
            t = re.sub(r"\s+", "", "".join(el.itertext()).replace("\u00a0", " "))
            if t:
                out.append(t)
        elif ln == "blockquote" and not any(isinstance(d.tag, str) and d.tag.lower() == "p" for d in el.iter() if d is not el):
            t = re.sub(r"\s+", "", "".join(el.itertext()).replace("\u00a0", " "))
            if t:
                out.append(t)
        elif ln in ("h1", "h2", "h3", "h4", "h5", "h6"):
            t = re.sub(r"\s+", "", "".join(el.itertext()).replace("\u00a0", " "))
            if t:
                out.append(t)
    return out


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    try:
        main(sys.argv[1])
    except BrokenPipeError:
        sys.exit(0)
