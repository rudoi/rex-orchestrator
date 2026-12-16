# Runs on a worker host (Windows, PowerShell 7). remote.sh copies this script and a spec to the host,
# runs it in a short-lived Rex window, and copies the output directory back. It only reads.
#   spec.json: {"worktrees":[{"name":"wt","path":"D:/w/wt"}], "git_status":false,
#               "resources":{"editor":["editor-app"],"build":["compiler","linker"]}}
#   Resource process names come from the host's budget in the project config.
#   (spec may add "integration_ref":"refs/remotes/origin/main" to report which stop commits it holds)
#   out/meta.json: {"version":1,"at":"...","worktrees":{"wt":{"exists":true,"branch":"b","head":"sha",
#                   "dirty":3|null,"on_ref":["sha"]}},
#                   "resources":{"editor":{"count":2,"worktrees":["wt"]}}}
#   out/tree/<wt>/...: WORKFLOW_STATE.json and plans/*-*/{WORKFLOW_STATE,STOP}.json at their relative paths.
param([Parameter(Mandatory)][string]$Spec, [Parameter(Mandatory)][string]$Out)
$ErrorActionPreference = 'Stop'
$cfg = Get-Content -Raw -LiteralPath $Spec | ConvertFrom-Json
if (Test-Path -LiteralPath $Out) { Remove-Item -LiteralPath $Out -Recurse -Force }
New-Item -ItemType Directory -Force -Path (Join-Path $Out 'tree') | Out-Null
$meta = [ordered]@{ version = 1; at = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ'); worktrees = [ordered]@{}; resources = [ordered]@{} }

foreach ($wt in $cfg.worktrees) {
    $root = $wt.path -replace '\\', '/'
    $info = [ordered]@{ exists = (Test-Path -LiteralPath $root); branch = ''; head = ''; dirty = $null; on_ref = @() }
    if ($info.exists) {
        $info.branch = (git -C $root --no-optional-locks branch --show-current 2>$null) -join ''
        $info.head = (git -C $root --no-optional-locks rev-parse HEAD 2>$null) -join ''
        if ($cfg.git_status) { $info.dirty = @(git -C $root --no-optional-locks status --porcelain 2>$null).Count }
        $dest = Join-Path (Join-Path $Out 'tree') $wt.name
        $files = @(Get-Item -LiteralPath (Join-Path $root 'WORKFLOW_STATE.json') -ErrorAction SilentlyContinue)
        $plans = Join-Path $root 'plans'
        if (Test-Path -LiteralPath $plans) {
            $files += Get-ChildItem -LiteralPath $plans -Directory -Filter '*-*' -ErrorAction SilentlyContinue |
                ForEach-Object { Get-ChildItem -LiteralPath $_.FullName -File -ErrorAction SilentlyContinue |
                    Where-Object Name -in 'WORKFLOW_STATE.json', 'STOP.json' }
        }
        foreach ($f in $files) {
            $rel = $f.FullName.Substring((Resolve-Path -LiteralPath $root).Path.Length).TrimStart('\', '/')
            $target = Join-Path $dest $rel
            New-Item -ItemType Directory -Force -Path (Split-Path $target) | Out-Null
            # A file mid-rewrite or locked is skipped; the watcher keeps its last good read.
            try { Copy-Item -LiteralPath $f.FullName -Destination $target -ErrorAction Stop } catch { continue }
            # stop.py cannot run git against a mirror: record which stop commits the integration ref holds.
            if ($f.Name -eq 'STOP.json' -and $cfg.integration_ref) {
                try { $commit = (Get-Content -Raw -LiteralPath $target | ConvertFrom-Json).commit } catch { $commit = $null }
                if ($commit -match '^[0-9a-f]{7,40}$') {
                    git -C $root --no-optional-locks merge-base --is-ancestor $commit $cfg.integration_ref 2>$null
                    if ($LASTEXITCODE -eq 0) { $info.on_ref += $commit }
                }
            }
        }
    }
    $meta.worktrees[$wt.name] = $info
}

$procs = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
foreach ($res in $cfg.resources.PSObject.Properties) {
    $names = @($res.Value | ForEach-Object { ($_ -replace '\.exe$', '').ToLowerInvariant() })
    $hits = @($procs | Where-Object { ($_.Name -replace '\.exe$', '').ToLowerInvariant() -in $names })
    $owners = @(foreach ($p in $hits) {
        foreach ($wt in $cfg.worktrees) {
            $a = $wt.path -replace '/', '\'; $b = $wt.path -replace '\\', '/'
            if ($p.CommandLine -and ($p.CommandLine.Contains($a) -or $p.CommandLine.Contains($b))) { $wt.name }
        }
    }) | Sort-Object -Unique
    $meta.resources[$res.Name] = [ordered]@{ count = $hits.Count; worktrees = @($owners) }
}
$meta | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $Out 'meta.json') -Encoding utf8NoBOM
