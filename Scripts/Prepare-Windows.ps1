#Requires -Version 5.1
<#
.SYNOPSIS
Inspect Windows prerequisites. With -Stage, verify the official AltServer
download and put the installer in Downloads without starting it or signing in.
#>
[CmdletBinding()]
param(
    [switch]$Stage,
    [string]$Archive,
    [string]$Destination = (Join-Path ([Environment]::GetFolderPath('UserProfile')) 'Downloads\AI Conference Papers'),
    [switch]$Reveal
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$windowsHost = $env:OS -eq 'Windows_NT'
$release = '1.8.8'
$url = 'https://cdn.altstore.io/file/altstore/altinstaller.zip'
$expected = @{
    'setup.exe' = 'e165103dbc3fb092c5115b0f0e7148c073b9c0bee72f075acb5d26b2cf01d4c4'
    'AltInstaller.msi' = 'fd2a07dea7414fdf4cf78b851cc4cc92ecb9221e63b9cbf763ae20fea6b13f0e'
}

# Report versions and presence only. Do not enumerate pairing files or print
# device instance IDs, account names, certificate information or network data.
$running = [bool](Get-Process -Name AltServer -ErrorAction SilentlyContinue)
$status = [ordered]@{
    Windows = $windowsHost
    iTunesStoreVersion = $null
    iTunesStore = 'https://apps.microsoft.com/detail/9pb2mz1zmb1s'
    AltServerVersion = $null
    AltServerRunning = $running
    AppleMobileDeviceService = $null
    iPhoneUSBDetected = $null
    Guide = 'https://faq.altstore.io/altstore-classic/how-to-install-altstore-windows'
    VerifiedInstaller = $null
    InstallerVersion = $null
}
if ($windowsHost) {
    if (Get-Command Get-AppxPackage -ErrorAction SilentlyContinue) {
        $status.iTunesStoreVersion = Get-AppxPackage -Name AppleInc.iTunes -ErrorAction SilentlyContinue |
            Select-Object -First 1 -ExpandProperty Version
    }
    $areas = @('HKLM:\SOFTWARE\Microsoft', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft', 'HKCU:\SOFTWARE\Microsoft')
    foreach ($area in $areas) {
        $found = Get-ItemProperty -Path "$area\Windows\CurrentVersion\Uninstall\*" -ErrorAction SilentlyContinue |
            Where-Object { $_.PSObject.Properties['DisplayName'] -and $_.DisplayName -eq 'AltServer' } |
            Select-Object -First 1
        if ($found -and $found.PSObject.Properties['DisplayVersion']) {
            $status.AltServerVersion = $found.DisplayVersion
            break
        }
    }
    $status.AppleMobileDeviceService = Get-Service -Name 'Apple Mobile Device Service' -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty Status
    if (Get-Command Get-PnpDevice -ErrorAction SilentlyContinue) {
        $status.iPhoneUSBDetected = [bool](Get-PnpDevice -PresentOnly -FriendlyName 'Apple iPhone' -ErrorAction SilentlyContinue |
            Where-Object { $_.Status -eq 'OK' } | Select-Object -First 1)
    }
}

if ($Stage -or $Archive) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $root = [IO.Path]::GetFullPath($Destination)
    $target = Join-Path $root "AltServer-$release"
    $temp = Join-Path $root ('.verify-' + [Guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($temp)
    try {
        if ($Archive) {
            $file = (Get-Item -LiteralPath $Archive).FullName
        } else {
            $file = Join-Path $temp 'download.zip'
            $ProgressPreference = 'SilentlyContinue'
            Invoke-WebRequest -UseBasicParsing -Uri $url -MaximumRedirection 0 -TimeoutSec 120 -OutFile $file
        }
        if ((Get-Item -LiteralPath $file).Length -gt 33554432) { throw 'Unexpected archive size.' }
        $verified = Join-Path $temp 'verified'
        [void][IO.Directory]::CreateDirectory($verified)
        $zip = [IO.Compression.ZipFile]::OpenRead($file)
        try {
            foreach ($name in $expected.Keys) {
                $part = $zip.GetEntry($name)
                if (-not $part -or $part.Length -gt 33554432) { throw 'Expected the official AltInstaller ZIP.' }
                $path = Join-Path $verified $name
                [IO.Compression.ZipFileExtensions]::ExtractToFile($part, $path, $false)
                if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne $expected[$name]) {
                    throw "Installer differs from AltServer $release. Check the official guide for an update."
                }
                if ($windowsHost) {
                    Set-Content -LiteralPath $path -Stream Zone.Identifier -Encoding ASCII -Value @(
                        '[ZoneTransfer]', 'ZoneId=3', "HostUrl=$url"
                    )
                }
            }
        } finally { $zip.Dispose() }
        if (Test-Path -LiteralPath $target) {
            if (@(Get-ChildItem -LiteralPath $target -Force).Count -ne 2) { throw 'Choose a clean installer directory.' }
            foreach ($name in $expected.Keys) {
                if ((Get-FileHash -LiteralPath (Join-Path $target $name) -Algorithm SHA256).Hash -ne $expected[$name]) {
                    throw 'Existing files differ. Nothing overwritten.'
                }
            }
        } else { [IO.Directory]::Move($verified, $target) }
        $status.VerifiedInstaller = Join-Path $target 'setup.exe'
        $status.InstallerVersion = $release
        if ($Reveal -and $windowsHost) { Start-Process -FilePath 'explorer.exe' -ArgumentList ('"' + $target + '"') }
    } finally { Remove-Item -LiteralPath $temp -Recurse -Force }
}
[PSCustomObject]$status
