param(
    [Parameter(Mandatory=$true)][string]$ImagePath,
    [string]$Lang = "zh-Hans-CN"
)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    })[0]
    function Await($WinRtTask, $ResultType) {
        $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
        $netTask = $asTask.Invoke($null, @($WinRtTask))
        $netTask.Wait(8000) | Out-Null
        $netTask.Result
    }
    [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime] | Out-Null
    [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
    [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
    [Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime] | Out-Null
    [Windows.Media.Ocr.OcrResult, Windows.Media.Ocr, ContentType=WindowsRuntime] | Out-Null
    [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime] | Out-Null

    $absPath = (Resolve-Path -LiteralPath $ImagePath).Path
    $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($absPath)) ([Windows.Storage.StorageFile])
    $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])

    $engine = $null
    try {
        $langObj = [Windows.Globalization.Language]::new($Lang)
        if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($langObj)) {
            $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($langObj)
        }
    } catch {}
    if (-not $engine) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    }
    if (-not $engine) {
        Write-Output '{"ok":false,"error":"No WinRT OCR language pack available","lines":[]}'
        exit 0
    }

    $res = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
    $lines = @()
    foreach ($ln in $res.Lines) {
        $words = @()
        $x1 = 999999; $y1 = 999999; $x2 = 0; $y2 = 0
        foreach ($w in $ln.Words) {
            $r = $w.BoundingRect
            $wx1 = [int][math]::Floor($r.X)
            $wy1 = [int][math]::Floor($r.Y)
            $wx2 = [int][math]::Ceiling($r.X + $r.Width)
            $wy2 = [int][math]::Ceiling($r.Y + $r.Height)
            if ($wx1 -lt $x1) { $x1 = $wx1 }
            if ($wy1 -lt $y1) { $y1 = $wy1 }
            if ($wx2 -gt $x2) { $x2 = $wx2 }
            if ($wy2 -gt $y2) { $y2 = $wy2 }
            $words += [ordered]@{ text = [string]$w.Text; rect = @($wx1, $wy1, $wx2, $wy2) }
        }
        if ($x2 -gt $x1) {
            $lines += [ordered]@{
                text = [string]$ln.Text
                rect = @($x1, $y1, $x2, $y2)
                words = $words
            }
        }
    }
    $out = [ordered]@{ ok = $true; lang = [string]$engine.RecognizerLanguage.LanguageTag; lines = $lines }
    Write-Output ($out | ConvertTo-Json -Depth 6 -Compress)
} catch {
    $err = [ordered]@{ ok = $false; error = $_.Exception.Message; lines = @() }
    Write-Output ($err | ConvertTo-Json -Compress)
}
