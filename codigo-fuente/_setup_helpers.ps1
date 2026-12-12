# Helpers para Setup Application.bat — Ambilight Control
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('CreateShortcut','CleanShortcuts','SetAutostart','Verify')]
    [string]$Action,

    [string]$LnkPath = '',
    [string]$Target = '',
    [string]$Arguments = '',
    [string]$WorkingDir = '',
    [string]$IconPath = '',
    [string]$SearchDir = '',
    [string]$AppName = 'AmbilightControl',
    [string]$ExePath = ''
)

$ErrorActionPreference = 'Stop'

function Normalize-Path([string]$p) {
    if ([string]::IsNullOrWhiteSpace($p)) { return $p }
    # Quitar comillas residuales y barra final (rompe el parseo de -File)
    $p = $p.Trim().Trim('"')
    while ($p.EndsWith('\') -or $p.EndsWith('/')) {
        $p = $p.Substring(0, $p.Length - 1)
    }
    return $p
}

function Create-AppShortcut {
    param($LnkPath, $Target, $Arguments, $WorkingDir, $IconPath)

    $LnkPath    = Normalize-Path $LnkPath
    $Target     = Normalize-Path $Target
    $WorkingDir = Normalize-Path $WorkingDir
    $IconPath   = Normalize-Path $IconPath
    if ($null -eq $Arguments) { $Arguments = '' }

    if (-not (Test-Path -LiteralPath $Target)) {
        throw "El ejecutable no existe: $Target"
    }

    $lnkDir = Split-Path -Parent $LnkPath
    if ($lnkDir -and -not (Test-Path -LiteralPath $lnkDir)) {
        New-Item -ItemType Directory -Path $lnkDir -Force | Out-Null
    }

    $ws = New-Object -ComObject WScript.Shell
    $s = $ws.CreateShortcut($LnkPath)
    $s.TargetPath       = $Target
    $s.Arguments        = $Arguments
    $s.WorkingDirectory = $WorkingDir
    $s.WindowStyle      = 1
    $s.Description      = 'Ambilight Control'
    if ($IconPath -and (Test-Path -LiteralPath $IconPath)) {
        $s.IconLocation = "$IconPath,0"
    } else {
        $s.IconLocation = "$Target,0"
    }
    $s.Save()

    if (-not (Test-Path -LiteralPath $LnkPath)) {
        throw "No se creo el acceso directo: $LnkPath"
    }
    Write-Host "  Creado: $LnkPath"
}

function Clean-OldShortcuts {
    param($SearchDir, $CurrentExe)

    $SearchDir  = Normalize-Path $SearchDir
    $CurrentExe = Normalize-Path $CurrentExe

    if (-not $SearchDir -or -not (Test-Path -LiteralPath $SearchDir)) { return }

    $currentFull = $null
    try { $currentFull = [System.IO.Path]::GetFullPath($CurrentExe) } catch { $currentFull = $CurrentExe }

    Get-ChildItem -LiteralPath $SearchDir -Filter '*.lnk' -ErrorAction SilentlyContinue | ForEach-Object {
        $lnk = $_.FullName
        $base = $_.Name
        $remove = $false

        if ($base -match '(?i)Ambilight') { $remove = $true }

        try {
            $sh = New-Object -ComObject WScript.Shell
            $s  = $sh.CreateShortcut($lnk)
            $t  = [string]$s.TargetPath
            $a  = [string]$s.Arguments
            if ($t -match '(?i)python(w)?\.exe' -and ($a -match '(?i)main\.py' -or $a -match '(?i)Ambilight')) {
                $remove = $true
            }
            if ($t -match '(?i)main\.py') { $remove = $true }
            if ($t -match '(?i)AmbilightControl\.exe') { $remove = $true }
            if ($base -match '(?i)Ambilight' -and $currentFull -and ($t -ne $currentFull)) {
                $remove = $true
            }
        } catch {}

        if ($remove) {
            Remove-Item -LiteralPath $lnk -Force -ErrorAction SilentlyContinue
            Write-Host "  Eliminado obsoleto: $lnk"
        }
    }
}

function Set-Autostart {
    param($ExePath, $AppName)

    $ExePath = Normalize-Path $ExePath
    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
    $cmd = "`"$ExePath`" --autostart"

    $existing = $null
    try {
        $existing = (Get-ItemProperty -Path $key -Name $AppName -ErrorAction SilentlyContinue).$AppName
    } catch {}

    if ($existing) {
        if ($existing -eq $cmd) {
            Write-Host "  Entrada del Registro ya correcta."
            return
        }
        Remove-ItemProperty -Path $key -Name $AppName -ErrorAction SilentlyContinue
        Write-Host "  Entrada anterior del Registro eliminada (target obsoleto)."
    }

    Set-ItemProperty -Path $key -Name $AppName -Value $cmd -Type String
    $check = (Get-ItemProperty -Path $key -Name $AppName -ErrorAction Stop).$AppName
    if ($check -ne $cmd) { throw "Verificacion del Registro fallo" }
    Write-Host "  OK  $cmd"
}

function Verify-Autostart {
    param($AppName)
    $v = $null
    try {
        $v = (Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name $AppName -ErrorAction SilentlyContinue).$AppName
    } catch {}
    if ($v -and ($v -like '*ambilight-control.exe*') -and ($v -like '*--autostart*')) {
        Write-Host "  OK  Verificacion Registro"
        exit 0
    }
    Write-Host "  FALLO verificacion Registro"
    exit 1
}

try {
    switch ($Action) {
        'CreateShortcut' {
            Create-AppShortcut -LnkPath $LnkPath -Target $Target -Arguments $Arguments `
                               -WorkingDir $WorkingDir -IconPath $IconPath
        }
        'CleanShortcuts' {
            Clean-OldShortcuts -SearchDir $SearchDir -CurrentExe $ExePath
        }
        'SetAutostart' {
            Set-Autostart -ExePath $ExePath -AppName $AppName
        }
        'Verify' {
            Verify-Autostart -AppName $AppName
        }
    }
} catch {
    Write-Host "  ERROR: $($_.Exception.Message)"
    exit 1
}
