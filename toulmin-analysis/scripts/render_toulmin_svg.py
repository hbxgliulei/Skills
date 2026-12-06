#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
图尔敏论证结构图渲染器 (Toulmin Argument Structure Renderer)

零依赖（仅标准库）。读取 JSON 描述的论证单元，输出 SVG 结构图。

用法:
    python render_toulmin_svg.py analysis.json -o toulmin.svg
    python render_toulmin_svg.py analysis.json            # 输出到 stdout
    python render_toulmin_svg.py analysis.json --theme dark -o dark.svg

JSON 格式见 assets/example-analysis.json 或 references/output-templates.md

设计要点:
- 依据(Grounds) -> 正当理由(Warrant) -> 主张(Claim) 构成横向主链
- 支撑(Backing) 挂在 Warrant 下方，限定(Qualifier) 与 反驳(Rebuttal) 挂在 Claim 下方
- 缺失要素渲染为虚线灰框 + "缺失" 标注
- 推断要素(非原文明示) 加 "【推断】" 角标
- 中文按字符宽度自动换行（东亚宽字符计 1.0，ASCII 计 0.55）
"""

import argparse
import json
import sys
import unicodedata
from pathlib import Path

# ---------------------------------------------------------------- 主题

THEMES = {
    "light": {
        "bg": "#ffffff",
        "panel": "#f7f8fa",
        "panel_border": "#dfe3e8",
        "text": "#1f2328",
        "text_soft": "#5a6472",
        "title": "#111418",
        "quote_bg": "#f2f4f7",
        "quote_bar": "#c3cad3",
        "arrow": "#8a94a3",
        "chain_label": "#6b7684",
        # 要素配色: (填充, 描边, 标题色)
        "claim": ("#e8f0fe", "#4c7dd9", "#2f5fb3"),
        "grounds": ("#e9f6ec", "#4f9d69", "#2f7a4a"),
        "warrant": ("#fff4e0", "#e08b26", "#b0650c"),
        "backing": ("#f1ecfb", "#8a6fd1", "#6348ad"),
        "qualifier": ("#e6f6f7", "#2f9aa3", "#1d7279"),
        "rebuttal": ("#fdecec", "#d35b5b", "#a83a3a"),
        "missing_fill": "#f4f5f7",
        "missing_stroke": "#c2c8d0",
        "missing_text": "#9aa3ae",
        "inferred_badge": "#eef0f3",
        "inferred_text": "#5a6472",
    },
    "dark": {
        "bg": "#16191d",
        "panel": "#1e2228",
        "panel_border": "#2e343c",
        "text": "#e4e7eb",
        "text_soft": "#9aa3ae",
        "title": "#f2f4f6",
        "quote_bg": "#21262c",
        "quote_bar": "#3a424c",
        "arrow": "#5c6673",
        "chain_label": "#8a94a3",
        "claim": ("#1c2a45", "#5b8ae0", "#9cbdf5"),
        "grounds": ("#1b3324", "#58ab74", "#9bd6b0"),
        "warrant": ("#3a2a12", "#e39435", "#f3c184"),
        "backing": ("#2a2340", "#9479db", "#c1aef0"),
        "qualifier": ("#153033", "#3aa9b2", "#8fd9df"),
        "rebuttal": ("#3a1e1e", "#d96a6a", "#f0a8a8"),
        "missing_fill": "#1b1f24",
        "missing_stroke": "#39414a",
        "missing_text": "#6b7684",
        "inferred_badge": "#262b32",
        "inferred_text": "#9aa3ae",
    },
}

# 要素元数据: key -> (中文名, 英文名, 所在行, 所在列)
# 第 1 行是主链：依据 -> 正当理由 -> 主张
# 第 2 行是挂件：反驳(左, 攻击推理) / 支撑(中, 支撑正当理由) / 限定(右, 修饰主张)
ELEMENTS = {
    "grounds": ("依据", "Grounds", 0, 0),
    "warrant": ("正当理由", "Warrant", 0, 1),
    "claim": ("主张", "Claim", 0, 2),
    "rebuttal": ("反驳", "Rebuttal", 1, 0),
    "backing": ("支撑", "Backing", 1, 1),
    "qualifier": ("限定", "Qualifier", 1, 2),
}

ROW1_KEYS = ["grounds", "warrant", "claim"]
ROW2_KEYS = ["rebuttal", "backing", "qualifier"]

# 视为"缺失"的占位写法：写 JSON 时常直接填"缺失"/"无"等字样
MISSING_TOKENS = {
    "", "-", "--", "—", "n/a", "na", "none", "null",
    "缺失", "无", "没有", "未提及", "未给出", "原文未明示", "无对应",
}

# ---------------------------------------------------------------- 布局常量

CANVAS_W = 1180
MARGIN = 28
PANEL_PAD = 22

COL_GAP = 26
ROW_GAP = 30

BOX_PAD_X = 14
BOX_PAD_Y = 12
TITLE_H = 22
BADGE_H = 20
LINE_H = 21

FONT_STACK = (
    "'Microsoft YaHei','PingFang SC','Hiragino Sans GB','Noto Sans CJK SC',"
    "'Source Han Sans SC','WenQuanYi Micro Hei',sans-serif"
)

TITLE_SIZE = 24
SUBTITLE_SIZE = 14
UNIT_LABEL_SIZE = 17
BOX_TITLE_SIZE = 14
BOX_EN_SIZE = 11
BODY_SIZE = 13.5
QUOTE_SIZE = 13
CHAIN_LABEL_SIZE = 11.5


# ---------------------------------------------------------------- 文本工具

def char_width(ch):
    """估算单字符相对宽度（以 em 为单位）。"""
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 1.0
    if ch == " ":
        return 0.32
    if ch in "iljI.,;:'|!":
        return 0.3
    if ch.isdigit() or ch.isupper():
        return 0.62
    return 0.55


def text_width(s, size):
    return sum(char_width(c) for c in s) * size


def wrap_text(s, max_px, size):
    """按像素宽度折行，支持显式换行符。避免行首闭合标点。"""
    if not s:
        return []
    no_lead = set("，。；：、！？）》」』”’%…·")
    lines = []
    for para in str(s).split("\n"):
        if not para:
            lines.append("")
            continue
        cur = ""
        cur_w = 0.0
        limit = max(max_px / size, 4)
        for ch in para:
            w = char_width(ch)
            if cur and cur_w + w > limit:
                if ch in no_lead:
                    cur += ch
                    lines.append(cur)
                    cur, cur_w = "", 0.0
                    continue
                lines.append(cur)
                cur, cur_w = "", 0.0
            cur += ch
            cur_w += w
        if cur:
            lines.append(cur)
    return lines


def esc(s):
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def trunc(s, n):
    s = str(s)
    return s if len(s) <= n else s[: n - 1] + "…"


# ---------------------------------------------------------------- 盒模型

def is_missing(text):
    """判断要素文本是否应视为缺失（含常见占位写法）。"""
    return str(text or "").strip().lower() in MISSING_TOKENS


class Box:
    __slots__ = ("key", "x", "y", "w", "h", "lines", "missing", "inferred", "text")

    def __init__(self, key, text, inferred, col_w):
        self.key = key
        self.text = text
        self.missing = is_missing(text)
        self.inferred = inferred and not self.missing
        inner_w = col_w - BOX_PAD_X * 2
        self.lines = [] if self.missing else wrap_text(text, inner_w, BODY_SIZE)
        body_h = max(1, len(self.lines)) * LINE_H
        self.h = BOX_PAD_Y * 2 + TITLE_H + body_h + (BADGE_H if self.inferred else 0)
        self.w = col_w
        self.x = 0.0
        self.y = 0.0


def build_unit_layout(unit, theme):
    """计算单个论证单元的内部布局，返回 (boxes, height, 附加信息)。"""
    n_cols = 4
    avail = CANVAS_W - MARGIN * 2 - PANEL_PAD * 2
    col_w = (avail - COL_GAP * (n_cols - 1)) / n_cols
    # row1 用 3 列（略宽），row2 用 3 列
    r1_w = (avail - COL_GAP * 2) / 3
    r2_w = (avail - COL_GAP * 2) / 3

    inferred = set(unit.get("inferred") or [])
    boxes = {}

    for key in ROW1_KEYS:
        text = (unit.get(key) or "").strip()
        boxes[key] = Box(key, text, key in inferred, r1_w)
    for key in ROW2_KEYS:
        text = (unit.get(key) or "").strip()
        boxes[key] = Box(key, text, key in inferred, r2_w)

    # row1: 顶对齐，高度取最大
    row1_h = max(boxes[k].h for k in ROW1_KEYS)
    x0 = MARGIN + PANEL_PAD
    for i, key in enumerate(ROW1_KEYS):
        b = boxes[key]
        b.x = x0 + i * (r1_w + COL_GAP)
        b.y = row1_h  # 相对单元内容区顶部，稍后加偏移
        b.h = row1_h

    row2_h = max(boxes[k].h for k in ROW2_KEYS)
    for i, key in enumerate(ROW2_KEYS):
        b = boxes[key]
        b.x = x0 + i * (r2_w + COL_GAP)
        b.y = row1_h + ROW_GAP + row2_h

    content_h = row1_h + ROW_GAP + row2_h
    return boxes, content_h, row1_h, row2_h


# ---------------------------------------------------------------- 绘制

def draw_box(b, theme, ox, oy, out):
    """绘制单个要素框。ox/oy 为单元内容区偏移。"""
    x, y = b.x + ox, b.y + oy
    cn, en, _, _ = ELEMENTS[b.key]
    fill, stroke, tcolor = theme[b.key]

    if b.missing:
        out.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{b.w:.1f}" height="{b.h:.1f}" '
            f'rx="7" fill="{theme["missing_fill"]}" stroke="{theme["missing_stroke"]}" '
            f'stroke-width="1.2" stroke-dasharray="5 4"/>'
        )
        out.append(
            f'<text x="{x + BOX_PAD_X:.1f}" y="{y + BOX_PAD_Y + 15:.1f}" '
            f'font-family="{FONT_STACK}" font-size="{BOX_TITLE_SIZE}" font-weight="700" '
            f'fill="{theme["missing_text"]}">{esc(cn)}'
            f'<tspan font-size="{BOX_EN_SIZE}" font-weight="400" dx="5">{esc(en)}</tspan></text>'
        )
        out.append(
            f'<text x="{x + BOX_PAD_X:.1f}" y="{y + BOX_PAD_Y + TITLE_H + 16:.1f}" '
            f'font-family="{FONT_STACK}" font-size="{BODY_SIZE}" '
            f'fill="{theme["missing_text"]}">缺失</text>'
        )
        return

    sw = 1.6 if b.key == "warrant" else 1.2
    out.append(
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{b.w:.1f}" height="{b.h:.1f}" '
        f'rx="7" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
    )
    # 标题行
    out.append(
        f'<text x="{x + BOX_PAD_X:.1f}" y="{y + BOX_PAD_Y + 15:.1f}" '
        f'font-family="{FONT_STACK}" font-size="{BOX_TITLE_SIZE}" font-weight="700" '
        f'fill="{tcolor}">{esc(cn)}'
        f'<tspan font-size="{BOX_EN_SIZE}" font-weight="400" dx="5" '
        f'fill="{tcolor}" opacity="0.75">{esc(en)}</tspan></text>'
    )
    # 推断角标
    ty = y + BOX_PAD_Y + TITLE_H
    if b.inferred:
        bw = text_width("【推断】", 11) + 12
        bx = x + b.w - BOX_PAD_X - bw
        out.append(
            f'<rect x="{bx:.1f}" y="{y + BOX_PAD_Y - 1:.1f}" width="{bw:.1f}" '
            f'height="{BADGE_H - 4}" rx="4" fill="{theme["inferred_badge"]}"/>'
        )
        out.append(
            f'<text x="{bx + 6:.1f}" y="{y + BOX_PAD_Y + 11:.1f}" font-family="{FONT_STACK}" '
            f'font-size="11" fill="{theme["inferred_text"]}">【推断】</text>'
        )
        ty += BADGE_H
    # 正文
    for i, ln in enumerate(b.lines):
        out.append(
            f'<text x="{x + BOX_PAD_X:.1f}" y="{ty + 15 + i * LINE_H:.1f}" '
            f'font-family="{FONT_STACK}" font-size="{BODY_SIZE}" '
            f'fill="{theme["text"]}">{esc(ln)}</text>'
        )


def draw_arrow(x1, y1, x2, y2, theme, out, dashed=False, label=None):
    out.append(
        f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
        f'stroke="{theme["arrow"]}" stroke-width="1.5" '
        f'marker-end="url(#arrowhead)"'
        + (' stroke-dasharray="4 3"' if dashed else "")
        + "/>"
    )
    if label:
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2 - 6
        out.append(
            f'<text x="{mx:.1f}" y="{my:.1f}" text-anchor="middle" font-family="{FONT_STACK}" '
            f'font-size="{CHAIN_LABEL_SIZE}" fill="{theme["chain_label"]}">{esc(label)}</text>'
        )


def render_unit(unit, theme, top):
    """渲染一个论证单元面板，返回 (svg片段列表, 面板高度)。"""
    out = []
    panel_x = MARGIN
    panel_w = CANVAS_W - MARGIN * 2

    boxes, content_h, row1_h, row2_h = build_unit_layout(unit, theme)
    inner_x = MARGIN + PANEL_PAD

    # 头部：编号 + 标签
    head_h = 30
    label = unit.get("label") or "未命名单元"
    uid = unit.get("id") or ""
    y = top + PANEL_PAD

    out.append(
        f'<text x="{inner_x:.1f}" y="{y + 18:.1f}" font-family="{FONT_STACK}" '
        f'font-size="{UNIT_LABEL_SIZE}" font-weight="700" fill="{theme["title"]}">'
        f'{esc(trunc(uid + "  " + label, 60))}</text>'
    )
    y += head_h

    # 原文摘录
    quote = (unit.get("quote") or "").strip()
    quote_h = 0
    if quote:
        qlines = wrap_text("原文摘录：" + quote, panel_w - PANEL_PAD * 2 - 22, QUOTE_SIZE)
        qh = len(qlines) * (LINE_H - 2) + 18
        out.append(
            f'<rect x="{inner_x:.1f}" y="{y:.1f}" width="{panel_w - PANEL_PAD * 2:.1f}" '
            f'height="{qh:.1f}" rx="5" fill="{theme["quote_bg"]}"/>'
        )
        out.append(
            f'<rect x="{inner_x:.1f}" y="{y:.1f}" width="3.5" height="{qh:.1f}" '
            f'rx="2" fill="{theme["quote_bar"]}"/>'
        )
        for i, ln in enumerate(qlines):
            out.append(
                f'<text x="{inner_x + 14:.1f}" y="{y + 20 + i * (LINE_H - 2):.1f}" '
                f'font-family="{FONT_STACK}" font-size="{QUOTE_SIZE}" '
                f'fill="{theme["text_soft"]}">{esc(ln)}</text>'
            )
        y += qh + 16
        quote_h = qh + 16

    # 要素框
    content_top = y
    for key in ROW1_KEYS + ROW2_KEYS:
        draw_box(boxes[key], theme, 0, content_top, out)

    # 主链箭头：依据 -> 正当理由 -> 主张
    cy = content_top + row1_h / 2
    g, w, c = boxes["grounds"], boxes["warrant"], boxes["claim"]
    draw_arrow(g.x + g.w + 3, cy, w.x - 3, cy, theme, out, label="所以")
    draw_arrow(w.x + w.w + 3, cy, c.x - 3, cy, theme, out, label="所以")

    # 支撑 -> 正当理由（竖向，同列）
    bk = boxes["backing"]
    wcx = w.x + w.w / 2
    draw_arrow(
        wcx, bk.y + content_top - 3, wcx, w.y + content_top + w.h + 3, theme, out
    )

    # 限定 -> 主张（竖向，同列）
    q = boxes["qualifier"]
    ccx = c.x + c.w / 2
    draw_arrow(
        ccx, q.y + content_top - 3, ccx, c.y + content_top + c.h + 3, theme, out
    )

    # 反驳：折线指向主张（"除非"例外条件），从反驳框右缘绕到主张底部
    r = boxes["rebuttal"]
    r_top = r.y + content_top
    start_x = r.x + r.w / 2
    start_y = r_top - 3
    mid_y = r_top - ROW_GAP / 2
    end_x = c.x + c.w * 0.28
    end_y = c.y + content_top + c.h + 3
    out.append(
        f'<path d="M {start_x:.1f} {start_y:.1f} L {start_x:.1f} {mid_y:.1f} '
        f'L {end_x:.1f} {mid_y:.1f} L {end_x:.1f} {end_y:.1f}" '
        f'stroke="{theme["arrow"]}" stroke-width="1.5" stroke-dasharray="4 3" '
        f'fill="none" marker-end="url(#arrowhead)"/>'
    )
    out.append(
        f'<text x="{(start_x + end_x) / 2:.1f}" y="{mid_y - 5:.1f}" '
        f'text-anchor="middle" font-family="{FONT_STACK}" '
        f'font-size="{CHAIN_LABEL_SIZE}" fill="{theme["chain_label"]}">除非</text>'
    )

    y = content_top + content_h

    # 单元判断
    verdict = (unit.get("verdict") or "").strip()
    verdict_h = 0
    if verdict:
        vlines = wrap_text("单元判断：" + verdict, panel_w - PANEL_PAD * 2, BODY_SIZE)
        verdict_h = len(vlines) * LINE_H + 6
        y += 14
        for i, ln in enumerate(vlines):
            out.append(
                f'<text x="{inner_x:.1f}" y="{y + 15 + i * LINE_H:.1f}" '
                f'font-family="{FONT_STACK}" font-size="{BODY_SIZE}" font-weight="700" '
                f'fill="{theme["text"]}">{esc(ln)}</text>'
            )
        y += verdict_h

    panel_h = y - top + PANEL_PAD
    panel = (
        f'<rect x="{panel_x:.1f}" y="{top:.1f}" width="{panel_w:.1f}" '
        f'height="{panel_h:.1f}" rx="10" fill="{theme["panel"]}" '
        f'stroke="{theme["panel_border"]}" stroke-width="1"/>'
    )
    return [panel] + out, panel_h


def render(data, theme_name="light"):
    theme = THEMES.get(theme_name, THEMES["light"])
    title = data.get("title") or "图尔敏论证结构拆解"
    subtitle = data.get("subtitle") or ""
    units = data.get("units") or []

    body = []
    y = MARGIN

    # 标题区
    body.append(
        f'<text x="{MARGIN:.1f}" y="{y + 26:.1f}" font-family="{FONT_STACK}" '
        f'font-size="{TITLE_SIZE}" font-weight="700" '
        f'fill="{theme["title"]}">{esc(trunc(title, 44))}</text>'
    )
    y += 38
    if subtitle:
        body.append(
            f'<text x="{MARGIN:.1f}" y="{y + 14:.1f}" font-family="{FONT_STACK}" '
            f'font-size="{SUBTITLE_SIZE}" fill="{theme["text_soft"]}">'
            f'{esc(trunc(subtitle, 90))}</text>'
        )
        y += 24

    # 图例
    legend_y = y + 6
    lx = MARGIN
    legend_items = [
        ("主张", theme["claim"]),
        ("依据", theme["grounds"]),
        ("正当理由", theme["warrant"]),
        ("支撑", theme["backing"]),
        ("限定", theme["qualifier"]),
        ("反驳", theme["rebuttal"]),
    ]
    for name, (fill, stroke, _) in legend_items:
        body.append(
            f'<rect x="{lx:.1f}" y="{legend_y:.1f}" width="12" height="12" rx="3" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.2"/>'
        )
        body.append(
            f'<text x="{lx + 17:.1f}" y="{legend_y + 11:.1f}" font-family="{FONT_STACK}" '
            f'font-size="12" fill="{theme["text_soft"]}">{esc(name)}</text>'
        )
        lx += 17 + text_width(name, 12) + 18
    # 缺失图例
    body.append(
        f'<rect x="{lx:.1f}" y="{legend_y:.1f}" width="12" height="12" rx="3" '
        f'fill="{theme["missing_fill"]}" stroke="{theme["missing_stroke"]}" '
        f'stroke-width="1.2" stroke-dasharray="3 2"/>'
    )
    body.append(
        f'<text x="{lx + 17:.1f}" y="{legend_y + 11:.1f}" font-family="{FONT_STACK}" '
        f'font-size="12" fill="{theme["text_soft"]}">缺失</text>'
    )
    lx += 17 + text_width("缺失", 12) + 18
    body.append(
        f'<text x="{lx:.1f}" y="{legend_y + 11:.1f}" font-family="{FONT_STACK}" '
        f'font-size="12" fill="{theme["text_soft"]}">【推断】= 原文未明示，分析者重构</text>'
    )
    y = legend_y + 26

    # 单元面板
    for i, unit in enumerate(units):
        frag, ph = render_unit(unit, theme, y)
        body.extend(frag)
        y += ph + 18

    total_h = y + MARGIN - 18

    head = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {CANVAS_W} {total_h:.0f}" '
        f'width="{CANVAS_W}" height="{total_h:.0f}" '
        f'font-family="{FONT_STACK}">\n'
        f'<defs>\n'
        f'<marker id="arrowhead" markerWidth="9" markerHeight="7" refX="8" refY="3.5" '
        f'orient="auto">\n'
        f'<polygon points="0 0, 9 3.5, 0 7" fill="{theme["arrow"]}"/>\n'
        f'</marker>\n</defs>\n'
        f'<rect x="0" y="0" width="{CANVAS_W}" height="{total_h:.0f}" '
        f'fill="{theme["bg"]}"/>\n'
    )
    return head + "\n".join(body) + "\n</svg>\n"


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser(
        description="渲染图尔敏论证结构图 (JSON -> SVG)"
    )
    ap.add_argument("input", help="JSON 文件路径；用 - 表示从 stdin 读取")
    ap.add_argument("-o", "--output", help="输出 SVG 路径；缺省写到 stdout")
    ap.add_argument(
        "--theme", choices=sorted(THEMES.keys()), default="light", help="配色主题"
    )
    args = ap.parse_args()

    try:
        if args.input == "-":
            raw = sys.stdin.read()
        else:
            raw = Path(args.input).read_text(encoding="utf-8")
        data = json.loads(raw)
    except FileNotFoundError:
        sys.stderr.write(f"错误: 找不到输入文件 {args.input}\n")
        return 1
    except json.JSONDecodeError as e:
        sys.stderr.write(f"错误: JSON 解析失败 -> {e}\n")
        return 1

    if not isinstance(data, dict) or "units" not in data:
        sys.stderr.write("错误: JSON 顶层必须包含 'units' 数组\n")
        return 1
    if not data["units"]:
        sys.stderr.write("错误: 'units' 为空，无内容可渲染\n")
        return 1

    svg = render(data, args.theme)

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(svg, encoding="utf-8")
        sys.stderr.write(f"已生成: {out_path}\n")
    else:
        sys.stdout.write(svg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
