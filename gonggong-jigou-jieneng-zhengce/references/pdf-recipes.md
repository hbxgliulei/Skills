# PDF 制作与排版技术手册

## 一、总体选择

| 素材形态 | 处理方式 |
| --- | --- |
| 官方 PDF | 直接下载，必要时用 pypdf 合并/拆页 |
| 官方 Word | WPS/Word COM 转 PDF，保留文号与版记 |
| 官网 HTML 正文 | 先整理成 Markdown，再排公文样式 HTML，Edge 无头打印 |
| 逐页扫描图 | img2pdf 合成 A4 |
| 一张超长图（一图读懂） | 按内容切页，加封面说明，合并 PDF |

## 二、Edge 无头打印

```powershell
& "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" `
  --headless=new --disable-gpu --no-pdf-header-footer `
  "--print-to-pdf=C:\out\文件.pdf" `
  ([System.Uri]"C:\out\文件.html").AbsoluteUri `
  "--user-data-dir=C:\Temp\edge_profile"
```

要点：

- `--no-pdf-header-footer` 去掉页眉页脚。
- `--user-data-dir` 用临时目录，避免占用用户配置。
- 打印后等 2 秒左右再读文件；脚本里用 `os.path.exists` 判断。
- 页面 CSS 用 `@page { size: A4; margin: 26mm 24mm 24mm 26mm; }`。

## 三、公文样式 CSS（可直接用）

```css
@page { size: A4; margin: 26mm 24mm 24mm 26mm; }
body { font-family: "仿宋_GB2312","仿宋","FangSong",serif; font-size: 15.5pt; line-height: 1.7; }
.agency { text-align:center; font-family:"方正小标宋简体","宋体",serif; font-size:17pt; font-weight:bold; }
.docno { text-align:center; font-size:15.5pt; }
.title { text-align:center; font-family:"方正小标宋简体","宋体",serif; font-size:21pt; line-height:1.5; }
h2 { font-family:"黑体","SimHei",sans-serif; font-size:15.5pt; font-weight:normal; text-indent:2em; }
p { text-indent:2em; text-align:justify; margin:0 0 2mm 0; }
table { width:100%; border-collapse:collapse; font-size:10.5pt; }
th,td { border:0.6pt solid #555; padding:1.6mm 2mm; vertical-align:top; }
th { background:#f2f2f2; font-family:"黑体","SimHei",sans-serif; font-weight:normal; }
```

首页封面页信息多时，字号压到 10.5～11pt 才能收进一页。

## 四、WPS / Word COM 转 PDF

```powershell
$w = New-Object -ComObject KWps.Application   # WPS
$w.Visible = $false
$d = $w.Documents.Open($doc,$false,$true)
$d.SaveAs($pdf,17)                            # 17 = PDF
$d.Close(0); $w.Quit()
```

WPS 不可用时换 Word：

```powershell
$w = New-Object -ComObject Word.Application
$w.Visible = $false
$d = $w.Documents.Open($doc,$false,$true)
$d.SaveAs([ref]$pdf,[ref]17)
$d.Close(0); $w.Quit()
```

## 五、扫描图合成 A4

img2pdf 没有 `A4` 常量，需自己算：

```python
import img2pdf, glob
ps = (img2pdf.mm_to_pt(210), img2pdf.mm_to_pt(297))
files = sorted(glob.glob("*.jpg"))
open("out.pdf","wb").write(img2pdf.convert(files, layout_fun=img2pdf.get_layout_fun(ps)))
```

600×849 的网页扫描图直接铺 A4 会略模糊，但可读；有更大原图优先用原图。

## 六、PDF 合并与拆页

```python
from pypdf import PdfWriter, PdfReader
w = PdfWriter()
for p in ["通知.pdf","方案.pdf"]:
    for page in PdfReader(p).pages:
        w.append(page)
w.write("合并.pdf")
```

## 七、超长“一图读懂”切页

问题：长图直接缩放成 A4 会字太小；按固定高度切会把标题/卡片切断。

做法：

1. 用 PIL 逐行计算灰度均值 `mean` 与标准差 `pstdev`。
2. 给每行打分：`score = stdev + (600 if mean>215 else 0) + (300 if mean<60 else 0)`。
   - 高分＝空白行、纯色块边界，适合切。
   - 低分＝有文字/图形的行，避开。
3. 设定目标切点（按总高均分），在目标 ±1100px 内找 score 最低的行。
4. 切完检查每页顶部没有半截标题、底部没有断行。

## 八、下载与目录

- 批量下载优先 `curl.exe -sS -L -o <path> <url>`；`Invoke-WebRequest -OutFile` 在部分环境会报“CreateProcessW failed”。
- 下载前先 `New-Item -ItemType Directory -Force` 建目录，目录不存在 curl 会报 error 23。
- 文件名含 `“”` 等全角引号时，PowerShell 双引号字符串会被截断；改用单引号或去掉引号字符。
- 下载后核对文件大小，0 字节说明被反爬或 404。

## 九、验收

```python
from pypdf import PdfReader
print(len(PdfReader("文件.pdf").pages))
```

再用 Read 工具看第 1 页和末页，确认红头/文号/版记/页码正常。清单里的页数必须与 `len(pages)` 一致。
