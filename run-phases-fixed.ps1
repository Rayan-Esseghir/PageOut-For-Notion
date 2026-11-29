#Requires -Version 5.1
<#
.SYNOPSIS
  Drives Claude Code through the PageOut stability/UI overhaul, one phase at a time.
  Live phase & tool progress, Node RAM cap, memory/timeout watchdog, verify loop, one commit per phase.

.EXAMPLE
  cd C:\Projects\Notion-Exporter
  pwsh -File .\run-phases.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\run-phases.ps1 -StartAt 0
  pwsh -File .\run-phases.ps1 -Safe            # acceptEdits + allow-list instead of skipping permission prompts
  pwsh -File .\run-phases.ps1 -StartAt 4       # jump to phase 4
  pwsh -File .\run-phases.ps1 -Reset           # forget progress and start over
  pwsh -File .\run-phases.ps1 -MaxRamMB 2048   # raise Node heap cap if needed
#>
[CmdletBinding()]
param(
  [string]$ProjectDir      = (Get-Location).Path,
  [string]$Branch          = "stability/ui-overhaul",
  [string]$Model           = "",
  [string]$Effort          = "low",
  [int]   $MaxTurns        = 35,
  [int]   $MaxRamMB        = 1536,
  [int]   $KillRamMB       = 2800,
  [int]   $PhaseTimeoutMin = 20,
  [int]   $HeartbeatSec    = 15,
  [int]   $MaxFixAttempts  = 3,
  [int]   $MaxRetries      = 2,
  [int]   $StartAt         = -1,
  [switch]$Safe,
  [switch]$Reset,
  [switch]$AllowDirty
)

# Continue (not Stop): in Windows PowerShell 5.1 any native stderr text would otherwise throw.
$ErrorActionPreference = 'Continue'
try {
  $utf8 = New-Object System.Text.UTF8Encoding($false)
  $OutputEncoding = $utf8
  [Console]::OutputEncoding = $utf8
} catch { }

$ProjectDir = (Resolve-Path $ProjectDir -ErrorAction Stop).Path
$WorkDir    = Join-Path $ProjectDir '.claude-phases'
$LogDir     = Join-Path $WorkDir 'logs'
$NotesFile  = Join-Path $WorkDir 'notes.md'
$StateFile  = Join-Path $WorkDir 'state.json'

function Write-Step([string]$Message, [string]$Color = 'Cyan') {
  Write-Host "[$(Get-Date -Format HH:mm:ss)] $Message" -ForegroundColor $Color
}

function Set-WindowTitle([string]$Title) {
  try { $Host.UI.RawUI.WindowTitle = $Title } catch { }
}

function Write-PhaseBanner([int]$PhaseId, [int]$LastPhaseId, [int]$StepNum, [int]$TotalSteps, [string]$Title, [string]$Stage = 'RUNNING') {
  $pct = if ($TotalSteps -gt 0) { [math]::Min(100, [math]::Round((($StepNum - 1) / $TotalSteps) * 100)) } else { 0 }
  $filled = [math]::Floor($pct / 5)
  $bar = ('#' * $filled) + ('-' * (20 - $filled))
  $line = '=' * 74
  Write-Host ""
  Write-Host $line -ForegroundColor Magenta
  Write-Host ("  NOW RUNNING: PHASE {0} of {1} (Step {2}/{3}) [{4}] {5}%  |  {6}" -f $PhaseId, $LastPhaseId, $StepNum, $TotalSteps, $bar, $pct, $Stage) -ForegroundColor Magenta
  Write-Host ("  Title  : {0}" -f $Title) -ForegroundColor White
  Write-Host ("  Started: {0}  |  Branch: {1}  |  RAM cap: {2} MB (kill: {3} MB)" -f (Get-Date -Format 'HH:mm:ss'), $Branch, $MaxRamMB, $KillRamMB) -ForegroundColor DarkGray
  Write-Host $line -ForegroundColor Magenta
  Set-WindowTitle ("PageOut - Phase {0}/{1}: {2} ({3})" -f $PhaseId, $LastPhaseId, $Title, $Stage)
}

function Git { & git -C $ProjectDir @args 2>&1 }

function Resolve-ClaudeCommand {
  $cmds = @(Get-Command claude -All -ErrorAction SilentlyContinue)
  if (-not $cmds.Count) { throw "'claude' not found on PATH." }
  $exe = $cmds | Where-Object { $_.Source -match '\.exe$' } | Select-Object -First 1
  if ($exe) { return @{ Kind = 'exe'; Path = $exe.Source } }
  $cmd = $cmds | Where-Object { $_.Source -match '\.(cmd|bat)$' } | Select-Object -First 1
  if ($cmd) { return @{ Kind = 'cmd'; Path = $cmd.Source } }
  return @{ Kind = 'other'; Path = $cmds[0].Source }
}

function Get-ProcessTreeRamMB([int]$RootPid) {
  try {
    $all = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue
    if (-not $all) {
      $p = Get-Process -Id $RootPid -ErrorAction SilentlyContinue
      if ($p) { return [math]::Round($p.WorkingSet64 / 1MB, 0) }
      return 0
    }
    $treePids = New-Object 'System.Collections.Generic.HashSet[int]'
    [void]$treePids.Add($RootPid)
    $added = $true
    while ($added) {
      $added = $false
      foreach ($procInfo in $all) {
        if ($treePids.Contains([int]$procInfo.ParentProcessId) -and -not $treePids.Contains([int]$procInfo.ProcessId)) {
          [void]$treePids.Add([int]$procInfo.ProcessId)
          $added = $true
        }
      }
    }
    $bytes = [int64]0
    foreach ($procInfo in $all) {
      if ($treePids.Contains([int]$procInfo.ProcessId)) {
        $bytes += [int64]$procInfo.WorkingSetSize
      }
    }
    return [math]::Round($bytes / 1MB, 0)
  } catch {
    return 0
  }
}

function Stop-ProcessTree([int]$RootPid) {
  if ($RootPid -le 0) { return }
  try { & taskkill /PID $RootPid /T /F 2>$null | Out-Null } catch { }
}

function Format-Elapsed([TimeSpan]$ts) {
  if ($ts.TotalHours -ge 1) { return $ts.ToString('hh\:mm\:ss') }
  return $ts.ToString('mm\:ss')
}

function Format-ShortText([string]$Text, [int]$MaxLen = 90) {
  if ([string]::IsNullOrEmpty($Text)) { return '' }
  $clean = ($Text -replace '[\r\n\t]+', ' ').Trim()
  if ($clean.Length -le $MaxLen) { return $clean }
  return $clean.Substring(0, $MaxLen - 3) + '...'
}

# ------------------------------------------------------------------ preflight
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw "'git' not found on PATH." }
$ClaudeCmd = Resolve-ClaudeCommand
Write-Step "Using claude: $($ClaudeCmd.Path) ($($ClaudeCmd.Kind))" 'DarkGray'

# Probe supported CLI flags once so we never fail on version mismatches
$claudeHelp = ''
try {
  $claudeHelp = (& claude --help 2>&1) -join "`n"
} catch { }
$HasStreamJson = $claudeHelp -match '--output-format'
$HasVerbose    = $claudeHelp -match '--verbose'
$HasMaxTurns   = $claudeHelp -match '--max-turns'
$HasEffort     = $claudeHelp -match '--effort'

$HavePython = [bool](Get-Command python -ErrorAction SilentlyContinue)
$HaveRuff   = $false
if (-not $HavePython) {
  Write-Step "python not found: verification will be skipped." 'Yellow'
} else {
  $null = & python -m ruff --version 2>&1
  $HaveRuff = ($LASTEXITCODE -eq 0)
  if (-not $HaveRuff) { Write-Step "ruff not installed in python env: skipping ruff check." 'DarkGray' }
}
if (-not (Test-Path (Join-Path $ProjectDir '.git'))) { throw "$ProjectDir is not a git repository." }

New-Item -ItemType Directory -Force -Path $LogDir -ErrorAction Stop | Out-Null
$exclude = Join-Path $ProjectDir '.git/info/exclude'
if (-not (Select-String -Path $exclude -Pattern '^\.claude-phases/' -Quiet -ErrorAction SilentlyContinue)) {
  Add-Content -Path $exclude -Value "`n.claude-phases/"
}
$self = Split-Path -Leaf $PSCommandPath
if ($self -and -not (Select-String -Path $exclude -Pattern ('^' + [regex]::Escape($self) + '$') -Quiet -ErrorAction SilentlyContinue)) {
  Add-Content -Path $exclude -Value $self
}
if ($Reset -and (Test-Path $StateFile)) { Remove-Item $StateFile -Force }
if (-not (Test-Path $NotesFile)) { Set-Content -Path $NotesFile -Value "# Phase notes (shared memory between phases)" -Encoding UTF8 }

$state = @{ done = @(); blocked = @() }
if (Test-Path $StateFile) {
  $o = Get-Content $StateFile -Raw | ConvertFrom-Json
  if ($o.done)    { $state.done    = @($o.done) }
  if ($o.blocked) { $state.blocked = @($o.blocked) }
}
function Save-State {
  $payload = @{
    done    = @($state.done)
    blocked = @($state.blocked)
  }
  $payload | ConvertTo-Json -Depth 5 | Set-Content -Path $StateFile -Encoding UTF8
}

# ------------------------------------------------------------------ branch
$current = ((Git rev-parse --abbrev-ref HEAD) | Select-Object -Last 1).ToString().Trim()
if ($current -ne $Branch) {
  if (-not $AllowDirty -and (Git status --porcelain --untracked-files=no)) {
    throw "Working tree is dirty. Commit/stash first (or use -AllowDirty)."
  }
  $exists = (Git branch --list $Branch)
  if ($exists) { Git checkout $Branch | Out-Null } else { Git checkout -b $Branch | Out-Null }
}
Write-Step "On branch '$Branch'. Memory cap: ${MaxRamMB}MB (watchdog kill: ${KillRamMB}MB), timeout: ${PhaseTimeoutMin}m/phase." 'Green'

# ------------------------------------------------------------------ claude wrapper (streaming + RAM/timeout watchdog)
function Invoke-Claude([string]$Prompt, [string]$LogFile, [string]$PhaseTag) {
  $argList = New-Object 'System.Collections.Generic.List[string]'
  $argList.Add('-p')

  if ($Safe) {
    $argList.Add('--permission-mode')
    $argList.Add('acceptEdits')
    $tools = @(
      'Read', 'Edit', 'Write', 'Glob', 'Grep',
      'Bash(git *)', 'Bash(python *)', 'Bash(pip *)', 'Bash(pytest *)', 'Bash(ruff *)',
      'Bash(mypy *)', 'Bash(dir *)', 'Bash(ls *)', 'Bash(rm *)', 'Bash(Remove-Item *)'
    )
    $argList.Add('--allowedTools')
    foreach ($t in $tools) { $argList.Add('"' + $t + '"') }
  } else {
    $argList.Add('--dangerously-skip-permissions')
  }

  if ($HasStreamJson -and $HasVerbose) {
    $argList.Add('--verbose')
    $argList.Add('--output-format')
    $argList.Add('stream-json')
  } elseif ($HasVerbose) {
    $argList.Add('--verbose')
  }

  if ($HasMaxTurns -and $MaxTurns -gt 0) {
    $argList.Add('--max-turns')
    $argList.Add($MaxTurns.ToString())
  }
  if ($HasEffort -and $Effort) {
    $argList.Add('--effort')
    $argList.Add($Effort)
  }
  if ($Model) {
    $argList.Add('--model')
    $argList.Add($Model)
  }

  $argString = ($argList -join ' ')

  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.WorkingDirectory       = $ProjectDir
  $psi.UseShellExecute        = $false
  $psi.RedirectStandardInput  = $true
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError  = $true
  $psi.CreateNoWindow         = $true
  $psi.StandardOutputEncoding = New-Object System.Text.UTF8Encoding($false)
  $psi.StandardErrorEncoding  = New-Object System.Text.UTF8Encoding($false)

  switch ($ClaudeCmd.Kind) {
    'exe' {
      $psi.FileName  = $ClaudeCmd.Path
      $psi.Arguments = $argString
    }
    'cmd' {
      $psi.FileName  = $env:ComSpec
      $psi.Arguments = "/d /c `"`"$($ClaudeCmd.Path)`" $argString`""
    }
    default {
      $psBin = (Get-Command powershell -ErrorAction SilentlyContinue).Source
      if (-not $psBin) { $psBin = (Get-Command pwsh).Source }
      $psi.FileName  = $psBin
      $psi.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$($ClaudeCmd.Path)`" $argString"
    }
  }

  # Cap Node.js heap so Claude cannot balloon to 5+ GB RAM
  $existingNodeOpts = $env:NODE_OPTIONS
  if ($existingNodeOpts -match '--max-old-space-size=') {
    $nodeOpts = $existingNodeOpts -replace '--max-old-space-size=\d+', "--max-old-space-size=$MaxRamMB"
  } elseif ($existingNodeOpts) {
    $nodeOpts = "$existingNodeOpts --max-old-space-size=$MaxRamMB"
  } else {
    $nodeOpts = "--max-old-space-size=$MaxRamMB"
  }
  $psi.EnvironmentVariables['NODE_OPTIONS'] = $nodeOpts
  $psi.EnvironmentVariables['CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC'] = '1'
  $psi.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'

  $rawLogWriter = New-Object System.IO.StreamWriter($LogFile, $true, (New-Object System.Text.UTF8Encoding($false)))
  $rawLogWriter.AutoFlush = $true
  $rawLogWriter.WriteLine("`n--- [$PhaseTag] Run started $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ---")

  $textBuilder = New-Object System.Text.StringBuilder
  $proc = New-Object System.Diagnostics.Process
  $proc.StartInfo = $psi

  $sw            = [System.Diagnostics.Stopwatch]::StartNew()
  $lastHeartbeat = [DateTime]::UtcNow
  $lastActivity  = [DateTime]::UtcNow
  $killedReason  = ''
  $turnCount     = 0
  $lastAction    = 'starting Claude...'

  try {
    if (-not $proc.Start()) {
      throw "Failed to start claude process."
    }

    # Feed prompt as UTF-8 bytes and immediately close stdin so claude gets clean EOF
    $promptBytes = (New-Object System.Text.UTF8Encoding($false)).GetBytes($Prompt)
    $proc.StandardInput.BaseStream.Write($promptBytes, 0, $promptBytes.Length)
    $proc.StandardInput.BaseStream.Flush()
    $proc.StandardInput.Close()

    $outTask = $proc.StandardOutput.ReadLineAsync()
    $errTask = $proc.StandardError.ReadLineAsync()
    $outEof  = $false
    $errEof  = $false

    while (-not ($proc.HasExited -and $outEof -and $errEof)) {
      $didWork = $false

      if (-not $outEof -and $outTask.IsCompleted) {
        $line = $outTask.GetAwaiter().GetResult()
        if ($null -eq $line) {
          $outEof = $true
        } else {
          $didWork = $true
          $lastActivity = [DateTime]::UtcNow
          $rawLogWriter.WriteLine($line)

          $parsed = $null
          if ($line.TrimStart().StartsWith('{')) {
            try { $parsed = $line | ConvertFrom-Json -ErrorAction Stop } catch { $parsed = $null }
          }

          if ($null -ne $parsed -and $parsed.PSObject.Properties['type']) {
            $evType = [string]$parsed.type
            if ($evType -eq 'system' -and $parsed.subtype -eq 'init') {
              $mName = if ($parsed.model) { $parsed.model } else { 'default' }
              $lastAction = "session ready (model: $mName)"
              Write-Host ("[{0}] [{1}] Session ready (model: {2})" -f (Get-Date -Format HH:mm:ss), $PhaseTag, $mName) -ForegroundColor DarkGray
            }
            elseif ($evType -eq 'assistant' -and $parsed.message -and $parsed.message.content) {
              $turnCount++
              foreach ($block in @($parsed.message.content)) {
                if ($block.type -eq 'tool_use') {
                  $toolName = [string]$block.name
                  $detail = ''
                  if ($block.input) {
                    if ($block.input.file_path)   { $detail = [string]$block.input.file_path }
                    elseif ($block.input.pattern) { $detail = [string]$block.input.pattern }
                    elseif ($block.input.command) { $detail = [string]$block.input.command }
                    elseif ($block.input.path)    { $detail = [string]$block.input.path }
                  }
                  $shortDetail = Format-ShortText $detail 75
                  $lastAction = if ($shortDetail) { "$toolName ($shortDetail)" } else { $toolName }
                  Write-Host ("[{0}] [{1} | {2}] Tool: {3}" -f (Get-Date -Format HH:mm:ss), $PhaseTag, (Format-Elapsed $sw.Elapsed), $lastAction) -ForegroundColor DarkCyan
                }
                elseif ($block.type -eq 'text' -and $block.text) {
                  $txt = [string]$block.text
                  [void]$textBuilder.AppendLine($txt)
                  $preview = Format-ShortText $txt 110
                  if ($preview) {
                    $lastAction = "writing response"
                    Write-Host ("[{0}] [{1}] {2}" -f (Get-Date -Format HH:mm:ss), $PhaseTag, $preview) -ForegroundColor Gray
                  }
                }
              }
            }
            elseif ($evType -eq 'result') {
              if ($parsed.result) {
                $resText = [string]$parsed.result
                [void]$textBuilder.AppendLine($resText)
              }
              $turnsUsed = if ($parsed.num_turns) { $parsed.num_turns } else { $turnCount }
              $isErr = [bool]$parsed.is_error
              $col = if ($isErr) { 'Red' } else { 'Green' }
              Write-Host ("[{0}] [{1} | {2}] Claude finished (turns: {3}, error: {4})" -f (Get-Date -Format HH:mm:ss), $PhaseTag, (Format-Elapsed $sw.Elapsed), $turnsUsed, $isErr) -ForegroundColor $col
            }
          } else {
            if (-not [string]::IsNullOrWhiteSpace($line)) {
              [void]$textBuilder.AppendLine($line)
              Write-Host ("[{0}] [{1}] {2}" -f (Get-Date -Format HH:mm:ss), $PhaseTag, (Format-ShortText $line 120)) -ForegroundColor Gray
            }
          }

          $outTask = $proc.StandardOutput.ReadLineAsync()
        }
      }

      if (-not $errEof -and $errTask.IsCompleted) {
        $eline = $errTask.GetAwaiter().GetResult()
        if ($null -eq $eline) {
          $errEof = $true
        } else {
          $didWork = $true
          $rawLogWriter.WriteLine("[STDERR] $eline")
          if (-not [string]::IsNullOrWhiteSpace($eline)) {
            Write-Host ("[{0}] [{1} STDERR] {2}" -f (Get-Date -Format HH:mm:ss), $PhaseTag, (Format-ShortText $eline 110)) -ForegroundColor DarkYellow
          }
          $errTask = $proc.StandardError.ReadLineAsync()
        }
      }

      # Periodic heartbeat + RAM & timeout watchdog
      $nowUtc = [DateTime]::UtcNow
      if (($nowUtc - $lastHeartbeat).TotalSeconds -ge $HeartbeatSec) {
        $lastHeartbeat = $nowUtc
        $ramMB = Get-ProcessTreeRamMB $proc.Id
        $elapsedStr = Format-Elapsed $sw.Elapsed
        $idleSec = [math]::Round(($nowUtc - $lastActivity).TotalSeconds)
        Write-Host ("[{0}] [{1}] Working... elapsed {2} | RAM {3} MB | idle {4}s | last: {5}" -f (Get-Date -Format HH:mm:ss), $PhaseTag, $elapsedStr, $ramMB, $idleSec, (Format-ShortText $lastAction 55)) -ForegroundColor DarkGray
        Set-WindowTitle ("PageOut - {0} | {1} | {2} MB" -f $PhaseTag, $elapsedStr, $ramMB)

        if ($KillRamMB -gt 0 -and $ramMB -ge $KillRamMB) {
          $killedReason = "RAM watchdog triggered (${ramMB} MB >= ${KillRamMB} MB)"
          Write-Step "[$PhaseTag] $killedReason - terminating stuck process tree." 'Red'
          Stop-ProcessTree $proc.Id
          break
        }
        if ($PhaseTimeoutMin -gt 0 -and $sw.Elapsed.TotalMinutes -ge $PhaseTimeoutMin) {
          $killedReason = "Timeout (${PhaseTimeoutMin} min exceeded)"
          Write-Step "[$PhaseTag] $killedReason - terminating stuck process tree." 'Red'
          Stop-ProcessTree $proc.Id
          break
        }
      }

      if (-not $didWork) { Start-Sleep -Milliseconds 150 }
    }

    if (-not $proc.HasExited) {
      $null = $proc.WaitForExit(5000)
      if (-not $proc.HasExited) { Stop-ProcessTree $proc.Id }
    }
    $exitCode = if ($killedReason) { 124 } else { [int]$proc.ExitCode }
  } finally {
    if ($proc -and -not $proc.HasExited) { Stop-ProcessTree $proc.Id }
    if ($proc) { $proc.Dispose() }
    $rawLogWriter.Dispose()
  }

  $plainText = $textBuilder.ToString()
  $phaseResult = ''
  $resMatches = [regex]::Matches($plainText, 'PHASE_RESULT:\s*(OK|BLOCKED[^\r\n]*)')
  if ($resMatches.Count -gt 0) {
    $phaseResult = $resMatches[$resMatches.Count - 1].Groups[1].Value.Trim()
  }

  return [pscustomobject]@{
    ExitCode     = $exitCode
    PhaseResult  = $phaseResult
    KilledReason = $killedReason
    ElapsedMin   = [math]::Round($sw.Elapsed.TotalMinutes, 1)
  }
}

# ------------------------------------------------------------------ verification
function Test-Project([string]$PhaseTag) {
  if (-not $HavePython) { return [pscustomobject]@{ Ok = $true; Output = '' } }
  $fails = @()
  Push-Location $ProjectDir
  try {
    $checks = @(
      @{ Name = 'compileall'; Cmd = @('python', '-m', 'compileall', '-q', 'pageout') },
      @{ Name = 'import';     Cmd = @('python', '-c', 'import pageout, pageout.cli') },
      @{ Name = 'pytest';     Cmd = @('python', '-m', 'pytest', '-q', '-x', '--tb=short') }
    )
    if ($HaveRuff) {
      $checks += @{ Name = 'ruff'; Cmd = @('python', '-m', 'ruff', 'check', 'pageout', 'tests') }
    }

    $idx = 0
    foreach ($chk in $checks) {
      $idx++
      Write-Step ("[{0}] Verify ({1}/{2}): {3}..." -f $PhaseTag, $idx, $checks.Count, $chk.Name) 'DarkCyan'
      $c = $chk.Cmd
      $o = & $c[0] $c[1..($c.Count - 1)] 2>&1 | Out-String
      if ($LASTEXITCODE -ne 0) {
        Write-Step ("[{0}] Verify FAILED: {1}" -f $PhaseTag, $chk.Name) 'Red'
        $fails += "### $($c -join ' ')`n$o"
      }
    }
  } finally { Pop-Location }

  $text = $fails -join "`n"
  if ($text.Length -gt 6000) { $text = $text.Substring($text.Length - 6000) }
  [pscustomobject]@{ Ok = ($fails.Count -eq 0); Output = $text }
}

function Save-Commit([string]$Message) {
  Git add -A | Out-Null
  Git diff --cached --quiet
  if ($LASTEXITCODE -ne 0) {
    Git commit -q -m $Message | Out-Null
    Write-Step "Committed: $Message" 'Green'
  } else {
    Write-Step "No changes to commit for: $Message" 'DarkGray'
  }
}

# ------------------------------------------------------------------ shared context
$Context = @'
You are working non-interactively inside the "PageOut for Notion" repository (Python package `pageout/`,
Tkinter GUI, CLI, renderers, PyInstaller build for Windows). You are one phase of a multi-phase STABILITY
overhaul. Nobody will answer questions: decide, act, and finish.

GOAL: a more stable, lighter, cleaner release. NOT new features.

HARD RULES
- Never ask the user anything. If something is ambiguous, pick the safest reading, do it, and note it in the notes file.
- MEMORY & CONTEXT DISCIPLINE (CRITICAL):
  * NEVER read or scan `dist/`, `build/`, `browsers/`, `.venv/`, `node_modules/`, `__pycache__/`, `.git/`, or binary files.
  * NEVER read large files (>200 lines) in full. ALWAYS use `Grep` to find line numbers first, then `Read` in focused 60-120 line slices (`offset` + `limit`).
  * Keep command outputs concise (`pytest -q --tb=line`, `git status -s`).
- Minimal, focused diffs. No drive-by rewrites, no new features, no new dependencies unless a phase says so.
- Do NOT switch branches, push, tag, or rewrite history. The runner script commits for you; do not run `git commit`.
- Never weaken or delete a test just to make it pass. Delete tests only when the feature they cover was deliberately removed in this phase.
- No network access in tests. Windows is the primary platform; keep paths pathlib-based and Windows-safe.
- Keep `notion_exporter.py` working as the launcher.
- After finishing, run: `python -m pytest -q --tb=line` (and `python -m ruff check pageout tests` if ruff is installed) and fix whatever you broke.
- Old user configs (config `_ver` <= 3) must still load: unknown/removed keys are ignored silently and migrated.

SHARED MEMORY
- Read `.claude-phases/notes.md` first (only the relevant sections / tail if long).
- Before finishing, APPEND 5-10 concise lines to `.claude-phases/notes.md`: what you changed, decisions made, anything left for later phases.

LAST LINE OF YOUR OUTPUT must be exactly one of:
PHASE_RESULT: OK
PHASE_RESULT: BLOCKED <one-line reason>
'@

# ------------------------------------------------------------------ phases
$Phases = @(

[pscustomobject]@{
  Id = 0; Title = 'audit and baseline'; Verify = $false; Prompt = @'
PHASE 0 - AUDIT (read-only except `.claude-phases/notes.md`; change NO source files)
IMPORTANT: Do NOT read every file in full! Use `git ls-files` + `Grep` + targeted 60-120 line `Read` slices so context stays small and fast. Never inspect `dist/`, `build/`, `browsers/`, or binary assets.
1. List tracked files with `git ls-files` and check file sizes for oversized/duplicated files.
2. Run `python -m pytest -q --tb=line` (and `ruff` if installed); record the baseline pass/fail counts in `.claude-phases/notes.md`.
3. Write a concise, concrete audit in `.claude-phases/notes.md` with sections a-i (file paths + line numbers/function names):
   a. Everything touching LaTeX / Gemini / "Copy LaTeX" / OCR (code, GUI, config keys, tests, golden files, docs, deps).
   b. Everything touching Chromium / Playwright / "Browser" PDF engine / Notion login / "Private pages" / saved Notion login.
   c. GUI architecture: widget toolkit mix (tk vs ttk), theme handling (why Dark breaks), "UI Scale" implementation, scrollable areas and mouse-wheel bindings.
   d. How page icons (emoji / external / file icons) and covers are read in `pageout/sources/` and rendered in each renderer.
   e. How RTL / Arabic is handled in html, pdf, docx, markdown and which fonts are used.
   f. Format checkboxes in the GUI (EPUB, reStructuredText, AsciiDoc, Text, ...) that have no working renderer behind them.
   g. Tracked files that are unreferenced, duplicated, generated, or oversized (list size in KB). Note where `icon.ico` lives.
   h. Top 15 stability risks (unhandled exceptions, GUI-thread calls from worker threads, missing 429/Retry-After handling, non-atomic writes, unsanitized Windows filenames, bare `except: pass`, etc.).
   i. Known GUI cosmetic bugs: truncated labels, clipped Export button, raw i18n keys (`pdf_files`, etc.), empty Examples comboboxes, stale tab numbers, bare "X" page-number format, "Max pages" default.
End with PHASE_RESULT: OK
'@
},

[pscustomobject]@{
  Id = 1; Title = 'remove LaTeX export and AI/Gemini'; Verify = $true; Prompt = @'
PHASE 1 - REMOVE "LaTeX & AI"
Remove completely: the "LaTeX & AI" GUI tab, the "Copy LaTeX" button, `pageout/ocr/` (Gemini), the LaTeX (.tex) export format and renderer,
the Gemini key and its keyring handling, related config keys/CLI flags/GUI strings, tests, golden files, README/CHANGELOG mentions, and any
dependency only they used (requirements*.txt).
KEEP: KaTeX-based math rendering of Notion equation blocks in HTML/PDF/Word/Markdown (that is not LaTeX export).
Config migration: old keys are dropped silently. If an old config had "latex" in its formats list, drop it and continue.
Renumber hint texts that refer to tab numbers. Add a short "Removed" note to CHANGELOG under a new `[1.0.0-rc.2]` heading (create it).
'@
},

[pscustomobject]@{
  Id = 2; Title = 'remove Chromium/Playwright browser engine'; Verify = $true; Prompt = @'
PHASE 2 - REMOVE CHROMIUM / BROWSER ENGINE
Remove: Playwright and every Chromium reference (code, imports, requirements, build scripts, spec excludes, README text), the "PDF Engine" selector,
the "Private pages - Browser PDF engine only" group, "Use my saved Notion login", "Log in to Notion...", the "Extra wait per page" setting,
the browser-profile/login storage, and any CLI flags/config keys for them.
PDF is now produced by the one remaining in-process engine (what the GUI calls "API"). Make sure it handles everything the Browser engine was
there for (page size, margins, page numbers, scale, backgrounds, empty-page removal); if a setting only ever applied to the Browser engine, remove it.
Old configs with engine="browser" must load and fall back silently to the default engine. Update the Source tab text (it only needs the token now),
README, and CHANGELOG (rc.2 "Removed").
'@
},

[pscustomobject]@{
  Id = 3; Title = 'core stability and error handling'; Verify = $true; Prompt = @'
PHASE 3 - CORE STABILITY (no new features)
Work from the audit's risk list (section h) and fix, with tests where practical:
- Notion API client: timeouts everywhere, retry with exponential backoff + jitter, honor `Retry-After` on 429, retry on 5xx/connection resets, clear error for 401/403/404 ("share the page with your integration").
- One error type hierarchy; the pipeline never crashes on one bad page: record the failure, continue, return it in Result (exit code 1 stays).
- File names: sanitize Windows-illegal chars, trailing dots/spaces, reserved names (CON, NUL, COM1...), enforce max path length, de-duplicate collisions deterministically.
- All writes (exports, cache, config, state) atomic: write to temp then os.replace.
- Config: strict validation with friendly messages, clamped numeric ranges, safe defaults. Default "Max pages" = 0 (no limit). Config `_ver` -> 4 with migration.
- Cancellation: Cancel stops cleanly, partial files are not left corrupted, cache is not poisoned.
- Replace every bare `except: pass` / over-broad catch with specific handling + logging.
- Logging: rotating log file in the user data dir, tokens redacted, uncaught exceptions logged with traceback (sys.excepthook + threading.excepthook), GUI shows a short human message plus "Open log".
- Keyring: if unavailable, behave exactly as the UI text says, never crash.
- Image downloads: size/time limits, content-type check, one corrupt image must not fail the page.
'@
},

[pscustomobject]@{
  Id = 4; Title = 'Arabic and RTL support'; Verify = $true; Prompt = @'
PHASE 4 - ARABIC / RTL MUST WORK
Audit section e tells you where it breaks. Make Arabic and mixed Arabic/Latin content correct in EVERY remaining format:
- HTML: `dir="auto"` per block (and `<html lang>` when detectable), `unicode-bidi: plaintext`, lists/quotes/callouts/tables/toggles mirror correctly, code blocks stay LTR.
- PDF: correct letter shaping and bidi (joined letters, right-to-left order, digits/Latin runs). Use a font stack that really contains Arabic glyphs
  (bundle a small permissively licensed Arabic-capable font ONLY if the engine cannot find one on Windows; keep added size minimal and record license).
- Word (.docx): paragraph `bidi`, run `rtl`, complex-script font (`w:cs`) set, table direction.
- Markdown/Text/others: preserve text exactly (UTF-8, no mojibake), file names with Arabic characters must work on Windows.
- Auto-detect per block; do not force RTL on English pages. Page numbers in RTL docs still correct.
Add fixtures + tests with Arabic and mixed text (offline, golden or structural assertions). Remove any README claim that is not actually true.
'@
},

[pscustomobject]@{
  Id = 5; Title = 'page icons and covers'; Verify = $true; Prompt = @'
PHASE 5 - EXPORTED PAGE ICON NOT SHOWING
Audit section d tells you where it breaks. Fix so the page icon appears next to/above the title in every renderer that has a title:
- Emoji icons: render as text emoji in HTML/Markdown/Text; in PDF/Word use a font that can draw emoji (or fall back gracefully to omitting only the icon, never blanking the title).
- External and Notion-hosted file icons: download (respect expiring URLs -> re-fetch), de-duplicate with the existing SHA-256 image cache, embed or save per the image-handling setting.
- Custom emoji / unsupported types: fall back silently to no icon, log at debug level.
- Markdown front matter and database index/CSV must not break because of an icon.
- "Include page cover images" must work with the same code path.
Add tests with emoji, external-URL, and file-type icon fixtures (no network; stub the downloader).
'@
},

[pscustomobject]@{
  Id = 6; Title = 'GUI overhaul: theme, fonts, checkboxes, scrolling, layout'; Verify = $true; Prompt = @'
PHASE 6 - GUI (stability and polish only; keep every remaining setting available)
1. One consistent style: use ttk everywhere (no tk.Checkbutton/Radiobutton/Entry mix). All checkboxes and radio buttons share ONE style, size and alignment.
2. Real theming: Light / Dark / System must restyle EVERYTHING (ttk styles, plain tk widgets like Text/Listbox/Canvas/Menu, scrollbars, comboboxes' dropdown lists, disabled states, tooltips).
   Dark mode is the default only if the OS is dark (System). Persist the choice. No flash of the wrong theme at startup. Windows 10/11 dark title bar via DwmSetWindowAttribute (guarded, never crash).
3. Font size control: replace the "UI Scale 0.9x" slider with a real font-size control that changes ALL named tk fonts (TkDefaultFont, TkTextFont, TkFixedFont, TkMenuFont, heading fonts) and row heights.
   Provide A- / A+ buttons or a spinbox (range 8-20 pt), Ctrl+MouseWheel and Ctrl+Plus/Minus/0 shortcuts. Persist. Layout must not clip at any size.
4. Mouse wheel scrolling works on EVERY scrollable area (tab content, page list, log box, comboboxes' lists, Text widgets): handle Windows `<MouseWheel>` (delta/120), Linux Button-4/5, macOS delta; bind on pointer enter / unbind on leave so the wheel scrolls the widget under the pointer; Shift+wheel for horizontal. If a tab's content is taller than the window it must get a scrollbar.
5. Layout bugs (audit section i): truncated radio labels; clipped Export button on Pages tab (use a fixed bottom action bar so it is always visible); raw `pdf_files` group title -> "PDF files"; empty "Examples" comboboxes -> fill or remove; stale "tab N" references -> use tab names; bare "X" in page-number Format -> friendly values (1, Page 1, 1 / N, Page 1 of N); sensible minimum window size; clean resizing.
6. High-DPI awareness on Windows (SetProcessDpiAwareness, guarded) so text is not blurry.
7. All long operations stay off the GUI thread; every worker->GUI update goes through a queue + `after()` polling. Export/Cancel buttons get correct enabled/disabled states; closing the window during an export asks to cancel first.
8. Tooltips/hint text: concise, no jargon, consistent punctuation. Tab list is now: Source, Pages, Formats, Design, Images, PDF, Output.
9. Clean, compact utility look (left tab list, grouped options, uniform controls). Do not add features.
Add GUI smoke tests that run headless where possible (skip if no display): construct the app, switch every tab, toggle every theme, change font size, destroy cleanly.
'@
},

[pscustomobject]@{
  Id = 7; Title = 'formats without a working renderer, simple mode, defaults'; Verify = $true; Prompt = @'
PHASE 7 - HONEST UI
- Audit section f: any format checkbox (EPUB, reStructuredText, AsciiDoc, ...) without a tested working renderer must be hidden or fully fixed. Prefer hiding over half-working. Remove stale config/CLI mentions.
- Simple Mode: make sure it shows only essentials (token, link, formats, output folder) and its defaults produce a good export with zero further tuning. Switching modes never loses settings.
- Profiles/Saved sources menus: no crash on empty/corrupt profile files; corrupt files are quarantined (renamed *.bad) with a log line.
- Load pages: handle 0 pages, huge databases (paging), and API errors with a clear message instead of a stack trace.
- Output folder: validate writable before starting; create if missing; clear message otherwise.
- Update README feature table and tab count text to the real current state.
'@
},

[pscustomobject]@{
  Id = 8; Title = 'icon.ico, lighter build, ctt-style launcher'; Verify = $true; Prompt = @'
PHASE 8 - PACKAGING (lighter + portable)
1. Icon: the repo's `icon.ico` is THE app icon. Use it for the Tk window/taskbar (`iconbitmap`, resolved via a resource_path() helper that works from source and from PyInstaller `sys._MEIPASS`), the .exe (`--icon`/spec), and set a Windows AppUserModelID so the taskbar shows it. Remove other icon variants/generators if unused.
2. Lighter exe: rewrite the PyInstaller invocation/spec: no Playwright/Chromium, explicit `excludes` for unused stdlib/third-party modules (tkinter.test, unittest, pydoc, numpy/pandas/matplotlib if unused, etc.), no `--collect-all` on big packages, strip debug, keep UPX OFF, bundle only needed KaTeX files and fonts. Prefer onefile for single download. Report before/after size in notes if you can build.
3. Add `install.ps1` (small, readable, no admin needed) that:
   - has `$Repo = 'OWNER/REPO'` clearly marked at the top,
   - downloads the latest release `PageOut-for-Notion.exe` via GitHub API, verifies SHA-256 against the release checksums file, saves to `%LOCALAPPDATA%\PageOut`,
   - launches it, supports `-NoLaunch` and `-Uninstall`, fails with friendly messages,
   - works via `irm https://raw.githubusercontent.com/OWNER/REPO/main/install.ps1 | iex`.
   Document the one-liner and portable usage in README.
4. Make `build_exe.ps1` the single build script (delete `build_exe.bat` or make it a 1-line wrapper). Fail fast with readable errors, print final exe size and SHA-256.
5. Update the GitHub Actions release workflow to the new build and publish SHA-256 checksums.
'@
},

[pscustomobject]@{
  Id = 9; Title = 'cleanup unnecessary files and docs'; Verify = $true; Prompt = @'
PHASE 9 - CLEANUP
Using audit section g: delete files that are unreferenced, duplicated, generated, or leftover (old launchers, scratch scripts, stale examples,
unused assets over 200 KB not referenced, build output, __pycache__, *.spec duplicates, .bak/.orig files, unused test fixtures).
Before deleting anything, grep for references; if anything references it, keep or fix the reference. Never delete: icon.ico, LICENSE, README, CHANGELOG,
tests covering live code, examples/hooks_example.py (if documented), requirements files in use.
Update `.gitignore` (build/, dist/, __pycache__/, *.egg-info, .pytest_cache, .ruff_cache, .mypy_cache, logs, local config, .claude-phases/).
Trim requirements*.txt to what is imported; pin lower bounds. Remove unused imports and dead code reported by ruff.
Rewrite README.md concisely and truthfully for the current state (no removed features, no marketing filler, correct tab list, install one-liner, CLI reference, exit codes).
Add a clear `[1.0.0-rc.2]` CHANGELOG entry (Removed / Fixed / Changed) and bump the version string everywhere to 1.0.0-rc.2.
'@
},

[pscustomobject]@{
  Id = 10; Title = 'final verification'; Verify = $true; Prompt = @'
PHASE 10 - FINAL VERIFICATION
1. Full run: `python -m pytest -q --tb=line` (and `ruff` / `mypy` if installed). Fix everything.
2. Headless smoke: import pageout, run the CLI `--help`, run `pageout export --zip <small fixture zip> -f md,html` into a temp dir, and (if a display exists) construct the GUI and close it.
3. Grep the whole repo (case-insensitive) for leftovers: latex, gemini, playwright, chromium, "browser engine", ocr. Remove stale mentions. (KaTeX math is allowed.)
4. If on Windows with PyInstaller available, build the exe with build_exe.ps1 and report its size; confirm it starts cleanly. If you cannot build, say so.
5. Write `.claude-phases/FINAL_REPORT.md`: what changed per phase, test counts, exe size, remaining known issues, and the manual checklist the maintainer should still run.
End with PHASE_RESULT: OK
'@
}
)

# ------------------------------------------------------------------ run
$started     = Get-Date
$totalSteps  = $Phases.Count
$lastPhaseId = $Phases[$Phases.Count - 1].Id

Write-Step "Starting PageOut overhaul runner ($totalSteps phases: 0..$lastPhaseId)." 'Cyan'
foreach ($p in $Phases) {
  $status = if ($state.done -contains $p.Id) { '[DONE]' } elseif ($StartAt -ge 0 -and $p.Id -lt $StartAt) { '[SKIP]' } else { '[TODO]' }
  Write-Host ("  {0,-6} Phase {1,2}: {2}" -f $status, $p.Id, $p.Title) -ForegroundColor DarkGray
}

$stepIndex = 0
foreach ($p in $Phases) {
  $stepIndex++
  if ($StartAt -ge 0 -and $p.Id -lt $StartAt) { continue }
  if ($StartAt -lt 0 -and $state.done -contains $p.Id) {
    Write-Step "Phase $($p.Id) ($($p.Title)) already done, skipping." 'DarkGray'
    continue
  }

  $phaseTag = "Phase $($p.Id)/$lastPhaseId"
  Write-PhaseBanner -PhaseId $p.Id -LastPhaseId $lastPhaseId -StepNum $stepIndex -TotalSteps $totalSteps -Title $p.Title -Stage 'RUNNING'

  $log    = Join-Path $LogDir ("phase{0:D2}.log" -f $p.Id)
  $prompt = "$Context`n`n$($p.Prompt)"
  $result = ''

  for ($try = 0; $try -le $MaxRetries; $try++) {
    if ($try -gt 0) {
      Write-Step "[$phaseTag] Retry $try/$MaxRetries after failure, waiting 30s..." 'Yellow'
      Start-Sleep -Seconds 30
    }
    $run = Invoke-Claude -Prompt $prompt -LogFile $log -PhaseTag $phaseTag
    if ($run.PhaseResult) { $result = $run.PhaseResult }
    if ($run.ExitCode -eq 0 -and $result) {
      Write-Step "[$phaseTag] Finished in $($run.ElapsedMin) min -> PHASE_RESULT: $result" 'Green'
      break
    }
    $reason = if ($run.KilledReason) { $run.KilledReason } else { "exit code $($run.ExitCode), no PHASE_RESULT found" }
    Write-Step "[$phaseTag] Attempt $($try + 1) incomplete ($reason)." 'Yellow'
  }

  if ($p.Verify) {
    Write-PhaseBanner -PhaseId $p.Id -LastPhaseId $lastPhaseId -StepNum $stepIndex -TotalSteps $totalSteps -Title $p.Title -Stage 'VERIFYING'
    for ($i = 1; $i -le $MaxFixAttempts; $i++) {
      $v = Test-Project -PhaseTag $phaseTag
      if ($v.Ok) {
        Write-Step "[$phaseTag] Verification passed." 'Green'
        break
      }
      Write-Step "[$phaseTag] Verification failed (fix attempt $i/$MaxFixAttempts); asking Claude to fix..." 'Yellow'
      $fixPrompt = "$Context`n`nVERIFICATION FAILED after phase $($p.Id) ($($p.Title)). Fix the root causes without weakening tests. Output:`n$($v.Output)`n`nEnd with PHASE_RESULT: OK"
      $fixLog    = Join-Path $LogDir ("phase{0:D2}-fix{1}.log" -f $p.Id, $i)
      $null      = Invoke-Claude -Prompt $fixPrompt -LogFile $fixLog -PhaseTag "$phaseTag FIX $i"
    }
    $v = Test-Project -PhaseTag $phaseTag
    if (-not $v.Ok) {
      Write-Step "[$phaseTag] Still failing verification; committing WIP and continuing." 'Red'
      $state.blocked += "phase $($p.Id): verification failing"
    }
  }

  if ($result -like 'BLOCKED*') { $state.blocked += "phase $($p.Id): $result" }
  $isBlocked = @($state.blocked -match ("phase " + $p.Id + ":")).Count -gt 0
  $label = if ($isBlocked) { 'WIP ' } else { '' }
  Save-Commit ("{0}phase {1}: {2}" -f $label, $p.Id, $p.Title)
  $state.done += $p.Id
  Save-State
}

# ------------------------------------------------------------------ summary
$mins = [math]::Round(((Get-Date) - $started).TotalMinutes, 1)
Set-WindowTitle "PageOut - ALL PHASES FINISHED ($mins min)"
Write-Host ""
Write-Step "ALL PHASES FINISHED in $mins min on branch '$Branch'." 'Green'
if ($state.blocked.Count) {
  Write-Step "Needs your attention:" 'Yellow'
  $state.blocked | ForEach-Object { Write-Host "  - $_" -ForegroundColor Yellow }
}
Write-Host "Logs:   $LogDir"
Write-Host "Report: $(Join-Path $WorkDir 'FINAL_REPORT.md')"
Git log --oneline -n 15
