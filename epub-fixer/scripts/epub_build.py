#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EPUB 重排与微信读书兼容修复：合并碎章 / 拆长段 / 重建目录 / 剔除页面 / 封面保留 / base64 图片落地。

用法：
    python epub_build.py in.epub out.epub [选项]

常用选项（全部可自由组合，--drop 在并章与不并章模式下都生效）：
    --merge-heading h1|h2|h3 按该级标题把碎片文件并回整章（默认 h1）
    --no-merge              不并章，只做拆段/删页/封面与目录整理
    --split-long 600        拆掉超过 600 字的段落（0=不拆，默认 0）
    --target 450            拆段目标长度（默认 450）
    --rebuild-toc           重建 NCX（脚本始终按最终章节重建 NCX 以保证链接有效；此参数兼容保留）
    --drop a.html,b.html    剔除指定文件（按文件名或 href 匹配，剔除字数不计入正文校验）
    --drop-toc              自动识别并剔除多余/内嵌重复目录页（封面、版权页不动；重建 NCX 与 nav.xhtml）
    --keep-inline-toc       与 --drop-toc 搭配时保留内嵌目录页为独立一章（链接自动重定向）
    --fix-date 2023-02-01   修正或插入 dc:date
    --title 书名            设置或补全 dc:title（缺失时插入）
    --creator 作者          设置或补全 dc:creator
    --language zh-CN        设置或补全 dc:language（原本缺失时默认补 zh-CN）
    --extract-images        把 HTML 内嵌的 data:image base64 图片提取为独立图片文件并登记 manifest
    --flat                  所有生成 HTML 平铺到 OPF 同级目录（消除 ../ 解析差异，自动改写 CSS/图片路径）
    --refresh-id            更换 dc:identifier 为新 UUID 并刷新 dcterms:modified（规避阅读器旧缓存）
    --cover-jpg             封面图转 RGB JPEG（需本机装有 Pillow；未安装时保留原格式并提示，不中断）
    --no-cover              不单独提取封面页（默认自动识别并保留封面）
    --weread                微信读书兼容预设 = --extract-images --flat --refresh-id --drop-toc + 封面四重登记；
                            可叠加 --merge-heading、--no-merge、--split-long、--fix-date、--title 等。

铁律保障：
- mimetype 第一个条目且 ZIP_STORED；拒绝 dst 与 src 相同。
- 正文一字不增删改：DOM 平衡切分 + 句末拆段；自检字数序列全等、XML 全部良构、链接 0 失效，否则退出非零且不交付。
"""
import argparse
import base64
import datetime
import hashlib
import html
import io
import os
import posixpath
import re
import sys
import uuid
import zipfile
import xml.etree.ElementTree as ET
from urllib.parse import unquote

TERM = "。！？…"
CLOSERS = "”’』」）】》"
VOID = {"br", "img", "hr", "wbr", "area", "base", "col", "embed", "input",
        "link", "meta", "param", "source", "track"}
INLINE = {"span", "a", "sup", "sub", "small", "b", "i", "em", "u", "strong",
          "cite", "code", "font", "big", "s", "strike", "abbr", "q", "tt"}

XHTML_NS = "http://www.w3.org/1999/xhtml"
EPUB_NS = "http://www.idpf.org/2007/ops"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("epub", EPUB_NS)
ET.register_namespace("xlink", XLINK_NS)


# ---------- 拆段与文本核心算法（与原脚本保持一致） ----------

def plain_len(s):
    return len(re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", html.unescape(s))))


def scan_cuts(inner):
    """返回句末标点后的切点：[(位置, 需补的闭合标签, 新段要重开标签)]"""
    cuts, stack = [], []
    i, n = 0, len(inner)
    while i < n:
        c = inner[i]
        if c == "<":
            j = inner.find(">", i)
            if j < 0:
                break
            tag = inner[i:j + 1]
            mm = re.match(r"</?\s*([a-zA-Z0-9:_-]+)", tag)
            nm = mm.group(1).lower() if mm else ""
            if tag.startswith("</"):
                for k in range(len(stack) - 1, -1, -1):
                    if stack[k][0] == nm:
                        del stack[k:]
                        break
            elif not tag.endswith("/>") and nm not in VOID:
                stack.append((nm, tag))
            i = j + 1
            continue
        if c in TERM and all(s[0] in INLINE for s in stack):
            while i < n and inner[i] in TERM:
                i += 1
            while i < n and inner[i] in CLOSERS:
                i += 1
            cuts.append((i, "".join("</%s>" % s[0] for s in reversed(stack)),
                         "".join(s[1] for s in stack)))
            continue
        i += 1
    return cuts


def split_pieces(inner, target=450):
    """按句末切点把一段话切成若干 ~target 字的小段；切不动返回 None。"""
    cuts = scan_cuts(inner)
    if not cuts:
        return None
    total = plain_len(inner)
    lens = [plain_len(inner[:c[0]]) for c in cuts]
    picked, last_i, boundary = [], -1, target
    while boundary < total - 60:
        cand = [(abs(lens[i] - boundary), i) for i in range(last_i + 1, len(cuts))
                if lens[i] < total - 60]
        if not cand:
            break
        i = min(cand)[1]
        picked.append(i)
        last_i = i
        boundary = lens[i] + target
    if not picked:
        return None
    pieces, prev, prefix = [], 0, ""
    for i in picked:
        pos, close, reopen = cuts[i]
        pieces.append(prefix + inner[prev:pos] + close)
        prefix, prev = reopen, pos
    pieces.append(prefix + inner[prev:])
    return pieces if len(pieces) > 1 else None


def split_long(raw, threshold=600, target=450):
    """DOM 版拆长段：只切真实 <p> 元素与不含子 <p> 的叶子 <blockquote>，空标签 <p/> 不会误吞后文。
    切点仍只用句末标点（scan_cuts/split_pieces 原算法），字序与标点完全不变，id 只保留在首段。
    """
    m = re.search(r"<body\b[^>]*>", raw, re.I)
    e = raw.rfind("</body>")
    if not m or e < 0:
        return raw, [0, 0]
    prefix, inner_html, suffix = raw[:m.end()], raw[m.end():e], raw[e:]
    hm = re.search(r"<html\b[^>]*>", raw, re.I)
    html_open = hm.group(0) if hm else "<html>"
    try:
        root = parse_fragment(inner_html, html_open)
    except ValueError:
        return raw, [0, 0]

    parent_map = {id(c): p for p in root.iter() for c in list(p)}
    targets = []
    for el in root.iter():
        ln = local_name(el.tag)
        if ln == "p":
            targets.append(el)
        elif ln == "blockquote" and not any(local_name(d.tag) == "p" for d in el.iter() if d is not el):
            targets.append(el)

    stat = [0, 0]
    replacements = []  # (parent, old_el, new_elements_list, tail)
    for el in targets:
        inner_xml = serialize_children(el)
        if plain_len(inner_xml) <= threshold:
            continue
        pieces = split_pieces(inner_xml, target)
        if not pieces or len(pieces) <= 1:
            continue
        parent = parent_map.get(id(el))
        if parent is None:
            continue
        new_elems = []
        for k, seg in enumerate(pieces):
            ne = ET.Element(el.tag, {k2: v2 for k2, v2 in el.attrib.items() if k2 != "id"})
            if k == 0 and "id" in el.attrib:
                ne.set("id", el.attrib["id"])
            sub = parse_fragment(seg, html_open)
            ne.text = sub.text
            for c in list(sub):
                ne.append(c)
            new_elems.append(ne)
        replacements.append((parent, el, new_elems, el.tail))
        stat[0] += 1
        stat[1] += len(new_elems)

    for parent, old_el, new_elems, tail in replacements:
        children = list(parent)
        idx = next((i for i, c in enumerate(children) if id(c) == id(old_el)), None)
        if idx is None:
            continue
        parent.remove(old_el)
        for offset, ne in enumerate(new_elems):
            parent.insert(idx + offset, ne)
        new_elems[-1].tail = tail

    new_inner = serialize_children(root)
    return prefix + new_inner + suffix, stat


def body_of(raw):
    m = re.search(r"<body[^>]*>", raw)
    e = raw.rfind("</body>")
    if not m or e < 0:
        return 0, len(raw)
    return m.end(), e


def text_of(s):
    s = re.sub(r"<br[^>]*>", "", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", "", html.unescape(s).replace("\u00a0", " "))


# ---------- DOM 与路径辅助 ----------

def parse_attrs(tag):
    """按属性名解析标签属性，兼容双/单引号与任意属性顺序。"""
    out = {}
    for m in re.finditer(r'([A-Za-z_:][\w:.-]*)\s*=\s*("([^"]*)"|\'([^\']*)\')', tag):
        val = m.group(3) if m.group(3) is not None else m.group(4)
        out[m.group(1).lower()] = html.unescape(val)
    return out


def local_name(tag):
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def znorm(p):
    p = posixpath.normpath(p.replace("\\", "/"))
    return p[2:] if p.startswith("./") else p


def pos_join(base, rel):
    if not base:
        return znorm(rel)
    return znorm(posixpath.join(base, rel))


def rel_href(from_dir, to_path):
    return posixpath.relpath(to_path, from_dir if from_dir else ".")


def split_doc(raw):
    m = re.search(r"<body\b[^>]*>", raw, re.I)
    e = raw.rfind("</body>")
    if not m or e < 0:
        return "<html><body>", raw, "\n</body>\n</html>\n", "<html>"
    hm = re.search(r"<html\b[^>]*>", raw, re.I)
    return raw[:m.end()], raw[m.end():e], raw[e:], (hm.group(0) if hm else "<html>")


def suffix_or_default(suffix):
    return suffix if suffix and "</body>" in suffix else "\n</body>\n</html>\n"


def heading_label(inner_html):
    s = re.sub(r"<br\s*/?>", " ", inner_html, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def parse_fragment(inner, html_open_tag):
    """把 body 内部 HTML 解析为 XML DOM（只声明前缀命名空间，不设默认 xmlns，避免序列化时给每个标签多写 xmlns）。"""
    decls = {}
    for m in re.finditer(r'xmlns:([A-Za-z0-9_-]+)\s*=\s*"([^"]+)"', html_open_tag or ""):
        decls[m.group(1)] = m.group(2)
    decls.setdefault("epub", EPUB_NS)
    decls.setdefault("xlink", XLINK_NS)
    ns_str = " ".join('xmlns:%s="%s"' % (k, v) for k, v in decls.items())
    try:
        return ET.fromstring("<body %s>%s</body>" % (ns_str, inner))
    except ET.ParseError as ex:
        raise ValueError("正文 XML 非良构（请先修复标签闭合/实体转义再重排）: %s" % ex)


def serialize_children(parent):
    s = html.escape(parent.text, quote=False) if parent.text else ""
    return s + "".join(ET.tostring(c, encoding="unicode") for c in list(parent))


def piece_html(piece):
    return serialize_children(piece)


def clone_shallow(elem, kept_id_elems):
    attrs = dict(elem.attrib)
    if elem in kept_id_elems:
        attrs.pop("id", None)
    else:
        kept_id_elems.add(elem)
    return ET.Element(elem.tag, attrs)


def split_dom_pieces(parent, htags, kept_id_elems):
    """在 DOM 上按标题标签切分，返回若干临时 __piece__ 元素（每个片段标签闭合平衡）。"""
    out_pieces = []
    cur = ET.Element("__piece__")
    cur.text = parent.text

    def has_content():
        return len(cur) > 0 or bool(cur.text and cur.text.strip())

    for child in list(parent):
        if local_name(child.tag) in htags:
            if has_content():
                out_pieces.append(cur)
            cur = ET.Element("__piece__")
            cur.append(child)
            continue
        has_heading_inside = any(local_name(d.tag) in htags for d in child.iter() if d is not child)
        if not has_heading_inside:
            cur.append(child)
        else:
            sub_pieces = split_dom_pieces(child, htags, kept_id_elems)
            for idx, sp in enumerate(sub_pieces):
                if idx > 0:
                    if has_content():
                        out_pieces.append(cur)
                    cur = ET.Element("__piece__")
                w = clone_shallow(child, kept_id_elems)
                w.text = sp.text
                for gc in list(sp):
                    w.append(gc)
                w.tail = child.tail if idx == len(sub_pieces) - 1 else None
                cur.append(w)
    if has_content():
        out_pieces.append(cur)
    return [p for p in out_pieces if len(p) > 0 or (p.text and p.text.strip())]


def starts_with_heading(piece, htags):
    cur = next((c for c in piece if isinstance(c.tag, str)), None)
    while cur is not None:
        if local_name(cur.tag) in htags:
            return True
        cur = next((c for c in cur if isinstance(c.tag, str)), None)
    return False


def remove_elements_preserve_tails(parent, remove_ids):
    children = list(parent)
    new_children = []
    for ch in children:
        if id(ch) in remove_ids:
            if ch.tail:
                if new_children:
                    new_children[-1].tail = (new_children[-1].tail or "") + ch.tail
                else:
                    parent.text = (parent.text or "") + ch.tail
        else:
            new_children.append(ch)
    for ch in list(parent):
        parent.remove(ch)
    for ch in new_children:
        parent.append(ch)


def norm_compact(s):
    return re.sub(r"\s+", "", s or "").lower()


def is_toc_title(s):
    return norm_compact(s) in ("目录", "目录页", "tableofcontents", "contents")


# ---------- 封面与目录检测 ----------

def cover_block_in(root):
    pm = {id(c): p for p in root.iter() for c in list(p)}
    for el in root.iter():
        if el is root:
            continue
        if local_name(el.tag) not in ("div", "section", "figure"):
            continue
        cls_tokens = set((el.attrib.get("class") or "").split())
        ep_type = el.attrib.get("{%s}type" % EPUB_NS, "")
        has_img = any(local_name(d.tag) in ("img", "svg", "image") for d in el.iter())
        if not has_img:
            continue
        if cls_tokens & {"cover-page", "cover", "titlepage", "title-page", "coverpage"} or ep_type == "cover":
            return el, pm.get(id(el))
    return None, None


def toc_heading_elem(root):
    pm = {id(c): p for p in root.iter() for c in list(p)}
    for el in root.iter():
        ln = local_name(el.tag)
        if ln not in ("h1", "h2", "div"):
            continue
        txt = "".join(el.itertext())
        cls = el.attrib.get("class", "") or ""
        if ln in ("h1", "h2") and is_toc_title(txt):
            return el, pm.get(id(el))
        if ln == "div" and ("toc-title" in cls.split() or "sgc-toc-title" in cls.split()):
            return el, pm.get(id(el))
    return None, None


def extract_inline_toc(root):
    """从 body DOM 中摘除内嵌目录块；返回 (removed_html, ok)。"""
    h, parent = toc_heading_elem(root)
    if h is None or parent is None:
        return "", False
    children = list(parent)
    idx_h = next((i for i, c in enumerate(children) if id(c) == id(h)), None)
    if idx_h is None:
        return "", False

    start = idx_h
    if start > 0:
        prev = children[start - 1]
        if "page-break" in (prev.attrib.get("class", "") or "") and "目录" in "".join(prev.itertext()):
            start -= 1

    end = idx_h + 1
    while end < len(children):
        c = children[end]
        ln = local_name(c.tag)
        cls = c.attrib.get("class", "") or ""
        if ln == "h1":
            break
        if ln == "div" and "page-break" in cls and "正文" in "".join(c.itertext()):
            end += 1
            break
        end += 1

    span = children[start:end]
    span_html = "".join(ET.tostring(c, encoding="unicode") for c in span)
    n_a = len(re.findall(r"<a\b", span_html))
    has_toc_cls = ("toc-h" in span_html or "sgc-toc" in span_html)
    if (n_a < 2 and not has_toc_cls) or len(text_of(span_html)) > 15000:
        return "", False
    remove_elements_preserve_tails(parent, {id(c) for c in span})
    return span_html, True


# ---------- 资源与链接改写 ----------

def is_external(h):
    return not h or h.startswith(("http:", "https:", "mailto:", "data:", "tel:", "javascript:"))


def target_zip_path(href_path, src_dir):
    u = unquote(href_path)
    if u.startswith("/"):
        return znorm(u.lstrip("/"))
    return znorm(posixpath.join(src_dir, u))


def replace_attr_in_tag(tag, attr_name, new_val):
    esc = html.escape(new_val, quote=True)
    pat = r'(\b' + re.escape(attr_name) + r'\s*=\s*")([^"]*)(")'
    if re.search(pat, tag, re.I):
        return re.sub(pat, lambda m: m.group(1) + esc + m.group(3), tag, count=1, flags=re.I)
    pat2 = r"(\b" + re.escape(attr_name) + r"\s*=\s*')([^']*)(')"
    if re.search(pat2, tag, re.I):
        return re.sub(pat2, lambda m: m.group(1) + esc + m.group(3), tag, count=1, flags=re.I)
    return tag


def rewrite_head_refs(head_str, src_dir, new_out_zp):
    """改写 head 内 <link href> 与 <script src> 相对路径，使文件移动/平铺后仍指向原资源。"""
    out_dir = posixpath.dirname(new_out_zp)

    def repl_link(m):
        tag = m.group(0)
        href = parse_attrs(tag).get("href", "")
        if is_external(href) or href.startswith("#"):
            return tag
        t = target_zip_path(href.split("#")[0], src_dir)
        return replace_attr_in_tag(tag, "href", rel_href(out_dir, t))

    def repl_script(m):
        tag = m.group(0)
        src = parse_attrs(tag).get("src", "")
        if is_external(src):
            return tag
        t = target_zip_path(src, src_dir)
        return replace_attr_in_tag(tag, "src", rel_href(out_dir, t))

    head_str = re.sub(r"<link\b[^>]*>", repl_link, head_str, flags=re.I)
    head_str = re.sub(r"<script\b[^>]*\bsrc=[^>]*>", repl_script, head_str, flags=re.I)
    return head_str


def mime_ext(sub):
    sub = sub.lower().split(";")[0].strip()
    if sub in ("jpeg", "jpg"):
        return "jpg", "image/jpeg"
    if sub == "png":
        return "png", "image/png"
    if sub == "gif":
        return "gif", "image/gif"
    if sub == "webp":
        return "webp", "image/webp"
    if sub in ("svg", "svg+xml"):
        return "svg", "image/svg+xml"
    return sub, "image/" + sub


class Base64Store:
    """收集 base64 图片落盘、按内容哈希去重；记录每张唯一图片的期望 SHA256 供落包后复核。"""

    def __init__(self, base, zin_names):
        self.dir = pos_join(base, "Images")
        self.used_paths = set(zin_names)
        self.by_sha = {}
        self.items = {}  # zp -> (bytes, media_type, sha256)
        self.refs = 0

    def put(self, sub, b64data, prefer_cover=False):
        self.refs += 1
        data = base64.b64decode(b64data)
        sha = hashlib.sha256(data).hexdigest()
        if sha in self.by_sha:
            return self.by_sha[sha]
        ext, mt = mime_ext(sub)
        if prefer_cover and not any(posixpath.basename(p).startswith("cover.") for p in self.items):
            fname = "cover." + ext
            zp = pos_join(self.dir, fname)
            k = 1
            while zp in self.used_paths:
                k += 1
                zp = pos_join(self.dir, f"cover_{k}.{ext}")
        else:
            k = len(self.items) + 1
            while True:
                zp = pos_join(self.dir, f"img{k:03d}.{ext}")
                if zp not in self.used_paths:
                    break
                k += 1
        self.used_paths.add(zp)
        self.by_sha[sha] = zp
        self.items[zp] = (data, mt, sha)
        return zp


def rewrite_body_refs(html_str, src_dir, new_out_zp, b64store=None,
                      extract_b64=False, prefer_cover_b64=False,
                      old_html_map=None, known_names=None):
    """改写正文片段内的 <img>/<image>/<link> 资源路径与 <a> 内部链接到目标新文件。"""
    out_dir = posixpath.dirname(new_out_zp)
    old_html_map = old_html_map or {}
    known_names = known_names or set()

    def handle_src(tag, attr_name):
        val = parse_attrs(tag).get(attr_name, "")
        if not val:
            return tag
        if val.startswith("data:image/"):
            if not (extract_b64 and b64store is not None):
                return tag
            m = re.match(r"data:image/([^;]+);base64,(.*)$", val, re.S)
            if not m:
                return tag
            zp = b64store.put(m.group(1), m.group(2), prefer_cover=prefer_cover_b64)
            return replace_attr_in_tag(tag, attr_name, rel_href(out_dir, zp))
        if is_external(val):
            return tag
        path_part, _, frag = val.partition("#")
        if not path_part:
            return tag
        t = target_zip_path(path_part, src_dir)
        if t in known_names:
            return replace_attr_in_tag(tag, attr_name, rel_href(out_dir, t) + ("#" + frag if frag else ""))
        return tag

    def repl_image(m):
        tag = m.group(0)
        return handle_src(tag, "xlink:href" if "xlink:href" in parse_attrs(tag) else "href")

    def repl_a(m):
        tag = m.group(0)
        href = parse_attrs(tag).get("href", "")
        if is_external(href) or not href:
            return tag
        path_part, sep, frag = href.partition("#")
        if not path_part:
            return tag
        t_orig = target_zip_path(path_part, src_dir)
        t_new = old_html_map.get(t_orig, t_orig if t_orig in known_names else None)
        if t_new is None:
            return tag
        return replace_attr_in_tag(tag, "href", rel_href(out_dir, t_new) + ("#" + frag if sep else ""))

    html_str = re.sub(r"<img\b[^>]*>", lambda m: handle_src(m.group(0), "src"), html_str, flags=re.I)
    html_str = re.sub(r"<image\b[^>]*>", repl_image, html_str, flags=re.I)
    html_str = re.sub(r"<link\b[^>]*>", lambda m: (
        m.group(0) if is_external(parse_attrs(m.group(0)).get("href", "")) else
        (replace_attr_in_tag(m.group(0), "href", rel_href(out_dir, target_zip_path(parse_attrs(m.group(0))["href"], src_dir)))
         if target_zip_path(parse_attrs(m.group(0))["href"], src_dir) in known_names else m.group(0))), html_str, flags=re.I)
    html_str = re.sub(r"<a\b[^>]*\bhref=[^>]*>", repl_a, html_str, flags=re.I)
    return html_str


# ---------- OPF 元数据辅助 ----------

def set_dc(head, tag, value):
    val_esc = html.escape(value, quote=False)
    pat = r"(<dc:" + tag + r"\b[^>]*>)(.*?)(</dc:" + tag + r">)"
    if re.search(pat, head, re.S):
        return re.sub(pat, lambda m: m.group(1) + val_esc + m.group(3), head, count=1, flags=re.S)
    pat_sc = r"<dc:" + tag + r"\b[^>]*/>"
    if re.search(pat_sc, head):
        return re.sub(pat_sc, "<dc:%s>%s</dc:%s>" % (tag, val_esc, tag), head, count=1)
    if "</metadata>" in head:
        return head.replace("</metadata>", "    <dc:%s>%s</dc:%s>\n  </metadata>" % (tag, val_esc, tag), 1)
    return head


def set_meta_name(head, name, content):
    for m in re.finditer(r"<meta\b[^>]*>", head):
        if parse_attrs(m.group(0)).get("name") == name:
            new_t = '<meta name="%s" content="%s"/>' % (
                html.escape(name, quote=True), html.escape(content, quote=True))
            return head[:m.start()] + new_t + head[m.end():]
    if "</metadata>" in head:
        return head.replace("</metadata>", '    <meta name="%s" content="%s"/>\n  </metadata>'
                           % (html.escape(name, quote=True), html.escape(content, quote=True)), 1)
    return head


def set_dcterms_modified(head, ts):
    pat = r'(<meta\b[^>]*property="dcterms:modified"[^>]*>)(.*?)(</meta>)'
    if re.search(pat, head, re.S):
        return re.sub(pat, lambda m: m.group(1) + ts + m.group(3), head, count=1, flags=re.S)
    if "</metadata>" in head:
        return head.replace("</metadata>", '    <meta property="dcterms:modified">%s</meta>\n  </metadata>' % ts, 1)
    return head


def refresh_identifier(head, new_urn):
    """更新 unique-identifier 指向的 dc:identifier（或多个 identifier 中的首个），并保持 package 属性一致。"""
    pm = re.search(r"<package\b[^>]*>", head)
    pkg_attrs = parse_attrs(pm.group(0)) if pm else {}
    uid_id = pkg_attrs.get("unique-identifier", "")

    blocks = list(re.finditer(r"<dc:identifier\b([^>]*)>(.*?)</dc:identifier>", head, re.S))
    target_m = None
    for b in blocks:
        if uid_id and parse_attrs("<dc:identifier" + b.group(1) + ">").get("id") == uid_id:
            target_m = b
            break
    if target_m is None and blocks:
        target_m = blocks[0]

    if target_m is not None:
        open_full = "<dc:identifier" + target_m.group(1) + ">"
        a = parse_attrs(open_full)
        final_id = a.get("id") or (uid_id or "BookId")
        if "id" not in a:
            open_full = open_full[:-1] + ' id="%s">' % final_id
        new_block = open_full + html.escape(new_urn, quote=False) + "</dc:identifier>"
        head = head[:target_m.start()] + new_block + head[target_m.end():]
    else:
        final_id = uid_id or "BookId"
        new_block = '    <dc:identifier id="%s">%s</dc:identifier>\n' % (final_id, html.escape(new_urn, quote=False))
        head = head.replace("</metadata>", new_block + "  </metadata>", 1)

    pm2 = re.search(r"<package\b[^>]*>", head)
    if pm2:
        old_pkg = pm2.group(0)
        if "unique-identifier" in parse_attrs(old_pkg):
            new_pkg = re.sub(r'(unique-identifier\s*=\s*")([^"]*)(")',
                             lambda m: m.group(1) + final_id + m.group(3), old_pkg, count=1)
        else:
            new_pkg = old_pkg[:-1] + ' unique-identifier="%s">' % final_id
        head = head[:pm2.start()] + new_pkg + head[pm2.end():]
    return head


# ---------- 主流程 ----------

def main():
    ap = argparse.ArgumentParser(description="EPUB 重排与微信读书兼容修复（正文一字不增删改）")
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--merge-heading", default="h1")
    ap.add_argument("--no-merge", action="store_true")
    ap.add_argument("--split-long", type=int, default=0)
    ap.add_argument("--target", type=int, default=450)
    ap.add_argument("--rebuild-toc", action="store_true")
    ap.add_argument("--drop", default="")
    ap.add_argument("--drop-toc", action="store_true")
    ap.add_argument("--keep-inline-toc", action="store_true")
    ap.add_argument("--fix-date", default="")
    ap.add_argument("--title", default="")
    ap.add_argument("--creator", default="")
    ap.add_argument("--language", default="")
    ap.add_argument("--extract-images", action="store_true")
    ap.add_argument("--flat", action="store_true")
    ap.add_argument("--refresh-id", action="store_true")
    ap.add_argument("--cover-jpg", action="store_true")
    ap.add_argument("--no-cover", action="store_true")
    ap.add_argument("--weread", action="store_true")
    a = ap.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if a.weread:
        a.extract_images = True
        a.flat = True
        a.refresh_id = True
        a.drop_toc = True

    if os.path.abspath(a.src) == os.path.abspath(a.dst):
        sys.exit("拒绝覆盖输入原书：dst 与 src 相同，请换一个输出文件名")

    zin = zipfile.ZipFile(a.src)
    names = [i.filename for i in zin.infolist()]
    names_set = set(names)

    cxml = zin.read("META-INF/container.xml").decode("utf-8")
    opf_name = re.search(r'full-path="([^"]+)"', cxml).group(1)
    base = posixpath.dirname(opf_name)
    opf = zin.read(opf_name).decode("utf-8")

    def res(href):
        return pos_join(base, unquote(href).split("#")[0])

    pm = re.search(r"<package\b[^>]*>", opf)
    pkg_ver = parse_attrs(pm.group(0)).get("version", "2.0") if pm else "2.0"
    is_epub3 = pkg_ver.startswith("3")

    items_list = []
    items_by_id = {}
    for m in re.finditer(r"<item\b([^>]*?)(?:/>|>)", opf):
        tag_full = m.group(0)
        attrs = parse_attrs(tag_full)
        if "href" not in attrs:
            continue
        rec = {
            "id": attrs.get("id", ""),
            "href": attrs["href"],
            "media-type": attrs.get("media-type", ""),
            "properties": attrs.get("properties", ""),
        }
        items_list.append(rec)
        if rec["id"]:
            items_by_id[rec["id"]] = rec

    spine_itemrefs = []
    for m in re.finditer(r"<itemref\b[^>]*>", opf):
        at = parse_attrs(m.group(0))
        if "idref" in at:
            spine_itemrefs.append((at["idref"], at.get("linear", "yes").lower() == "no"))

    guide_toc_targets = set()
    gm0 = re.search(r"<guide\b.*?</guide>", opf, re.S)
    if gm0:
        for rm in re.finditer(r"<reference\b[^>]*>", gm0.group(0)):
            ra = parse_attrs(rm.group(0))
            if ra.get("type") == "toc" and ra.get("href"):
                guide_toc_targets.add(res(ra["href"]))

    nav_item = None
    nav_item_ids = set()
    for rec in items_list:
        if "nav" in set(rec["properties"].split()):
            nav_item_ids.add(rec["id"])
            if nav_item is None:
                nav_item = rec

    drop_tokens = [x.strip() for x in a.drop.split(",") if x.strip()]
    drop_full = set()
    for r in items_list:
        zp = res(r["href"])
        if posixpath.basename(zp) in drop_tokens or zp in drop_tokens or r["href"] in drop_tokens:
            drop_full.add(zp)
    for tok in drop_tokens:
        for zp in names:
            if zp.endswith((".html", ".xhtml", ".htm")) and (posixpath.basename(zp) == tok or zp == tok):
                drop_full.add(zp)

    # 读取 spine 正文（nav 文档不混入正文流，也不计入正文字数）
    kept = []
    dropped_info = []
    for iid, linear_no in spine_itemrefs:
        rec = items_by_id.get(iid)
        if rec is None:
            continue
        h = rec["href"]
        if not h.lower().endswith((".html", ".xhtml", ".htm")):
            continue
        zp = res(h)
        if iid in nav_item_ids:
            continue
        if zp in drop_full:
            if zp in names_set:
                raw = zin.read(zp).decode("utf-8", "replace")
                s, e = body_of(raw)
                dropped_info.append((posixpath.basename(zp), len(text_of(raw[s:e]))))
            continue
        if zp not in names_set:
            continue
        raw = zin.read(zp).decode("utf-8")
        prefix, inner, suffix, html_open = split_doc(raw)
        kept.append({"iid": iid, "zp": zp, "prefix": prefix, "inner": inner,
                     "suffix": suffix, "html_open": html_open})

    if not kept:
        sys.exit("没有可处理的正文文件（检查 container.xml / spine / --drop 参数）")

    # 自动剔除独立纯目录页（仅 --drop-toc / --weread 开启）
    if a.drop_toc:
        still = []
        for idx, k in enumerate(kept):
            bn = posixpath.basename(k["zp"]).lower()
            n_a = len(re.findall(r"<a\b", k["inner"]))
            inner_t = text_of(k["inner"])
            is_named = bn in ("toc.xhtml", "toc.html", "toc-en.html") or "sgc-toc-title" in k["inner"]
            is_guide = (k["zp"] in guide_toc_targets) and (idx <= 2 or idx >= len(kept) - 2)
            if (is_named or is_guide) and n_a >= 2 and len(inner_t) < 20000:
                dropped_info.append((posixpath.basename(k["zp"]), len(inner_t)))
            else:
                still.append(k)
        kept = still
        if not kept:
            sys.exit("剔除目录页后没有剩余正文文件，请检查 --drop-toc 判定")

    # ---- 封面提取 ----
    cover_info = None
    if not a.no_cover:
        for k in kept[:3]:
            try:
                root = parse_fragment(k["inner"], k["html_open"])
            except ValueError:
                continue
            el, parent = cover_block_in(root)
            if el is not None and parent is not None:
                cover_inner = ET.tostring(el, encoding="unicode")
                remove_elements_preserve_tails(parent, {id(el)})
                k["inner"] = serialize_children(root)
                cover_info = {"inner": cover_inner, "src_zp": k["zp"], "src_dir": posixpath.dirname(k["zp"]),
                              "prefix": k["prefix"], "suffix": k["suffix"]}
                break
        if cover_info is None:
            for idx, k in enumerate(kept[:2]):
                if text_of(k["inner"]) == "" and re.search(r"<img\b|<svg\b|<image\b", k["inner"], re.I):
                    cover_info = {"inner": k["inner"], "src_zp": k["zp"], "src_dir": posixpath.dirname(k["zp"]),
                                  "prefix": k["prefix"], "suffix": k["suffix"]}
                    kept.pop(idx)
                    break
        # 封面块移走后只剩空壳的文件不进入章节
        kept = [k for k in kept if text_of(k["inner"]) != "" or re.search(r"<img\b|<svg\b", k["inner"], re.I)]

    # ---- 内嵌目录块处理 ----
    if a.drop_toc and not a.keep_inline_toc:
        new_kept = []
        for k in kept:
            try:
                root = parse_fragment(k["inner"], k["html_open"])
            except ValueError:
                new_kept.append(k)
                continue
            removed_html, ok = extract_inline_toc(root)
            if ok:
                dlen = len(text_of(removed_html))
                if dlen > 0:
                    dropped_info.append(("内嵌目录块(" + posixpath.basename(k["zp"]) + ")", dlen))
                k = dict(k)
                k["inner"] = serialize_children(root)
                if text_of(k["inner"]) == "" and not re.search(r"<img\b|<svg\b", k["inner"], re.I):
                    continue
            new_kept.append(k)
        kept = new_kept

    if not kept and cover_info is None:
        sys.exit("整理封面与目录后没有剩余正文")

    b64store = Base64Store(base, names_set)

    orig_ext = ".html"
    if kept:
        orig_ext = ".xhtml" if kept[0]["zp"].lower().endswith(".xhtml") else ".html"
    ext = ".xhtml" if is_epub3 else orig_ext

    # ---- 分组：封面 / 前置页（无 h1） / 正章 ----
    htag = (a.merge_heading or "h1").lower()
    htags = {htag}
    kept_id_elems = set()
    front_groups = []
    chapter_groups = []

    if not a.no_merge:
        cur_ch = None
        cur_front = None
        for k in kept:
            src_dir = posixpath.dirname(k["zp"])
            try:
                root = parse_fragment(k["inner"], k["html_open"])
                pieces = split_dom_pieces(root, htags, kept_id_elems)
            except ValueError as ex:
                sys.exit(f"{k['zp']}: {ex}")
            for p in pieces:
                ph = piece_html(p)
                if text_of(ph) == "" and not re.search(r"<img\b|<svg\b", ph, re.I):
                    continue
                st_h = starts_with_heading(p, htags)
                unit = (ph, src_dir, k["zp"])
                if st_h:
                    cur_ch = {"src_zp": k["zp"], "src_dir": src_dir, "prefix": k["prefix"],
                              "suffix": k["suffix"], "parts": [unit]}
                    chapter_groups.append(cur_ch)
                    cur_front = None
                elif cur_ch is None:
                    if cur_front is None or cur_front["src_zp"] != k["zp"]:
                        cur_front = {"src_zp": k["zp"], "src_dir": src_dir, "prefix": k["prefix"],
                                     "suffix": k["suffix"], "parts": [unit]}
                        front_groups.append(cur_front)
                    else:
                        cur_front["parts"].append(unit)
                else:
                    cur_ch["parts"].append(unit)
    else:
        for k in kept:
            b_inner = k["inner"]
            if text_of(b_inner) == "" and not re.search(r"<img\b|<svg\b", b_inner, re.I):
                continue
            src_dir = posixpath.dirname(k["zp"])
            chapter_groups.append({"src_zp": k["zp"], "src_dir": src_dir, "prefix": k["prefix"],
                                  "suffix": k["suffix"], "parts": [(b_inner, src_dir, k["zp"])]})

    html_base_dir = base if a.flat else posixpath.dirname(kept[0]["zp"] if kept else cover_info["src_zp"])
    used_html_zps = set()
    # 保留未消费的额外 HTML 文件名，避免新文件覆盖同名未消费文件
    all_spine_zps = {res(items_by_id[iid]["href"]) for iid, _ in spine_itemrefs if iid in items_by_id}
    for r in items_list:
        if r["href"].lower().endswith((".html", ".xhtml", ".htm")):
            zp = res(r["href"])
            if zp not in all_spine_zps:
                used_html_zps.add(zp)

    def alloc_name(preferred):
        zp = znorm(preferred)
        if zp not in used_html_zps:
            used_html_zps.add(zp)
            return zp
        stem, e = posixpath.splitext(zp)
        n = 1
        while znorm(f"{stem}_{n}{e}") in used_html_zps:
            n += 1
        zp2 = znorm(f"{stem}_{n}{e}")
        used_html_zps.add(zp2)
        return zp2

    out_specs = []
    if cover_info is not None:
        cover_out_zp = alloc_name(pos_join(html_base_dir, "cover" + ext))
        out_specs.append({"kind": "cover", "out_zp": cover_out_zp, "grp": cover_info, "title": "封面", "keep_in_toc": False})
    else:
        cover_out_zp = None

    n_front = 0
    for fg in front_groups:
        n_front += 1
        fo_zp = alloc_name(pos_join(html_base_dir, "front%04d%s" % (n_front, ext)))
        out_specs.append({"kind": "front", "out_zp": fo_zp, "grp": fg, "title": "前置页", "keep_in_toc": False})

    ch_seq = 0
    front_seq = n_front
    for grp in chapter_groups:
        sample = "".join(p[0] for p in grp["parts"])
        h_title = ""
        for pat in (r"<" + htag + r"\b[^>]*>(.*?)</" + htag + ">",
                    r"<(h[123])\b[^>]*>(.*?)</\1>"):
            for mm in re.finditer(pat, sample, re.S | re.I):
                cand = heading_label(mm.group(1) if mm.lastindex == 1 else mm.group(2))
                if cand:
                    h_title = cand
                    break
            if h_title:
                break
        if a.no_merge and not h_title:
            kind = "front"
            front_seq += 1
            out_zp = alloc_name(pos_join(html_base_dir, "front%04d%s" % (front_seq, ext))) if a.flat else alloc_name(grp["src_zp"])
            title = "版权页" if "copyright" in sample.lower() else "前置页"
            keep_toc = False
        else:
            kind = "chapter"
            ch_seq += 1
            if a.no_merge and not a.flat:
                out_zp = alloc_name(grp["src_zp"])
            else:
                out_zp = alloc_name(pos_join(html_base_dir, "part%04d%s" % (ch_seq, ext)))
            title = h_title or os.path.splitext(posixpath.basename(grp["src_zp"]))[0] or ("part%04d" % ch_seq)
            keep_toc = True
        out_specs.append({"kind": kind, "out_zp": out_zp, "grp": grp, "title": title, "keep_in_toc": keep_toc})

    first_ch_out = next((s["out_zp"] for s in out_specs if s["kind"] == "chapter"),
                        (out_specs[0]["out_zp"] if out_specs else ""))
    old_html_map = {}
    for spec in out_specs:
        old_html_map.setdefault(spec["grp"]["src_zp"], spec["out_zp"])
        for _, _, src_zp in spec["grp"].get("parts", []):
            old_html_map.setdefault(src_zp, spec["out_zp"])
    for zp in drop_full:
        old_html_map.setdefault(zp, first_ch_out)

    # 逐片段改写资源与链接并拼接，然后拆长段
    final_pages = []  # dict: zp, full, title, keep, kind, old_body
    split_stat = [0, 0]
    for spec in out_specs:
        out_zp = spec["out_zp"]
        if spec["kind"] == "cover":
            c = spec["grp"]
            sdir = c["src_dir"]
            prefix_h = rewrite_head_refs(c["prefix"], sdir, out_zp)
            prefix_h = re.sub(r"<title>.*?</title>", "<title>封面</title>", prefix_h, count=1, flags=re.S | re.I)
            body_in = rewrite_body_refs(c["inner"], sdir, out_zp, b64store=b64store,
                                        extract_b64=True, prefer_cover_b64=True,
                                        known_names=names_set)
            body_joined = body_in.strip()
            full_html = prefix_h + "\n" + body_joined + "\n" + suffix_or_default(c["suffix"])
            final_pages.append({"zp": out_zp, "full": full_html, "title": spec["title"],
                                "keep": False, "kind": "cover", "old_body": body_joined})
            continue

        grp = spec["grp"]
        prefix_h = rewrite_head_refs(grp["prefix"], posixpath.dirname(grp["src_zp"]), out_zp)
        parts_out = []
        for ph, sdir, szp in grp["parts"]:
            parts_out.append(rewrite_body_refs(ph, sdir, out_zp, b64store=b64store,
                                               extract_b64=a.extract_images, prefer_cover_b64=False,
                                               old_html_map=old_html_map, known_names=names_set))
        body_joined = "\n".join(parts_out).strip()
        full_html = prefix_h + "\n" + body_joined + "\n" + suffix_or_default(grp["suffix"])
        st = [0, 0]
        if spec["kind"] == "chapter" and a.split_long > 0:
            full_html, st = split_long(full_html, threshold=a.split_long, target=a.target)
            split_stat[0] += st[0]
            split_stat[1] += st[1]
        final_pages.append({"zp": out_zp, "full": full_html, "title": spec["title"],
                            "keep": spec["keep_in_toc"], "kind": spec["kind"], "old_body": body_joined})

    # ---- 封面图片定位与可选转 JPG ----
    cover_img_zp = None
    extra_cover_files = {}
    if cover_out_zp is not None:
        ci = next(i for i, p in enumerate(final_pages) if p["kind"] == "cover")
        cover_full = final_pages[ci]["full"]
        mb = re.search(r'<img\b[^>]*\bsrc="([^"]+)"', cover_full, re.I)
        csrc = None
        if mb:
            csrc = mb.group(1)
        else:
            ms = re.search(r'<image\b[^>]*(?:xlink:href|href)="([^"]+)"', cover_full, re.I)
            if ms:
                csrc = ms.group(1)
        if csrc and not csrc.startswith("data:") and not is_external(csrc):
            cover_img_zp = znorm(posixpath.join(posixpath.dirname(cover_out_zp), unquote(csrc).split("#")[0]))
        elif csrc and csrc.startswith("data:image/"):
            md = re.match(r"data:image/([^;]+);base64,(.*)$", csrc, re.S)
            if md:
                cover_img_zp = b64store.put(md.group(1), md.group(2), prefer_cover=True)
                out_d = posixpath.dirname(cover_out_zp)
                rel_c = rel_href(out_d, cover_img_zp)
                cover_full = re.sub(r'(<img\b[^>]*\bsrc=")[^"]*(")', lambda m: m.group(1) + rel_c + m.group(2), cover_full, count=1, flags=re.I)
                cover_full = re.sub(r'(<image\b[^>]*(?:xlink:href|href)=")[^"]*(")', lambda m: m.group(1) + rel_c + m.group(2), cover_full, count=1, flags=re.I)
                final_pages[ci]["full"] = cover_full

        if a.cover_jpg and cover_img_zp:
            raw_cb = b64store.items[cover_img_zp][0] if cover_img_zp in b64store.items else (
                zin.read(cover_img_zp) if cover_img_zp in names_set else None)
            if raw_cb is not None:
                try:
                    from PIL import Image  # type: ignore
                    im = Image.open(io.BytesIO(raw_cb)).convert("RGB")
                    buf = io.BytesIO()
                    im.save(buf, format="JPEG", quality=95)
                    jpg_zp = pos_join(posixpath.dirname(cover_img_zp), "cover.jpg")
                    extra_cover_files[jpg_zp] = (buf.getvalue(), "image/jpeg")
                    out_d = posixpath.dirname(cover_out_zp)
                    rel_j = rel_href(out_d, jpg_zp)
                    new_full = re.sub(r'(<img\b[^>]*\bsrc=")[^"]*(")',
                                      lambda m: m.group(1) + rel_j + m.group(2), cover_full, count=1, flags=re.I)
                    new_full = re.sub(r'(<image\b[^>]*(?:xlink:href|href)=")[^"]*(")',
                                      lambda m: m.group(1) + rel_j + m.group(2), new_full, count=1, flags=re.I)
                    final_pages[ci]["full"] = new_full
                    cover_img_zp = jpg_zp
                except ImportError:
                    print("提示: 未安装 Pillow，--cover-jpg 跳过转换，封面保留原格式（JPEG/PNG 均可被识别）")

    # ---- 缺失锚点兜底（优先跨文件重定向到含该 id 的文件，否则去 #frag 保留跳文件） ----
    id_map = {}
    id_owners = {}
    for p in final_pages:
        ids = set(re.findall(r'\bid="([^"]+)"', p["full"]))
        id_map[p["zp"]] = ids
        for i in ids:
            id_owners.setdefault(i, []).append(p["zp"])

    for p in final_pages:
        zp = p["zp"]
        out_d = posixpath.dirname(zp)

        def clean_href(m):
            tag = m.group(0)
            href = parse_attrs(tag).get("href", "")
            if is_external(href) or "#" not in href:
                return tag
            path_part, frag = href.split("#", 1)
            target = znorm(posixpath.join(out_d, unquote(path_part))) if path_part else zp
            fid = unquote(frag)
            if target in id_map and fid in id_map[target]:
                return tag
            owners = id_owners.get(fid, [])
            if owners:
                t2 = owners[0]
                return replace_attr_in_tag(tag, "href", rel_href(out_d, t2) + "#" + frag)
            t_rel = path_part if path_part else rel_href(out_d, target)
            return replace_attr_in_tag(tag, "href", t_rel)

        p["full"] = re.sub(r"<a\b[^>]*\bhref=[^>]*>", clean_href, p["full"], flags=re.I)

    # ---- OPF head / metadata 处理 ----
    meta_start = opf.find("<manifest")
    head = opf[:meta_start].rstrip()

    if a.fix_date:
        head = set_dc(head, "date", a.fix_date)
    if a.title:
        head = set_dc(head, "title", a.title)
    if a.creator:
        head = set_dc(head, "creator", a.creator)
    if a.language:
        head = set_dc(head, "language", a.language)

    if not re.search(r"<dc:title\b", head):
        stem = os.path.splitext(os.path.basename(a.src))[0]
        stem_clean = re.sub(r"\s*\((?:z-library\.sk|1lib\.sk|z-lib\.sk)[^)]*\)", "", stem, flags=re.I)
        stem_clean = re.sub(r"\s*\(z-library.*$", "", stem_clean, flags=re.I).strip() or stem
        head = set_dc(head, "title", stem_clean)
        print("已自动补全缺失的 dc:title（可用 --title 指定精确书名）: %s" % stem_clean)
    if not re.search(r"<dc:language\b", head):
        head = set_dc(head, "language", "zh-CN")
        print("已自动补全缺失的 dc:language: zh-CN")

    new_uuid_urn = None
    if a.refresh_id:
        new_uuid_urn = "urn:uuid:" + str(uuid.uuid4())
        head = refresh_identifier(head, new_uuid_urn)

    now_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if is_epub3 or 'property="dcterms:modified"' in head:
        head = set_dcterms_modified(head, now_utc)

    orig_ncx_rec = next((r for r in items_list
                         if r["href"].lower().endswith(".ncx") or r["media-type"] == "application/x-dtbncx+xml"), None)
    ncx_zp = res(orig_ncx_rec["href"]) if orig_ncx_rec else pos_join(base, "toc.ncx")
    ncx_item_id = (orig_ncx_rec["id"] if orig_ncx_rec and orig_ncx_rec["id"] else "ncx")

    toc = [(p["title"], p["zp"]) for p in final_pages if p["keep"] and p["kind"] == "chapter"]
    ncx_dir = posixpath.dirname(ncx_zp)
    uid_for_ncx = new_uuid_urn
    if not uid_for_ncx:
        um = re.search(r"<dc:identifier\b[^>]*>([^<]+)</dc:identifier>", head, re.S)
        uid_for_ncx = um.group(1).strip() if um else "unknown"
    bt_m = re.search(r"<dc:title\b[^>]*>(.*?)</dc:title>", head, re.S)
    book_title = html.unescape(bt_m.group(1)) if bt_m else ""

    nav_points = []
    for i, (t, zp) in enumerate(toc, 1):
        src_rel = rel_href(ncx_dir, zp)
        nav_points.append('    <navPoint id="navPoint-%d" playOrder="%d">\n'
                          '      <navLabel>\n        <text>%s</text>\n      </navLabel>\n'
                          '      <content src="%s"/>\n    </navPoint>'
                          % (i, i, html.escape(t, quote=False), html.escape(src_rel, quote=True)))
    ncx_content = ('<?xml version="1.0" encoding="utf-8"?>\n'
                   '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1" xml:lang="zh-CN">\n'
                   '  <head>\n'
                   '    <meta name="dtb:uid" content="%s"/>\n'
                   '    <meta name="dtb:depth" content="1"/>\n'
                   '    <meta name="dtb:totalPageCount" content="0"/>\n'
                   '    <meta name="dtb:maxPageNumber" content="0"/>\n'
                   '  </head>\n'
                   '  <docTitle>\n    <text>%s</text>\n  </docTitle>\n'
                   '  <navMap>\n%s\n  </navMap>\n</ncx>\n') % (
        html.escape(uid_for_ncx, quote=True), html.escape(book_title, quote=False), "\n".join(nav_points))

    need_nav = is_epub3 or nav_item is not None
    nav_zp = None
    nav_content = None
    nav_item_id = None
    if need_nav:
        if a.flat or nav_item is None:
            nav_zp = pos_join(base, "nav.xhtml")
        else:
            nav_zp = res(nav_item["href"])
        nav_item_id = nav_item["id"] if nav_item and nav_item["id"] else "nav"
        nav_dir = posixpath.dirname(nav_zp)
        lis = ['      <li><a href="%s">%s</a></li>' % (
            html.escape(rel_href(nav_dir, zp), quote=True), html.escape(t, quote=False)) for t, zp in toc]
        lm_items = []
        if cover_out_zp:
            lm_items.append('    <li><a epub:type="cover" href="%s">封面</a></li>'
                            % html.escape(rel_href(nav_dir, cover_out_zp), quote=True))
        if toc:
            lm_items.append('    <li><a epub:type="bodymatter" href="%s">正文</a></li>'
                            % html.escape(rel_href(nav_dir, toc[0][1]), quote=True))
        lm_xml = ""
        if lm_items:
            lm_xml = ('<nav epub:type="landmarks" id="landmarks" hidden="hidden">\n'
                      '  <h2>Landmarks</h2>\n  <ol>\n%s\n  </ol>\n</nav>\n' % "\n".join(lm_items))
        nav_content = ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
                       '<html lang="zh-CN" xml:lang="zh-CN" xmlns="http://www.w3.org/1999/xhtml" '
                       'xmlns:epub="http://www.idpf.org/2007/ops">\n'
                       '<head>\n<meta charset="utf-8"/>\n'
                       '<meta name="viewport" content="width=device-width, initial-scale=1.0"/>\n'
                       '<title>目录</title>\n</head>\n<body>\n'
                       '<nav epub:type="toc" id="toc" role="doc-toc">\n  <h1>目录</h1>\n  <ol>\n%s\n  </ol>\n</nav>\n'
                       '%s</body>\n</html>\n') % ("\n".join(lis), lm_xml)

    # ---- manifest 组装 ----
    man_entries = []  # [id, href, mt, properties]
    used_ids = set()

    referenced_css = set()
    for p in final_pages:
        for lm in re.finditer(r"<link\b[^>]*>", p["full"], re.I):
            href = parse_attrs(lm.group(0)).get("href", "")
            if href and not is_external(href):
                referenced_css.add(znorm(posixpath.join(posixpath.dirname(p["zp"]), unquote(href).split("#")[0])))

    referenced_imgs = set()
    for p in final_pages:
        for im in re.finditer(r'<img\b[^>]*\bsrc="([^"]+)"', p["full"], re.I):
            src = im.group(1)
            if not src.startswith("data:") and not is_external(src):
                referenced_imgs.add(znorm(posixpath.join(posixpath.dirname(p["zp"]), unquote(src).split("#")[0])))
        for im in re.finditer(r'<image\b[^>]*(?:xlink:href|href)="([^"]+)"', p["full"], re.I):
            src = im.group(1)
            if not src.startswith("data:") and not is_external(src):
                referenced_imgs.add(znorm(posixpath.join(posixpath.dirname(p["zp"]), unquote(src).split("#")[0])))

    def unique_id(want):
        base_id = re.sub(r"[^\w-]", "_", want) or "item"
        cand = base_id
        n = 1
        while cand in used_ids:
            n += 1
            cand = "%s_%d" % (base_id, n)
        used_ids.add(cand)
        return cand

    seen_res_hrefs = set()
    zp_to_man_idx = {}
    pruned_css_zps = set()
    for r in items_list:
        h_low = r["href"].lower()
        if h_low.endswith((".html", ".xhtml", ".htm")) or h_low.endswith(".ncx") or r["media-type"] == "application/x-dtbncx+xml":
            continue
        if r["id"] in nav_item_ids:
            continue
        zp = res(r["href"])
        if zp in drop_full or zp not in names_set:
            continue
        if r["media-type"] == "text/css" or h_low.endswith(".css"):
            if zp not in referenced_css:
                pruned_css_zps.add(zp)
                continue
        href_key = r["href"]
        if href_key in seen_res_hrefs:
            continue
        seen_res_hrefs.add(href_key)
        iid = r["id"] if r["id"] and r["id"] not in used_ids else unique_id(r["id"] or "res_" + posixpath.basename(zp))
        used_ids.add(iid)
        props = r["properties"] if is_epub3 else ""
        zp_to_man_idx[zp] = len(man_entries)
        man_entries.append([iid, href_key, r["media-type"] or "application/octet-stream", props])

    # base64 提取图片与封面 JPG 加入 manifest
    all_new_imgs = {zp: (v[0], v[1]) for zp, v in b64store.items.items()}
    all_new_imgs.update(extra_cover_files)
    for zp, (data, mt) in all_new_imgs.items():
        href = rel_href(base, zp)
        if zp in zp_to_man_idx or href in seen_res_hrefs:
            continue
        stem = posixpath.splitext(posixpath.basename(zp))[0]
        want_id = "cover-image" if zp == cover_img_zp else "img_" + stem
        iid = unique_id(want_id)
        props = "cover-image" if (is_epub3 and zp == cover_img_zp) else ""
        seen_res_hrefs.add(href)
        zp_to_man_idx[zp] = len(man_entries)
        man_entries.append([iid, href, mt, props])

    cover_img_item_id = None
    if cover_img_zp:
        for entry in man_entries:
            iid, href, mt, props = entry
            if res(href) == cover_img_zp:
                cover_img_item_id = iid
                if is_epub3 and "cover-image" not in props.split():
                    entry[3] = (props + " cover-image").strip()
                if mt in ("", "application/octet-stream"):
                    low = href.lower()
                    entry[2] = ("image/jpeg" if low.endswith((".jpg", ".jpeg")) else
                                "image/png" if low.endswith(".png") else mt)
                break
        if cover_img_item_id is None:
            low = cover_img_zp.lower()
            mt = ("image/png" if low.endswith(".png") else
                  "image/svg+xml" if low.endswith(".svg") else "image/jpeg")
            cover_img_item_id = unique_id("cover-image")
            man_entries.append([cover_img_item_id, rel_href(base, cover_img_zp), mt,
                                "cover-image" if is_epub3 else ""])
            zp_to_man_idx[cover_img_zp] = len(man_entries) - 1
        if cover_img_item_id:
            head = set_meta_name(head, "cover", cover_img_item_id)

    # 被引用但尚未进 manifest 的图片补登记
    for zp in sorted(referenced_imgs):
        if zp in zp_to_man_idx:
            continue
        if zp not in names_set and zp not in all_new_imgs:
            continue
        low = zp.lower()
        mt = ("image/jpeg" if low.endswith((".jpg", ".jpeg")) else
              "image/png" if low.endswith(".png") else
              "image/gif" if low.endswith(".gif") else
              "image/webp" if low.endswith(".webp") else
              "image/svg+xml" if low.endswith(".svg") else "application/octet-stream")
        iid = unique_id("img_" + posixpath.splitext(posixpath.basename(zp))[0])
        man_entries.append([iid, rel_href(base, zp), mt, ""])
        zp_to_man_idx[zp] = len(man_entries) - 1

    # 原 manifest 中非 spine 的额外 HTML 原样保留
    all_spine_html_set = {res(items_by_id[iid]["href"]) for iid, _ in spine_itemrefs if iid in items_by_id}
    new_page_zps = {p["zp"] for p in final_pages}
    preserved_extra_html = []
    for r in items_list:
        if not r["href"].lower().endswith((".html", ".xhtml", ".htm")):
            continue
        zp = res(r["href"])
        if zp in all_spine_html_set or zp in drop_full or zp in new_page_zps or zp == nav_zp:
            continue
        if zp in names_set:
            iid = r["id"] if r["id"] and r["id"] not in used_ids else unique_id(r["id"] or "extra_html")
            used_ids.add(iid)
            preserved_extra_html.append((zp, r["href"]))
            man_entries.append([iid, r["href"], r["media-type"] or "application/xhtml+xml",
                                r["properties"] if is_epub3 else ""])

    page_ids = []
    for idx, p in enumerate(final_pages, 1):
        pid = unique_id("pg_%04d" % idx)
        page_ids.append(pid)
        man_entries.append([pid, rel_href(base, p["zp"]), "application/xhtml+xml", ""])

    if ncx_item_id in used_ids:
        ncx_item_id = unique_id(ncx_item_id)
    else:
        used_ids.add(ncx_item_id)
    man_entries.append([ncx_item_id, rel_href(base, ncx_zp), "application/x-dtbncx+xml", ""])

    if need_nav and nav_zp and nav_content is not None:
        if nav_item_id in used_ids:
            nav_item_id = unique_id(nav_item_id)
        else:
            used_ids.add(nav_item_id)
        man_entries.append([nav_item_id, rel_href(base, nav_zp), "application/xhtml+xml",
                            "nav" if is_epub3 else ""])

    # ---- guide 保留与修正 ----
    guide_refs = []
    cover_guide_done = False
    text_guide_done = False
    alive_nonnew = names_set
    if gm0:
        for rm in re.finditer(r"<reference\b[^>]*>", gm0.group(0)):
            ra = parse_attrs(rm.group(0))
            rtype = ra.get("type", "other")
            href = ra.get("href", "")
            if not href or is_external(href):
                continue
            t_orig = pos_join(base, unquote(href).split("#")[0])
            t_new = old_html_map.get(t_orig)
            if t_new is None and (t_orig in new_page_zps or (t_orig in alive_nonnew and t_orig not in all_spine_html_set)):
                t_new = t_orig
            if rtype == "cover" and cover_out_zp:
                t_new = cover_out_zp
            if rtype == "text" and toc:
                t_new = toc[0][1]
            if t_new is None:
                continue
            guide_refs.append((rtype, ra.get("title", rtype), rel_href(base, t_new)))
            if rtype == "cover":
                cover_guide_done = True
            if rtype == "text":
                text_guide_done = True
    if cover_out_zp and not cover_guide_done:
        guide_refs.insert(0, ("cover", "封面", rel_href(base, cover_out_zp)))
    if toc and not text_guide_done:
        guide_refs.append(("text", toc[0][0][:30], rel_href(base, toc[0][1])))

    man_lines = []
    for iid, href, mt, props in man_entries:
        s = '    <item id="%s" href="%s" media-type="%s"' % (
            html.escape(iid, quote=True), html.escape(href, quote=True), html.escape(mt, quote=True))
        if props:
            s += ' properties="%s"' % html.escape(props, quote=True)
        man_lines.append(s + "/>")

    spine_lines = ['    <itemref idref="%s"/>' % pid for pid in page_ids]
    opf_out = (head + "\n  <manifest>\n" + "\n".join(man_lines) + "\n  </manifest>\n" +
               '  <spine toc="%s">\n' % html.escape(ncx_item_id, quote=True) +
               "\n".join(spine_lines) + "\n  </spine>\n")
    if guide_refs:
        opf_out += "  <guide>\n" + "\n".join(
            '    <reference type="%s" title="%s" href="%s"/>' % (
                html.escape(r[0], quote=True), html.escape(r[1], quote=True), html.escape(r[2], quote=True))
            for r in guide_refs) + "\n  </guide>\n"
    opf_out += "</package>\n"

    # ---- write_map（字典键唯一，杜绝 zip 重名条目） ----
    old_ncx_zps = {res(r["href"]) for r in items_list if r["href"].lower().endswith(".ncx")}
    old_nav_zps = {res(r["href"]) for r in items_list if r["id"] in nav_item_ids}
    preserved_extra_zps = {zp for zp, _ in preserved_extra_html}

    write_map = {}
    for n in names:
        if n in ("mimetype", opf_name):
            continue
        if n in all_spine_html_set and n not in preserved_extra_zps:
            continue
        if n in drop_full or n in old_ncx_zps or n in old_nav_zps or n in pruned_css_zps:
            continue
        write_map[n] = zin.read(n)
    write_map[opf_name] = opf_out
    write_map[ncx_zp] = ncx_content
    if nav_zp and nav_content is not None:
        write_map[nav_zp] = nav_content
    for p in final_pages:
        write_map[p["zp"]] = p["full"]
    for zp, v in b64store.items.items():
        write_map[zp] = v[0]
    for zp, (data, mt) in extra_cover_files.items():
        write_map[zp] = data

    # ---- 写前自检 ----
    bad_xml = []
    for zp, content in write_map.items():
        if zp.lower().endswith((".html", ".xhtml", ".htm", ".opf", ".ncx", ".xml")):
            b = content.encode("utf-8") if isinstance(content, str) else content
            try:
                ET.fromstring(b)
            except Exception as ex:
                bad_xml.append((zp, str(ex)[:120]))
    if bad_xml:
        for z, e in bad_xml[:10]:
            print("XML 不良构: %s -> %s" % (z, e), file=sys.stderr)
        sys.exit(1)

    new_text = "".join(text_of(p["full"][body_of(p["full"])[0]:body_of(p["full"])[1]]) for p in final_pages)
    old_text = "".join(text_of(p["old_body"]) for p in final_pages)

    out_names = set(write_map.keys())
    broken = []
    for p in final_pages:
        zp, full = p["zp"], p["full"]
        for h in re.findall(r'href="([^"]+)"', full) + re.findall(r'src="([^"]+)"', full):
            if is_external(h):
                continue
            t = h.split("#")[0]
            if not t:
                continue
            path_t = znorm(posixpath.join(posixpath.dirname(zp), unquote(t)))
            if path_t not in out_names:
                broken.append((zp, h))
    if nav_zp and nav_content:
        for h in re.findall(r'href="([^"]+)"', nav_content):
            if is_external(h) or h.startswith("#"):
                continue
            pth = znorm(posixpath.join(posixpath.dirname(nav_zp), unquote(h.split("#")[0])))
            if pth not in out_names:
                broken.append((nav_zp, h))
    for m in re.finditer(r'<content src="([^"]+)"', ncx_content):
        if znorm(posixpath.join(ncx_dir, unquote(m.group(1)))) not in out_names:
            broken.append((ncx_zp, m.group(1)))
    for iid, href, mt, props in man_entries:
        zp = znorm(posixpath.join(base, unquote(href))) if base else znorm(unquote(href))
        if zp not in out_names:
            broken.append(("manifest", iid, href))
    if broken or old_text != new_text:
        short_b = [(str(b[0])[:60], str(b[1])[:80], str(b[2])[:40] if len(b) > 2 else "") for b in broken[:5]]
        print("自检未通过！broken=%s（共%d条） 字数一致=%s（不交付）" % (short_b, len(broken), old_text == new_text), file=sys.stderr)
        if os.path.exists(a.dst):
            os.remove(a.dst)
        sys.exit(1)

    # ---- 写 zip ----
    if os.path.exists(a.dst):
        os.remove(a.dst)
    with zipfile.ZipFile(a.dst, "w") as z:
        zi = zipfile.ZipInfo("mimetype")
        zi.compress_type = zipfile.ZIP_STORED
        z.writestr(zi, "application/epub+zip")
        ordered = []
        for n in ("META-INF/container.xml", opf_name):
            if n in write_map:
                ordered.append(n)
        for n in names:
            if n in write_map and n not in ordered and n != "mimetype":
                ordered.append(n)
        for n in write_map:
            if n not in ordered and n != "mimetype":
                ordered.append(n)
        for n in ordered:
            v = write_map[n]
            data = v.encode("utf-8") if isinstance(v, str) else v
            z.writestr(n, data, zipfile.ZIP_DEFLATED)

    # 落包后复核 mimetype 与图片 SHA256
    with zipfile.ZipFile(a.dst) as z:
        assert z.infolist()[0].filename == "mimetype" and z.infolist()[0].compress_type == zipfile.ZIP_STORED
        assert z.read("mimetype") == b"application/epub+zip"
        for zp, (data, mt, sha) in b64store.items.items():
            assert hashlib.sha256(z.read(zp)).hexdigest() == sha

    # ---- 报告（与 epub_inspect.py 相同的 DOM 段落口径：<p> + 叶子 blockquote，len>=16） ----
    p_lens_after = []
    for p in final_pages:
        if p["kind"] != "chapter":
            continue
        b = p["full"][body_of(p["full"])[0]:body_of(p["full"])[1]]
        try:
            root = parse_fragment(b, "<html>")
            for el in root.iter():
                ln = local_name(el.tag)
                is_leaf_bq = ln == "blockquote" and not any(local_name(d.tag) == "p" for d in el.iter() if d is not el)
                if ln == "p" or is_leaf_bq or ln in ("h1", "h2", "h3", "h4", "h5", "h6"):
                    t = re.sub(r"\s+", "", "".join(el.itertext()).replace("\u00a0", " "))
                    if len(t) >= 16:
                        p_lens_after.append(len(t))
        except ValueError:
            pass

    n_ch = sum(1 for p in final_pages if p["kind"] == "chapter")
    print("章节: %d 章（NCX 目录条目 %d）  生成 spine 页面: %d" % (n_ch, len(toc), len(final_pages)))
    if a.split_long > 0:
        print("长段拆分: %d 处 → 拆出 %d 段（阈值 %d / 目标 %d）；<p>/<blockquote> 实测最长 %d 字、>600字 %d 段" % (
            split_stat[0], split_stat[1], a.split_long, a.target,
            max(p_lens_after) if p_lens_after else 0, sum(1 for x in p_lens_after if x > 600)))
    else:
        print("长段拆分: 未启用（--split-long 0）；<p>/<blockquote> 实测最长 %d 字、>600字 %d 段" % (
            max(p_lens_after) if p_lens_after else 0, sum(1 for x in p_lens_after if x > 600)))

    if cover_out_zp and cover_img_zp:
        cprop = ("properties=cover-image + ") if is_epub3 else ""
        print("封面: 页面 %s → 图片 %s（独立封面页 + %s meta name=cover + guide 封面引用，封面入 spine 首位）" % (
            rel_href(base, cover_out_zp), rel_href(base, cover_img_zp), cprop))
    else:
        print("封面: 未识别到独立封面图")

    if b64store.refs > 0:
        print("base64 图片提取: %d 处引用 → %d 个独立图片文件，落包 SHA256 逐张与解码原图一致: True" % (
            b64store.refs, len(b64store.items)))
    elif a.extract_images:
        print("base64 图片提取: 0 张内嵌图片")

    if dropped_info:
        tot_d = sum(d for _, d in dropped_info)
        label = "，".join("%s(%d字)" % (n, d) for n, d in dropped_info[:6])
        if len(dropped_info) > 6:
            label += " 等 %d 项" % len(dropped_info)
        print("剔除: %s（合计 %d 字，已不计入正文校验）" % (label, tot_d))

    if nav_content is not None:
        if nav_item_ids:
            print('EPUB3 nav: 已同步章名与新链接，properties="nav" 保留在 manifest 并移出 spine（不计入正文）')
        else:
            print('EPUB3 nav: 已新建 nav.xhtml 并登记 properties="nav"（不进 spine，与 NCX 同步）')

    if new_uuid_urn:
        print("BookId 已刷新为新 UUID（规避阅读器旧封面/元数据缓存；旧导入的阅读进度不继承）: %s" % new_uuid_urn)

    print("章节表：")
    for p in final_pages:
        flag = "（封面，不进目录）" if p["kind"] == "cover" else ("" if p["keep"] else "（不进目录）")
        print("  %-24s %-28s %s" % (p["title"][:24], rel_href(base, p["zp"]), flag))

    print("正文校验: 原 %d 字 / 新 %d 字  一致: %s" % (len(old_text), len(new_text), old_text == new_text))
    print("自检通过: XML 全部良构，manifest/spine/NCX/nav/图片链接 0 失效，mimetype 首条 Stored")
    print("已输出:", a.dst)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        sys.exit(0)
