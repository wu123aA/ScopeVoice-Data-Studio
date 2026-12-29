$ErrorActionPreference = 'Stop'
$voice = New-Object -ComObject SAPI.SpVoice
$zira = $voice.GetVoices() | Where-Object { $_.GetDescription() -like 'Microsoft Zira Desktop*' } | Select-Object -First 1
if (!$zira) { throw 'No offline English voice' }
$voice.Voice = $zira
$stream = New-Object -ComObject SAPI.SpFileStream
$stream.Format.Type = 22
$stream.Open([System.IO.Path]::Combine((Get-Location).Path,'speech.wav'),3,$false)
try {
    $voice.AudioOutputStream = $stream
    $voice.Rate = 0
    $voice.Volume = 100
    $text = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::ReadLine()))
    [void]$voice.Speak($text,16)
} finally { $stream.Close() }
