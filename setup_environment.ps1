#requires -Version 5.1
<#
.SYNOPSIS
Create a new Windows Conda environment for this downloaded GUI repository.
.DESCRIPTION
Requires an existing 64-bit Windows Miniconda/Anaconda installation and internet.
Never updates/replaces an existing environment or opens experimental input files.
Failed installations are retained; no removal or automatic retry is performed.
.EXAMPLE
.\setup_environment.ps1 -DryRun
.EXAMPLE
.\setup_environment.ps1
.EXAMPLE
.\setup_environment.ps1 -Name mz-gui-new -CondaPath 'C:\Miniconda3\Scripts\conda.exe'
#>
[CmdletBinding()]
param(
    [ValidatePattern('^[A-Za-z][A-Za-z0-9_-]{0,47}$')]
    [string] $Name = 'mz-gui',
    [string] $CondaPath,
    [switch] $DryRun
)

function Resolve-SetupConda {
    param([string] $RequestedPath)
    if (-not $RequestedPath) {
        if ($env:CONDA_EXE) {
            $RequestedPath = $env:CONDA_EXE
        } else {
            $command = Get-Command conda.exe -CommandType Application -ErrorAction SilentlyContinue
            if ($command) { $RequestedPath = $command.Source }
        }
    }
    if (-not $RequestedPath -or -not (Test-Path -LiteralPath $RequestedPath -PathType Leaf)) {
        throw 'Conda was not found. Open Anaconda PowerShell Prompt, or pass -CondaPath with the full path to Scripts\conda.exe. Install Miniconda/Anaconda first if needed.'
    }
    $resolved = (Resolve-Path -LiteralPath $RequestedPath).ProviderPath
    if ([IO.Path]::GetExtension($resolved) -ine '.exe') {
        throw 'CondaPath must point to conda.exe, not a shell/batch wrapper.'
    }
    return $resolved
}

function Invoke-SetupConda {
    param([string] $Executable, [string[]] $Arguments)
    # Pass separate arguments; never evaluate command text or use another shell.
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Conda step '$($Arguments[0])' failed (exit $LASTEXITCODE). Setup stopped; any new partial environment/build files were retained. No automatic cleanup was performed."
    }
}

function Get-SetupCondaInfo {
    param([string] $Executable)
    $info = (Invoke-SetupConda $Executable @('info', '--json') | Out-String) | ConvertFrom-Json
    foreach ($property in @('root_prefix', 'envs_dirs', 'envs', 'platform')) {
        if (-not $info -or $property -notin $info.PSObject.Properties.Name) {
            throw "Conda returned incomplete information: $property is missing."
        }
    }
    if ($info.platform -ne 'win-64') {
        throw 'This setup script requires 64-bit Windows Conda (win-64).'
    }
    if (-not $info.root_prefix -or @($info.envs_dirs).Count -eq 0) {
        throw 'Conda did not report its installation and environment directories.'
    }
    foreach ($path in @($info.root_prefix) + @($info.envs_dirs) + @($info.envs)) {
        if (-not $path -or -not [IO.Path]::IsPathRooted($path)) {
            throw 'Conda returned an invalid environment path. Setup stopped; any partial installation was retained.'
        }
    }
    return $info
}

function Invoke-EnvironmentSetup {
    [CmdletBinding()]
    param(
        [ValidatePattern('^[A-Za-z][A-Za-z0-9_-]{0,47}$')]
        [string] $Name = 'mz-gui',
        [string] $CondaPath,
        [switch] $DryRun,
        [string] $RepositoryRoot = $PSScriptRoot
    )
    Set-StrictMode -Version Latest
    $ErrorActionPreference = 'Stop'
    # PS 7 can otherwise throw before our native exit-code message. Script scope only.
    $PSNativeCommandUseErrorActionPreference = $false
    if ($Name -in @('base', 'root', 'msanalysis')) {
        throw 'Choose a new GUI environment name; base, root and msanalysis are protected.'
    }
    $project = (Resolve-Path -LiteralPath $RepositoryRoot).ProviderPath
    foreach ($file in @('environment.yml', 'pyproject.toml', 'run_gui.py', 'src\app\gui_main.py')) {
        if (-not (Test-Path -LiteralPath (Join-Path $project $file) -PathType Leaf)) {
            throw "Repository file missing: $file. Download/clone the complete repository first."
        }
    }
    $definition = Join-Path $project 'environment.yml'
    $launcher = Join-Path $project 'run_gui.py'
    if ($DryRun) {
        Write-Host "Preview only: create NEW Conda environment '$Name' using $definition."
        Write-Host 'Plan: check Conda/existing environments; create Python 3.10 + Tk + dependencies; install this GUI; pip check; run_gui.py --check.'
        Write-Host 'No Conda command, download, installation, GUI check or file write was performed.'
        return
    }
    $executable = Resolve-SetupConda $CondaPath
    $before = Get-SetupCondaInfo $executable
    # Refuse both registered environments and unregistered/partial directories.
    foreach ($prefix in @($before.envs) + @($before.root_prefix)) {
        if ((Split-Path -Leaf $prefix.TrimEnd('\', '/')) -ieq $Name) {
            throw "Environment '$Name' already exists or is registered. Use a different -Name; setup never replaces it."
        }
    }
    $candidatePrefixes = @($before.envs_dirs | ForEach-Object { Join-Path $_ $Name })
    foreach ($candidate in $candidatePrefixes) {
        if (Test-Path -LiteralPath $candidate) {
            throw "Environment directory '$Name' already exists. Use a different -Name; partial installations are retained."
        }
    }
    Write-Host "Creating '$Name' with Python 3.10. Conda/package downloads need internet."
    # Do not use --force/--yes: retain Conda's prompts and existing-prefix safeguards.
    Invoke-SetupConda $executable @('env', 'create', '--name', $Name, '--file', $definition, '--no-default-packages') | Out-Host
    $after = Get-SetupCondaInfo $executable
    $createdPrefixes = @($after.envs | Where-Object { (Split-Path -Leaf $_.TrimEnd('\', '/')) -ieq $Name } | Select-Object -Unique)
    if ($createdPrefixes.Count -ne 1) {
        throw 'Cannot uniquely identify the new environment. Setup stopped without installing into another environment.'
    }
    $prefix = $createdPrefixes[0]
    if ($prefix -notin $candidatePrefixes -or $prefix -in @($before.envs) -or $prefix -ieq $before.root_prefix) {
        throw 'Conda reported an unexpected or existing environment as the new target. Further installation refused.'
    }
    # Keep every subsequent operation bound to the new exact prefix, regardless
    # of the caller's active environment. No conda init or shell/profile changes.
    $run = @('run', '--prefix', $prefix, '--no-capture-output', 'python', '-B', '-I')
    Invoke-SetupConda $executable ($run + @('-m', 'pip', '--isolated', 'install', '--no-input', '--no-deps', '--no-cache-dir', $project)) | Out-Host
    Invoke-SetupConda $executable ($run + @('-m', 'pip', '--isolated', 'check')) | Out-Host
    # Existing check-only startup creates one new session log; no data is selected.
    Invoke-SetupConda $executable ($run + @($launcher, '--check')) | Out-Host
    Write-Host "Setup complete. Environment: $prefix"
    Write-Host 'Launch from PowerShell with:'
    $quotedPrefix = "'" + $prefix.Replace("'", "''") + "'"
    $quotedLauncher = "'" + $launcher.Replace("'", "''") + "'"
    $quotedConda = "'" + $executable.Replace("'", "''") + "'"
    Write-Host "& $quotedConda run --prefix $quotedPrefix --no-capture-output python -B -I $quotedLauncher"
    Write-Host "In VS Code, select the Python interpreter inside $prefix."
}

# Dot-sourcing only defines functions, allowing simulated tests without Conda.
if ($MyInvocation.InvocationName -ne '.') {
    try {
        Invoke-EnvironmentSetup -Name $Name -CondaPath $CondaPath -DryRun:$DryRun
        exit 0
    } catch {
        Write-Error -Message $_.Exception.Message -ErrorAction Continue
        exit 1
    }
}
