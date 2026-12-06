<#
.SYNOPSIS
  copy_snapshot.ps1 - 复制源资料到项目内（PowerShell 版本）
  显式排除 .env / __pycache__ / *.pyc / 危险项目专用目录
  落 source_imports.json + copy_log.txt
.NOTES
  优先 Python 版本（copy_snapshot.py），本脚本为 PowerShell 偏好者提供。
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)] [string]$Src,
    [Parameter(Mandatory=$true)] [string]$Dst,
    [Parameter(Mandatory=$true)] [string]$Ledger,
    [Parameter(Mandatory=$true)] [string]$Log
)

$ErrorActionPreference = "Stop"

$excludeFiles = @('.env', '.env.example', '*.pyc', '*.pyo', 'thumbs.db', '.DS_Store')
$excludeDirs  = @('__pycache__', '.git', '.venv', 'venv', 'env', 'node_modules', 'dist', 'build', '_rebuild_tools', '公司管理文件', '法律', '索引资料_kb')
$excludeSuffixes = @('_kb')

function Test-Excluded {
    param([string]$Rel)
    $parts = $Rel -split "[\\/]"
    foreach ($p in $parts) {
        foreach ($d in $excludeDirs) { if ($p -eq $d) { return $true } }
        foreach ($s in $excludeSuffixes) { if ($p -like "*$s") { return $true } }
    }
    $name = Split-Path -Path $Rel -Leaf
    foreach ($f in $excludeFiles) {
        if ($f -like "*.*") {
            if ($name -like $f) { return $true }
        } else {
            if ($name -eq $f) { return $true }
        }
    }
    return $false
}

function Get-Sha256 {
    param([string]$Path)
    $h = [System.Security.Cryptography.SHA256]::Create()
    try {
        $stream = [System.IO.File]::OpenRead($Path)
        try { return [BitConverter]::ToString($h.ComputeHash($stream)).Replace('-','').ToLower() } finally { $stream.Dispose(); $h.Dispose() }
    } catch {
        return $null
    }
}

if (-not (Test-Path $Src)) { Write-Error "src not found: $Src"; exit 2 }
if (-not (Test-Path $Dst)) { New-Item -ItemType Directory -Path $Dst -Force | Out-Null }

$records = New-Object System.Collections.Generic.List[object]
$stats = @{ copied=0; skipped=0; excluded=0; errors=0; total_seen=0 }

Get-ChildItem -Path $Src -Recurse -File -Force | ForEach-Object {
    $f = $_
    $stats.total_seen++
    $rel = $f.FullName.Substring($Src.Length).TrimStart('\','/').Replace('\','/')
    if (Test-Excluded -Rel $rel) {
        $stats.excluded++
        $records.Add([pscustomobject]@{ src=$f.FullName; dst="(excluded)"; rel=$rel; status="excluded" })
        return
    }
    $target = Join-Path $Dst ($rel -replace '/', [System.IO.Path]::DirectorySeparatorChar)
    $targetDir = Split-Path -Path $target -Parent
    if (-not (Test-Path $targetDir)) { New-Item -ItemType Directory -Path $targetDir -Force | Out-Null }
    $sha = Get-Sha256 -Path $f.FullName
    if ($null -eq $sha) {
        $stats.errors++
        $records.Add([pscustomobject]@{ src=$f.FullName; dst=$target; sha256=$null; status="hash_error" })
        return
    }
    if (Test-Path $target) {
        $cur = Get-Sha256 -Path $target
        if ($cur -eq $sha) {
            $stats.skipped++
            $records.Add([pscustomobject]@{ src=$f.FullName; dst=$target; sha256=$sha; status="skipped" })
            return
        }
    }
    try {
        Copy-Item -Path $f.FullName -Destination $target -Force
        $verify = Get-Sha256 -Path $target
        if ($verify -eq $sha) {
            $stats.copied++
            $records.Add([pscustomobject]@{ src=$f.FullName; dst=$target; sha256=$sha; size=$f.Length; status="copied" })
        } else {
            $stats.errors++
            $records.Add([pscustomobject]@{ src=$f.FullName; dst=$target; sha256=$sha; status="verify_failed" })
        }
    } catch {
        $stats.errors++
        $records.Add([pscustomobject]@{ src=$f.FullName; dst=$target; sha256=$sha; status="copy_error"; error=$_.Exception.Message })
    }
}

$manifest = [pscustomobject]@{
    generated_at = (Get-Date).ToString("o")
    src_root = $Src
    dst_root = $Dst
    stats = $stats
    rules = @{
        exclude_file_patterns = $excludeFiles
        exclude_dir_names = $excludeDirs
        exclude_dir_suffixes = $excludeSuffixes
    }
    records = $records
}
$manifest | ConvertTo-Json -Depth 6 | Out-File -FilePath $Ledger -Encoding utf8

$logText = @(
    "# copy_snapshot log",
    "generated_at: $((Get-Date).ToString('o'))",
    "src: $Src",
    "dst: $Dst",
    "total_seen: $($stats.total_seen)",
    "copied: $($stats.copied)",
    "skipped: $($stats.skipped)",
    "excluded: $($stats.excluded)",
    "errors: $($stats.errors)"
) -join "`n"
Out-File -FilePath $Log -InputObject $logText -Encoding utf8

Write-Host "Copied: $($stats.copied)  Skipped: $($stats.skipped)  Excluded: $($stats.excluded)  Errors: $($stats.errors)"
if ($stats.errors -gt 0) { exit 1 }
