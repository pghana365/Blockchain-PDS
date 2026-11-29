[CmdletBinding()]
param(
    [string]$OutputPath
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path.TrimEnd([char[]]@("\", "/"))

if ([string]::IsNullOrWhiteSpace($OutputPath)) {
    $parent = Split-Path $root -Parent
    $projectName = Split-Path $root -Leaf
    $OutputPath = Join-Path $parent ($projectName + "-submission.zip")
}
$OutputPath = [System.IO.Path]::GetFullPath($OutputPath)
if ($OutputPath.StartsWith($root + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "The submission ZIP must be saved outside the project folder."
}

$outputDirectory = Split-Path $OutputPath -Parent
if (-not (Test-Path -LiteralPath $outputDirectory)) {
    New-Item -ItemType Directory -Path $outputDirectory -Force | Out-Null
}
if (Test-Path -LiteralPath $OutputPath) {
    Remove-Item -LiteralPath $OutputPath -Force
}

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$script:ProjectRoot = $root
$script:Archive = [System.IO.Compression.ZipFile]::Open(
    $OutputPath,
    [System.IO.Compression.ZipArchiveMode]::Create
)
$script:EntryNames = New-Object "System.Collections.Generic.List[string]"
$excludedDirectories = @(
    ".git", ".venv", "venv", "node_modules", "wallet", "__pycache__",
    ".pytest_cache", ".vscode", ".idea", "instance", "coverage"
)
$excludedExtensions = @(
    ".pyc", ".pyo", ".log", ".sqlite", ".sqlite3", ".db", ".key", ".pem", ".p12", ".pfx"
)

function Add-SubmissionDirectory {
    param([string]$Directory)

    foreach ($item in Get-ChildItem -LiteralPath $Directory -Force) {
        if ($item.PSIsContainer) {
            if ($excludedDirectories -contains $item.Name) { continue }
            Add-SubmissionDirectory -Directory $item.FullName
            continue
        }

        $name = $item.Name
        $extension = $item.Extension.ToLowerInvariant()
        $isLocalEnv = ($name -eq ".env") -or ($name -like ".env.*" -and $name -ne ".env.example")
        if ($isLocalEnv -or ($name -match "_sk$") -or
            ($excludedExtensions -contains $extension) -or
            $name -in @("Thumbs.db", ".DS_Store")) {
            continue
        }

        $relativePath = $item.FullName.Substring($script:ProjectRoot.Length).TrimStart([char[]]@("\", "/"))
        $entryName = $relativePath.Replace("\", "/")
        $entry = $script:Archive.CreateEntry($entryName, [System.IO.Compression.CompressionLevel]::Optimal)
        $source = [System.IO.File]::OpenRead($item.FullName)
        $destination = $entry.Open()
        try {
            $source.CopyTo($destination)
        } finally {
            $destination.Dispose()
            $source.Dispose()
        }
        $script:EntryNames.Add($entryName)
    }
}

try {
    Add-SubmissionDirectory -Directory $root
    foreach ($required in @("README.md", ".env.example", "docs/setup-guide.md")) {
        if (-not $script:EntryNames.Contains($required)) {
            throw "Required submission file is missing: $required"
        }
    }
} catch {
    $script:Archive.Dispose()
    Remove-Item -LiteralPath $OutputPath -Force -ErrorAction SilentlyContinue
    throw
}

$script:Archive.Dispose()
Write-Host ("Created {0} ({1:N0} source files)." -f $OutputPath, $script:EntryNames.Count)
Write-Host "Excluded .env, wallet credentials, virtual environments, node_modules, and local caches."
