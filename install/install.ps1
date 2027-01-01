# Installs Memory OS for this user on Windows, without administrator rights:
#   powershell -ExecutionPolicy ByPass -c "irm https://github.com/omidiz/Memory-OS/releases/latest/download/install.ps1 | iex"
# It fetches uv (https://docs.astral.sh/uv/) if it is missing, which brings its own Python.

& {
    $ErrorActionPreference = "Stop"
    $ProgressPreference = "SilentlyContinue"  # the progress bar makes downloads very slow
    # The release workflow writes the address of its own release here.
    $from = if ($env:MEMORY_OS_FROM) { $env:MEMORY_OS_FROM } else { "@RELEASE@" }
    $wheel = "@WHEEL@"

    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        $env:Path = "$HOME\.local\bin;$env:Path"
        if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
            powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
        }
    }
    $folder = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid())
    New-Item -ItemType Directory $folder | Out-Null
    try {
        foreach ($file in $wheel, "constraints.txt") {
            Invoke-WebRequest -UseBasicParsing "$from/$file" -OutFile "$folder\$file"
        }
        # The constraints are the exact versions that were tested.
        uv tool install --force --python 3.13 --constraints "$folder\constraints.txt" "$folder\$wheel"
        if ($LASTEXITCODE) { throw "The installation failed" }
        & "$(uv tool dir --bin)\memory-os.exe" shortcut
        if ($LASTEXITCODE) { throw "The entry in the Start menu could not be made" }
    }
    finally {
        Remove-Item -Recurse -Force $folder
    }
    Write-Host ""
    Write-Host "Memory OS is installed. Open it from the Start menu."
    Write-Host "The first start downloads the models, about 0.7 GB."
}
