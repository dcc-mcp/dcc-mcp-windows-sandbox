//! Scoped CueMesh `sandbox:<instance>` execution-node adapter.
//!
//! Bridges CueMesh `MeshExecute` (`POST /api/v1/mesh/local-execute`) to the
//! existing stdio MCP server in `src/mcp.rs` without introducing a second
//! scheduler, a desktop UI, arbitrary guest commands, or local/SSH fallback.

use crate::mcp::{self, FRAME_LIMIT, LifecycleState, PROTOCOL, SERVER};
use crate::preset::Preset;
use crate::{Result, is_indirect, require_directory};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::fs::{self, File};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::{Duration, Instant};

pub const MESH_LOCAL_EXECUTE_PATH: &str = "/api/v1/mesh/local-execute";
pub const MESH_CAPABILITIES_PATH: &str = "/api/v1/mesh/capabilities";
pub const COMMAND_RECEIPT_SCHEMA: &str = "cuemesh.command_receipt.v1";
const RUNTIME_NAME: &str = "dcc-mcp-windows-sandbox";
const HTTP_BODY_LIMIT: usize = 64 * 1024;
const HTTP_HEADER_LIMIT: usize = 16 * 1024;
const MAX_CORRELATION_LEN: usize = 128;
const MAX_INSTANCE_LEN: usize = 64;
const DEFAULT_POLL_INTERVAL: Duration = Duration::from_secs(2);
const DEFAULT_POLL_TIMEOUT: Duration = Duration::from_secs(300);
const MCP_IO_TIMEOUT: Duration = Duration::from_secs(90);
// Exceeds src/mcp.rs worst-case inner budgets:
// - sandbox_start: list (60s) + start (75s) + either connect_guest (60s) or
//   late close_owned (list 60s + stop 60s + list 60s = 180s) = 315s, plus margin.
// - sandbox_close: close_owned (list 60s + stop 60s + list 60s = 180s), plus margin.
const MCP_START_TIMEOUT: Duration = Duration::from_secs(345);
const MCP_CLOSE_TIMEOUT: Duration = Duration::from_secs(210);
const PROOF_LIMIT: u64 = 16 * 1024;

fn mcp_timeout_for_tool(name: &str) -> Duration {
    match name {
        "sandbox_start" => MCP_START_TIMEOUT,
        "sandbox_close" => MCP_CLOSE_TIMEOUT,
        _ => MCP_IO_TIMEOUT,
    }
}

/// Validate a sandbox instance identifier used in `execution_node:sandbox:<instance>`.
pub fn valid_instance_id(instance: &str) -> bool {
    !instance.is_empty()
        && instance.len() <= MAX_INSTANCE_LEN
        && instance
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.'))
}

/// Validate an external CueMesh correlation token (`run_id`, `attempt_id`, etc.).
fn valid_correlation_id(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= MAX_CORRELATION_LEN
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.' | b':'))
}

pub fn execution_node_id(instance: &str) -> String {
    format!("sandbox:{instance}")
}

/// Only advertise `execution_node:sandbox:<instance>` when the host prerequisites
/// and armed offline `blender-smoke` preset are genuinely serviceable.
/// Never advertise `execution_node:local` or `desktop:interactive`.
pub fn advertised_capabilities(os: &str, instance: &str, doctor: &Value) -> Vec<String> {
    let mut caps = vec![format!("os:{os}")];
    if os == "windows" && valid_instance_id(instance) && doctor_serviceable(doctor) {
        caps.push(format!("execution_node:{}", execution_node_id(instance)));
        caps.push("preset:blender-smoke".to_owned());
    }
    caps
}

fn doctor_serviceable(doctor: &Value) -> bool {
    doctor.get("platform").and_then(Value::as_str) == Some("windows")
        && doctor.get("supported_edition").and_then(Value::as_bool) == Some(true)
        && doctor.get("feature_enabled").and_then(Value::as_bool) == Some(true)
        && doctor.get("launcher_present").and_then(Value::as_bool) == Some(true)
        && doctor.get("wsb_cli_present").and_then(Value::as_bool) == Some(true)
        && doctor.get("preset_enabled").and_then(Value::as_bool) == Some(true)
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum NodeTransportKind {
    Local,
    CloudRelay,
    DirectLan,
    Tailscale,
    Custom(String),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "snake_case")]
pub enum MeshDispatchMode {
    #[default]
    Agent,
    McpTool,
    DccAction,
}

/// Mirror of CueMesh `MeshDispatchRequest` (`cuemesh-core/src/mesh.rs`).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MeshDispatchRequest {
    pub target_node: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub expected_instance_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub agent_id: Option<String>,
    #[serde(default)]
    pub goal: String,
    #[serde(default)]
    pub mode: MeshDispatchMode,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub tool: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub arguments: Option<Value>,
    #[serde(default = "default_true")]
    pub wait_for_ack: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub idempotency_key: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub execution_node: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub runtime_version: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub workspace: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub dcc_instance_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mcp_endpoint: Option<String>,
}

fn default_true() -> bool {
    true
}

/// Mirror of CueMesh `MeshDispatchResult` (`cuemesh-core/src/mesh.rs`).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MeshDispatchResult {
    pub ok: bool,
    pub resolved_node_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub resolved_instance_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub resolved_alias: Option<String>,
    pub transport: NodeTransportKind,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub task_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub session_id: Option<String>,
    pub status: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub output: Option<Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub error: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub execution_node: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub desktop_capability: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub local_fallback: Option<bool>,
}

/// Strict allow-listed arguments accepted by this adapter.
/// Rejects arbitrary shell commands, host paths, credentials, elevation flags,
/// and caller-supplied approval overrides.
#[derive(Debug, Default, Deserialize)]
#[serde(deny_unknown_fields)]
struct AdapterArguments {
    #[serde(default)]
    preset: Option<Preset>,
    #[serde(default)]
    run_id: Option<String>,
    #[serde(default)]
    attempt_id: Option<String>,
    #[serde(default)]
    attempt: Option<i64>,
}

/// CueMesh PR #199 normalized command execution receipt (`cuemesh.command_receipt.v1`).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CommandReceipt {
    pub schema: String,
    pub command_id: String,
    pub run_id: String,
    pub attempt: i64,
    pub execution_node: ExecutionNodeRef,
    pub runtime: String,
    pub state: CommandState,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub exit_code: Option<i32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub termination_reason: Option<TerminationReason>,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub explicit_failure: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub output_summary: Option<String>,
    #[serde(default)]
    pub output_bounded: bool,
    pub scope: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ExecutionNodeRef {
    pub kind: ExecutionNodeKind,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub id: Option<String>,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum ExecutionNodeKind {
    Sandbox,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum CommandState {
    Queued,
    Running,
    Exited,
    LaunchFailed,
    TimedOut,
    Cancelled,
    Unknown,
    Unsupported,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum TerminationReason {
    Exit,
    LaunchError,
    Timeout,
    Cancelled,
    Signal,
    TransportDisconnect,
    Unknown,
    Unsupported,
}

#[derive(Debug, Clone)]
pub struct VerifiedArtifact {
    pub name: String,
    pub bytes: u64,
    pub sha256: String,
    pub blender_version: Option<String>,
    pub object_count: Option<i64>,
    pub verified_reopened: bool,
}

#[derive(Debug, Clone)]
pub struct ForwardRequest {
    pub external_run_id: String,
    pub attempt_id: Option<String>,
    pub attempt: i64,
    pub sandbox_id: Option<String>,
    pub sandbox_run_id: Option<String>,
    pub execution_node: String,
    pub receipt_payload: Value,
}

#[derive(Debug, Clone)]
pub struct CleanupNotice {
    pub external_run_id: String,
    pub attempt_id: Option<String>,
    pub attempt: i64,
    pub sandbox_id: Option<String>,
    pub guest_completed: bool,
    pub host_cleanup_completed: bool,
    pub cleanup_error: Option<String>,
}

/// Transport abstraction over the existing stdio MCP tool surface.
pub trait McpTransport {
    fn call_tool(&mut self, name: &str, arguments: Value) -> std::result::Result<Value, String>;
}

/// Durable handoff boundary invoked strictly before closing the owned sandbox.
pub trait ArtifactForwarder {
    fn forward(&mut self, req: &ForwardRequest) -> std::result::Result<VerifiedArtifact, String>;
    fn record_cleanup(&mut self, notice: &CleanupNotice) -> std::result::Result<(), String>;
}

pub struct SubprocessMcpTransport {
    child: Child,
    stdin: ChildStdin,
    lines: mpsc::Receiver<io::Result<String>>,
    next_id: u64,
}

fn read_matching_reply(
    lines: &mpsc::Receiver<io::Result<String>>,
    expected_id: u64,
    timeout: Duration,
) -> std::result::Result<Value, String> {
    let deadline = Instant::now() + timeout;
    loop {
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            return Err("mcp_timeout".to_owned());
        }
        let line = lines
            .recv_timeout(remaining)
            .map_err(|_| "mcp_timeout".to_owned())?
            .map_err(|_| "mcp_read_failed".to_owned())?;
        let reply: Value =
            serde_json::from_str(&line).map_err(|_| "mcp_invalid_json".to_owned())?;
        if reply.get("id").and_then(Value::as_u64) == Some(expected_id) {
            return Ok(reply);
        }
    }
}

impl SubprocessMcpTransport {
    pub fn spawn_blender(preset_dir: &Path, connect_guest: bool) -> Result<Self> {
        let exe = std::env::current_exe().map_err(|e| format!("Cannot resolve binary: {e}"))?;
        let mut cmd = Command::new(exe);
        cmd.args(["mcp", "--blender-preset-dir"])
            .arg(preset_dir)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        if connect_guest {
            cmd.arg("--connect-guest");
        }
        let mut child = cmd
            .spawn()
            .map_err(|e| format!("Cannot spawn stdio MCP process: {e}"))?;
        let stdin = child.stdin.take().ok_or("MCP stdin unavailable.")?;
        let stdout = child.stdout.take().ok_or("MCP stdout unavailable.")?;
        let (tx, rx) = mpsc::channel();
        thread::spawn(move || {
            let mut reader = BufReader::new(stdout);
            loop {
                let mut bytes = Vec::with_capacity(1024);
                let res = reader
                    .by_ref()
                    .take((FRAME_LIMIT + 1) as u64)
                    .read_until(b'\n', &mut bytes)
                    .and_then(|n| {
                        if n == 0 {
                            return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "mcp closed"));
                        }
                        if n > FRAME_LIMIT {
                            return Err(io::Error::new(
                                io::ErrorKind::InvalidData,
                                "mcp frame exceeds limit",
                            ));
                        }
                        String::from_utf8(bytes)
                            .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "invalid utf8"))
                    });
                let done = res.is_err();
                if tx.send(res).is_err() || done {
                    break;
                }
            }
        });
        let mut transport = Self {
            child,
            stdin,
            lines: rx,
            next_id: 1,
        };
        transport.handshake()?;
        Ok(transport)
    }

    fn send_frame(&mut self, frame: &Value) -> std::result::Result<(), String> {
        let mut line = serde_json::to_vec(frame).map_err(|_| "mcp_encode_failed".to_owned())?;
        line.push(b'\n');
        self.stdin
            .write_all(&line)
            .and_then(|()| self.stdin.flush())
            .map_err(|_| "mcp_write_failed".to_owned())
    }

    fn read_reply(
        &mut self,
        expected_id: u64,
        timeout: Duration,
    ) -> std::result::Result<Value, String> {
        read_matching_reply(&self.lines, expected_id, timeout)
    }

    fn handshake(&mut self) -> Result<()> {
        let id = self.next_id;
        self.next_id += 1;
        self.send_frame(&json!({
            "jsonrpc": "2.0",
            "id": id,
            "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "cuemesh-sandbox-adapter", "version": env!("CARGO_PKG_VERSION")}
            }
        }))?;
        let init = self.read_reply(id, Duration::from_secs(15))?;
        if init["result"]["serverInfo"]["name"].as_str() != Some(SERVER) {
            return Err("Unexpected MCP server identity.".to_owned());
        }
        self.send_frame(&json!({
            "jsonrpc": "2.0",
            "method": "notifications/initialized"
        }))?;
        let list_id = self.next_id;
        self.next_id += 1;
        self.send_frame(&json!({
            "jsonrpc": "2.0",
            "id": list_id,
            "method": "tools/list",
            "params": {}
        }))?;
        let list = self.read_reply(list_id, Duration::from_secs(15))?;
        let tools = list["result"]["tools"]
            .as_array()
            .ok_or("MCP tools/list missing.")?;
        for required in [
            "sandbox_doctor",
            "sandbox_status",
            "sandbox_start",
            "sandbox_read_receipt",
            "sandbox_close",
        ] {
            if !tools.iter().any(|t| t["name"].as_str() == Some(required)) {
                return Err(format!("MCP server missing required tool: {required}"));
            }
        }
        Ok(())
    }
}

impl Drop for SubprocessMcpTransport {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl McpTransport for SubprocessMcpTransport {
    fn call_tool(&mut self, name: &str, arguments: Value) -> std::result::Result<Value, String> {
        let id = self.next_id;
        self.next_id += 1;
        self.send_frame(&json!({
            "jsonrpc": "2.0",
            "id": id,
            "method": "tools/call",
            "params": {
                "name": name,
                "arguments": arguments,
            }
        }))?;
        let reply = self.read_reply(id, mcp_timeout_for_tool(name))?;
        if reply.get("error").is_some() {
            return Err("mcp_rpc_error".to_owned());
        }
        let result = reply
            .get("result")
            .ok_or_else(|| "mcp_invalid_reply".to_owned())?;
        let text = result["content"][0]["text"]
            .as_str()
            .ok_or_else(|| "mcp_invalid_content".to_owned())?;
        let payload: Value =
            serde_json::from_str(text).map_err(|_| "mcp_invalid_tool_json".to_owned())?;
        if result["isError"] == true {
            let code = payload
                .get("error")
                .and_then(Value::as_str)
                .unwrap_or("mcp_tool_error");
            return Err(code.to_owned());
        }
        Ok(payload)
    }
}

/// Copies the verified `sandbox-cube.blend` artifact, proof, and run-bound receipt
/// into an operator-configured durable handoff directory before closing the guest.
pub struct DirArtifactForwarder {
    preset_output_dir: PathBuf,
    handoff_dir: PathBuf,
}

impl DirArtifactForwarder {
    pub fn new(preset_dir: &Path, handoff_dir: &Path) -> Result<Self> {
        require_directory(preset_dir)?;
        let preset_output_dir = preset_dir.join("output");
        require_directory(&preset_output_dir)?;
        fs::create_dir_all(handoff_dir)
            .map_err(|e| format!("Cannot prepare artifact handoff dir: {e}"))?;
        require_directory(handoff_dir)?;
        Ok(Self {
            preset_output_dir: preset_output_dir
                .canonicalize()
                .map_err(|e| e.to_string())?,
            handoff_dir: handoff_dir.canonicalize().map_err(|e| e.to_string())?,
        })
    }

    fn run_dir(&self, external_run_id: &str, attempt: i64, attempt_id: Option<&str>) -> PathBuf {
        let mut hasher = Sha256::new();
        hasher.update(external_run_id.as_bytes());
        hasher.update(b"\0");
        hasher.update(attempt.to_string().as_bytes());
        hasher.update(b"\0");
        hasher.update(attempt_id.unwrap_or("").as_bytes());
        let digest = format!("{:x}", hasher.finalize());
        self.handoff_dir.join(&digest[..24])
    }
}

fn write_atomic(path: &Path, bytes: &[u8]) -> std::result::Result<(), String> {
    let tmp = path.with_extension("tmp");
    let mut file = File::create(&tmp).map_err(|_| "artifact_forward_failed".to_owned())?;
    file.write_all(bytes)
        .and_then(|()| file.sync_all())
        .map_err(|_| {
            let _ = fs::remove_file(&tmp);
            "artifact_forward_failed".to_owned()
        })?;
    drop(file);
    fs::rename(&tmp, path).map_err(|_| {
        let _ = fs::remove_file(&tmp);
        "artifact_forward_failed".to_owned()
    })
}

fn copy_and_hash_regular(src: &Path, dst: &Path) -> std::result::Result<(u64, String), String> {
    let meta = fs::symlink_metadata(src).map_err(|_| "artifact_missing".to_owned())?;
    if !meta.is_file() || is_indirect(&meta) || meta.len() == 0 {
        return Err("artifact_missing".to_owned());
    }
    let tmp = dst.with_extension("tmp");
    let mut reader = File::open(src).map_err(|_| "artifact_missing".to_owned())?;
    let mut writer = File::create(&tmp).map_err(|_| "artifact_forward_failed".to_owned())?;
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 8192];
    let mut total = 0u64;
    loop {
        let n = reader.read(&mut buf).map_err(|_| {
            let _ = fs::remove_file(&tmp);
            "artifact_forward_failed".to_owned()
        })?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
        writer.write_all(&buf[..n]).map_err(|_| {
            let _ = fs::remove_file(&tmp);
            "artifact_forward_failed".to_owned()
        })?;
        total += n as u64;
    }
    if total == 0 {
        let _ = fs::remove_file(&tmp);
        return Err("artifact_missing".to_owned());
    }
    writer.sync_all().map_err(|_| {
        let _ = fs::remove_file(&tmp);
        "artifact_forward_failed".to_owned()
    })?;
    drop(writer);
    fs::rename(&tmp, dst).map_err(|_| {
        let _ = fs::remove_file(&tmp);
        "artifact_forward_failed".to_owned()
    })?;
    Ok((total, format!("{:x}", hasher.finalize())))
}

impl ArtifactForwarder for DirArtifactForwarder {
    fn forward(&mut self, req: &ForwardRequest) -> std::result::Result<VerifiedArtifact, String> {
        let artifact_name = Preset::Blender.artifact();
        let src_blend = self.preset_output_dir.join(artifact_name);
        let src_proof = self.preset_output_dir.join("blender-proof.json");
        let proof_meta =
            fs::symlink_metadata(&src_proof).map_err(|_| "receipt_proof_invalid".to_owned())?;
        if !proof_meta.is_file() || is_indirect(&proof_meta) || proof_meta.len() > PROOF_LIMIT {
            return Err("receipt_proof_invalid".to_owned());
        }
        let mut proof_bytes = Vec::new();
        File::open(&src_proof)
            .map_err(|_| "receipt_proof_invalid".to_owned())?
            .take(PROOF_LIMIT + 1)
            .read_to_end(&mut proof_bytes)
            .map_err(|_| "receipt_proof_invalid".to_owned())?;
        if proof_bytes.len() as u64 > PROOF_LIMIT {
            return Err("receipt_proof_invalid".to_owned());
        }
        let proof_bytes = proof_bytes
            .strip_prefix(&[0xef, 0xbb, 0xbf])
            .unwrap_or(&proof_bytes);
        let proof: Value =
            serde_json::from_slice(proof_bytes).map_err(|_| "receipt_proof_invalid".to_owned())?;
        if proof["reopened"] != true
            || proof["object_name"] != "SandboxProofCube"
            || proof["type"] != "MESH"
            || proof["object_count"] != 1
            || proof["vertices"] != 8
            || proof["blender_version"] != "5.1.1"
        {
            return Err("receipt_proof_invalid".to_owned());
        }
        let dest_dir = self.run_dir(&req.external_run_id, req.attempt, req.attempt_id.as_deref());
        if dest_dir.join("receipt.json").exists() {
            return Err("artifact_conflict".to_owned());
        }
        fs::create_dir_all(&dest_dir).map_err(|_| "artifact_forward_failed".to_owned())?;
        let (bytes, sha256) = copy_and_hash_regular(&src_blend, &dest_dir.join(artifact_name))?;
        let (_, _) = copy_and_hash_regular(&src_proof, &dest_dir.join("blender-proof.json"))?;
        let mut durable_receipt = req.receipt_payload.clone();
        if let Some(obj) = durable_receipt.as_object_mut() {
            obj.insert("execution_node".into(), json!(req.execution_node));
            obj.insert("sandbox_id".into(), json!(req.sandbox_id));
            obj.insert("sandbox_run_id".into(), json!(req.sandbox_run_id));
            obj.insert("artifact_forwarded".into(), json!(true));
            obj.insert("artifact_forward_order".into(), json!("before_close"));
            obj.insert(
                "artifact".into(),
                json!({
                    "name": artifact_name,
                    "bytes": bytes,
                    "sha256": sha256,
                    "verified_reopened": true,
                    "blender_version": "5.1.1",
                    "object_count": 1,
                }),
            );
        }
        let encoded = serde_json::to_vec_pretty(&durable_receipt)
            .map_err(|_| "artifact_forward_failed".to_owned())?;
        write_atomic(&dest_dir.join("receipt.json"), &encoded)?;
        Ok(VerifiedArtifact {
            name: artifact_name.to_owned(),
            bytes,
            sha256,
            blender_version: Some("5.1.1".to_owned()),
            object_count: Some(1),
            verified_reopened: true,
        })
    }

    fn record_cleanup(&mut self, notice: &CleanupNotice) -> std::result::Result<(), String> {
        let dest_dir = self.run_dir(
            &notice.external_run_id,
            notice.attempt,
            notice.attempt_id.as_deref(),
        );
        fs::create_dir_all(&dest_dir).map_err(|_| "artifact_forward_failed".to_owned())?;
        let payload = json!({
            "external_run_id": notice.external_run_id,
            "attempt_id": notice.attempt_id,
            "attempt": notice.attempt,
            "sandbox_id": notice.sandbox_id,
            "guest_completed": notice.guest_completed,
            "host_cleanup_completed": notice.host_cleanup_completed,
            "cleanup_error": notice.cleanup_error,
        });
        let encoded = serde_json::to_vec_pretty(&payload)
            .map_err(|_| "artifact_forward_failed".to_owned())?;
        write_atomic(&dest_dir.join("cleanup.json"), &encoded)
    }
}

pub struct NodeAdapterConfig {
    pub instance: String,
    pub poll_interval: Duration,
    pub poll_timeout: Duration,
}

impl NodeAdapterConfig {
    pub fn new(instance: impl Into<String>) -> Result<Self> {
        let instance = instance.into();
        if !valid_instance_id(&instance) {
            return Err("Invalid sandbox instance ID.".to_owned());
        }
        Ok(Self {
            instance,
            poll_interval: DEFAULT_POLL_INTERVAL,
            poll_timeout: DEFAULT_POLL_TIMEOUT,
        })
    }
}

pub struct NodeAdapter<'a, T: McpTransport, F: ArtifactForwarder> {
    cfg: &'a NodeAdapterConfig,
    mcp: &'a mut T,
    forwarder: &'a mut F,
}

fn push_state(state_history: &mut Vec<&'static str>, s: LifecycleState) {
    let label = s.as_str();
    if state_history.last().copied() != Some(label) {
        state_history.push(label);
    }
}

struct ParsedDispatch {
    external_run_id: String,
    attempt_id: Option<String>,
    attempt: i64,
}

impl<'a, T: McpTransport, F: ArtifactForwarder> NodeAdapter<'a, T, F> {
    pub fn new(cfg: &'a NodeAdapterConfig, mcp: &'a mut T, forwarder: &'a mut F) -> Self {
        Self {
            cfg,
            mcp,
            forwarder,
        }
    }

    pub fn capabilities(&mut self) -> Value {
        let execution_node = execution_node_id(&self.cfg.instance);
        let doctor = self
            .mcp
            .call_tool("sandbox_doctor", json!({}))
            .unwrap_or_else(|err| json!({"error": err}));
        let serviceable = doctor_serviceable(&doctor);
        let caps = advertised_capabilities(std::env::consts::OS, &self.cfg.instance, &doctor);
        json!({
            "instance": self.cfg.instance,
            "execution_node": execution_node,
            "serviceable": serviceable,
            "desktop_capability": if serviceable { "headless" } else { "unavailable" },
            "local_fallback": false,
            "capabilities": caps,
            "doctor": doctor,
        })
    }

    fn reject(&self, status: &str, reason: &str, output: Option<Value>) -> MeshDispatchResult {
        MeshDispatchResult {
            ok: false,
            resolved_node_id: execution_node_id(&self.cfg.instance),
            resolved_instance_id: Some(self.cfg.instance.clone()),
            resolved_alias: None,
            transport: NodeTransportKind::CloudRelay,
            task_id: None,
            session_id: None,
            status: status.to_owned(),
            output,
            error: Some(reason.to_owned()),
            execution_node: Some(execution_node_id(&self.cfg.instance)),
            desktop_capability: Some("unavailable".to_owned()),
            local_fallback: Some(false),
        }
    }

    fn validate_request(
        &self,
        req: &MeshDispatchRequest,
    ) -> std::result::Result<ParsedDispatch, (&'static str, &'static str)> {
        let expected_node = execution_node_id(&self.cfg.instance);
        if req
            .expected_instance_id
            .as_deref()
            .is_some_and(|id| id != self.cfg.instance)
        {
            return Err((
                "instance_changed",
                "Refresh the mesh roster before dispatching to this sandbox instance",
            ));
        }
        if req.execution_node.as_deref() != Some(expected_node.as_str()) {
            return Err((
                "execution_node_mismatch",
                "Request does not pin this exact sandbox execution target; no local fallback",
            ));
        }
        let has_non_empty =
            |opt: &Option<String>| opt.as_deref().is_some_and(|s| !s.trim().is_empty());
        if req.workspace.is_some()
            || req.mcp_endpoint.is_some()
            || has_non_empty(&req.runtime_version)
            || has_non_empty(&req.dcc_instance_id)
        {
            return Err((
                "unsupported_node_contract",
                "Offline sandbox fixture adapter does not bind runtime_version, workspace, dcc_instance_id, or mcp_endpoint",
            ));
        }
        if let Some(tool) = req.tool.as_deref().filter(|s| !s.trim().is_empty())
            && !matches!(tool, "blender-smoke" | "sandbox_run_preset")
        {
            return Err((
                "forbidden_tool",
                "Only the offline blender-smoke preset is exposed by this adapter",
            ));
        }
        let parsed: AdapterArguments = match &req.arguments {
            None => AdapterArguments::default(),
            Some(v) => serde_json::from_value(v.clone()).map_err(|_| {
                (
                    "invalid_arguments",
                    "Unexpected or forbidden argument field",
                )
            })?,
        };
        if parsed.preset.is_some_and(|p| p != Preset::Blender) {
            return Err((
                "unsupported_preset",
                "Only the offline blender-smoke fixture is enabled on this execution node",
            ));
        }
        let raw_run_id = parsed
            .run_id
            .as_deref()
            .filter(|s| !s.trim().is_empty())
            .or_else(|| {
                req.idempotency_key
                    .as_deref()
                    .filter(|s| !s.trim().is_empty())
            })
            .ok_or((
                "invalid_arguments",
                "Missing external run_id or idempotency_key correlation",
            ))?;
        if !valid_correlation_id(raw_run_id) {
            return Err(("invalid_arguments", "Invalid external run_id correlation"));
        }
        if parsed
            .attempt_id
            .as_deref()
            .is_some_and(|a| !valid_correlation_id(a))
        {
            return Err(("invalid_arguments", "Invalid attempt_id correlation"));
        }
        let attempt = parsed.attempt.unwrap_or(1).max(0);
        Ok(ParsedDispatch {
            external_run_id: raw_run_id.to_owned(),
            attempt_id: parsed.attempt_id,
            attempt,
        })
    }

    pub fn execute(&mut self, req: &MeshDispatchRequest) -> MeshDispatchResult {
        let execution_node = execution_node_id(&self.cfg.instance);
        let parsed = match self.validate_request(req) {
            Ok(p) => p,
            Err((status, reason)) => return self.reject(status, reason, None),
        };

        let mut state_history: Vec<&'static str> = Vec::new();

        // 1. Check host prerequisites via sandbox_doctor.
        let doctor = match self.mcp.call_tool("sandbox_doctor", json!({})) {
            Ok(d) => d,
            Err(code) => {
                push_state(&mut state_history, LifecycleState::Failed);
                let output = self.build_output(
                    &parsed,
                    None,
                    None,
                    LifecycleState::Failed,
                    &state_history,
                    "not_requested",
                    false,
                    false,
                    false,
                    false,
                    None,
                    None,
                    None,
                    None,
                    CommandState::LaunchFailed,
                    Some(TerminationReason::LaunchError),
                    Some(&code),
                    None,
                );
                return self.reject(&code, "sandbox_doctor failed", Some(output));
            }
        };
        if !doctor_serviceable(&doctor) {
            push_state(&mut state_history, LifecycleState::Failed);
            let output = self.build_output(
                &parsed,
                None,
                None,
                LifecycleState::Failed,
                &state_history,
                "not_requested",
                false,
                false,
                false,
                false,
                None,
                None,
                None,
                None,
                CommandState::Unsupported,
                Some(TerminationReason::Unsupported),
                Some("execution_node_unavailable"),
                None,
            );
            return self.reject(
                "execution_node_unavailable",
                "Windows Sandbox prerequisites or blender-smoke preset are not ready; no local fallback",
                Some(output),
            );
        }

        // 2. Check existing session ownership before starting anything.
        match self.mcp.call_tool("sandbox_status", json!({})) {
            Ok(status_val) => {
                let st = status_val.get("state").and_then(Value::as_str);
                if matches!(st, Some("owned_session_running" | "start_outcome_unknown")) {
                    let code = if st == Some("start_outcome_unknown") {
                        "start_outcome_unknown"
                    } else {
                        "another_sandbox_is_running"
                    };
                    push_state(&mut state_history, LifecycleState::Failed);
                    let output = self.build_output(
                        &parsed,
                        None,
                        None,
                        LifecycleState::Failed,
                        &state_history,
                        "not_requested",
                        false,
                        false,
                        false,
                        false,
                        None,
                        None,
                        None,
                        None,
                        CommandState::LaunchFailed,
                        Some(TerminationReason::LaunchError),
                        Some(code),
                        None,
                    );
                    return self.reject(
                        code,
                        "Existing sandbox instance blocks this run",
                        Some(output),
                    );
                }
            }
            Err(code) => {
                push_state(&mut state_history, LifecycleState::Failed);
                let output = self.build_output(
                    &parsed,
                    None,
                    None,
                    LifecycleState::Failed,
                    &state_history,
                    "not_requested",
                    false,
                    false,
                    false,
                    false,
                    None,
                    None,
                    None,
                    None,
                    CommandState::Unknown,
                    Some(TerminationReason::Unknown),
                    Some(&code),
                    None,
                );
                return self.reject(&code, "sandbox_status failed", Some(output));
            }
        }

        // 3. Start the armed offline blender-smoke preset.
        let started = match self
            .mcp
            .call_tool("sandbox_start", json!({"preset": "blender-smoke"}))
        {
            Ok(v) => v,
            Err(code) => {
                if code == "late_start_cleanup_unconfirmed" {
                    let status_val = self.mcp.call_tool("sandbox_status", json!({})).ok();
                    let retained_id = status_val
                        .as_ref()
                        .and_then(|v| v.get("sandbox_id"))
                        .and_then(Value::as_str)
                        .filter(|id| mcp::valid_id(id))
                        .map(str::to_owned);
                    let retained_run_id = status_val
                        .as_ref()
                        .and_then(|v| v.get("run_id"))
                        .and_then(Value::as_str)
                        .map(str::to_owned);
                    let (host_cleanup_completed, cleanup_error) =
                        match self.mcp.call_tool("sandbox_close", json!({})) {
                            Ok(val)
                                if matches!(
                                    val.get("state").and_then(Value::as_str),
                                    Some("owned_session_closed" | "owned_session_not_running")
                                ) =>
                            {
                                (true, None)
                            }
                            Ok(_) => (false, Some("close_not_confirmed".to_owned())),
                            Err(cerr) => (false, Some(cerr)),
                        };
                    push_state(&mut state_history, LifecycleState::Failed);
                    let lifecycle = if host_cleanup_completed {
                        push_state(&mut state_history, LifecycleState::Closed);
                        LifecycleState::Closed
                    } else {
                        LifecycleState::Failed
                    };
                    let output = self.build_output(
                        &parsed,
                        retained_id.as_deref(),
                        retained_run_id.as_deref(),
                        lifecycle,
                        &state_history,
                        "not_requested",
                        false,
                        false,
                        host_cleanup_completed,
                        false,
                        None,
                        None,
                        cleanup_error.as_deref(),
                        None,
                        CommandState::LaunchFailed,
                        Some(TerminationReason::LaunchError),
                        Some(&code),
                        None,
                    );
                    let mut rejected =
                        self.reject(&code, "sandbox_start refused or failed", Some(output));
                    rejected.session_id = retained_id;
                    return rejected;
                }
                let cleaned = code == "late_start_cleaned_up";
                push_state(&mut state_history, LifecycleState::Failed);
                let output = self.build_output(
                    &parsed,
                    None,
                    None,
                    LifecycleState::Failed,
                    &state_history,
                    "not_requested",
                    false,
                    false,
                    cleaned,
                    false,
                    None,
                    None,
                    None,
                    None,
                    CommandState::LaunchFailed,
                    Some(TerminationReason::LaunchError),
                    Some(&code),
                    None,
                );
                return self.reject(&code, "sandbox_start refused or failed", Some(output));
            }
        };

        let sandbox_id = started
            .get("sandbox_id")
            .and_then(Value::as_str)
            .filter(|id| mcp::valid_id(id))
            .map(str::to_owned);
        let sandbox_run_id = started
            .get("run_id")
            .and_then(Value::as_str)
            .map(str::to_owned);
        let interactive_connect = started
            .get("interactive_connect")
            .and_then(Value::as_str)
            .unwrap_or("not_requested")
            .to_owned();
        push_state(&mut state_history, LifecycleState::Allocated);
        if interactive_connect == "requested" {
            push_state(&mut state_history, LifecycleState::Connected);
        }

        // 4. Short-circuit connect failure, otherwise poll sandbox_read_receipt.
        let mut current_state;
        let guest_ready;
        let guest_completed;
        let mut last_receipt: Option<Value> = None;
        let mut outcome_error: Option<String> = None;
        let cmd_state;
        let term_reason: Option<TerminationReason>;

        if interactive_connect == "failed" {
            current_state = LifecycleState::Failed;
            guest_ready = false;
            guest_completed = false;
            outcome_error = Some("interactive_connect_failed".to_owned());
            cmd_state = CommandState::LaunchFailed;
            term_reason = Some(TerminationReason::LaunchError);
            push_state(&mut state_history, LifecycleState::Failed);
        } else {
            let deadline = Instant::now() + self.cfg.poll_timeout;
            loop {
                match self.mcp.call_tool("sandbox_read_receipt", json!({})) {
                    Ok(receipt) => {
                        if let (Some(expected_id), Some(actual_id)) = (
                            sandbox_id.as_deref(),
                            receipt.get("sandbox_id").and_then(Value::as_str),
                        ) && !expected_id.eq_ignore_ascii_case(actual_id)
                        {
                            current_state = LifecycleState::Failed;
                            guest_ready = false;
                            guest_completed = false;
                            cmd_state = CommandState::Unknown;
                            term_reason = Some(TerminationReason::Unknown);
                            outcome_error = Some("receipt_run_mismatch".to_owned());
                            last_receipt = Some(receipt);
                            push_state(&mut state_history, LifecycleState::Failed);
                            break;
                        }
                        let state_str = receipt.get("state").and_then(Value::as_str);
                        let guest_state = receipt.get("guest_state").and_then(Value::as_str);
                        let handshake = receipt
                            .get("guest_handshake")
                            .and_then(Value::as_bool)
                            .unwrap_or(false);

                        if state_str == Some("receipt_pending") {
                            last_receipt = Some(receipt);
                        } else {
                            last_receipt = Some(receipt.clone());
                            match guest_state {
                                Some("ready") if handshake => {
                                    push_state(&mut state_history, LifecycleState::GuestReady);
                                }
                                Some("running") => {
                                    push_state(&mut state_history, LifecycleState::Executing);
                                }
                                Some("completed") if receipt["passed"] == true => {
                                    if receipt.get("scene_saved") == Some(&json!(false))
                                        || receipt.get("scene_reopened") == Some(&json!(false))
                                        || receipt.get("geometry_verified") == Some(&json!(false))
                                    {
                                        current_state = LifecycleState::Failed;
                                        guest_ready = false;
                                        guest_completed = false;
                                        cmd_state = CommandState::Unknown;
                                        term_reason = Some(TerminationReason::Unknown);
                                        outcome_error = Some("receipt_proof_invalid".to_owned());
                                        push_state(&mut state_history, LifecycleState::Failed);
                                        break;
                                    }
                                    current_state = LifecycleState::ResultVerified;
                                    guest_ready = false;
                                    guest_completed = true;
                                    cmd_state = CommandState::Exited;
                                    term_reason = Some(TerminationReason::Exit);
                                    push_state(&mut state_history, LifecycleState::ResultVerified);
                                    break;
                                }
                                Some("failed") => {
                                    current_state = LifecycleState::Failed;
                                    guest_ready = false;
                                    guest_completed = false;
                                    cmd_state = CommandState::Exited;
                                    term_reason = Some(TerminationReason::Exit);
                                    outcome_error = Some("guest_failed".to_owned());
                                    push_state(&mut state_history, LifecycleState::Failed);
                                    break;
                                }
                                _ => {
                                    current_state = LifecycleState::Failed;
                                    guest_ready = false;
                                    guest_completed = false;
                                    cmd_state = CommandState::Unknown;
                                    term_reason = Some(TerminationReason::Unknown);
                                    outcome_error = Some("receipt_state_invalid".to_owned());
                                    push_state(&mut state_history, LifecycleState::Failed);
                                    break;
                                }
                            }
                        }
                    }
                    Err(code) => {
                        current_state = LifecycleState::Failed;
                        guest_ready = false;
                        guest_completed = false;
                        cmd_state = CommandState::Unknown;
                        term_reason = Some(TerminationReason::Unknown);
                        outcome_error = Some(code);
                        last_receipt = None;
                        push_state(&mut state_history, LifecycleState::Failed);
                        break;
                    }
                }

                if Instant::now() >= deadline {
                    current_state = LifecycleState::Failed;
                    guest_ready = false;
                    guest_completed = false;
                    cmd_state = CommandState::TimedOut;
                    term_reason = Some(TerminationReason::Timeout);
                    outcome_error = Some("receipt_pending".to_owned());
                    push_state(&mut state_history, LifecycleState::Failed);
                    break;
                }
                if !self.cfg.poll_interval.is_zero() {
                    thread::sleep(self.cfg.poll_interval);
                }
            }
        }

        // 5. Forward durable verified artifact & receipt strictly BEFORE closing.
        let mut artifact_forwarded = false;
        let mut forwarded_artifact: Option<VerifiedArtifact> = None;
        if guest_completed {
            let pre_close_output = self.build_output(
                &parsed,
                sandbox_id.as_deref(),
                sandbox_run_id.as_deref(),
                current_state,
                &state_history,
                &interactive_connect,
                false,
                true,
                false,
                false,
                None,
                last_receipt.as_ref(),
                None,
                None,
                cmd_state,
                term_reason,
                None,
                None,
            );
            let forward_req = ForwardRequest {
                external_run_id: parsed.external_run_id.clone(),
                attempt_id: parsed.attempt_id.clone(),
                attempt: parsed.attempt,
                sandbox_id: sandbox_id.clone(),
                sandbox_run_id: sandbox_run_id.clone(),
                execution_node: execution_node.clone(),
                receipt_payload: pre_close_output,
            };
            match self.forwarder.forward(&forward_req) {
                Ok(artifact) => {
                    artifact_forwarded = true;
                    forwarded_artifact = Some(artifact);
                }
                Err(code) => {
                    outcome_error = Some(code);
                    current_state = LifecycleState::Failed;
                    push_state(&mut state_history, LifecycleState::Failed);
                }
            }
        }

        // 6. Close ONLY the exact sandbox instance created for this run.
        let (host_cleanup_completed, cleanup_error) =
            match self.mcp.call_tool("sandbox_close", json!({})) {
                Ok(val)
                    if matches!(
                        val.get("state").and_then(Value::as_str),
                        Some("owned_session_closed" | "owned_session_not_running")
                    ) =>
                {
                    push_state(&mut state_history, LifecycleState::Closed);
                    current_state = LifecycleState::Closed;
                    (true, None)
                }
                Ok(_) => (false, Some("close_not_confirmed".to_owned())),
                Err(code) => (false, Some(code)),
            };

        let cleanup_record_error = self
            .forwarder
            .record_cleanup(&CleanupNotice {
                external_run_id: parsed.external_run_id.clone(),
                attempt_id: parsed.attempt_id.clone(),
                attempt: parsed.attempt,
                sandbox_id: sandbox_id.clone(),
                guest_completed,
                host_cleanup_completed,
                cleanup_error: cleanup_error.clone(),
            })
            .err();

        let ok = guest_completed
            && artifact_forwarded
            && host_cleanup_completed
            && outcome_error.is_none()
            && cleanup_record_error.is_none();
        let final_status = if ok {
            "completed".to_owned()
        } else if let Some(ref err) = outcome_error {
            err.clone()
        } else if let Some(ref cerr) = cleanup_error {
            cerr.clone()
        } else if let Some(ref rerr) = cleanup_record_error {
            rerr.clone()
        } else {
            "failed".to_owned()
        };

        let output = self.build_output(
            &parsed,
            sandbox_id.as_deref(),
            sandbox_run_id.as_deref(),
            current_state,
            &state_history,
            &interactive_connect,
            guest_ready,
            guest_completed,
            host_cleanup_completed,
            artifact_forwarded,
            forwarded_artifact.as_ref(),
            last_receipt.as_ref(),
            cleanup_error.as_deref(),
            cleanup_record_error.as_deref(),
            cmd_state,
            term_reason,
            outcome_error.as_deref(),
            artifact_forwarded.then_some("before_close"),
        );

        MeshDispatchResult {
            ok,
            resolved_node_id: execution_node.clone(),
            resolved_instance_id: Some(self.cfg.instance.clone()),
            resolved_alias: None,
            transport: NodeTransportKind::CloudRelay,
            task_id: Some(parsed.external_run_id),
            session_id: sandbox_id,
            status: final_status,
            output: Some(output),
            error: if ok {
                None
            } else {
                outcome_error.or(cleanup_error).or(cleanup_record_error)
            },
            execution_node: Some(execution_node),
            desktop_capability: Some("headless".to_owned()),
            local_fallback: Some(false),
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn build_output(
        &self,
        parsed: &ParsedDispatch,
        sandbox_id: Option<&str>,
        sandbox_run_id: Option<&str>,
        lifecycle_state: LifecycleState,
        state_history: &[&'static str],
        interactive_connect: &str,
        guest_ready: bool,
        guest_completed: bool,
        host_cleanup_completed: bool,
        artifact_forwarded: bool,
        artifact: Option<&VerifiedArtifact>,
        guest_receipt: Option<&Value>,
        cleanup_error: Option<&str>,
        cleanup_record_error: Option<&str>,
        cmd_state: CommandState,
        termination_reason: Option<TerminationReason>,
        outcome_error: Option<&str>,
        artifact_forward_order: Option<&str>,
    ) -> Value {
        let execution_node = execution_node_id(&self.cfg.instance);
        let exit_code = if cmd_state == CommandState::Exited {
            Some(if guest_completed { 0 } else { 1 })
        } else {
            None
        };
        let explicit_failure =
            outcome_error.is_some() || cleanup_error.is_some() || cleanup_record_error.is_some();
        let command_receipt = CommandReceipt {
            schema: COMMAND_RECEIPT_SCHEMA.to_owned(),
            command_id: format!(
                "{}:blender-smoke:{}",
                execution_node,
                parsed.attempt_id.as_deref().unwrap_or("1")
            ),
            run_id: parsed.external_run_id.clone(),
            attempt: parsed.attempt,
            execution_node: ExecutionNodeRef {
                kind: ExecutionNodeKind::Sandbox,
                id: sandbox_id
                    .map(str::to_owned)
                    .or_else(|| Some(self.cfg.instance.clone())),
            },
            runtime: RUNTIME_NAME.to_owned(),
            state: cmd_state,
            exit_code,
            termination_reason,
            explicit_failure,
            output_summary: Some(format!(
                "lifecycle={} guest_completed={} host_cleanup_completed={} artifact_forwarded={}",
                lifecycle_state.as_str(),
                guest_completed,
                host_cleanup_completed,
                artifact_forwarded
            )),
            output_bounded: false,
            scope: "command".to_owned(),
        };
        let mut obj = json!({
            "execution_node": execution_node,
            "preset": "blender-smoke",
            "lifecycle_state": lifecycle_state,
            "state_history": state_history,
            "interactive_connect": interactive_connect,
            "external_run_id": parsed.external_run_id,
            "attempt_id": parsed.attempt_id,
            "attempt": parsed.attempt,
            "sandbox_id": sandbox_id,
            "sandbox_run_id": sandbox_run_id,
            "guest_ready": guest_ready,
            "guest_completed": guest_completed,
            "host_cleanup_completed": host_cleanup_completed,
            "artifact_forwarded": artifact_forwarded,
            "local_fallback": false,
            "command_receipt": command_receipt,
        });
        if let Some(order) = artifact_forward_order {
            obj["artifact_forward_order"] = json!(order);
        }
        if let Some(art) = artifact {
            obj["artifact"] = json!({
                "name": art.name,
                "bytes": art.bytes,
                "sha256": art.sha256,
                "blender_version": art.blender_version,
                "object_count": art.object_count,
                "verified_reopened": art.verified_reopened,
            });
        }
        if let Some(receipt) = guest_receipt {
            obj["guest_receipt"] = receipt.clone();
        }
        if let Some(err) = outcome_error {
            obj["error"] = json!(err);
        }
        if let Some(err) = cleanup_error {
            obj["cleanup_error"] = json!(err);
        }
        if let Some(err) = cleanup_record_error {
            obj["cleanup_record_error"] = json!(err);
        }
        obj
    }
}

/// CLI entrypoint for single-request stdin/stdout execution (`node-execute`).
pub fn run_once(
    instance: String,
    preset_dir: &Path,
    handoff_dir: &Path,
    connect_guest: bool,
) -> Result<()> {
    let cfg = NodeAdapterConfig::new(instance)?;
    let mut raw = Vec::new();
    io::stdin()
        .take((HTTP_BODY_LIMIT + 1) as u64)
        .read_to_end(&mut raw)
        .map_err(|e| format!("Cannot read dispatch request: {e}"))?;
    if raw.len() > HTTP_BODY_LIMIT {
        return Err("Dispatch request exceeds body limit.".to_owned());
    }
    let req: MeshDispatchRequest =
        serde_json::from_slice(&raw).map_err(|e| format!("Invalid MeshDispatchRequest: {e}"))?;
    let mut mcp = SubprocessMcpTransport::spawn_blender(preset_dir, connect_guest)?;
    let mut forwarder = DirArtifactForwarder::new(preset_dir, handoff_dir)?;
    let res = NodeAdapter::new(&cfg, &mut mcp, &mut forwarder).execute(&req);
    println!(
        "{}",
        serde_json::to_string(&res).map_err(|e| e.to_string())?
    );
    if res.ok {
        Ok(())
    } else {
        Err(format!("Node dispatch failed: {}", res.status))
    }
}

/// Reject non-loopback listen addresses so this adapter never exposes an open network service.
pub fn parse_loopback_addr(listen: &str) -> Result<SocketAddr> {
    let addr: SocketAddr = listen
        .parse()
        .map_err(|_| "Listen address must be an explicit IP:PORT socket address.".to_owned())?;
    if !addr.ip().is_loopback() {
        return Err("Refusing to bind non-loopback address for sandbox node adapter.".to_owned());
    }
    Ok(addr)
}

/// Minimal loopback-only HTTP/1.1 listener for `POST /api/v1/mesh/local-execute`
/// and `GET /api/v1/mesh/capabilities`.
pub fn serve_loopback(
    instance: String,
    preset_dir: &Path,
    handoff_dir: &Path,
    listen: &str,
    connect_guest: bool,
) -> Result<()> {
    let cfg = NodeAdapterConfig::new(instance)?;
    let addr = parse_loopback_addr(listen)?;
    let listener =
        TcpListener::bind(addr).map_err(|e| format!("Cannot bind loopback listener: {e}"))?;
    let bound = listener.local_addr().map_err(|e| e.to_string())?;
    println!(
        "{}",
        json!({
            "listening": bound.to_string(),
            "execution_node": execution_node_id(&cfg.instance),
            "execute_path": MESH_LOCAL_EXECUTE_PATH,
            "capabilities_path": MESH_CAPABILITIES_PATH,
            "local_fallback": false,
        })
    );
    for stream in listener.incoming() {
        let Ok(mut stream) = stream else {
            continue;
        };
        let _ = stream.set_read_timeout(Some(Duration::from_secs(15)));
        let _ = stream.set_write_timeout(Some(Duration::from_secs(15)));
        handle_http_connection(&mut stream, &cfg, preset_dir, handoff_dir, connect_guest);
    }
    Ok(())
}

fn handle_http_connection(
    stream: &mut TcpStream,
    cfg: &NodeAdapterConfig,
    preset_dir: &Path,
    handoff_dir: &Path,
    connect_guest: bool,
) {
    handle_http_connection_with(
        stream,
        cfg,
        || SubprocessMcpTransport::spawn_blender(preset_dir, connect_guest),
        || DirArtifactForwarder::new(preset_dir, handoff_dir),
    );
}

fn handle_http_connection_with<T, F, MKM, MKF>(
    stream: &mut TcpStream,
    cfg: &NodeAdapterConfig,
    mut make_mcp: MKM,
    mut make_forwarder: MKF,
) where
    T: McpTransport,
    F: ArtifactForwarder,
    MKM: FnMut() -> Result<T>,
    MKF: FnMut() -> Result<F>,
{
    let HttpRequest {
        method,
        path,
        content_type,
        body,
    } = match read_http_request(stream) {
        Ok(req) => req,
        Err((code, msg)) => {
            write_http_json(stream, code, &json!({"ok": false, "error": msg}));
            return;
        }
    };
    match (method.as_str(), path.as_str()) {
        ("GET", MESH_CAPABILITIES_PATH) => {
            let Ok(mut mcp) = make_mcp() else {
                write_http_json(
                    stream,
                    503,
                    &json!({
                        "execution_node": execution_node_id(&cfg.instance),
                        "serviceable": false,
                        "desktop_capability": "unavailable",
                        "local_fallback": false,
                        "capabilities": [format!("os:{}", std::env::consts::OS)],
                    }),
                );
                return;
            };
            let Ok(mut forwarder) = make_forwarder() else {
                write_http_json(
                    stream,
                    503,
                    &json!({
                        "execution_node": execution_node_id(&cfg.instance),
                        "serviceable": false,
                        "desktop_capability": "unavailable",
                        "local_fallback": false,
                        "capabilities": [format!("os:{}", std::env::consts::OS)],
                    }),
                );
                return;
            };
            let caps = NodeAdapter::new(cfg, &mut mcp, &mut forwarder).capabilities();
            write_http_json(stream, 200, &caps);
        }
        ("POST", MESH_LOCAL_EXECUTE_PATH) => {
            let is_json = content_type
                .as_deref()
                .and_then(|ct| ct.split(';').next())
                .is_some_and(|media| media.trim().eq_ignore_ascii_case("application/json"));
            if !is_json {
                write_http_json(
                    stream,
                    415,
                    &json!({
                        "ok": false,
                        "status": "unsupported_media_type",
                        "execution_node": execution_node_id(&cfg.instance),
                        "local_fallback": false,
                        "error": "unsupported_media_type",
                    }),
                );
                return;
            }
            let Ok(req) = serde_json::from_slice::<MeshDispatchRequest>(&body) else {
                write_http_json(
                    stream,
                    400,
                    &json!({
                        "ok": false,
                        "status": "invalid_request",
                        "execution_node": execution_node_id(&cfg.instance),
                        "local_fallback": false,
                        "error": "Invalid MeshDispatchRequest JSON",
                    }),
                );
                return;
            };
            let Ok(mut mcp) = make_mcp() else {
                write_http_json(
                    stream,
                    503,
                    &json!({
                        "ok": false,
                        "status": "execution_node_unavailable",
                        "execution_node": execution_node_id(&cfg.instance),
                        "desktop_capability": "unavailable",
                        "local_fallback": false,
                        "error": "mcp_unavailable",
                    }),
                );
                return;
            };
            let Ok(mut forwarder) = make_forwarder() else {
                write_http_json(
                    stream,
                    503,
                    &json!({
                        "ok": false,
                        "status": "artifact_forward_failed",
                        "execution_node": execution_node_id(&cfg.instance),
                        "desktop_capability": "unavailable",
                        "local_fallback": false,
                        "error": "artifact_handoff_unavailable",
                    }),
                );
                return;
            };
            let res = NodeAdapter::new(cfg, &mut mcp, &mut forwarder).execute(&req);
            let status_code = http_status_for_result(&res);
            write_http_json(stream, status_code, &json!(res));
        }
        _ => {
            write_http_json(stream, 404, &json!({"ok": false, "error": "not_found"}));
        }
    }
}

fn http_status_for_result(res: &MeshDispatchResult) -> u16 {
    if res.ok {
        200
    } else if matches!(
        res.status.as_str(),
        "instance_changed" | "another_sandbox_is_running"
    ) {
        409
    } else if matches!(
        res.status.as_str(),
        "execution_node_unavailable"
            | "execution_node_mismatch"
            | "unsupported_node_contract"
            | "unsupported_preset"
            | "forbidden_tool"
            | "invalid_arguments"
            | "invalid_request"
    ) {
        400
    } else {
        500
    }
}

struct HttpRequest {
    method: String,
    path: String,
    content_type: Option<String>,
    body: Vec<u8>,
}

fn read_http_request(
    stream: &mut TcpStream,
) -> std::result::Result<HttpRequest, (u16, &'static str)> {
    let mut reader = BufReader::new(stream);
    let mut head = Vec::new();
    let mut content_length = 0usize;
    let mut content_type: Option<String> = None;
    loop {
        let mut line = String::new();
        let n = reader
            .by_ref()
            .take((HTTP_HEADER_LIMIT + 1) as u64)
            .read_line(&mut line)
            .map_err(|_| (400, "invalid_http_request"))?;
        if n == 0 {
            return Err((400, "empty_request"));
        }
        head.extend_from_slice(line.as_bytes());
        if head.len() > HTTP_HEADER_LIMIT {
            return Err((431, "headers_too_large"));
        }
        if line == "\r\n" || line == "\n" {
            break;
        }
        if let Some((k, v)) = line.split_once(':') {
            let key = k.trim();
            if key.eq_ignore_ascii_case("origin") {
                return Err((403, "cross_origin_forbidden"));
            }
            if key.eq_ignore_ascii_case("content-type") {
                content_type = Some(v.trim().to_owned());
            } else if key.eq_ignore_ascii_case("content-length") {
                content_length = v
                    .trim()
                    .parse::<usize>()
                    .map_err(|_| (400, "invalid_content_length"))?;
                if content_length > HTTP_BODY_LIMIT {
                    return Err((413, "body_too_large"));
                }
            }
        }
    }
    let header_text = String::from_utf8(head).map_err(|_| (400, "invalid_utf8"))?;
    let request_line = header_text
        .lines()
        .next()
        .ok_or((400, "missing_request_line"))?;
    let mut parts = request_line.split_whitespace();
    let method = parts.next().ok_or((400, "missing_method"))?.to_owned();
    let raw_target = parts.next().ok_or((400, "missing_path"))?;
    let path = raw_target
        .split('?')
        .next()
        .unwrap_or(raw_target)
        .to_owned();
    let mut body = vec![0u8; content_length];
    if content_length > 0 {
        reader
            .read_exact(&mut body)
            .map_err(|_| (400, "truncated_body"))?;
    }
    Ok(HttpRequest {
        method,
        path,
        content_type,
        body,
    })
}

fn write_http_json(stream: &mut TcpStream, status: u16, body: &Value) {
    let reason = match status {
        200 => "OK",
        400 => "Bad Request",
        403 => "Forbidden",
        404 => "Not Found",
        409 => "Conflict",
        413 => "Payload Too Large",
        415 => "Unsupported Media Type",
        431 => "Request Header Fields Too Large",
        503 => "Service Unavailable",
        _ => "Internal Server Error",
    };
    let encoded = serde_json::to_vec(body).unwrap_or_else(|_| b"{}".to_vec());
    let header = format!(
        "HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        encoded.len()
    );
    let _ = stream.write_all(header.as_bytes());
    let _ = stream.write_all(&encoded);
    let _ = stream.flush();
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;
    use std::collections::VecDeque;
    use std::rc::Rc;

    const SANDBOX_ID: &str = "11111111-2222-3333-4444-555555555555";
    const SANDBOX_RUN_ID: &str = "0123456789abcdef0123456789abcdef";

    fn ready_doctor() -> Value {
        json!({
            "platform": "windows",
            "supported_edition": true,
            "feature_enabled": true,
            "launcher_present": true,
            "wsb_cli_present": true,
            "preset_enabled": true
        })
    }

    fn base_request(instance: &str) -> MeshDispatchRequest {
        MeshDispatchRequest {
            target_node: format!("sandbox:{instance}"),
            expected_instance_id: Some(instance.to_owned()),
            agent_id: Some("blender-worker".to_owned()),
            goal: "Run offline blender-smoke fixture".to_owned(),
            mode: MeshDispatchMode::McpTool,
            tool: Some("blender-smoke".to_owned()),
            arguments: Some(json!({
                "preset": "blender-smoke",
                "run_id": "cm-run-42",
                "attempt_id": "att-2",
                "attempt": 2
            })),
            wait_for_ack: true,
            idempotency_key: None,
            execution_node: Some(format!("sandbox:{instance}")),
            runtime_version: None,
            workspace: None,
            dcc_instance_id: None,
            mcp_endpoint: None,
        }
    }

    struct ScriptedMcp {
        responses: VecDeque<(&'static str, std::result::Result<Value, &'static str>)>,
        events: Rc<RefCell<Vec<String>>>,
    }

    impl McpTransport for ScriptedMcp {
        fn call_tool(&mut self, name: &str, _args: Value) -> std::result::Result<Value, String> {
            self.events.borrow_mut().push(format!("mcp:{name}"));
            let (expected, reply) = self
                .responses
                .pop_front()
                .unwrap_or_else(|| panic!("unexpected MCP call: {name}"));
            assert_eq!(name, expected);
            reply.map_err(str::to_owned)
        }
    }

    struct RecordingForwarder {
        events: Rc<RefCell<Vec<String>>>,
        fail_with: Option<&'static str>,
        forwarded_reqs: Vec<ForwardRequest>,
        cleanups: Vec<CleanupNotice>,
    }

    impl ArtifactForwarder for RecordingForwarder {
        fn forward(
            &mut self,
            req: &ForwardRequest,
        ) -> std::result::Result<VerifiedArtifact, String> {
            self.events.borrow_mut().push("forward_artifact".to_owned());
            self.forwarded_reqs.push(req.clone());
            if let Some(code) = self.fail_with {
                return Err(code.to_owned());
            }
            Ok(VerifiedArtifact {
                name: "sandbox-cube.blend".to_owned(),
                bytes: 4096,
                sha256: "abc123".to_owned(),
                blender_version: Some("5.1.1".to_owned()),
                object_count: Some(1),
                verified_reopened: true,
            })
        }

        fn record_cleanup(&mut self, notice: &CleanupNotice) -> std::result::Result<(), String> {
            self.events.borrow_mut().push("record_cleanup".to_owned());
            self.cleanups.push(notice.clone());
            Ok(())
        }
    }

    #[test]
    fn advertises_sandbox_node_only_when_serviceable() {
        let caps = advertised_capabilities("windows", "win-01", &ready_doctor());
        assert!(caps.contains(&"execution_node:sandbox:win-01".to_owned()));
        assert!(!caps.iter().any(|c| c == "execution_node:local"));
        assert!(!caps.iter().any(|c| c == "desktop:interactive"));

        let mut no_preset = ready_doctor();
        no_preset["preset_enabled"] = json!(false);
        let unserviceable = advertised_capabilities("windows", "win-01", &no_preset);
        assert!(
            !unserviceable
                .iter()
                .any(|c| c.starts_with("execution_node:"))
        );
        assert!(
            !advertised_capabilities("linux", "win-01", &ready_doctor())
                .iter()
                .any(|c| c.starts_with("execution_node:"))
        );
        assert!(!valid_instance_id("bad instance:id"));
        assert!(valid_instance_id("win-sbx_01.a"));
    }

    #[test]
    fn rejects_fallback_scopes_and_forbidden_inputs_without_starting() {
        let cfg = NodeAdapterConfig::new("win-01").unwrap();
        let events = Rc::new(RefCell::new(Vec::new()));
        let mut mcp = ScriptedMcp {
            responses: VecDeque::new(),
            events: events.clone(),
        };
        let mut forwarder = RecordingForwarder {
            events: events.clone(),
            fail_with: None,
            forwarded_reqs: Vec::new(),
            cleanups: Vec::new(),
        };

        type Case = fn(&mut MeshDispatchRequest);
        let cases: &[Case] = &[
            |r| r.execution_node = Some("local".into()),
            |r| r.execution_node = Some("ssh:buildbox".into()),
            |r| r.execution_node = Some("sandbox:other".into()),
            |r| r.execution_node = None,
            |r| r.expected_instance_id = Some("stale".into()),
            |r| r.runtime_version = Some("5.1.1".into()),
            |r| r.dcc_instance_id = Some("blender-live-1".into()),
            |r| r.workspace = Some("/remote/ws".into()),
            |r| r.mcp_endpoint = Some("http://127.0.0.1:9".into()),
            |r| r.tool = Some("powershell".into()),
            |r| r.arguments = Some(json!({"preset":"7zip-smoke"})),
            |r| r.arguments = Some(json!({"preset":"blender-smoke","command":"whoami"})),
            |r| r.arguments = Some(json!({"preset":"blender-smoke","token":"secret"})),
            |r| r.arguments = Some(json!({"preset":"blender-smoke","path":"C:\\host"})),
            |r| r.arguments = Some(json!({"preset":"blender-smoke","decided_by":"agent"})),
        ];

        for mutate in cases {
            let mut req = base_request("win-01");
            mutate(&mut req);
            let res = NodeAdapter::new(&cfg, &mut mcp, &mut forwarder).execute(&req);
            assert!(!res.ok);
            assert_eq!(res.local_fallback, Some(false));
            assert_eq!(res.execution_node.as_deref(), Some("sandbox:win-01"));
            assert_eq!(res.desktop_capability.as_deref(), Some("unavailable"));
        }
        assert!(events.borrow().is_empty());
    }

    #[test]
    fn happy_path_forwards_verified_artifact_before_closing_and_binds_receipts() {
        let mut cfg = NodeAdapterConfig::new("win-01").unwrap();
        cfg.poll_interval = Duration::ZERO;
        let events = Rc::new(RefCell::new(Vec::new()));
        let mut mcp = ScriptedMcp {
            responses: VecDeque::from([
                ("sandbox_doctor", Ok(ready_doctor())),
                ("sandbox_status", Ok(json!({"state":"no_owned_session"}))),
                (
                    "sandbox_start",
                    Ok(json!({
                        "state": "start_accepted",
                        "sandbox_id": SANDBOX_ID,
                        "run_id": SANDBOX_RUN_ID,
                        "interactive_connect": "requested",
                        "guest_ready": false,
                    })),
                ),
                (
                    "sandbox_read_receipt",
                    Ok(json!({"state":"receipt_pending","guest_ready":false})),
                ),
                (
                    "sandbox_read_receipt",
                    Ok(json!({
                        "state": "receipt_available",
                        "guest_state": "ready",
                        "guest_handshake": true,
                        "passed": false,
                        "sandbox_id": SANDBOX_ID,
                        "run_id": SANDBOX_RUN_ID,
                    })),
                ),
                (
                    "sandbox_read_receipt",
                    Ok(json!({
                        "state": "receipt_available",
                        "guest_state": "running",
                        "guest_handshake": true,
                        "passed": false,
                        "sandbox_id": SANDBOX_ID,
                        "run_id": SANDBOX_RUN_ID,
                    })),
                ),
                (
                    "sandbox_read_receipt",
                    Ok(json!({
                        "state": "receipt_available",
                        "guest_state": "completed",
                        "guest_handshake": true,
                        "passed": true,
                        "scene_saved": true,
                        "scene_reopened": true,
                        "geometry_verified": true,
                        "blender_version": "5.1.1",
                        "object_count": 1,
                        "sandbox_id": SANDBOX_ID,
                        "run_id": SANDBOX_RUN_ID,
                    })),
                ),
                (
                    "sandbox_close",
                    Ok(json!({"state":"owned_session_closed","host_cleanup_completed":true})),
                ),
            ]),
            events: events.clone(),
        };
        let mut forwarder = RecordingForwarder {
            events: events.clone(),
            fail_with: None,
            forwarded_reqs: Vec::new(),
            cleanups: Vec::new(),
        };

        let res = NodeAdapter::new(&cfg, &mut mcp, &mut forwarder).execute(&base_request("win-01"));
        assert!(res.ok);
        assert_eq!(res.status, "completed");
        assert_eq!(res.local_fallback, Some(false));
        assert_eq!(res.desktop_capability.as_deref(), Some("headless"));
        assert_eq!(res.execution_node.as_deref(), Some("sandbox:win-01"));
        let out = res.output.unwrap();
        assert_eq!(
            out["state_history"],
            json!([
                "allocated",
                "connected",
                "guest_ready",
                "executing",
                "result_verified",
                "closed"
            ])
        );
        assert_eq!(out["external_run_id"], "cm-run-42");
        assert_eq!(out["attempt_id"], "att-2");
        assert_eq!(out["sandbox_id"], SANDBOX_ID);
        assert_eq!(out["sandbox_run_id"], SANDBOX_RUN_ID);
        assert_eq!(out["guest_completed"], true);
        assert_eq!(out["host_cleanup_completed"], true);
        assert_eq!(out["artifact_forwarded"], true);
        assert_eq!(out["artifact_forward_order"], "before_close");
        assert_eq!(out["command_receipt"]["schema"], COMMAND_RECEIPT_SCHEMA);
        assert_eq!(out["command_receipt"]["run_id"], "cm-run-42");
        assert_eq!(out["command_receipt"]["attempt"], 2);
        assert_eq!(
            out["command_receipt"]["execution_node"],
            json!({"kind": "sandbox", "id": SANDBOX_ID})
        );
        assert_eq!(out["command_receipt"]["state"], "exited");
        assert_eq!(out["command_receipt"]["exit_code"], 0);

        let trace = events.borrow();
        let fwd_idx = trace.iter().position(|e| e == "forward_artifact").unwrap();
        let close_idx = trace.iter().position(|e| e == "mcp:sandbox_close").unwrap();
        assert!(fwd_idx < close_idx, "artifact must forward before close");
        assert_eq!(forwarder.forwarded_reqs.len(), 1);
        assert_eq!(
            forwarder.forwarded_reqs[0].receipt_payload["host_cleanup_completed"],
            false
        );
    }

    #[test]
    fn preserves_preexisting_sandbox_and_never_closes_it() {
        let cfg = NodeAdapterConfig::new("win-01").unwrap();
        let events = Rc::new(RefCell::new(Vec::new()));
        let mut mcp = ScriptedMcp {
            responses: VecDeque::from([
                ("sandbox_doctor", Ok(ready_doctor())),
                (
                    "sandbox_status",
                    Ok(json!({"state":"owned_session_running"})),
                ),
            ]),
            events: events.clone(),
        };
        let mut forwarder = RecordingForwarder {
            events: events.clone(),
            fail_with: None,
            forwarded_reqs: Vec::new(),
            cleanups: Vec::new(),
        };
        let res = NodeAdapter::new(&cfg, &mut mcp, &mut forwarder).execute(&base_request("win-01"));
        assert!(!res.ok);
        assert_eq!(res.status, "another_sandbox_is_running");
        assert_eq!(res.local_fallback, Some(false));
        assert!(!events.borrow().iter().any(|e| e == "mcp:sandbox_close"));
        assert!(forwarder.forwarded_reqs.is_empty());
    }

    #[test]
    fn reports_receipt_pending_artifact_missing_proof_invalid_and_run_mismatch() {
        for err_code in [
            "artifact_missing",
            "receipt_proof_invalid",
            "receipt_run_mismatch",
        ] {
            let mut cfg = NodeAdapterConfig::new("win-01").unwrap();
            cfg.poll_interval = Duration::ZERO;
            let events = Rc::new(RefCell::new(Vec::new()));
            let mut mcp = ScriptedMcp {
                responses: VecDeque::from([
                    ("sandbox_doctor", Ok(ready_doctor())),
                    ("sandbox_status", Ok(json!({"state":"no_owned_session"}))),
                    (
                        "sandbox_start",
                        Ok(json!({
                            "state": "start_accepted",
                            "sandbox_id": SANDBOX_ID,
                            "run_id": SANDBOX_RUN_ID,
                            "interactive_connect": "not_requested",
                        })),
                    ),
                    ("sandbox_read_receipt", Err(err_code)),
                    ("sandbox_close", Ok(json!({"state":"owned_session_closed"}))),
                ]),
                events: events.clone(),
            };
            let mut forwarder = RecordingForwarder {
                events,
                fail_with: None,
                forwarded_reqs: Vec::new(),
                cleanups: Vec::new(),
            };
            let res =
                NodeAdapter::new(&cfg, &mut mcp, &mut forwarder).execute(&base_request("win-01"));
            assert!(!res.ok);
            assert_eq!(res.status, err_code);
            let out = res.output.unwrap();
            assert_eq!(out["guest_completed"], false);
            assert_eq!(out["host_cleanup_completed"], true);
            assert_eq!(out["artifact_forwarded"], false);
            assert!(forwarder.forwarded_reqs.is_empty());
        }

        // receipt_pending deadline timeout
        let mut cfg = NodeAdapterConfig::new("win-01").unwrap();
        cfg.poll_interval = Duration::ZERO;
        cfg.poll_timeout = Duration::ZERO;
        let events = Rc::new(RefCell::new(Vec::new()));
        let mut mcp = ScriptedMcp {
            responses: VecDeque::from([
                ("sandbox_doctor", Ok(ready_doctor())),
                ("sandbox_status", Ok(json!({"state":"no_owned_session"}))),
                (
                    "sandbox_start",
                    Ok(json!({
                        "state": "start_accepted",
                        "sandbox_id": SANDBOX_ID,
                        "run_id": SANDBOX_RUN_ID,
                        "interactive_connect": "not_requested",
                    })),
                ),
                (
                    "sandbox_read_receipt",
                    Ok(json!({"state":"receipt_pending"})),
                ),
                ("sandbox_close", Ok(json!({"state":"owned_session_closed"}))),
            ]),
            events: events.clone(),
        };
        let mut forwarder = RecordingForwarder {
            events,
            fail_with: None,
            forwarded_reqs: Vec::new(),
            cleanups: Vec::new(),
        };
        let res = NodeAdapter::new(&cfg, &mut mcp, &mut forwarder).execute(&base_request("win-01"));
        assert!(!res.ok);
        assert_eq!(res.status, "receipt_pending");
        let out = res.output.unwrap();
        assert_eq!(out["guest_ready"], false);
        assert_eq!(out["guest_completed"], false);
        assert_eq!(out["host_cleanup_completed"], true);
        assert_eq!(out["command_receipt"]["state"], "timed_out");
    }

    #[test]
    fn distinguishes_guest_completion_from_failed_host_cleanup() {
        let mut cfg = NodeAdapterConfig::new("win-01").unwrap();
        cfg.poll_interval = Duration::ZERO;
        let events = Rc::new(RefCell::new(Vec::new()));
        let mut mcp = ScriptedMcp {
            responses: VecDeque::from([
                ("sandbox_doctor", Ok(ready_doctor())),
                ("sandbox_status", Ok(json!({"state":"no_owned_session"}))),
                (
                    "sandbox_start",
                    Ok(json!({
                        "state": "start_accepted",
                        "sandbox_id": SANDBOX_ID,
                        "run_id": SANDBOX_RUN_ID,
                        "interactive_connect": "not_requested",
                    })),
                ),
                (
                    "sandbox_read_receipt",
                    Ok(json!({
                        "state": "receipt_available",
                        "guest_state": "completed",
                        "guest_handshake": true,
                        "passed": true,
                        "sandbox_id": SANDBOX_ID,
                        "run_id": SANDBOX_RUN_ID,
                    })),
                ),
                ("sandbox_close", Err("close_not_confirmed")),
            ]),
            events: events.clone(),
        };
        let mut forwarder = RecordingForwarder {
            events,
            fail_with: None,
            forwarded_reqs: Vec::new(),
            cleanups: Vec::new(),
        };
        let res = NodeAdapter::new(&cfg, &mut mcp, &mut forwarder).execute(&base_request("win-01"));
        assert!(!res.ok);
        assert_eq!(res.status, "close_not_confirmed");
        let out = res.output.unwrap();
        assert_eq!(out["guest_completed"], true);
        assert_eq!(out["artifact_forwarded"], true);
        assert_eq!(out["host_cleanup_completed"], false);
        assert_eq!(out["cleanup_error"], "close_not_confirmed");
        assert_eq!(out["local_fallback"], false);
        assert_eq!(forwarder.cleanups.len(), 1);
        assert!(forwarder.cleanups[0].guest_completed);
        assert!(!forwarder.cleanups[0].host_cleanup_completed);
    }

    #[test]
    fn artifact_forward_failure_does_not_report_success() {
        let mut cfg = NodeAdapterConfig::new("win-01").unwrap();
        cfg.poll_interval = Duration::ZERO;
        let events = Rc::new(RefCell::new(Vec::new()));
        let mut mcp = ScriptedMcp {
            responses: VecDeque::from([
                ("sandbox_doctor", Ok(ready_doctor())),
                ("sandbox_status", Ok(json!({"state":"no_owned_session"}))),
                (
                    "sandbox_start",
                    Ok(json!({
                        "state": "start_accepted",
                        "sandbox_id": SANDBOX_ID,
                        "run_id": SANDBOX_RUN_ID,
                        "interactive_connect": "not_requested",
                    })),
                ),
                (
                    "sandbox_read_receipt",
                    Ok(json!({
                        "state": "receipt_available",
                        "guest_state": "completed",
                        "guest_handshake": true,
                        "passed": true,
                        "scene_saved": true,
                        "scene_reopened": true,
                        "geometry_verified": true,
                        "sandbox_id": SANDBOX_ID,
                        "run_id": SANDBOX_RUN_ID,
                    })),
                ),
                ("sandbox_close", Ok(json!({"state":"owned_session_closed"}))),
            ]),
            events: events.clone(),
        };
        let mut forwarder = RecordingForwarder {
            events: events.clone(),
            fail_with: Some("artifact_missing"),
            forwarded_reqs: Vec::new(),
            cleanups: Vec::new(),
        };
        let res = NodeAdapter::new(&cfg, &mut mcp, &mut forwarder).execute(&base_request("win-01"));
        assert!(!res.ok);
        assert_eq!(res.status, "artifact_missing");
        let out = res.output.unwrap();
        assert_eq!(out["guest_completed"], true);
        assert_eq!(out["artifact_forwarded"], false);
        assert_eq!(out["host_cleanup_completed"], true);
        assert_eq!(out["local_fallback"], false);
    }

    #[test]
    fn loopback_listener_rejects_public_bind_and_inprocess_mcp_handshake_works() {
        assert!(parse_loopback_addr("0.0.0.0:9000").is_err());
        assert!(parse_loopback_addr("127.0.0.1:0").is_ok());

        let mut service = mcp::Service::default();
        let init_reply = mcp::handle(
            &mut service,
            json!({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}
            })
            .to_string()
            .as_bytes(),
        )
        .unwrap();
        assert_eq!(init_reply["result"]["serverInfo"]["name"], SERVER);
        assert!(
            mcp::handle(
                &mut service,
                br#"{"jsonrpc":"2.0","method":"notifications/initialized"}"#
            )
            .is_none()
        );
        let status_reply = mcp::handle(
            &mut service,
            json!({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "sandbox_status", "arguments": {}}
            })
            .to_string()
            .as_bytes(),
        )
        .unwrap();
        let payload: Value = serde_json::from_str(
            status_reply["result"]["content"][0]["text"]
                .as_str()
                .unwrap(),
        )
        .unwrap();
        assert_eq!(payload["state"], "no_owned_session");
        assert_eq!(payload["guest_ready"], false);
        assert_eq!(payload["interactive_connect"], "not_requested");
    }

    #[test]
    fn dir_artifact_forwarder_copies_verified_blender_artifact_and_cleanup() {
        let mut seed = [0u8; 16];
        getrandom::fill(&mut seed).unwrap();
        let root = std::env::temp_dir().join(format!(
            "sandbox-node-forwarder-{:x}",
            u128::from_le_bytes(seed)
        ));
        let preset_dir = root.join("preset");
        let output_dir = preset_dir.join("output");
        let handoff_dir = root.join("handoff");
        fs::create_dir_all(&output_dir).unwrap();
        fs::write(output_dir.join("sandbox-cube.blend"), b"BLENDER-test-data").unwrap();
        fs::write(
            output_dir.join("blender-proof.json"),
            serde_json::to_vec(&json!({
                "reopened": true,
                "object_name": "SandboxProofCube",
                "type": "MESH",
                "object_count": 1,
                "vertices": 8,
                "blender_version": "5.1.1"
            }))
            .unwrap(),
        )
        .unwrap();

        let mut forwarder = DirArtifactForwarder::new(&preset_dir, &handoff_dir).unwrap();
        let art = forwarder
            .forward(&ForwardRequest {
                external_run_id: "cm-run-99".into(),
                attempt_id: Some("att-1".into()),
                attempt: 1,
                sandbox_id: Some(SANDBOX_ID.into()),
                sandbox_run_id: Some(SANDBOX_RUN_ID.into()),
                execution_node: "sandbox:win-01".into(),
                receipt_payload: json!({"host_cleanup_completed": false}),
            })
            .unwrap();
        assert_eq!(art.name, "sandbox-cube.blend");
        assert_eq!(art.bytes, 17);
        assert!(art.verified_reopened);

        forwarder
            .record_cleanup(&CleanupNotice {
                external_run_id: "cm-run-99".into(),
                attempt_id: Some("att-1".into()),
                attempt: 1,
                sandbox_id: Some(SANDBOX_ID.into()),
                guest_completed: true,
                host_cleanup_completed: true,
                cleanup_error: None,
            })
            .unwrap();

        let run_dir = forwarder.run_dir("cm-run-99", 1, Some("att-1"));
        assert!(run_dir.join("sandbox-cube.blend").is_file());
        let pre_close: Value =
            serde_json::from_slice(&fs::read(run_dir.join("receipt.json")).unwrap()).unwrap();
        assert_eq!(pre_close["host_cleanup_completed"], false);
        assert_eq!(pre_close["artifact_forward_order"], "before_close");
        let cleanup: Value =
            serde_json::from_slice(&fs::read(run_dir.join("cleanup.json")).unwrap()).unwrap();
        assert_eq!(cleanup["guest_completed"], true);
        assert_eq!(cleanup["host_cleanup_completed"], true);

        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn mcp_timeout_budget_exceeds_inner_start_and_close_deadlines() {
        // sandbox_start worst case: list (60s) + start (75s) + late close_owned (180s) = 315s.
        assert!(mcp_timeout_for_tool("sandbox_start") > Duration::from_secs(315));
        // sandbox_close worst case: list (60s) + stop (60s) + list (60s) = 180s.
        assert!(mcp_timeout_for_tool("sandbox_close") > Duration::from_secs(180));
        // sandbox_status worst case: list (60s).
        assert!(mcp_timeout_for_tool("sandbox_status") > Duration::from_secs(60));
        assert_eq!(mcp_timeout_for_tool("sandbox_doctor"), MCP_IO_TIMEOUT);
    }

    #[test]
    fn rejects_runtime_version_and_dcc_instance_id_with_unsupported_node_contract() {
        let cfg = NodeAdapterConfig::new("win-01").unwrap();
        let events = Rc::new(RefCell::new(Vec::new()));
        let mut mcp = ScriptedMcp {
            responses: VecDeque::new(),
            events: events.clone(),
        };
        let mut forwarder = RecordingForwarder {
            events: events.clone(),
            fail_with: None,
            forwarded_reqs: Vec::new(),
            cleanups: Vec::new(),
        };

        let mut req = base_request("win-01");
        req.runtime_version = Some("5.1.1".into());
        let res = NodeAdapter::new(&cfg, &mut mcp, &mut forwarder).execute(&req);
        assert!(!res.ok);
        assert_eq!(res.status, "unsupported_node_contract");
        assert_eq!(res.local_fallback, Some(false));

        let mut req = base_request("win-01");
        req.dcc_instance_id = Some("blender-live-1".into());
        let res = NodeAdapter::new(&cfg, &mut mcp, &mut forwarder).execute(&req);
        assert!(!res.ok);
        assert_eq!(res.status, "unsupported_node_contract");
        assert_eq!(res.local_fallback, Some(false));

        assert!(events.borrow().is_empty());
    }

    #[test]
    fn interactive_connect_failure_closes_immediately_without_polling() {
        let mut cfg = NodeAdapterConfig::new("win-01").unwrap();
        cfg.poll_timeout = Duration::from_secs(300);
        let events = Rc::new(RefCell::new(Vec::new()));
        let mut mcp = ScriptedMcp {
            responses: VecDeque::from([
                ("sandbox_doctor", Ok(ready_doctor())),
                ("sandbox_status", Ok(json!({"state":"no_owned_session"}))),
                (
                    "sandbox_start",
                    Ok(json!({
                        "state": "start_accepted",
                        "sandbox_id": SANDBOX_ID,
                        "run_id": SANDBOX_RUN_ID,
                        "interactive_connect": "failed",
                        "guest_ready": false,
                    })),
                ),
                ("sandbox_close", Ok(json!({"state":"owned_session_closed"}))),
            ]),
            events: events.clone(),
        };
        let mut forwarder = RecordingForwarder {
            events: events.clone(),
            fail_with: None,
            forwarded_reqs: Vec::new(),
            cleanups: Vec::new(),
        };
        let res = NodeAdapter::new(&cfg, &mut mcp, &mut forwarder).execute(&base_request("win-01"));
        assert!(!res.ok);
        assert_eq!(res.status, "interactive_connect_failed");
        assert_eq!(res.error.as_deref(), Some("interactive_connect_failed"));
        let out = res.output.unwrap();
        assert_eq!(out["interactive_connect"], "failed");
        assert_eq!(out["guest_ready"], false);
        assert_eq!(out["guest_completed"], false);
        assert_eq!(out["host_cleanup_completed"], true);
        assert_eq!(out["artifact_forwarded"], false);
        assert_eq!(out["command_receipt"]["state"], "launch_failed");
        assert_eq!(
            out["state_history"],
            json!(["allocated", "failed", "closed"])
        );
        assert!(
            !events
                .borrow()
                .iter()
                .any(|e| e == "mcp:sandbox_read_receipt")
        );
        assert!(forwarder.forwarded_reqs.is_empty());
        assert_eq!(forwarder.cleanups.len(), 1);
        assert!(forwarder.cleanups[0].host_cleanup_completed);
    }

    #[test]
    fn dir_artifact_forwarder_rejects_oversized_proof_file() {
        let mut seed = [0u8; 16];
        getrandom::fill(&mut seed).unwrap();
        let root = std::env::temp_dir().join(format!(
            "sandbox-node-proof-limit-{:x}",
            u128::from_le_bytes(seed)
        ));
        let preset_dir = root.join("preset");
        let output_dir = preset_dir.join("output");
        let handoff_dir = root.join("handoff");
        fs::create_dir_all(&output_dir).unwrap();
        fs::write(output_dir.join("sandbox-cube.blend"), b"BLENDER-test-data").unwrap();
        fs::write(
            output_dir.join("blender-proof.json"),
            vec![b' '; (PROOF_LIMIT + 1) as usize],
        )
        .unwrap();

        let mut forwarder = DirArtifactForwarder::new(&preset_dir, &handoff_dir).unwrap();
        let err = forwarder
            .forward(&ForwardRequest {
                external_run_id: "cm-run-oversized".into(),
                attempt_id: Some("att-1".into()),
                attempt: 1,
                sandbox_id: Some(SANDBOX_ID.into()),
                sandbox_run_id: Some(SANDBOX_RUN_ID.into()),
                execution_node: "sandbox:win-01".into(),
                receipt_payload: json!({"host_cleanup_completed": false}),
            })
            .unwrap_err();
        assert_eq!(err, "receipt_proof_invalid");
        fs::remove_dir_all(&root).unwrap();
    }

    fn send_http<T, F, MKM, MKF>(
        cfg: &NodeAdapterConfig,
        raw_req: &str,
        make_mcp: MKM,
        make_forwarder: MKF,
    ) -> (u16, Value)
    where
        T: McpTransport,
        F: ArtifactForwarder,
        MKM: FnMut() -> Result<T>,
        MKF: FnMut() -> Result<F>,
    {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = listener.local_addr().unwrap();
        let req_bytes = raw_req.as_bytes().to_vec();
        let client_thread = thread::spawn(move || {
            let mut client = TcpStream::connect(addr).unwrap();
            client.write_all(&req_bytes).unwrap();
            client.flush().unwrap();
            let mut resp = String::new();
            client.read_to_string(&mut resp).unwrap();
            resp
        });
        let (mut server, _) = listener.accept().unwrap();
        handle_http_connection_with(&mut server, cfg, make_mcp, make_forwarder);
        drop(server);
        let resp = client_thread.join().unwrap();
        let (head, body) = resp.split_once("\r\n\r\n").unwrap();
        let status: u16 = head
            .lines()
            .next()
            .unwrap()
            .split_whitespace()
            .nth(1)
            .unwrap()
            .parse()
            .unwrap();
        (status, serde_json::from_str(body).unwrap())
    }

    fn post_json_request(path: &str, body: &str) -> String {
        format!(
            "POST {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            body.len()
        )
    }

    #[test]
    fn http_routes_map_status_codes_and_redact_host_paths_on_503() {
        let cfg = NodeAdapterConfig::new("win-01").unwrap();
        let events = Rc::new(RefCell::new(Vec::new()));

        // GET /api/v1/mesh/capabilities -> 200
        let (code, body) = send_http(
            &cfg,
            &format!(
                "GET {MESH_CAPABILITIES_PATH} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
            ),
            || {
                Ok(ScriptedMcp {
                    responses: VecDeque::from([("sandbox_doctor", Ok(ready_doctor()))]),
                    events: events.clone(),
                })
            },
            || {
                Ok(RecordingForwarder {
                    events: events.clone(),
                    fail_with: None,
                    forwarded_reqs: Vec::new(),
                    cleanups: Vec::new(),
                })
            },
        );
        assert_eq!(code, 200);
        assert_eq!(body["execution_node"], "sandbox:win-01");
        assert_eq!(body["local_fallback"], false);

        // GET /unknown -> 404
        let (code, body) = send_http(
            &cfg,
            "GET /unknown HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
            || Err::<ScriptedMcp, _>("unused".to_owned()),
            || Err::<RecordingForwarder, _>("unused".to_owned()),
        );
        assert_eq!(code, 404);
        assert_eq!(body["error"], "not_found");

        // POST invalid JSON -> 400 invalid_request
        let (code, body) = send_http(
            &cfg,
            &post_json_request(MESH_LOCAL_EXECUTE_PATH, "{bad"),
            || Err::<ScriptedMcp, _>("unused".to_owned()),
            || Err::<RecordingForwarder, _>("unused".to_owned()),
        );
        assert_eq!(code, 400);
        assert_eq!(body["status"], "invalid_request");

        // POST with runtime_version -> 400 unsupported_node_contract
        let mut unsupported_req = base_request("win-01");
        unsupported_req.runtime_version = Some("5.1.1".into());
        let (code, body) = send_http(
            &cfg,
            &post_json_request(
                MESH_LOCAL_EXECUTE_PATH,
                &serde_json::to_string(&unsupported_req).unwrap(),
            ),
            || {
                Ok(ScriptedMcp {
                    responses: VecDeque::new(),
                    events: events.clone(),
                })
            },
            || {
                Ok(RecordingForwarder {
                    events: events.clone(),
                    fail_with: None,
                    forwarded_reqs: Vec::new(),
                    cleanups: Vec::new(),
                })
            },
        );
        assert_eq!(code, 400);
        assert_eq!(body["status"], "unsupported_node_contract");

        // POST with preexisting running sandbox -> 409 another_sandbox_is_running
        let valid_body = serde_json::to_string(&base_request("win-01")).unwrap();
        let (code, body) = send_http(
            &cfg,
            &post_json_request(MESH_LOCAL_EXECUTE_PATH, &valid_body),
            || {
                Ok(ScriptedMcp {
                    responses: VecDeque::from([
                        ("sandbox_doctor", Ok(ready_doctor())),
                        (
                            "sandbox_status",
                            Ok(json!({"state":"owned_session_running"})),
                        ),
                    ]),
                    events: events.clone(),
                })
            },
            || {
                Ok(RecordingForwarder {
                    events: events.clone(),
                    fail_with: None,
                    forwarded_reqs: Vec::new(),
                    cleanups: Vec::new(),
                })
            },
        );
        assert_eq!(code, 409);
        assert_eq!(body["status"], "another_sandbox_is_running");

        // POST when MCP spawn fails -> 503 redacted error code (no host path leak)
        let (code, body) = send_http(
            &cfg,
            &post_json_request(MESH_LOCAL_EXECUTE_PATH, &valid_body),
            || Err::<ScriptedMcp, _>(r"Cannot spawn binary: C:\private\host\path".to_owned()),
            || Err::<RecordingForwarder, _>("unused".to_owned()),
        );
        assert_eq!(code, 503);
        assert_eq!(body["status"], "execution_node_unavailable");
        assert_eq!(body["error"], "mcp_unavailable");
        assert!(!body.to_string().contains("private"));
        assert!(!body.to_string().contains("C:\\"));

        // POST when forwarder init fails -> 503 redacted error code (no host path leak)
        let (code, body) = send_http(
            &cfg,
            &post_json_request(MESH_LOCAL_EXECUTE_PATH, &valid_body),
            || {
                Ok(ScriptedMcp {
                    responses: VecDeque::new(),
                    events: events.clone(),
                })
            },
            || {
                Err::<RecordingForwarder, _>(
                    r"Cannot prepare artifact handoff dir: C:\private\handoff\dir".to_owned(),
                )
            },
        );
        assert_eq!(code, 503);
        assert_eq!(body["status"], "artifact_forward_failed");
        assert_eq!(body["error"], "artifact_handoff_unavailable");
        assert!(!body.to_string().contains("private"));
        assert!(!body.to_string().contains("handoff\\dir"));

        // POST happy path -> 200 completed
        let (code, body) = send_http(
            &cfg,
            &post_json_request(MESH_LOCAL_EXECUTE_PATH, &valid_body),
            || {
                Ok(ScriptedMcp {
                    responses: VecDeque::from([
                        ("sandbox_doctor", Ok(ready_doctor())),
                        ("sandbox_status", Ok(json!({"state":"no_owned_session"}))),
                        (
                            "sandbox_start",
                            Ok(json!({
                                "state": "start_accepted",
                                "sandbox_id": SANDBOX_ID,
                                "run_id": SANDBOX_RUN_ID,
                                "interactive_connect": "not_requested",
                            })),
                        ),
                        (
                            "sandbox_read_receipt",
                            Ok(json!({
                                "state": "receipt_available",
                                "guest_state": "completed",
                                "guest_handshake": true,
                                "passed": true,
                                "scene_saved": true,
                                "scene_reopened": true,
                                "geometry_verified": true,
                                "sandbox_id": SANDBOX_ID,
                                "run_id": SANDBOX_RUN_ID,
                            })),
                        ),
                        ("sandbox_close", Ok(json!({"state":"owned_session_closed"}))),
                    ]),
                    events: events.clone(),
                })
            },
            || {
                Ok(RecordingForwarder {
                    events: events.clone(),
                    fail_with: None,
                    forwarded_reqs: Vec::new(),
                    cleanups: Vec::new(),
                })
            },
        );
        assert_eq!(code, 200);
        assert_eq!(body["ok"], true);
        assert_eq!(body["status"], "completed");
    }

    #[test]
    fn late_start_cleanup_unconfirmed_recovers_ownership_and_retries_close() {
        // Case 1: retry close succeeds in the same MCP session.
        let cfg = NodeAdapterConfig::new("win-01").unwrap();
        let events = Rc::new(RefCell::new(Vec::new()));
        let mut mcp = ScriptedMcp {
            responses: VecDeque::from([
                ("sandbox_doctor", Ok(ready_doctor())),
                ("sandbox_status", Ok(json!({"state":"no_owned_session"}))),
                ("sandbox_start", Err("late_start_cleanup_unconfirmed")),
                (
                    "sandbox_status",
                    Ok(json!({
                        "state": "owned_session_running",
                        "sandbox_id": SANDBOX_ID,
                        "run_id": SANDBOX_RUN_ID,
                    })),
                ),
                ("sandbox_close", Ok(json!({"state":"owned_session_closed"}))),
            ]),
            events: events.clone(),
        };
        let mut forwarder = RecordingForwarder {
            events,
            fail_with: None,
            forwarded_reqs: Vec::new(),
            cleanups: Vec::new(),
        };
        let res = NodeAdapter::new(&cfg, &mut mcp, &mut forwarder).execute(&base_request("win-01"));
        assert!(!res.ok);
        assert_eq!(res.status, "late_start_cleanup_unconfirmed");
        assert_eq!(res.session_id.as_deref(), Some(SANDBOX_ID));
        let out = res.output.unwrap();
        assert_eq!(out["sandbox_id"], SANDBOX_ID);
        assert_eq!(out["sandbox_run_id"], SANDBOX_RUN_ID);
        assert_eq!(out["host_cleanup_completed"], true);
        assert!(out.get("cleanup_error").is_none());
        assert_eq!(out["state_history"], json!(["failed", "closed"]));

        // Case 2: retry close still fails -> sandbox_id and cleanup_error are both surfaced.
        let events = Rc::new(RefCell::new(Vec::new()));
        let mut mcp = ScriptedMcp {
            responses: VecDeque::from([
                ("sandbox_doctor", Ok(ready_doctor())),
                ("sandbox_status", Ok(json!({"state":"no_owned_session"}))),
                ("sandbox_start", Err("late_start_cleanup_unconfirmed")),
                (
                    "sandbox_status",
                    Ok(json!({
                        "state": "owned_session_running",
                        "sandbox_id": SANDBOX_ID,
                        "run_id": SANDBOX_RUN_ID,
                    })),
                ),
                ("sandbox_close", Err("close_not_confirmed")),
            ]),
            events: events.clone(),
        };
        let mut forwarder = RecordingForwarder {
            events,
            fail_with: None,
            forwarded_reqs: Vec::new(),
            cleanups: Vec::new(),
        };
        let res = NodeAdapter::new(&cfg, &mut mcp, &mut forwarder).execute(&base_request("win-01"));
        assert!(!res.ok);
        assert_eq!(res.status, "late_start_cleanup_unconfirmed");
        assert_eq!(res.session_id.as_deref(), Some(SANDBOX_ID));
        let out = res.output.unwrap();
        assert_eq!(out["sandbox_id"], SANDBOX_ID);
        assert_eq!(out["sandbox_run_id"], SANDBOX_RUN_ID);
        assert_eq!(out["host_cleanup_completed"], false);
        assert_eq!(out["cleanup_error"], "close_not_confirmed");
        assert_eq!(out["state_history"], json!(["failed"]));
    }

    #[test]
    fn rejects_missing_or_blank_correlation_id_and_forward_conflict() {
        let cfg = NodeAdapterConfig::new("win-01").unwrap();
        let events = Rc::new(RefCell::new(Vec::new()));
        let mut mcp = ScriptedMcp {
            responses: VecDeque::new(),
            events: events.clone(),
        };
        let mut forwarder = RecordingForwarder {
            events: events.clone(),
            fail_with: None,
            forwarded_reqs: Vec::new(),
            cleanups: Vec::new(),
        };

        for (args, idem) in [
            (Some(json!({"preset": "blender-smoke"})), None),
            (
                Some(json!({"preset": "blender-smoke", "run_id": "   "})),
                Some("".to_owned()),
            ),
            (None, None),
        ] {
            let mut req = base_request("win-01");
            req.arguments = args;
            req.idempotency_key = idem;
            let res = NodeAdapter::new(&cfg, &mut mcp, &mut forwarder).execute(&req);
            assert!(!res.ok);
            assert_eq!(res.status, "invalid_arguments");
        }
        assert!(events.borrow().is_empty());

        // Duplicate forward into an existing generation must fail with artifact_conflict.
        let mut seed = [0u8; 16];
        getrandom::fill(&mut seed).unwrap();
        let root = std::env::temp_dir().join(format!(
            "sandbox-node-conflict-{:x}",
            u128::from_le_bytes(seed)
        ));
        let preset_dir = root.join("preset");
        let output_dir = preset_dir.join("output");
        let handoff_dir = root.join("handoff");
        fs::create_dir_all(&output_dir).unwrap();
        fs::write(output_dir.join("sandbox-cube.blend"), b"BLENDER-v1").unwrap();
        fs::write(
            output_dir.join("blender-proof.json"),
            serde_json::to_vec(&json!({
                "reopened": true,
                "object_name": "SandboxProofCube",
                "type": "MESH",
                "object_count": 1,
                "vertices": 8,
                "blender_version": "5.1.1"
            }))
            .unwrap(),
        )
        .unwrap();
        let mut dir_fwd = DirArtifactForwarder::new(&preset_dir, &handoff_dir).unwrap();
        let fwd_req = ForwardRequest {
            external_run_id: "cm-run-dup".into(),
            attempt_id: Some("att-1".into()),
            attempt: 1,
            sandbox_id: Some(SANDBOX_ID.into()),
            sandbox_run_id: Some(SANDBOX_RUN_ID.into()),
            execution_node: "sandbox:win-01".into(),
            receipt_payload: json!({"host_cleanup_completed": false}),
        };
        dir_fwd.forward(&fwd_req).unwrap();
        let err = dir_fwd.forward(&fwd_req).unwrap_err();
        assert_eq!(err, "artifact_conflict");
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn read_matching_reply_skips_stale_ids_and_notifications() {
        let (tx, rx) = mpsc::channel();
        tx.send(Ok(
            r#"{"jsonrpc":"2.0","method":"notifications/log"}"#.to_owned()
        ))
        .unwrap();
        tx.send(Ok(
            r#"{"jsonrpc":"2.0","id":3,"result":{"stale":true}}"#.to_owned()
        ))
        .unwrap();
        tx.send(Ok(
            r#"{"jsonrpc":"2.0","id":4,"result":{"ok":true}}"#.to_owned()
        ))
        .unwrap();
        let reply = read_matching_reply(&rx, 4, Duration::from_secs(1)).unwrap();
        assert_eq!(reply["id"], 4);
        assert_eq!(reply["result"]["ok"], true);

        let (tx2, rx2) = mpsc::channel();
        tx2.send(Ok(
            r#"{"jsonrpc":"2.0","id":9,"result":{"stale":true}}"#.to_owned()
        ))
        .unwrap();
        let err = read_matching_reply(&rx2, 10, Duration::from_millis(20)).unwrap_err();
        assert_eq!(err, "mcp_timeout");
    }

    #[test]
    fn record_cleanup_failure_is_surfaced_while_preserving_host_cleanup_flag() {
        struct FailingCleanupForwarder;
        impl ArtifactForwarder for FailingCleanupForwarder {
            fn forward(
                &mut self,
                _req: &ForwardRequest,
            ) -> std::result::Result<VerifiedArtifact, String> {
                Ok(VerifiedArtifact {
                    name: "sandbox-cube.blend".to_owned(),
                    bytes: 4096,
                    sha256: "abc123".to_owned(),
                    blender_version: Some("5.1.1".to_owned()),
                    object_count: Some(1),
                    verified_reopened: true,
                })
            }

            fn record_cleanup(
                &mut self,
                _notice: &CleanupNotice,
            ) -> std::result::Result<(), String> {
                Err("artifact_forward_failed".to_owned())
            }
        }

        let mut cfg = NodeAdapterConfig::new("win-01").unwrap();
        cfg.poll_interval = Duration::ZERO;
        let events = Rc::new(RefCell::new(Vec::new()));
        let mut mcp = ScriptedMcp {
            responses: VecDeque::from([
                ("sandbox_doctor", Ok(ready_doctor())),
                ("sandbox_status", Ok(json!({"state":"no_owned_session"}))),
                (
                    "sandbox_start",
                    Ok(json!({
                        "state": "start_accepted",
                        "sandbox_id": SANDBOX_ID,
                        "run_id": SANDBOX_RUN_ID,
                        "interactive_connect": "not_requested",
                    })),
                ),
                (
                    "sandbox_read_receipt",
                    Ok(json!({
                        "state": "receipt_available",
                        "guest_state": "completed",
                        "guest_handshake": true,
                        "passed": true,
                        "scene_saved": true,
                        "scene_reopened": true,
                        "geometry_verified": true,
                        "sandbox_id": SANDBOX_ID,
                        "run_id": SANDBOX_RUN_ID,
                    })),
                ),
                ("sandbox_close", Ok(json!({"state":"owned_session_closed"}))),
            ]),
            events,
        };
        let mut forwarder = FailingCleanupForwarder;
        let res = NodeAdapter::new(&cfg, &mut mcp, &mut forwarder).execute(&base_request("win-01"));
        assert!(!res.ok);
        assert_eq!(res.status, "artifact_forward_failed");
        assert_eq!(res.error.as_deref(), Some("artifact_forward_failed"));
        let out = res.output.unwrap();
        assert_eq!(out["guest_completed"], true);
        assert_eq!(out["artifact_forwarded"], true);
        assert_eq!(out["host_cleanup_completed"], true);
        assert_eq!(out["cleanup_record_error"], "artifact_forward_failed");
        assert_eq!(out["command_receipt"]["explicit_failure"], true);
    }

    #[test]
    fn http_routes_block_cross_origin_and_non_json_content_type() {
        let cfg = NodeAdapterConfig::new("win-01").unwrap();
        let events = Rc::new(RefCell::new(Vec::new()));
        let valid_body = serde_json::to_string(&base_request("win-01")).unwrap();

        // Cross-origin GET and POST -> 403
        for raw in [
            format!(
                "GET {MESH_CAPABILITIES_PATH} HTTP/1.1\r\nHost: 127.0.0.1\r\nOrigin: https://evil.example\r\nConnection: close\r\n\r\n"
            ),
            format!(
                "POST {MESH_LOCAL_EXECUTE_PATH} HTTP/1.1\r\nHost: 127.0.0.1\r\nOrigin: https://evil.example\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{valid_body}",
                valid_body.len()
            ),
        ] {
            let (code, body) = send_http(
                &cfg,
                &raw,
                || Err::<ScriptedMcp, _>("unused".to_owned()),
                || Err::<RecordingForwarder, _>("unused".to_owned()),
            );
            assert_eq!(code, 403);
            assert_eq!(body["error"], "cross_origin_forbidden");
        }

        // POST text/plain and missing Content-Type -> 415
        for raw in [
            format!(
                "POST {MESH_LOCAL_EXECUTE_PATH} HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: text/plain\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{valid_body}",
                valid_body.len()
            ),
            format!(
                "POST {MESH_LOCAL_EXECUTE_PATH} HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{valid_body}",
                valid_body.len()
            ),
        ] {
            let (code, body) = send_http(
                &cfg,
                &raw,
                || Err::<ScriptedMcp, _>("unused".to_owned()),
                || Err::<RecordingForwarder, _>("unused".to_owned()),
            );
            assert_eq!(code, 415);
            assert_eq!(body["status"], "unsupported_media_type");
        }

        // POST application/json; charset=utf-8 is accepted.
        let (code, body) = send_http(
            &cfg,
            &format!(
                "POST {MESH_LOCAL_EXECUTE_PATH} HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{valid_body}",
                valid_body.len()
            ),
            || {
                Ok(ScriptedMcp {
                    responses: VecDeque::from([
                        ("sandbox_doctor", Ok(ready_doctor())),
                        (
                            "sandbox_status",
                            Ok(json!({"state":"owned_session_running"})),
                        ),
                    ]),
                    events: events.clone(),
                })
            },
            || {
                Ok(RecordingForwarder {
                    events: events.clone(),
                    fail_with: None,
                    forwarded_reqs: Vec::new(),
                    cleanups: Vec::new(),
                })
            },
        );
        assert_eq!(code, 409);
        assert_eq!(body["status"], "another_sandbox_is_running");
    }
}
