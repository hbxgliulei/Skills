# 用 WPS 或 Word COM 把 doc/docx 转成 PDF
# 用法: powershell -File doc_to_pdf.ps1 输入.doc 输出.pdf
param(
    [Parameter(Mandatory=$true)][string]$InputPath,
    [Parameter(Mandatory=$true)][string]$OutputPath
)
$ErrorActionPreference = 'Stop'
$in = (Resolve-Path -LiteralPath $InputPath).Path
$out = [System.IO.Path]::GetFullPath($OutputPath)
New-Item -ItemType Directory -Force -Path (Split-Path $out) | Out-Null

function Try-Convert($progId) {
    $app = New-Object -ComObject $progId
    try { $app.Visible = $false } catch {}
    $doc = $app.Documents.Open($in, $false, $true)
    try {
        $doc.SaveAs($out, 17)
    } finally {
        $doc.Close(0)
        $app.Quit()
    }
}

$ok = $false
foreach ($prog in @('KWps.Application', 'Word.Application')) {
    try {
        Try-Convert $prog
        if (Test-Path -LiteralPath $out) { $ok = $true; Write-Output "OK ($prog) -> $out"; break }
    } catch {
        Write-Output "SKIP $prog : $($_.Exception.Message)"
    }
}
if (-not $ok) { Write-Error "转换失败：$in"; exit 1 }
