use crate::{Result, config_and_contents, init, is_indirect, require_directory, verify_config};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::{self, Write},
    path::{Path, PathBuf},
};

pub const ENTRY: &str = "smoke.cmd";
const BLENDER_ZIP: &str = "blender-5.1.1-windows-x64.zip";
const BLENDER_HASH: &str = include_str!("../presets/blender-smoke/blender.sha256");
const ENTRY_TEXT: &str = include_str!("../presets/blender-smoke/smoke.cmd");
type Files = &'static [(&'static str, &'static str)];

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum Preset {
    #[serde(rename = "blender-smoke")]
    Blender,
    #[serde(rename = "7zip-smoke")]
    SevenZip,
}

impl Preset {
    pub fn parse(name: &str) -> Result<Self> {
        serde_json::from_value(json!(name)).map_err(|_| "Unknown preset.".into())
    }

    fn scripts(self) -> Files {
        match self {
            Self::Blender => &[
                (ENTRY, ENTRY_TEXT),
                (
                    "smoke.ps1",
                    include_str!("../presets/blender-smoke/smoke.ps1"),
                ),
                ("blender.sha256", BLENDER_HASH),
                (
                    "create_fixture.py",
                    include_str!("../presets/blender-smoke/create_fixture.py"),
                ),
                (
                    "verify_fixture.py",
                    include_str!("../presets/blender-smoke/verify_fixture.py"),
                ),
            ],
            Self::SevenZip => &[
                (ENTRY, ENTRY_TEXT),
                ("smoke.ps1", include_str!("../presets/7zip-smoke/smoke.ps1")),
            ],
        }
    }

    fn payloads(self) -> Files {
        match self {
            Self::Blender => &[(BLENDER_ZIP, BLENDER_HASH)],
            // 7-Zip 26.06 Windows x64, copied from the operator's installation.
            Self::SevenZip => &[
                (
                    "7z.exe",
                    "dc0493429fe28136fcb177a0e77c9875cbb3b0bff5f2f8eeba4df302e98cef76",
                ),
                (
                    "7z.dll",
                    "500db9eb17f3c21b729ba41dd02ecfe1823da05028c7e4ba129084cc74cc364e",
                ),
            ],
        }
    }

    pub fn artifact(self) -> &'static str {
        match self {
            Self::Blender => "sandbox-cube.blend",
            Self::SevenZip => "roundtrip.7z",
        }
    }

    pub fn verified(self, value: &Value) -> bool {
        if value["state"] != "completed"
            || value["passed"] != true
            || value["artifact"] != self.artifact()
        {
            return false;
        }
        match self {
            Self::SevenZip => value["roundtrip_verified"] == true,
            Self::Blender => {
                let proof = &value["proof"];
                value["scene_saved"] == true
                    && value["scene_reopened"] == true
                    && value["geometry_verified"] == true
                    && value["object_count"] == 1
                    && value["blender_version"] == "5.1.1"
                    && proof["blender_version"] == "5.1.1"
                    && proof["reopened"] == true
                    && proof["object_name"] == "SandboxProofCube"
                    && proof["type"] == "MESH"
                    && proof["object_count"] == 1
                    && proof["vertices"] == 8
            }
        }
    }
}

pub struct Prepared {
    pub root: PathBuf,
    pub preset: Preset,
}

fn regular(path: &Path) -> Result<fs::Metadata> {
    let meta = fs::symlink_metadata(path).map_err(|e| format!("{}: {e}", path.display()))?;
    if !meta.is_file() || is_indirect(&meta) {
        return Err("Expected a direct regular file.".into());
    }
    Ok(meta)
}

fn write_new(path: &Path, bytes: &[u8]) -> Result<()> {
    fs::File::create_new(path)
        .and_then(|mut f| f.write_all(bytes))
        .map_err(|e| e.to_string())
}

impl Prepared {
    pub fn stage(dir: &Path, preset: Preset, source: &Path, batch: bool) -> Result<Self> {
        require_directory(source)?;
        fs::create_dir(dir).map_err(|e| format!("Use a new run directory: {e}"))?;
        init(dir, (!batch).then_some(ENTRY))?;
        let input = dir.join("input");
        for &(name, contents) in preset.scripts() {
            write_new(&input.join(name), contents.as_bytes())?;
        }
        for &(name, _) in preset.payloads() {
            let path = source.join(name);
            regular(&path)?;
            let mut src = fs::File::open(path).map_err(|e| e.to_string())?;
            let mut dest = fs::File::create_new(input.join(name)).map_err(|e| e.to_string())?;
            io::copy(&mut src, &mut dest).map_err(|e| e.to_string())?;
        }
        Self::load(dir, preset, batch)
    }

    pub fn load(dir: &Path, preset: Preset, batch: bool) -> Result<Self> {
        require_directory(dir)?;
        let run = Self {
            root: dir.canonicalize().map_err(|e| e.to_string())?,
            preset,
        };
        run.validate(batch)?;
        Ok(run)
    }

    pub fn validate(&self, batch: bool) -> Result<String> {
        let (profile, xml) = config_and_contents(&self.root, (!batch).then_some(ENTRY))?;
        verify_config(&profile, &xml)?;
        let input = self.root.join("input");
        let expected = self.preset.scripts().len() + self.preset.payloads().len();
        if fs::read_dir(&input).map_err(|e| e.to_string())?.count() != expected {
            return Err("Use only the reviewed preset files in a fresh run.".into());
        }
        for &(name, contents) in self.preset.scripts() {
            let path = input.join(name);
            if regular(&path)?.len() > 64 * 1024
                || fs::read_to_string(path)
                    .map_err(|e| e.to_string())?
                    .replace("\r\n", "\n")
                    != contents.replace("\r\n", "\n")
            {
                return Err(format!("Unexpected contents in {name}."));
            }
        }
        for &(name, digest) in self.preset.payloads() {
            let path = input.join(name);
            regular(&path)?;
            let mut file = fs::File::open(path).map_err(|e| e.to_string())?;
            let mut hash = Sha256::new();
            io::copy(&mut file, &mut hash).map_err(|e| e.to_string())?;
            if format!("{:x}", hash.finalize()) != digest.trim() {
                return Err(format!("{name} does not match its pinned SHA-256."));
            }
        }
        Ok(xml)
    }

    pub fn bind(&self) -> Result<String> {
        let mut bytes = [0u8; 16];
        getrandom::fill(&mut bytes).map_err(|e| e.to_string())?;
        let id = format!("{:032x}", u128::from_be_bytes(bytes));
        write_new(&self.root.join("input/run.id"), id.as_bytes())?;
        Ok(id)
    }
}
