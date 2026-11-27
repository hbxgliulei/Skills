#!/usr/bin/env python3
"""把 A4 版式的 HTML 渲染成纯白底、高分辨率 PNG。

用法:
    python html2png.py 输入.html [输出.png] [--width 794] [--scale 3] [--no-trim]

行为:
    1. 复制 HTML 并注入覆盖样式：去灰底、去阴影、去 body 外边距
    2. 先用 1 倍渲染一次，测出内容实际高度
    3. 按测出的高度以 N 倍分辨率重渲染（默认 3 倍，A4 宽 794 → 2382px）

依赖:
    Pillow（用于测高）。缺失时退化为固定 A4 高度 1123 并给出提示。
    Chrome 或 Edge，任一路径可用即可。
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
]

OVERRIDE_CSS = """
<style id="__export_override">
html,body{background:#FFFFFF !important;padding:0 !important;margin:0 !important;}
.page{box-shadow:none !important;}
</style>
</head>"""


def find_browser() -> str:
    for p in CHROME_CANDIDATES:
        if p and os.path.isfile(p):
            return p
    for name in ("chrome", "google-chrome", "chromium", "msedge"):
        from shutil import which

        hit = which(name)
        if hit:
            return hit
    sys.exit("未找到 Chrome / Edge，请手动指定浏览器路径后重试。")


def patch_html(src: str, dst: str) -> None:
    html = open(src, encoding="utf-8").read()
    if "</head>" in html:
        html = html.replace("</head>", OVERRIDE_CSS, 1)
    else:
        html = OVERRIDE_CSS.replace("</head>", "") + html
    open(dst, "w", encoding="utf-8").write(html)


def render(browser: str, url: str, out: str, width: int, height: int, scale: float) -> None:
    cmd = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        f"--force-device-scale-factor={scale}",
        f"--window-size={width},{height}",
        f"--screenshot={out}",
        url,
    ]
    subprocess.run(cmd, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def content_height(png: str, fallback: int) -> int:
    try:
        from PIL import Image
    except ImportError:
        print("  ! 当前解释器无 Pillow，跳过测高，改用 A4 固定高度")
        print("    需要精确裁剪白边时，换一个装了 Pillow 的解释器运行，例如：")
        print("    <装有 Pillow 的 python> scripts/html2png.py ...")
        return fallback
    im = Image.open(png).convert("RGB")
    w, h = im.size
    px = im.load()
    bottom = h
    for y in range(h - 1, -1, -1):
        row_blank = True
        for x in range(0, w, 4):
            r, g, b = px[x, y]
            if r < 248 or g < 248 or b < 248:
                row_blank = False
                break
        if not row_blank:
            bottom = y + 1
            break
    im.close()
    return max(bottom, 200)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("html")
    ap.add_argument("png", nargs="?")
    ap.add_argument("--width", type=int, default=794, help="CSS 宽度，A4 约 794")
    ap.add_argument("--scale", type=float, default=3.0, help="设备像素比，默认 3")
    ap.add_argument("--height", type=int, default=1123, help="测高失败时的兜底高度")
    ap.add_argument("--no-trim", action="store_true", help="跳过测高，直接用 --height")
    args = ap.parse_args()

    if not os.path.isfile(args.html):
        sys.exit(f"文件不存在：{args.html}")

    out = args.png or re.sub(r"\.[^.]+$", "", args.html) + ".png"
    browser = find_browser()
    tmpdir = tempfile.mkdtemp(prefix="html2png_")
    patched = os.path.join(tmpdir, "patched.html")

    print(f"浏览器  {browser}")
    print(f"输出    {out}")
    patch_html(args.html, patched)
    url = "file:///" + os.path.abspath(patched).replace("\\", "/")

    if args.no_trim:
        height = args.height
    else:
        probe = os.path.join(tmpdir, "probe.png")
        render(browser, url, probe, args.width, 3000, 1)
        height = content_height(probe, args.height)
        print(f"内容高  {height}px")

    render(browser, url, out, args.width, height, args.scale)

    if os.path.isfile(out):
        try:
            from PIL import Image

            w, h = Image.open(out).size
            print(f"完成    {w} × {h} px   {os.path.getsize(out) / 1024:.0f} KB")
        except Exception:
            print(f"完成    {os.path.getsize(out) / 1024:.0f} KB")
    else:
        sys.exit("渲染失败，请检查浏览器是否可执行。")


if __name__ == "__main__":
    main()
