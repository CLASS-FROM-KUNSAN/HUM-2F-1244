# Expand a .tar.gz WITHOUT tar.exe (dot-source this file, then call Expand-TarGz).
#
# Why: tar.exe ships with Windows 10 1803 (build 17063) and later. Windows 10 1607
# LTSB (build 14393) and 1703/1709 do not have it, so bootstrap_python.ps1 could not
# unpack the pinned CPython runtime there (user decision 2026-12-26: Windows 10
# 14393 must be supported). PowerShell 5.1 + .NET 4.6 on those builds do have
# System.IO.Compression.GZipStream, so this reads the tar stream directly.
#
# Supports: ustar (with prefix), GNU long names ('L'), pax headers ('x' path=),
# regular files ('0' / NUL), directories ('5'). Global pax ('g') and long link
# names ('K') are skipped; links ('1'/'2') are skipped with a warning.
# Safety: an entry with an absolute path, a drive letter or '..' is refused.

function Read-TarBlock {
    param($Stream, [byte[]]$Buffer, [int]$Count)
    $off = 0
    while ($off -lt $Count) {
        $n = $Stream.Read($Buffer, $off, $Count - $off)
        if ($n -le 0) { return $false }
        $off += $n
    }
    return $true
}

function Get-TarString {
    param([byte[]]$Header, [int]$Offset, [int]$Length)
    $end = $Offset
    $stop = $Offset + $Length
    while ($end -lt $stop -and $Header[$end] -ne 0) { $end++ }
    return [Text.Encoding]::UTF8.GetString($Header, $Offset, $end - $Offset)
}

function Get-TarOctal {
    param([byte[]]$Header, [int]$Offset, [int]$Length)
    if (($Header[$Offset] -band 0x80) -ne 0) {
        # GNU base-256 (sizes of 8 GiB and more)
        [long]$v = 0
        for ($i = $Offset + 1; $i -lt $Offset + $Length; $i++) { $v = ($v * 256) + $Header[$i] }
        return $v
    }
    $s = (Get-TarString $Header $Offset $Length).Trim().Trim([char]0)
    if (-not $s) { return [long]0 }
    return [Convert]::ToInt64($s, 8)
}

function Read-TarData {
    param($Stream, [long]$Size)
    $ms = New-Object IO.MemoryStream
    $buf = New-Object byte[] 65536
    [long]$left = $Size
    while ($left -gt 0) {
        $want = [int][Math]::Min([long]$buf.Length, $left)
        $n = $Stream.Read($buf, 0, $want)
        if ($n -le 0) { throw 'truncated tar data' }
        $ms.Write($buf, 0, $n)
        $left -= $n
    }
    return $ms.ToArray()
}

function Skip-TarPadding {
    param($Stream, [long]$Size)
    $pad = (512 - ($Size % 512)) % 512
    if ($pad -gt 0) {
        $tmp = New-Object byte[] $pad
        if (-not (Read-TarBlock $Stream $tmp $pad)) { throw 'truncated tar padding' }
    }
}

function Resolve-TarTarget {
    param([string]$Root, [string]$Name)
    $rel = $Name.Replace('\', '/')
    while ($rel.StartsWith('./')) { $rel = $rel.Substring(2) }
    $rel = $rel.TrimEnd('/')
    if (-not $rel) { return $null }
    if ($rel.StartsWith('/') -or $rel -match '^[A-Za-z]:' -or ($rel.Split('/') -contains '..')) {
        throw ('refusing unsafe tar entry: ' + $Name)
    }
    $full = [IO.Path]::GetFullPath([IO.Path]::Combine($Root, $rel.Replace('/', '\')))
    if (-not $full.StartsWith($Root.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw ('refusing tar entry outside the target: ' + $Name)
    }
    return $full
}

function Expand-TarGz {
    param([Parameter(Mandatory = $true)][string]$Archive, [Parameter(Mandatory = $true)][string]$Into)
    New-Item -ItemType Directory -Path $Into -Force | Out-Null
    $root = [IO.Path]::GetFullPath($Into)
    $fs = [IO.File]::OpenRead($Archive)
    $gz = New-Object IO.Compression.GZipStream($fs, [IO.Compression.CompressionMode]::Decompress)
    $count = 0
    try {
        $hdr = New-Object byte[] 512
        $nextName = $null
        while ($true) {
            if (-not (Read-TarBlock $gz $hdr 512)) { break }
            $zero = $true
            for ($i = 0; $i -lt 512; $i++) { if ($hdr[$i] -ne 0) { $zero = $false; break } }
            if ($zero) { break }                                   # end-of-archive block
            $name = Get-TarString $hdr 0 100
            $size = Get-TarOctal $hdr 124 12
            $type = [char]$hdr[156]
            if ((Get-TarString $hdr 257 5) -eq 'ustar') {
                $prefix = Get-TarString $hdr 345 155
                if ($prefix) { $name = $prefix + '/' + $name }
            }
            if ($nextName) { $name = $nextName; $nextName = $null }

            if ($type -eq 'L') {                                   # GNU long name for the next entry
                $nextName = [Text.Encoding]::UTF8.GetString((Read-TarData $gz $size)).TrimEnd([char]0)
                Skip-TarPadding $gz $size; continue
            }
            if ($type -eq 'x') {                                   # pax header: take path=
                $text = [Text.Encoding]::UTF8.GetString((Read-TarData $gz $size))
                foreach ($rec in $text.Split("`n")) {
                    $sp = $rec.IndexOf(' ')
                    if ($sp -lt 0) { continue }
                    $kv = $rec.Substring($sp + 1)
                    if ($kv.StartsWith('path=')) { $nextName = $kv.Substring(5) }
                }
                Skip-TarPadding $gz $size; continue
            }
            if ($type -eq 'g' -or $type -eq 'K') {
                [void](Read-TarData $gz $size); Skip-TarPadding $gz $size; continue
            }

            $target = Resolve-TarTarget $root $name
            if ($type -eq '5') {
                if ($target) { New-Item -ItemType Directory -Path $target -Force | Out-Null }
                continue
            }
            if ($type -eq '0' -or [int]$type -eq 0) {
                if ($target) {
                    $dir = [IO.Path]::GetDirectoryName($target)
                    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
                    $out = [IO.File]::Create($target)
                    try {
                        $buf = New-Object byte[] 65536
                        [long]$left = $size
                        while ($left -gt 0) {
                            $want = [int][Math]::Min([long]$buf.Length, $left)
                            $n = $gz.Read($buf, 0, $want)
                            if ($n -le 0) { throw 'truncated tar file data' }
                            $out.Write($buf, 0, $n)
                            $left -= $n
                        }
                    } finally { $out.Dispose() }
                    $count++
                } else { [void](Read-TarData $gz $size) }
                Skip-TarPadding $gz $size
                continue
            }
            Write-Warning ('skipping tar entry of type ' + $type + ': ' + $name)
            [void](Read-TarData $gz $size); Skip-TarPadding $gz $size
        }
    } finally {
        $gz.Dispose(); $fs.Dispose()
    }
    return $count
}
