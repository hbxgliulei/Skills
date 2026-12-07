#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Markdown -> 公文样式 HTML -> Edge 无头打印 PDF.

用法:
    python build_gongwen_pdf.py 输入.md 输出.pdf
"""
import argparse
import os
import pathlib
import re
import subprocess
import sys
import tempfile

CSS = """
@page { size: A4; margin: 26mm 24mm 24mm 26mm; }
* { box-sizing: border-box; }
body { font-family: "仿宋_GB2312","仿宋","FangSong","STFangsong",serif; font-size: 15.5pt; line-height: 1.7; color:#000; margin:0; }
.agency { text-align:center; font-family:"方正小标宋简体","宋体","SimSun",serif; font-weight:bold; font-size:17pt; line-height:1.5; margin:0 0 5mm 0;}
.docno { text-align:center; font-size:15.5pt; margin:0 0 7mm 0; }
.hr { border-top:1.2pt solid #000; margin:0 0 9mm 0; }
.title { text-align:center; font-family:"方正小标宋简体","宋体","SimSun",serif; font-size:21pt; line-height:1.5; margin:5mm 0 6mm 0; }
.kicker { text-align:center; font-size:10.5pt; letter-spacing:2px; color:#666; margin-bottom:3mm;}
p { text-indent: 2em; margin: 0 0 2mm 0; text-align: justify; }
p.ni { text-indent:0; }
h2 { font-family:"黑体","SimHei",sans-serif; font-size:15.5pt; font-weight:normal; margin:5mm 0 2mm 0; text-indent:2em; }
table { width:100%; border-collapse:collapse; margin:3mm 0 4mm 0; font-size:10.5pt; line-height:1.5; }
th,td { border:0.6pt solid #555; padding:1.6mm 2mm; text-align:left; vertical-align:top; }
th { background:#f2f2f2; font-family:"黑体","SimHei",sans-serif; font-weight:normal; }
th:first-child, td:first-child { width: 27%; }
ul { margin:2mm 0 3mm 6mm; padding:0; }
li { margin:0 0 1.2mm 0; }
.note { margin-top:9mm; padding-top:3mm; border-top:0.5pt dashed #999; font-size:10pt; color:#444; line-height:1.5; text-indent:0;}
.pb { page-break-before: always; }
"""


def inline(s):
    return s.replace("**", "")


def render_table(rows):
    out = ["<table>"]
    for i, r in enumerate(rows):
        cells = [c.strip() for c in r.strip().strip("|").split("|")]
        tag = "th" if i == 0 else "td"
        out.append("<tr>" + "".join(f"<{tag}>{inline(c)}</{tag}>" for c in cells) + "</tr>")
    out.append("</table>")
    return "\n".join(out)


def find_edge():
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/usr/bin/microsoft-edge",
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    raise RuntimeError("未找到 Microsoft Edge，可用 --edge 指定路径")


def render(md_path, pdf_path, edge):
    txt = open(md_path, encoding="utf-8").read().splitlines()
    meta, i = {}, 0
    if txt and txt[0].strip() == "---":
        i = 1
        while i < len(txt) and txt[i].strip() != "---":
            k, _, v = txt[i].partition(":")
            meta[k.strip()] = v.strip()
            i += 1
        i += 1
    lines = txt[i:]
    html = ["<!DOCTYPE html><html><head><meta charset='utf-8'><style>" + CSS + "</style></head><body>"]
    if meta.get("kicker"):
        html.append(f"<div class='kicker'>{meta['kicker']}</div>")
    if meta.get("agency"):
        html.append(f"<div class='agency'>{meta['agency']}</div>")
    if meta.get("docno"):
        html.append(f"<div class='docno'>{meta['docno']}</div>")
    if meta.get("agency"):
        html.append("<div class='hr'></div>")
    html.append("<div class='title'>" + meta.get("title", "").replace("|", "<br/>") + "</div>")
    j = 0
    while j < len(lines):
        s = lines[j].strip()
        if not s:
            j += 1
            continue
        if s == "PAGEBREAK":
            html.append("<div class='pb'></div>")
        elif s.startswith("## "):
            html.append(f"<h2>{inline(s[3:])}</h2>")
        elif s.startswith("|"):
            rows = []
            while j < len(lines) and lines[j].strip().startswith("|"):
                if not re.match(r"^[\|\s\-:]+$", lines[j].strip()):
                    rows.append(lines[j].strip())
                j += 1
            html.append(render_table(rows))
            continue
        elif s.startswith("- "):
            items = []
            while j < len(lines) and lines[j].strip().startswith("- "):
                items.append(f"<li>{inline(lines[j].strip()[2:])}</li>")
                j += 1
            html.append("<ul>" + "".join(items) + "</ul>")
            continue
        else:
            cls = " class='ni'" if s.startswith("说明：") or s.startswith("来源：") else ""
            html.append(f"<p{cls}>{inline(s)}</p>")
        j += 1
    if meta.get("note") or meta.get("source"):
        html.append(f"<div class='note'>说明：{meta.get('note','')}<br/>来源：{meta.get('source','')}</div>")
    html.append("</body></html>")

    os.makedirs(os.path.dirname(os.path.abspath(pdf_path)), exist_ok=True)
    hpath = os.path.splitext(pdf_path)[0] + ".html"
    open(hpath, "w", encoding="utf-8").write("\n".join(html))
    tmp = tempfile.mkdtemp()
    cmd = [edge, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
           f"--print-to-pdf={os.path.abspath(pdf_path)}",
           pathlib.Path(os.path.abspath(hpath)).as_uri(),
           f"--user-data-dir={tmp}"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if not os.path.exists(pdf_path):
        raise RuntimeError("Edge 打印失败：" + (r.stderr or "")[-500:])
    print("OK", pdf_path)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("input_md")
    ap.add_argument("output_pdf")
    ap.add_argument("--edge", default=None)
    args = ap.parse_args()
    try:
        render(args.input_md, args.output_pdf, args.edge or find_edge())
    except Exception as e:
        print("FAIL:", e, file=sys.stderr)
        sys.exit(1)
