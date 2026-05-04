//! Local Tensor Vault
//! Manages the filesystem layout for `.safetensors`, fingerprints, and manifests.
//! Forms the retrieval base for the Tensor Cloud.

use std::fs;
use std::path::PathBuf;
use std::env;
use tracing::{info, warn};
use serde::{Serialize, Deserialize};

#[derive(Debug, Serialize, Deserialize)]
pub struct SkillManifest {
    pub name: String,
    pub target_isa: String,
    pub peripheral_deps: Vec<String>,
}

pub fn get_vault_dir() -> PathBuf {
    PathBuf::from(env::var("TC_VAULT_DIR").unwrap_or_else(|_| "tensor_cloud/skills".to_string()))
}

pub fn init_vault() -> Result<(), String> {
    let path = get_vault_dir();
    if !path.exists() {
        info!("Initializing Local Tensor Vault at {:?}", path);
        fs::create_dir_all(&path).map_err(|e| format!("Failed to create vault dir: {}", e))?;
    }
    Ok(())
}

pub fn list_skills() -> Result<Vec<String>, String> {
    let path = get_vault_dir();
    if !path.exists() {
        return Ok(vec![]);
    }

    let mut skills = Vec::new();
    let entries = fs::read_dir(&path).map_err(|e| e.to_string())?;

    for entry in entries {
        match entry {
            Ok(entry) => {
                if let Ok(file_type) = entry.file_type() {
                    if file_type.is_dir() {
                        if let Ok(name) = entry.file_name().into_string() {
                            skills.push(name);
                        }
                    }
                }
            }
            Err(e) => {
                warn!("Skipping unreadable entry in vault: {}", e);
            }
        }
    }

    Ok(skills)
}

pub fn save_manifest(skill_name: &str, manifest: &SkillManifest) -> Result<(), String> {
    let dir = get_vault_dir().join(skill_name);
    if !dir.exists() {
        fs::create_dir_all(&dir).map_err(|e| format!("Failed to create skill directory: {}", e))?;
    }

    let path = dir.join("manifest.toml");
    let toml_string = toml::to_string(manifest).map_err(|e| format!("TOML serialization error: {}", e))?;

    fs::write(&path, toml_string).map_err(|e| format!("Failed to write manifest: {}", e))?;
    info!("Saved manifest for skill '{}'", skill_name);
    Ok(())
}

pub fn load_manifest(skill_name: &str) -> Result<SkillManifest, String> {
    let path = get_vault_dir().join(skill_name).join("manifest.toml");

    let content = fs::read_to_string(&path)
        .map_err(|e| format!("Failed to read manifest for '{}': {}", skill_name, e))?;

    let manifest: SkillManifest = toml::from_str(&content)
        .map_err(|e| format!("TOML parsing error in '{}': {}", skill_name, e))?;

    Ok(manifest)
}
