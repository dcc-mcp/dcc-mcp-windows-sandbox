mod mcp;
mod node;
mod preset;
use preset::{Prepared, Preset};
use std::env;
use std::ffi::OsString;
use std::fs::{self, OpenOptions};
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};

const CONFIG: &str = "offline-test.wsb";
const USAGE: &str =
    "dcc-mcp-windows-sandbox smoke <blender-smoke|7zip-smoke> <software-dir> <new-run-dir>
dcc-mcp-windows-sandbox prepare <blender-smoke|7zip-smoke> <software-dir> <new-run-dir>
dcc-mcp-windows-sandbox mcp [--blender-preset-dir|--7zip-preset-dir <prepared-test-dir> [--connect-guest]]
dcc-mcp-windows-sandbox node-execute --instance <id> --blender-preset-dir <prepared-test-dir> --artifact-dir <handoff-dir> [--connect-guest]
dcc-mcp-windows-sandbox node-serve --instance <id> --blender-preset-dir <prepared-test-dir> --artifact-dir <handoff-dir> [--listen 127.0.0.1:0] [--connect-guest]
dcc-mcp-windows-sandbox doctor
dcc-mcp-windows-sandbox init <new-test-dir> [--enable] [--launch] [--guest-script name.cmd]
dcc-mcp-windows-sandbox start <test-dir> [--guest-script name.cmd]
dcc-mcp-windows-sandbox resume <test-dir> [--guest-script name.cmd]
dcc-mcp-windows-sandbox enable

init writes an offline Windows Sandbox config. No system changes by default.
--enable requests the Windows feature with NoRestart; if required, reboot
manually, then run resume with the same directory. No auto-start registration.";

type Result<T> = std::result::Result<T, String>;

fn main() -> ExitCode {
    match run(env::args_os().skip(1).collect()) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("dcc-mcp-windows-sandbox: {e}");
            ExitCode::FAILURE
        }
    }
}

fn run(args: Vec<OsString>) -> Result<()> {
    if matches!(
        args.first().and_then(|s| s.to_str()),
        None | Some("--help" | "-h" | "help")
    ) {
        println!("{USAGE}");
        return Ok(());
    }
    if args.len() == 1 && args[0] == "--version" {
        println!("dcc-mcp-windows-sandbox {}", env!("CARGO_PKG_VERSION"));
        return Ok(());
    }
    match args[0].to_str() {
        Some("prepare" | "smoke") if args.len() == 4 => {
            let preset = Preset::parse(args[1].to_str().unwrap_or_default())?;
            let batch = args[0] == "smoke";
            let run = Prepared::stage(Path::new(&args[3]), preset, Path::new(&args[2]), batch)?;
            if batch {
                mcp::smoke(run)
            } else {
                println!(
                    "{}",
                    serde_json::json!({"state":"prepared", "preset":preset})
                );
                Ok(())
            }
        }
        Some("mcp") if args.len() == 1 => mcp::run(None, false),
        Some("mcp")
            if (args[1] == "--blender-preset-dir" || args[1] == "--7zip-preset-dir")
                && (args.len() == 3 || (args.len() == 4 && args[3] == "--connect-guest")) =>
        {
            let preset = if args[1] == "--7zip-preset-dir" {
                Preset::SevenZip
            } else {
                Preset::Blender
            };
            mcp::run(
                Some(Prepared::load(Path::new(&args[2]), preset, false)?),
                args.len() == 4,
            )
        }
        Some("node-execute" | "node-serve") if args.len() >= 2 => {
            let serve = args[0] == "node-serve";
            let mut instance: Option<String> = None;
            let mut preset_dir: Option<PathBuf> = None;
            let mut artifact_dir: Option<PathBuf> = None;
            let mut listen = "127.0.0.1:0".to_owned();
            let mut listen_set = false;
            let mut connect_guest = false;
            let mut options = args[1..].iter();
            while let Some(option) = options.next() {
                match option.to_str() {
                    Some("--instance") if instance.is_none() => {
                        let val = options
                            .next()
                            .and_then(|v| v.to_str())
                            .ok_or("Expected --instance <id>.")?;
                        instance = Some(val.to_owned());
                    }
                    Some("--blender-preset-dir") if preset_dir.is_none() => {
                        let val = options
                            .next()
                            .ok_or("Expected --blender-preset-dir <prepared-test-dir>.")?;
                        preset_dir = Some(PathBuf::from(val));
                    }
                    Some("--artifact-dir") if artifact_dir.is_none() => {
                        let val = options
                            .next()
                            .ok_or("Expected --artifact-dir <handoff-dir>.")?;
                        artifact_dir = Some(PathBuf::from(val));
                    }
                    Some("--listen") if serve && !listen_set => {
                        let val = options
                            .next()
                            .and_then(|v| v.to_str())
                            .ok_or("Expected --listen <loopback-ip:port>.")?;
                        listen = val.to_owned();
                        listen_set = true;
                    }
                    Some("--connect-guest") if !connect_guest => connect_guest = true,
                    _ => return Err(format!("Unknown or repeated option: {option:?}")),
                }
            }
            let instance = instance.ok_or("Missing --instance <id>.")?;
            let preset_dir = preset_dir.ok_or("Missing --blender-preset-dir <dir>.")?;
            let artifact_dir = artifact_dir.ok_or("Missing --artifact-dir <dir>.")?;
            if serve {
                node::serve_loopback(instance, &preset_dir, &artifact_dir, &listen, connect_guest)
            } else {
                node::run_once(instance, &preset_dir, &artifact_dir, connect_guest)
            }
        }
        Some("doctor") if args.len() == 1 => doctor(),
        Some("enable") if args.len() == 1 => {
            enable()?;
            Ok(())
        }
        Some("init" | "start" | "resume") if args.len() >= 2 => {
            let is_init = args[0] == "init";
            let mut enable_feature = false;
            let mut launch = !is_init;
            let mut guest = None;
            let mut options = args[2..].iter();
            while let Some(option) = options.next() {
                match option.to_str() {
                    Some("--enable") if is_init && !enable_feature => enable_feature = true,
                    Some("--launch") if is_init && !launch => launch = true,
                    Some("--guest-script") if guest.is_none() => {
                        let name = options
                            .next()
                            .and_then(|v| v.to_str())
                            .ok_or("Expected a simple guest script filename.")?;
                        guest_command(name)?;
                        guest = Some(name);
                    }
                    _ => return Err(format!("Unknown or repeated option: {option:?}")),
                }
            }
            let dir = Path::new(&args[1]);
            if is_init {
                let file = init(dir, guest)?;
                println!("Configuration: {}", file.display());
                if enable_feature && !enable()? {
                    println!(
                        "After reboot: dcc-mcp-windows-sandbox resume {}{}",
                        powershell_path(file.parent().ok_or("No test directory.")?)?,
                        guest
                            .map(|name| format!(" --guest-script {name}"))
                            .unwrap_or_default()
                    );
                    return Ok(());
                }
            }
            if launch {
                open_sandbox(dir, guest)?;
            }
            Ok(())
        }
        _ => Err(format!("Invalid arguments.\n{USAGE}")),
    }
}

fn system32(relative: &str) -> Result<PathBuf> {
    if !cfg!(windows) {
        return Err("This command requires Windows.".to_owned());
    }
    let root = env::var_os("SystemRoot").ok_or("Windows SystemRoot is missing.")?;
    Ok(PathBuf::from(root).join("System32").join(relative))
}

fn powershell(script: &str) -> Result<String> {
    let output = Command::new(system32(r"WindowsPowerShell\v1.0\powershell.exe")?)
        .args(["-NoProfile", "-NonInteractive", "-Command", script])
        .output()
        .map_err(|e| format!("Cannot launch Windows PowerShell: {e}"))?;
    if !output.status.success() {
        return Err(format!(
            "Windows PowerShell failed ({}): {}",
            output.status,
            String::from_utf8_lossy(&output.stderr).trim()
        ));
    }
    Ok(String::from_utf8_lossy(&output.stdout).trim().to_owned())
}

const EDITION: &str =
    r"Get-ItemPropertyValue 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' EditionID";
const FEATURE: &str = "Containers-DisposableClientVM";
const QUERY_FEATURE: &str = "$f = Get-CimInstance Win32_OptionalFeature -Filter \"Name='Containers-DisposableClientVM'\" -ErrorAction Stop; if($null -eq $f){'missing'} else {[int]$f.InstallState}";

fn edition_supported(edition: &str) -> bool {
    [
        "Professional",
        "Enterprise",
        "Education",
        "IoTEnterprise",
        "CloudEdition",
    ]
    .iter()
    .any(|prefix| edition.starts_with(prefix))
}

fn doctor() -> Result<()> {
    let edition = powershell(EDITION)?;
    let feature = powershell(QUERY_FEATURE)?;
    let virt = powershell(
        "$s=Get-CimInstance Win32_ComputerSystem -ErrorAction Stop; $p=Get-CimInstance Win32_Processor -ErrorAction Stop; [bool]($s.HypervisorPresent -or $p.VirtualizationFirmwareEnabled -contains $true)",
    )?;
    let launcher = system32("WindowsSandbox.exe")?.is_file();
    println!("edition={edition}");
    println!("known_supported_edition={}", edition_supported(&edition));
    println!("virtualization_reported={virt}");
    println!(
        "feature={}",
        match feature.as_str() {
            "1" => "enabled",
            "2" => "disabled",
            "3" => "absent",
            _ => "unknown",
        }
    );
    println!("launcher_present={launcher}");
    println!("wsb_cli_present={}", wsb_alias().is_some());
    if feature != "1" || !launcher || virt != "True" {
        return Err("Sandbox prerequisites are not fully confirmed.".to_owned());
    }
    Ok(())
}

// True means no reboot was reported. Explicit authorisation is required by the CLI.
fn enable() -> Result<bool> {
    if powershell(QUERY_FEATURE)? == "1" {
        println!("Windows Sandbox feature already enabled.");
        return Ok(true);
    }
    if !edition_supported(&powershell(EDITION)?) {
        return Err("Windows edition is not recognised as supporting Sandbox.".to_owned());
    }
    let script = format!(
        "$ErrorActionPreference='Stop'; \
         $id=[Security.Principal.WindowsIdentity]::GetCurrent(); \
         $p=New-Object Security.Principal.WindowsPrincipal($id); \
         if(-not $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {{throw 'Run dcc-mcp-windows-sandbox enable from an elevated terminal.'}}; \
         $r=Enable-WindowsOptionalFeature -Online -FeatureName '{FEATURE}' -All -NoRestart; \
         [bool]$r.RestartNeeded"
    );
    let result = powershell(&script)?;
    match result.as_str() {
        "True" => {
            println!("Windows reports a reboot is required. No reboot was started.");
            Ok(false)
        }
        "False" => {
            println!("Feature enable completed without a reported reboot.");
            Ok(true)
        }
        _ => Err(format!("Unexpected Windows feature response: {result}")),
    }
}

fn init(dir: &Path, guest: Option<&str>) -> Result<PathBuf> {
    match fs::create_dir(dir) {
        Ok(()) => {}
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {}
        Err(e) => return Err(format!("Cannot create test directory: {e}")),
    }
    require_directory(dir)?;
    let already_initialized = dir.join(CONFIG).exists();
    for entry in fs::read_dir(dir).map_err(|e| e.to_string())? {
        let name = entry.map_err(|e| e.to_string())?.file_name();
        if !already_initialized || (name != "input" && name != "output" && name != CONFIG) {
            return Err("Use a dedicated empty test directory.".to_owned());
        }
    }
    for name in ["input", "output"] {
        let p = dir.join(name);
        if let Err(e) = fs::create_dir(&p)
            && e.kind() != io::ErrorKind::AlreadyExists
        {
            return Err(format!("Cannot create mapped directory {name}: {e}"));
        }
        require_directory(&p)?;
    }
    let (file, expected) = config_and_contents(dir, guest)?;
    match OpenOptions::new().write(true).create_new(true).open(&file) {
        Ok(mut f) => f
            .write_all(expected.as_bytes())
            .map_err(|e| e.to_string())?,
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists => verify_config(&file, &expected)?,
        Err(e) => return Err(format!("Cannot write config: {e}")),
    }
    Ok(file)
}

fn is_indirect(m: &fs::Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        m.file_attributes() & 0x400 != 0
    }
    #[cfg(not(windows))]
    m.file_type().is_symlink()
}

fn require_directory(path: &Path) -> Result<()> {
    let m = fs::symlink_metadata(path)
        .map_err(|e| format!("Cannot inspect {}: {e}", path.display()))?;
    if !m.is_dir() || is_indirect(&m) {
        return Err(format!("Not a direct directory: {}", path.display()));
    }
    Ok(())
}

fn config_and_contents(dir: &Path, guest: Option<&str>) -> Result<(PathBuf, String)> {
    require_directory(dir)?;
    let location = dir.canonicalize().map_err(|e| e.to_string())?;
    let mut mappings = Vec::new();
    for name in ["input", "output"] {
        let path = location.join(name);
        require_directory(&path)?;
        // Do not permit reparse points anywhere in a host folder shared with the guest.
        check_tree(&path)?;
        let chars = path.to_str().ok_or("Path is not valid Unicode.")?;
        // .wsb expects ordinary DOS absolute paths, not extended or UNC names.
        let normal = chars.strip_prefix(r"\\?\").unwrap_or(chars);
        if cfg!(windows)
            && (normal.as_bytes().get(1..3) != Some(b":\\") || normal.starts_with(r"\\"))
        {
            return Err("Use a local drive directory, not a network share.".to_owned());
        }
        mappings.push(xml_escape(normal));
    }
    Ok((
        location.join(CONFIG),
        config_xml(
            &mappings[0],
            &mappings[1],
            guest.map(guest_command).transpose()?.as_deref(),
        ),
    ))
}

fn check_tree(root: &Path) -> Result<()> {
    let mut dirs = vec![root.to_owned()];
    while let Some(dir) = dirs.pop() {
        for entry in fs::read_dir(&dir).map_err(|e| e.to_string())? {
            let path = entry.map_err(|e| e.to_string())?.path();
            let m = fs::symlink_metadata(&path).map_err(|e| e.to_string())?;
            if is_indirect(&m) {
                return Err(
                    "Mapped folders must not contain reparse points or symlinks.".to_owned(),
                );
            }
            if m.is_dir() {
                dirs.push(path);
            }
        }
    }
    Ok(())
}

fn verify_config(config: &Path, expected: &str) -> Result<()> {
    let m = fs::symlink_metadata(config).map_err(|e| e.to_string())?;
    if !m.is_file()
        || is_indirect(&m)
        || m.len() != expected.len() as u64
        || fs::read(config).map_err(|e| e.to_string())? != expected.as_bytes()
    {
        return Err(
            "Config is not the generated offline profile. Use a fresh directory.".to_owned(),
        );
    }
    Ok(())
}

fn xml_escape(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&apos;")
}

fn powershell_path(dir: &Path) -> Result<String> {
    let value = dir.to_str().ok_or("Path is not valid Unicode.")?;
    let value = value.strip_prefix(r"\\?\").unwrap_or(value);
    Ok(format!("'{}'", value.replace('\'', "''")))
}
fn guest_command(name: &str) -> Result<String> {
    let (stem, ext) = name
        .rsplit_once('.')
        .ok_or("Guest script must end in .cmd or .ps1.")?;
    if stem.is_empty()
        || !stem
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-'))
    {
        return Err("Guest script must be a simple filename in input, without a path.".to_owned());
    }
    match ext {
        "cmd" => Ok(format!(r"cmd.exe /d /c C:\ProbeInput\{name}")),
        "ps1" => Ok(format!(
            r"powershell.exe -NoProfile -NonInteractive -File C:\ProbeInput\{name}"
        )),
        _ => Err("Guest script must end in lowercase .cmd or .ps1.".to_owned()),
    }
}

fn config_xml(input: &str, output: &str, guest: Option<&str>) -> String {
    let logon = guest
        .map(|cmd| {
            format!(
                "  <LogonCommand><Command>{}</Command></LogonCommand>\n",
                xml_escape(cmd)
            )
        })
        .unwrap_or_default();
    format!(
        "<Configuration>\n  <Networking>Disable</Networking>\n  <ClipboardRedirection>Disable</ClipboardRedirection>\n  <AudioInput>Disable</AudioInput>\n  <VideoInput>Disable</VideoInput>\n  <PrinterRedirection>Disable</PrinterRedirection>\n  <vGPU>Disable</vGPU>\n  <MappedFolders>\n    <MappedFolder><HostFolder>{input}</HostFolder><SandboxFolder>C:\\ProbeInput</SandboxFolder><ReadOnly>true</ReadOnly></MappedFolder>\n    <MappedFolder><HostFolder>{output}</HostFolder><SandboxFolder>C:\\ProbeOutput</SandboxFolder><ReadOnly>false</ReadOnly></MappedFolder>\n  </MappedFolders>\n{logon}</Configuration>\n"
    )
}

fn wsb_alias() -> Option<PathBuf> {
    env::var_os("LOCALAPPDATA")
        .map(|dir| PathBuf::from(dir).join(r"Microsoft\WindowsApps\wsb.exe"))
        .filter(|p| fs::symlink_metadata(p).is_ok())
}

// The packaged CLI launches WindowsSandboxServer.exe by name. Agent hosts
// may omit WindowsApps from PATH. Resolve helpers beside the CLI, never in
// the caller's project directory. Leave the parent environment untouched.
fn wsb_command(cli: &Path) -> Command {
    let mut command = Command::new(cli);
    let aliases = cli.parent().expect("wsb alias has an absolute parent");
    let mut path = aliases.as_os_str().to_owned();
    if let Some(inherited) = env::var_os("PATH") {
        path.push(";");
        path.push(inherited);
    }
    command.current_dir(aliases).env("PATH", path);
    command
}

fn open_sandbox(dir: &Path, guest: Option<&str>) -> Result<()> {
    let (config, expected) = config_and_contents(dir, guest)?;
    verify_config(&config, &expected)?;
    if let Some(name) = guest {
        let file = dir.join("input").join(name);
        let meta = fs::symlink_metadata(&file)
            .map_err(|e| format!("Guest script missing from input: {e}"))?;
        if !meta.is_file() || is_indirect(&meta) {
            return Err("Guest entry must be a regular file in input.".to_owned());
        }
    }
    if powershell(QUERY_FEATURE)? != "1" {
        return Err("Windows Sandbox is not enabled. Run 'dcc-mcp-windows-sandbox enable' from an elevated terminal, then reboot if requested.".into());
    }
    if let Some(wsb) = wsb_alias() {
        let outcome = wsb_command(&wsb)
            .args(["--raw", "start", "--config", &expected])
            .output()
            .map_err(|e| format!("Could not start Windows Sandbox CLI: {e}"))?;
        let stdout = String::from_utf8_lossy(&outcome.stdout);
        let stderr = String::from_utf8_lossy(&outcome.stderr);
        if !outcome.status.success() || stdout.trim().is_empty() {
            return Err(format!(
                "Windows Sandbox CLI did not return a launch receipt ({}): {} {}",
                outcome.status,
                stdout.trim(),
                stderr.trim()
            ));
        }
        println!(
            "Sandbox API response (guest startup not checked): {}",
            stdout.trim()
        );
        return Ok(());
    }
    let path = config.to_str().ok_or("Config path is not valid Unicode.")?;
    let path = path.strip_prefix(r"\\?\").unwrap_or(path);
    let launcher = system32("WindowsSandbox.exe")?;
    if !launcher.is_file() {
        return Err("Windows Sandbox launcher was not found.".to_owned());
    }
    Command::new(launcher)
        .arg(path)
        .spawn()
        .map_err(|e| format!("Cannot request Windows Sandbox launch: {e}"))?;
    println!("Launch requested. This does not confirm guest startup.");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(windows)]
    #[test]
    fn packaged_cli_uses_sibling_helpers_even_with_a_restricted_host_path() {
        let aliases = Path::new(r"C:\fixture\Microsoft\WindowsApps");
        let command = wsb_command(&aliases.join("wsb.exe"));
        assert_eq!(command.get_current_dir(), Some(aliases));
        let path = command
            .get_envs()
            .find(|(key, _)| *key == "PATH")
            .unwrap()
            .1
            .unwrap();
        assert_eq!(env::split_paths(path).next().as_deref(), Some(aliases));
    }

    #[test]
    fn offline_defaults_and_paths() {
        let xml = config_xml(&xml_escape(r#"C:\a&b<>"'"#), "output", None);
        for tag in [
            "Networking",
            "ClipboardRedirection",
            "AudioInput",
            "VideoInput",
            "PrinterRedirection",
            "vGPU",
        ] {
            assert!(xml.contains(&format!("<{tag}>Disable</{tag}>")));
        }
        assert!(xml.contains(r"C:\a&amp;b&lt;&gt;&quot;&apos;"));
        assert!(xml.contains(r"C:\ProbeInput</SandboxFolder><ReadOnly>true"));
        assert!(xml.contains(r"C:\ProbeOutput</SandboxFolder><ReadOnly>false"));
        assert!(!xml.contains("LogonCommand"));
    }

    #[test]
    fn guest_entry_is_an_explicit_simple_filename() {
        assert_eq!(
            guest_command("smoke.cmd").unwrap(),
            r"cmd.exe /d /c C:\ProbeInput\smoke.cmd"
        );
        assert!(
            !guest_command("probe.ps1")
                .unwrap()
                .contains("ExecutionPolicy")
        );
        for invalid in ["../evil.cmd", "foo&bar.cmd", "x.cmd.exe", ".cmd", "a b.ps1"] {
            assert!(guest_command(invalid).is_err());
        }
        let x = config_xml(
            "input",
            "output",
            Some(&guest_command("smoke.cmd").unwrap()),
        );
        assert!(x.contains(
            r"<LogonCommand><Command>cmd.exe /d /c C:\ProbeInput\smoke.cmd</Command></LogonCommand>"
        ));
    }

    #[test]
    fn editions_distinguish_home() {
        assert!(edition_supported("Professional"));
        assert!(edition_supported("EnterpriseS"));
        assert!(edition_supported("Education"));
        assert!(!edition_supported("Core"));
    }

    #[test]
    fn config_is_idempotent_and_refuses_changes() {
        let dir = env::temp_dir().join(
            format!(
                "dcc-mcp-windows-sandbox-test-{}-{:?}",
                std::process::id(),
                std::thread::current().id()
            )
            .replace('(', "")
            .replace(')', ""),
        );
        let config = init(&dir, None).unwrap();
        assert_eq!(init(&dir, None).unwrap(), config);
        fs::write(&config, "unexpected content").unwrap();
        assert!(init(&dir, None).is_err());
        fs::remove_file(config).unwrap();
        fs::remove_dir(dir.join("input")).unwrap();
        fs::remove_dir(dir.join("output")).unwrap();
        fs::remove_dir(dir).unwrap();
    }
}
