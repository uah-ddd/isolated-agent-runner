# Runs one program as an agent account. Called by volumes.py with the path of a launch description.
# The program and everything it starts share one job: when this script ends, Windows ends them all.
$ErrorActionPreference = 'Stop'
try {
    Add-Type -TypeDefinition @'
using System; using System.ComponentModel; using System.Runtime.InteropServices;
public static class AgentJob {
    [StructLayout(LayoutKind.Sequential)] struct Limits {
        public long PerProcessTime, PerJobTime; public uint Flags; public UIntPtr MinSet, MaxSet;
        public uint ActiveProcesses; public UIntPtr Affinity; public uint Priority, Scheduling;
        public ulong ReadOps, WriteOps, OtherOps, ReadBytes, WriteBytes, OtherBytes;
        public UIntPtr ProcessMemory, JobMemory, PeakProcess, PeakJob;
    }
    [DllImport("kernel32", SetLastError = true)] static extern IntPtr CreateJobObject(IntPtr security, IntPtr name);
    [DllImport("kernel32", SetLastError = true)] static extern bool SetInformationJobObject(IntPtr job, int kind, ref Limits limits, int size);
    [DllImport("kernel32", SetLastError = true)] static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32", SetLastError = true)] static extern bool TerminateJobObject(IntPtr job, uint code);
    static IntPtr job;
    public static void Create() {
        job = CreateJobObject(IntPtr.Zero, IntPtr.Zero);
        var limits = new Limits { Flags = 0x2000 };  // kill on close
        if (job == IntPtr.Zero || !SetInformationJobObject(job, 9, ref limits, Marshal.SizeOf(limits))) throw new Win32Exception();
    }
    public static void Add(IntPtr process) { if (!AssignProcessToJobObject(job, process)) throw new Win32Exception(); }
    public static void End() { TerminateJobObject(job, 1); }
}
'@
    [AgentJob]::Create()
    $spec = Get-Content -LiteralPath $args[0] -Raw -Encoding UTF8 | ConvertFrom-Json
    $runner = [Diagnostics.Process]::GetProcessById($spec.runner)
    $state = Join-Path $env:LOCALAPPDATA 'ModuleRunner'
    $account = (Import-Clixml -LiteralPath "$state\agents.xml")[$spec.drive]
    $info = New-Object Diagnostics.ProcessStartInfo $spec.file, $spec.arguments
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardInput = $info.RedirectStandardOutput = $info.RedirectStandardError = $true
    $info.WorkingDirectory = $spec.cwd
    $info.Domain = '.'
    $info.UserName = $account.UserName
    $info.Password = $account.Password
    $info.EnvironmentVariables.Clear()   # the owner's environment may hold credentials
    foreach ($item in $spec.env.PSObject.Properties) { $info.EnvironmentVariables[$item.Name] = $item.Value }
    if ($spec.signIn) {
        $signIn = Import-Clixml -LiteralPath "$state\claude.xml"
        if ($signIn.BaseUrl) { $info.EnvironmentVariables['ANTHROPIC_BASE_URL'] = $signIn.BaseUrl }
        $info.EnvironmentVariables[$signIn.Variable] = (New-Object Management.Automation.PSCredential 'x', $signIn.Token).GetNetworkCredential().Password
    }
    $process = [Diagnostics.Process]::Start($info)
    try { [AgentJob]::Add($process.Handle) } catch { $process.Kill(); throw }
} catch {
    [Console]::Error.WriteLine("Agent launch failed: $($_.Exception.Message)")
    exit 125
}
$out = $process.StandardOutput.BaseStream.CopyToAsync([Console]::OpenStandardOutput())
$err = $process.StandardError.BaseStream.CopyToAsync([Console]::OpenStandardError())
$in = [Console]::OpenStandardInput().CopyToAsync($process.StandardInput.BaseStream)
$open = $true
while (-not $process.WaitForExit(200)) {
    if ($open -and $in.IsCompleted) { $open = $false; try { $process.StandardInput.Close() } catch { } }
    if ($runner.HasExited) { exit 126 }
}
$code = $process.ExitCode
[AgentJob]::End()   # nothing may still write while the runner collects the results
try { [void][Threading.Tasks.Task]::WaitAll(@($out, $err), 3000) } catch { }
exit $code
