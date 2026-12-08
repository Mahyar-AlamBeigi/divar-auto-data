param(
    [ValidateSet("register", "unregister", "status")]
    [string]$Action = "status",
    [int]$IntervalHours = 6,
    [string]$TaskName = "DivarAutoDataPipeline"
)

$ScriptPath = Join-Path $PSScriptRoot "run_scheduled_pipeline.ps1"

switch ($Action) {
    "register" {
        $TaskAction = New-ScheduledTaskAction `
            -Execute "powershell.exe" `
            -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$ScriptPath`""
        $Trigger = New-ScheduledTaskTrigger `
            -Once `
            -At (Get-Date).AddMinutes(5) `
            -RepetitionInterval (New-TimeSpan -Hours $IntervalHours)
        $Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries

        Register-ScheduledTask `
            -TaskName $TaskName `
            -Action $TaskAction `
            -Trigger $Trigger `
            -Settings $Settings `
            -Description "Runs the Divar Auto Data pipeline and health monitor every $IntervalHours hours." `
            -Force | Out-Null

        Write-Output "Registered scheduled task '$TaskName' (every $IntervalHours hours)."
    }
    "unregister" {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
        Write-Output "Unregistered scheduled task '$TaskName'."
    }
    "status" {
        Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue |
            Select-Object TaskName, State
    }
}
