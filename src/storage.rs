//! Local Tensor Vault
//! Manages the filesystem layout for `.safetensors`, fingerprints, and manifests.
//! Forms the retrieval base for the Tensor Cloud.

use std::fs;
use std::path::Path;
use tracing::info;
use serde::{Serialize, Deserialize};

const VAULT_DIR: &str = "tensor_cloud/skills";

#[derive(Debug, Serialize, Deserialize)]
pub struct SkillManifest {
    pub name: String,
    pub target_isa: String,
    pub peripheral_deps: Vec<String>,
}

pub fn init_vault() -> Result<(), String> {
    let path = Path::new(VAULT_DIR);
    if !path.exists() {
        info!("Initializing Local Tensor Vault at {:?}", path);
        fs::create_dir_all(path).map_err(|e| format!("Failed to create vault dir: {}", e))?;
    }
    Ok(())
}

pub fn list_skills() -> Result<Vec<String>, String> {
    let path = Path::new(VAULT_DIR);
    if !path.exists() {
        return Ok(vec![]);
    }

    let mut skills = Vec::new();
    let entries = fs::read_dir(path).map_err(|e| e.to_string())?;

    for entry in entries.flatten() {
        if let Ok(file_type) = entry.file_type() {
            if file_type.is_dir() {
                if let Ok(name) = entry.file_name().into_string() {
                    skills.push(name);
                }
            }
        }
    }

    Ok(skills)
}
