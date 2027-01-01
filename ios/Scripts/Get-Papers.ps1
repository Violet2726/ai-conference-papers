#Requires -Version 5.1
<#
.SYNOPSIS
Download the latest successful iOS build, or verify an Actions artifact ZIP.
Only reads the build. Signing and installation stay in AltStore Classic.
#>
[CmdletBinding()]
param(
    [string]$Archive,
    [string]$Branch = 'dev/monorepo',
    [string]$Destination = (Join-Path ([Environment]::GetFolderPath('UserProfile')) 'Downloads\AI Conference Papers'),
    [switch]$AllowOlder,
    [switch]$Reveal
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repo = 'Violet2726/ai-conference-papers'
$bundle = 'io.github.violet2726.papers'
Add-Type -AssemblyName System.IO.Compression.FileSystem

function Test-PapersDeviceBinary {
    param([string]$Path, $meta)
    $zip = [IO.Compression.ZipFile]::OpenRead($Path)
    try {
        foreach ($member in $zip.Entries) {
            if ($member.FullName -cnotmatch '^Payload/Papers\.app/[^\\:]+$' -or $member.FullName -match '(^|/)\.\.(/|$)' -or
                $member.FullName -match '(embedded\.mobileprovision|_CodeSignature/|\.appex/|\.(sqlite|pdf|gz|wasm)$)') {
                throw 'Unexpected IPA contents.'
            }
        }
        $app = $zip.GetEntry('Payload/Papers.app/Papers')
        $seed = $zip.GetEntry('Payload/Papers.app/CatalogSeed.json')
        if (-not $app -or -not $zip.GetEntry('Payload/Papers.app/Info.plist') -or
            -not $seed -or $seed.Length -ne $meta.seedBytes -or $seed.Length -gt 2097152) {
            throw 'Missing app, catalog seed or Info.plist.'
        }
        $digest = [Security.Cryptography.SHA256]::Create()
        $stream = $seed.Open()
        try {
            if ([BitConverter]::ToString($digest.ComputeHash($stream)).Replace('-', '') -ne $meta.snapshot) {
                throw 'Catalog seed checksum mismatch.'
            }
        } finally { $stream.Dispose(); $digest.Dispose() }
        $fonts = @($zip.Entries | Where-Object { $_.FullName -match '\.otf$' })
        if ($fonts.Count -gt 0 -or $meta.PSObject.Properties['mathFontSha256']) {
            if ($fonts.Count -ne 1 -or $fonts[0].Name -cne 'latinmodern-math.otf' -or $fonts[0].Length -gt 2097152 -or
                $meta.swiftMath -cnotmatch '^[a-f0-9]{40}$' -or $meta.mathFontSha256 -cnotmatch '^[a-f0-9]{64}$') {
                throw 'Unexpected math font or missing release metadata.'
            }
            $digest = [Security.Cryptography.SHA256]::Create()
            $stream = $fonts[0].Open()
            try {
                if ([BitConverter]::ToString($digest.ComputeHash($stream)).Replace('-', '') -ne $meta.mathFontSha256) {
                    throw 'Math font checksum mismatch.'
                }
            } finally { $stream.Dispose(); $digest.Dispose() }
        }
        $reader = New-Object IO.BinaryReader($app.Open())
        try {
            if ($reader.ReadUInt32() -ne 4277009103 -or $reader.ReadUInt32() -ne 16777228) {
                throw 'Expected a thin arm64 Mach-O executable.'
            }
            [void]$reader.ReadUInt32()
            if ($reader.ReadUInt32() -ne 2) { throw 'Not an executable.' }
            $commands = $reader.ReadUInt32()
            $bytes = $reader.ReadUInt32()
            if ($commands -lt 1 -or $commands -gt 4096 -or $bytes -gt 1048576) { throw 'Invalid load commands.' }
            [void]$reader.ReadBytes(8)
            $used = 0
            $found = $false
            for ($i = 0; $i -lt $commands; $i++) {
                $cmd = $reader.ReadUInt32()
                $length = $reader.ReadUInt32()
                if ($length -lt 8 -or $used + $length -gt $bytes) { throw 'Invalid load command.' }
                $body = $reader.ReadBytes($length - 8)
                if ($body.Length -ne $length - 8) { throw 'Truncated binary.' }
                if ($cmd -eq 50) {
                    if ($found -or $body.Length -lt 16 -or [BitConverter]::ToUInt32($body, 0) -ne 2 -or
                        [BitConverter]::ToUInt32($body, 4) -ne 1703936) { throw 'Expected iPhoneOS 26.0, not a simulator.' }
                    $found = $true
                }
                $used += $length
            }
            if (-not $found -or $used -ne $bytes) { throw 'Missing iPhone build information.' }
        } finally { $reader.Dispose() }
    } finally { $zip.Dispose() }
}

$work = Join-Path ([IO.Path]::GetTempPath()) ('papers-' + [Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($work)
try {
    $run = $null
    if ($Archive) {
        $file = Get-Item -LiteralPath $Archive
        $zip = [IO.Compression.ZipFile]::OpenRead($file.FullName)
        try {
            if ($zip.Entries.Count -ne 2) { throw 'Choose the complete Papers-iPhone Actions ZIP.' }
            foreach ($entry in $zip.Entries) {
                if ($entry.FullName -cnotmatch '^(manifest\.json|Papers-[0-9]+(\.[0-9]+){1,2}-[1-9][0-9]*\.ipa)$' -or
                    $entry.Length -gt 1073741824) { throw 'Unexpected artifact entry.' }
                $target = Join-Path $work $entry.FullName
                [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target, $false)
            }
        } finally { $zip.Dispose() }
    } else {
        if (-not (Get-Command gh -CommandType Application -ErrorAction SilentlyContinue)) {
            throw 'Supply -Archive with a GitHub Actions ZIP, or install GitHub CLI and sign in locally.'
        }
        # A publication or cloud update need not rebuild the app. Find the
        # latest successful iPhone artifact, including when newer runs lack one.
        $page = 1
        do {
            $list = gh api "repos/$repo/actions/artifacts?per_page=100&page=$page" | ConvertFrom-Json
            if ($LASTEXITCODE -ne 0) { throw 'Could not list Actions artifacts.' }
            foreach ($item in $list.artifacts) {
                if ($item.expired -or $item.name -cnotmatch '^Papers-iPhone-([1-9]\d*)$' -or
                    $item.workflow_run.head_branch -cne $Branch) { continue }
                $number = [int]$Matches[1]
                if ($run -and $run.run_number -ge $number) { continue }
                $buildRun = gh api "repos/$repo/actions/runs/$($item.workflow_run.id)" | ConvertFrom-Json
                if ($LASTEXITCODE -ne 0) { throw 'Could not verify workflow origin.' }
                if ($buildRun.path -ceq '.github/workflows/ci.yml' -and
                    $buildRun.head_repository.full_name -ceq $repo -and $buildRun.head_branch -ceq $Branch -and
                    $buildRun.head_sha -ceq $item.workflow_run.head_sha -and $buildRun.run_number -eq $number -and
                    $buildRun.event -cin @('push', 'workflow_dispatch') -and $buildRun.conclusion -ceq 'success') {
                    $run = $buildRun
                }
            }
            $page++
        } while (-not $run -and $list.artifacts.Count -eq 100)
        if (-not $run) { throw 'No unexpired successful iPhone build is available.' }
        gh run download $run.id --repo $repo --name "Papers-iPhone-$($run.run_number)" --dir $work
        if ($LASTEXITCODE -ne 0) { throw 'Download failed. Use -Archive with the ZIP from the successful run.' }
    }
    $manifest = Join-Path $work 'manifest.json'
    if ((Get-Item -LiteralPath $manifest).Length -gt 16384) { throw 'Invalid delivery manifest.' }
    $meta = Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($meta.bundle -cne $bundle -or $meta.signed -isnot [bool] -or $meta.signed -or
        $meta.platform -cne 'iphoneos' -or $meta.arch -cne 'arm64' -or $meta.minimumOS -cne '26.0' -or
        $meta.commit -cnotmatch '^[0-9a-f]{40}$' -or $meta.sha256 -cnotmatch '^[0-9a-f]{64}$' -or
        $meta.catalogBundled -isnot [bool] -or $meta.catalogBundled -or $meta.coreVersion -cnotmatch '^\d+\.\d+\.\d+$' -or
        $meta.snapshot -cnotmatch '^[0-9a-f]{64}$' -or $meta.papers -lt 1 -or
        $meta.version -cnotmatch '^[0-9]+(\.[0-9]+){1,2}$' -or [string]$meta.build -cnotmatch '^[1-9][0-9]*$' -or
        $meta.file -cne "Papers-$($meta.version)-$($meta.build).ipa") { throw 'Unexpected build manifest.' }
    if ($run -and ($run.head_sha -cne $meta.commit -or $run.run_number -ne $meta.build)) {
        throw 'Artifact does not match the selected GitHub commit.'
    }
    $source = Join-Path $work $meta.file
    if ((Get-Item -LiteralPath $source).Length -ne $meta.bytes -or
        (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash -ne $meta.sha256) { throw 'IPA checksum mismatch.' }
    Test-PapersDeviceBinary -Path $source -meta $meta

    $destinationPath = [IO.Path]::GetFullPath($Destination)
    [void][IO.Directory]::CreateDirectory($destinationPath)
    $target = Join-Path $destinationPath $meta.file
    $last = Join-Path $destinationPath 'Papers.latest.json'
    $previous = 0
    if (Test-Path -LiteralPath $last) {
        $old = Get-Content -LiteralPath $last -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($old.bundle -cne $bundle) { throw 'Unrecognized state file. Choose another directory.' }
        $previous = [long]$old.build
        if ($previous -gt [long]$meta.build -and -not $AllowOlder) { throw 'A newer build is already saved.' }
    }
    if (Test-Path -LiteralPath $target) {
        if ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ne $meta.sha256) {
            throw 'A different file exists with this name. No file was overwritten.'
        }
    } else {
        $stage = $target + '.' + [Guid]::NewGuid().ToString('N') + '.tmp'
        try {
            [IO.File]::Copy($source, $stage, $false)
            [IO.File]::Move($stage, $target)
        } finally {
            if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage }
        }
    }
    if ([long]$meta.build -ge $previous) { [IO.File]::Copy($manifest, $last, $true) }
    [PSCustomObject]@{
        IPA = $target
        Version = "$($meta.version) ($($meta.build))"
        PreviousDownload = $previous
        Device = 'iPhone arm64, iOS 26.0+'
        BundleBeforeSigning = $meta.bundle
        SHA256 = $meta.sha256
        Commit = $meta.commit
        Signed = $false
        AltServerRunning = [bool](Get-Process -Name AltServer -ErrorAction SilentlyContinue)
    }
    if ($Reveal -and $env:OS -eq 'Windows_NT') {
        Start-Process -FilePath 'explorer.exe' -ArgumentList ('/select,"' + $target + '"')
    }
} finally {
    Remove-Item -LiteralPath $work -Force -Recurse
}
