# Commons App 0.9.52 for Windows x64

**Unsigned technical beta for testing.** This ZIP contains the desktop App
and its assets. There is no installer. Windows may show an unknown publisher
warning or block the App. If Windows or your organization blocks it, stop.
Keep your security settings enabled.

[Download the Windows ZIP](https://github.com/dhiway/commons-releases/releases/download/app-v0.9.52-windows/Commons-0.9.52-windows-x64.zip)
· [Download the SHA-256 checksum](https://github.com/dhiway/commons-releases/releases/download/app-v0.9.52-windows/Commons-0.9.52-windows-x64.zip.sha256)

## Before you start

Use a separate standard Windows account with a local NTFS profile and
non-sensitive test data. Extracting to a new folder alone does not isolate
the App from an existing profile. Back up existing data first.

The App needs the [Microsoft Edge WebView2 Evergreen Runtime](https://developer.microsoft.com/en-us/microsoft-edge/webview2/)
and the [Microsoft Visual C++ v14 x64 Redistributable](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist).
Get missing runtimes directly from Microsoft.

## Verify the ZIP

Save both files in the same folder. Open PowerShell in that folder and run
the following block. Continue only if it prints **ZIP checksum matches**.
A matching checksum confirms the downloaded bytes agree with this release.
It does not establish publisher identity.

```powershell
& {
    $ErrorActionPreference = 'Stop'
    $file = 'Commons-0.9.52-windows-x64.zip'
    $expected = 'e8ac6b977049265aa3baae7cebf4a0c8912a4ffba2721fab6554df1daefcd651'
    $listed = ((Get-Content -LiteralPath "$file.sha256" -Raw) -split '\s+')[0]
    $actual = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
    if ($listed -ne $expected -or $actual -ne $expected) { throw 'Checksum mismatch' }
    'ZIP checksum matches'
}
```

## Run and remove

1. In File Explorer, select the ZIP and choose **Extract All**.
2. In the extracted folder, leave `commons.exe` and `assets` together.
   Open `commons.exe` without administrator privileges.
3. Try importing a CSV, correcting a record, refreshing a view and searching
   the results. This build includes native DuckDB analytics. Excel workbook
   import is unavailable on Windows.
4. To remove the program, quit Commons and confirm it has exited before
   deleting the extracted folder. Closing the window may leave the App
   running. Your profile and records are stored separately.

Updates are manual. The Node updater does not install or update this App.

## Test coverage and feedback

The extracted App started on Windows Server 2025 x64. We verified its local
engine, welcome controls and second launch. All 66 selected Windows tests
passed. Windows 11 desktop qualification, accessibility and display scaling
at 100%, 125% and 150% remain open.

[Report a Windows beta issue](https://github.com/dhiway/commons-releases/issues/new).
Include your Windows build, display scaling, steps to reproduce and what you
expected. The report is public. Omit personal data, recovery words, access
tickets, private files and unredacted logs.

## Build and known limitations

App `ef576682083d54a51789904028428172181414fe` uses Node 0.9.60 at
`a358a058d91ecd9220647e3e6d6cd82d6097a1b7`. We used Rust 1.101.0,
Dioxus CLI 0.7.10 and the MSVC x64 release profile with optimization level 3,
LTO, one code generation unit and stripping enabled.

```text
dx build --platform desktop --renderer webview --package commons-app --bin commons --no-default-features --features desktop --locked --release
```

The shared transport took slightly longer to establish the first connection
in comparative Linux tests. We have no corresponding Windows timing.
This beta retains Chrono 0.4.46 under a version-specific maintenance
exception for RUSTSEC-2026-0543.
