# Windows helper for a user-approved screen reservation: the focuser.sh counterpart.
# Brings each window of the named process to the foreground once a second, skipping
# processes started with --headless. focuser.sh runs this automatically on Windows.
param(
    [Parameter(Position = 0)][string]$Name,
    [Parameter(Position = 1)][int]$Seconds = 60
)
if (-not $Name -or $Name -in '-h', '--help') {
    'Usage: focuser.ps1 EXACT_PROCESS_NAME [seconds]'
    exit
}
if ($Seconds -lt 1) { exit 2 }
$Name = $Name -replace '\.exe$', ''

Add-Type -Namespace RexOrchestrator -Name Win32 -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
[DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr hWnd, int nCmdShow);
[DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
[DllImport("user32.dll")] public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);
'@

function Show-Window([IntPtr]$hwnd) {
    $w = [RexOrchestrator.Win32]
    if ($w::GetForegroundWindow() -eq $hwnd) { return }
    if ($w::IsIconic($hwnd)) { [void]$w::ShowWindowAsync($hwnd, 9) }  # SW_RESTORE
    # Windows only lets the process that last had input take the foreground; a synthetic
    # Alt press counts as input, so SetForegroundWindow is honoured.
    $w::keybd_event(0x12, 0, 0, [UIntPtr]::Zero)
    $w::keybd_event(0x12, 0, 2, [UIntPtr]::Zero)
    [void]$w::SetForegroundWindow($hwnd)
}

$headless = @{}
$end = (Get-Date).AddSeconds($Seconds)
while ((Get-Date) -lt $end) {
    foreach ($p in Get-Process -Name $Name -ErrorAction SilentlyContinue) {
        if (-not $headless.ContainsKey($p.Id)) {
            $cmd = (Get-CimInstance Win32_Process -Filter "ProcessId=$($p.Id)" -ErrorAction SilentlyContinue).CommandLine
            $headless[$p.Id] = [bool]($cmd -and $cmd.Contains('--headless'))
        }
        if (-not $headless[$p.Id] -and $p.MainWindowHandle -ne [IntPtr]::Zero) {
            Show-Window $p.MainWindowHandle
        }
    }
    Start-Sleep -Seconds 1
}
