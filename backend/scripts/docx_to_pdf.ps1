# Convert the reviewer-response DOCX to PDF with the installed Word.
# Usage: powershell.exe -NoProfile -ExecutionPolicy Bypass -File docx_to_pdf.ps1 -InputFile <docx> -OutputFile <pdf>
param(
    [Parameter(Mandatory = $true)][string]$InputFile,
    [Parameter(Mandatory = $true)][string]$OutputFile
)

$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
try {
    $doc = $word.Documents.Open($InputFile, $false, $true)
    # 17 = wdExportFormatPDF
    $doc.ExportAsFixedFormat($OutputFile, 17)
    $doc.Close($false)
    Write-Output "converted: $OutputFile"
}
finally {
    $word.Quit()
    [System.Runtime.Interopservices.Marshal]::ReleaseComObject($word) | Out-Null
}
