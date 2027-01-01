# Register AI IME language profile via official TSF ITfInputProcessorProfiles API.
# Unlike raw registry writes, AddLanguageProfile notifies running TSF / Explorer processes
# so the taskbar input method icon (IconFile) is refreshed without a reboot.
param(
    [Parameter(Mandatory = $true)][string]$IconPath
)

$ErrorActionPreference = "Continue"

if (-not (Test-Path -LiteralPath $IconPath)) {
    Write-Warning "Icon file not found: $IconPath"
    exit 0
}
$iconFull = (Resolve-Path -LiteralPath $IconPath).ProviderPath

# Build "AI---" with char codes so this script stays pure ASCII (PS 5.1 encoding safe).
$desc = "AI" + [char]0x8F93 + [char]0x5165 + [char]0x6CD5

$source = @"
using System;
using System.Runtime.InteropServices;

[ComImport, Guid("1f02b6c5-7842-4ee6-8a0b-9a24183a95ca"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface ITfInputProcessorProfiles {
    void Register(ref Guid rclsid);
    void Unregister(ref Guid rclsid);
    void AddLanguageProfile(ref Guid rclsid, ushort langid, ref Guid guidProfile,
        [MarshalAs(UnmanagedType.LPWStr)] string pchDesc, uint cchDesc,
        [MarshalAs(UnmanagedType.LPWStr)] string pchIconFile, uint cchFile, uint uIconIndex);
    void RemoveLanguageProfile(ref Guid rclsid, ushort langid, ref Guid guidProfile);
    void EnumInputProcessorInfo(out IntPtr ppEnum);
    void GetDefaultLanguageProfile(ushort langid, ref Guid catid, out Guid pclsid, out Guid pguidProfile);
    void SetDefaultLanguageProfile(ushort langid, ref Guid rclsid, ref Guid guidProfiles);
    void ActivateLanguageProfile(ref Guid rclsid, ushort langid, ref Guid guidProfiles);
    void GetActiveLanguageProfile(ref Guid rclsid, out ushort langid, out Guid pguidProfile);
    void GetLanguageProfileDescription(ref Guid rclsid, ushort langid, ref Guid guidProfile,
        [MarshalAs(UnmanagedType.BStr)] out string pbstrProfile);
    void GetCurrentLanguage(out ushort langid);
    void ChangeCurrentLanguage(ushort langid);
    void GetLanguageList(out IntPtr langids, out uint count);
    void EnumLanguageProfiles(ushort langid, out IntPtr ppEnum);
    void EnableLanguageProfile(ref Guid rclsid, ushort langid, ref Guid guidProfile,
        [MarshalAs(UnmanagedType.Bool)] bool fEnable);
    void IsEnabledLanguageProfile(ref Guid rclsid, ushort langid, ref Guid guidProfile,
        [MarshalAs(UnmanagedType.Bool)] out bool pfEnable);
    void EnableLanguageProfileByDefault(ref Guid rclsid, ushort langid, ref Guid guidProfile,
        [MarshalAs(UnmanagedType.Bool)] bool fEnable);
    void SubstituteKeyboardLayout(ref Guid rclsid, ushort langid, ref Guid guidProfile, IntPtr hKL);
}

public static class AiImeProfileHelper {
    public static string Run(string iconFull, string desc) {
        ITfInputProcessorProfiles profiles = null;
        try {
            Type t = Type.GetTypeFromCLSID(new Guid("33C53A50-F456-4884-B049-85FD643ECFED"));
            object obj = Activator.CreateInstance(t);
            profiles = (ITfInputProcessorProfiles)obj; // proper COM QueryInterface inside C#
            Guid tipClsid = new Guid("35F67E9D-A54D-4177-9697-8B0AB71A9E04");
            Guid profileGuid = new Guid("1FC8E29E-09F2-4E3E-A414-8FF3D4EFE3DD");
            ushort langid = 0x0804;

            try { profiles.Register(ref tipClsid); } catch { }

            // Read-only call to verify COM interop binding works before writing.
            string curDesc;
            profiles.GetLanguageProfileDescription(ref tipClsid, langid, ref profileGuid, out curDesc);

            profiles.AddLanguageProfile(ref tipClsid, langid, ref profileGuid,
                desc, (uint)desc.Length, iconFull, (uint)iconFull.Length, 0);
            profiles.EnableLanguageProfile(ref tipClsid, langid, ref profileGuid, true);

            bool enabled;
            profiles.IsEnabledLanguageProfile(ref tipClsid, langid, ref profileGuid, out enabled);
            return "OK (enabled=" + enabled + ", desc=" + curDesc + ")";
        } catch (Exception ex) {
            return "ERROR: " + ex.Message;
        } finally {
            if (profiles != null) {
                Marshal.FinalReleaseComObject(profiles);
            }
        }
    }

    public static string CheckOnly() {
        ITfInputProcessorProfiles profiles = null;
        try {
            Type t = Type.GetTypeFromCLSID(new Guid("33C53A50-F456-4884-B049-85FD643ECFED"));
            profiles = (ITfInputProcessorProfiles)Activator.CreateInstance(t);
            Guid tipClsid = new Guid("35F67E9D-A54D-4177-9697-8B0AB71A9E04");
            Guid profileGuid = new Guid("1FC8E29E-09F2-4E3E-A414-8FF3D4EFE3DD");
            ushort langid = 0x0804;
            string curDesc;
            profiles.GetLanguageProfileDescription(ref tipClsid, langid, ref profileGuid, out curDesc);
            bool enabled;
            profiles.IsEnabledLanguageProfile(ref tipClsid, langid, ref profileGuid, out enabled);
            return "CHECK_OK enabled=" + enabled + " desc=" + curDesc;
        } catch (Exception ex) {
            return "CHECK_ERROR: " + ex.Message;
        } finally {
            if (profiles != null) { Marshal.FinalReleaseComObject(profiles); }
        }
    }
}
"@

try {
    Add-Type -TypeDefinition $source -ErrorAction Stop
    if ($env:AI_IME_PROFILE_CHECK_ONLY -eq "1") {
        Write-Host ([AiImeProfileHelper]::CheckOnly())
        exit 0
    }
    $result = [AiImeProfileHelper]::Run($iconFull, $desc)
    Write-Host "TSF AddLanguageProfile result: $result"
} catch {
    Write-Warning "TSF profile helper failed: $_"
}

# Ensure IconFile / Description registry values are exact (native + WOW6432Node).
foreach ($root in @("HKLM:\SOFTWARE\Microsoft\CTF\TIP", "HKLM:\SOFTWARE\WOW6432Node\Microsoft\CTF\TIP")) {
    $key = Join-Path $root "{35F67E9D-A54D-4177-9697-8B0AB71A9E04}\LanguageProfile\0x00000804\{1FC8E29E-09F2-4E3E-A414-8FF3D4EFE3DD}"
    try {
        if (-not (Test-Path $key)) { New-Item -Path $key -Force | Out-Null }
        Set-ItemProperty -Path $key -Name "Description" -Value $desc -Type String
        Set-ItemProperty -Path $key -Name "IconFile" -Value $iconFull -Type String
        Set-ItemProperty -Path $key -Name "IconIndex" -Value 0 -Type DWord
    } catch {
        Write-Warning "Registry icon update skipped ($key): $_"
    }
}
exit 0
