#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""目录内扫描图按文件名排序合成 A4 PDF.

用法:
    python images_to_pdf.py 图片目录 输出.pdf
支持 jpg/jpeg/png/bmp/tif；按文件名自然排序（01,02,...,10）。
"""
import argparse
import glob
import os
import re

import img2pdf


def natural_key(path):
    name = os.path.basename(path)
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image_dir")
    ap.add_argument("output_pdf")
    args = ap.parse_args()
    exts = ("*.jpg", "*.jpeg", "*.png", "*.bmp", "*.tif", "*.tiff")
    files = []
    for e in exts:
        files += glob.glob(os.path.join(args.image_dir, e))
    files = sorted(files, key=natural_key)
    if not files:
        raise SystemExit("目录内没有图片：" + args.image_dir)
    ps = (img2pdf.mm_to_pt(210), img2pdf.mm_to_pt(297))
    out = os.path.abspath(args.output_pdf)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "wb") as f:
        f.write(img2pdf.convert(files, layout_fun=img2pdf.get_layout_fun(ps)))
    print(f"OK {out} pages={len(files)}")


if __name__ == "__main__":
    main()
