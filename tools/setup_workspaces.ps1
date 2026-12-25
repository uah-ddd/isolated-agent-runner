<#
Agent workspaces on small volumes inside ONE virtual disk file. Physical partitions are never changed.

  Preview (default, changes nothing):  .\setup_workspaces.ps1
  Create volumes and accounts:         .\setup_workspaces.ps1 -Apply
  Block agents from data drives:       .\setup_workspaces.ps1 -LockDrives F,H
  Attach again / repair access:        .\setup_workspaces.ps1 -Reattach
  Undo (the disk file is kept):        .\setup_workspaces.ps1 -Remove -LockDrives F,H

Everything except the preview needs an elevated PowerShell. -LockDrives adds an inherited deny rule for
the agent group only; on a drive with many files this takes a while. Your own access does not change.
#>
param(
    [string]$DiskFile = 'G:\module-runner-workspaces.vhdx',
    [ValidateCount(1, 10)][string[]]$Letters = @('P','Q','R','S','T','U','V','W','X','Y'),
    [ValidateRange(100, 10000)][int]$SizeMB = 500,
    [string[]]$LockDrives = @(),
    [switch]$Apply,
    [switch]$Reattach,
    [switch]$Remove
)
$ErrorActionPreference = 'Stop'
$Group = 'ModuleAgents'
$TaskName = 'ModuleRunnerAttachWorkspaces'
$Marker = 'Module Runner agent'
$Secrets = Join-Path $env:LOCALAPPDATA 'ModuleRunner\agents.xml'
$Me = [Security.Principal.WindowsIdentity]::GetCurrent()
$TotalMB = $Letters.Count * $SizeMB + 100

function AgentName([int]$i) { 'ModuleAgent{0:d2}' -f ($i + 1) }
function Run([string]$exe, [string[]]$arguments) {
    & $exe @arguments | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "$exe failed with exit code $LASTEXITCODE" }
}
# Windows copies the disk file's permissions to its volumes at the moment of attaching. So the owner and
# the agents get access to the file only for that moment; volume root permissions do the real work.
function AttachCode([string]$options) {
@"
`$ErrorActionPreference = 'Stop'
icacls '$DiskFile' /grant '*$($Me.User.Value):M' '$($Group):M' | Out-Null
if (`$LASTEXITCODE) { throw 'Could not open the disk file permissions' }
try { Mount-DiskImage -ImagePath '$DiskFile' $options | Out-Null }
finally { icacls '$DiskFile' /remove:g '*$($Me.User.Value)' '$Group' | Out-Null }
if (`$LASTEXITCODE) { throw 'Could not close the disk file permissions' }
"@
}
function RegisterAttachTask {
    # The code is stored inside the task: a script file could be edited by others and would run as SYSTEM.
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes((AttachCode '')))
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -NonInteractive -EncodedCommand $encoded"
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger (New-ScheduledTaskTrigger -AtStartup) -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
}
function NewPassword {
    $bytes = New-Object byte[] 24
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    ConvertTo-SecureString ([Convert]::ToBase64String($bytes) + 'aA1!') -AsPlainText -Force
}

foreach ($letter in @($Letters) + @($LockDrives)) {
    if ($letter -notmatch '^[A-Za-z]$') { throw "Not a drive letter: $letter" }
}
if ($LockDrives -contains $env:SystemDrive[0]) { throw 'The Windows drive cannot be locked: agents need it to run.' }
if (([int][bool]$Apply + [int][bool]$Remove + [int][bool]$Reattach) -gt 1) { throw 'Choose one of -Apply, -Reattach and -Remove.' }
if ($DiskFile -notmatch '^[A-Za-z]:\\[\w\\. -]+\.vhdx$') { throw 'DiskFile must be a full, plain path ending in .vhdx' }

if (-not ($Apply -or $Remove -or $Reattach -or $LockDrives)) {
    "PREVIEW - nothing is changed"
    "Disk file: $DiskFile (grows up to $TotalMB MB)"
    for ($i = 0; $i -lt $Letters.Count; $i++) { "  $($Letters[$i]):  $SizeMB MB  only for account $(AgentName $i)" }
    "Startup task: $TaskName (reattaches the disk file)"
    "Passwords: encrypted for $($Me.Name) in $Secrets"
    $used = @($Letters | Where-Object { Test-Path "$($_):\" })
    if ($used) { "PROBLEM: letters already in use: $($used -join ', ')" }
    if (Test-Path -LiteralPath $DiskFile) { "PROBLEM: the disk file already exists" }
    return
}
if (-not (New-Object Security.Principal.WindowsPrincipal $Me).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this from an elevated PowerShell.'
}

if ($Remove) {
    "This removes the agent accounts and the startup task, and detaches $DiskFile. The file itself is kept."
    if ((Read-Host 'Type REMOVE to continue') -cne 'REMOVE') { 'Cancelled.'; return }
    foreach ($drive in $LockDrives) { Run icacls @("$($drive):\", '/remove:d', $Group) }
    Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue | Unregister-ScheduledTask -Confirm:$false
    if ((Test-Path -LiteralPath $DiskFile) -and (Get-DiskImage -ImagePath $DiskFile).Attached) {
        Dismount-DiskImage -ImagePath $DiskFile | Out-Null
    }
    Get-LocalUser | Where-Object { $_.Name -like 'ModuleAgent*' -and $_.Description -eq $Marker } | Remove-LocalUser
    if (Get-LocalGroup -Name $Group -ErrorAction SilentlyContinue) { Remove-LocalGroup -Name $Group }
    "Done. Delete $DiskFile yourself once you no longer need its contents."
    return
}

if ($Apply) {
    # Check everything before the first change.
    if (Test-Path -LiteralPath $DiskFile) { throw "Already exists: $DiskFile" }
    foreach ($letter in $Letters) { if (Test-Path "$($letter):\") { throw "Drive letter in use: $letter" } }
    if (Get-LocalGroup -Name $Group -ErrorAction SilentlyContinue) { throw "Group already exists: $Group" }
    if (Get-LocalUser | Where-Object Name -like 'ModuleAgent*') { throw 'ModuleAgent accounts already exist.' }
    if (Test-Path -LiteralPath $Secrets) { throw "Already exists: $Secrets" }
    if ((Get-Volume -DriveLetter $DiskFile[0]).SizeRemaining -lt ($TotalMB + 1024) * 1MB) { throw 'Not enough free space.' }

    $script = [IO.Path]::GetTempFileName()
    try {
        Set-Content -LiteralPath $script -Encoding Ascii -Value "create vdisk file=`"$DiskFile`" maximum=$TotalMB type=expandable"
        Run diskpart @('/s', $script)
    } finally { Remove-Item -LiteralPath $script }
    Run icacls @($DiskFile, '/inheritance:r', '/grant:r', '*S-1-5-18:F', '*S-1-5-32-544:F')
    New-LocalGroup -Name $Group -Description $Marker | Out-Null
    & ([scriptblock]::Create((AttachCode '-NoDriveLetter')))
    $disk = Get-DiskImage -ImagePath $DiskFile | Get-Disk
    # Only ever partition the new, empty virtual disk.
    if (@($disk).Count -ne 1 -or $disk.BusType -ne 'File Backed Virtual' -or $disk.PartitionStyle -ne 'RAW') {
        throw 'Unexpected disk; stopped before partitioning.'
    }
    Initialize-Disk -Number $disk.Number -PartitionStyle GPT

    $credentials = @{}
    for ($i = 0; $i -lt $Letters.Count; $i++) {
        $letter, $name = $Letters[$i], (AgentName $i)
        $partition = New-Partition -DiskNumber $disk.Number -Size ($SizeMB * 1MB)
        $partition | Format-Volume -FileSystem NTFS -NewFileSystemLabel ('AGENT{0:d2}' -f ($i + 1)) -Confirm:$false | Out-Null
        $partition | Set-Partition -NewDriveLetter $letter

        $password = NewPassword
        $user = New-LocalUser -Name $name -Password $password -Description $Marker -PasswordNeverExpires -UserMayNotChangePassword
        Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $user
        Add-LocalGroupMember -Name $Group -Member $user
        $credentials[$letter] = New-Object Management.Automation.PSCredential $name, $password
        # The volume is open to its own agent, the runner's owner and the system; no other agent.
        Run icacls @("$($letter):\", '/inheritance:r', '/grant:r', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F',
                     "*$($Me.User.Value):(OI)(CI)F", "*$($user.SID.Value):(OI)(CI)M")
        & icacls "$($letter):\" /remove:g '*S-1-1-0' '*S-1-5-11' '*S-1-5-32-545' | Out-Null
    }
    New-Item -ItemType Directory -Force -Path (Split-Path $Secrets) | Out-Null
    $credentials | Export-Clixml -LiteralPath $Secrets   # encrypted by Windows for this user on this PC

    RegisterAttachTask
    "Created $($Letters.Count) workspaces."
}

if ($Reattach) {
    if (-not (Get-LocalGroup -Name $Group -ErrorAction SilentlyContinue)) { throw 'Run -Apply first.' }
    if ((Get-DiskImage -ImagePath $DiskFile).Attached) { Dismount-DiskImage -ImagePath $DiskFile | Out-Null }
    & ([scriptblock]::Create((AttachCode '')))
    RegisterAttachTask
    'Reattached.'
}

if ($LockDrives) {
    if (-not (Get-LocalGroup -Name $Group -ErrorAction SilentlyContinue)) { throw 'Run -Apply first.' }
    foreach ($drive in $LockDrives) {
        "Blocking agents from $($drive): ..."
        Run icacls @("$($drive):\", '/deny', "$($Group):(OI)(CI)F", '/C', '/Q')
    }
}
