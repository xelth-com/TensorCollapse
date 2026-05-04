//! Local Tensor Vault
//! Manages the filesystem layout for `.safetensors`, fingerprints, and manifests.
//! Forms the retrieval base for the Tensor Cloud.

use std::fs;
use std::path::PathBuf;
use std::env;
use tracing::{info, warn};
use serde::{Serialize, Deserialize};

const VAULT_DIR: &str = "tensor_cloud/skills";

#[derive(Debug, Serialize, Deserialize)]
pub struct SkillManifest {
    pub name: String,
    pub target_isa: String,
    pub peripheral_deps: Vec<String>,
}

pub fn validate_skill_name(name: &str) -> Result<(), String> {
    if name.is_empty() {
        return Err("Skill name cannot be empty".to_string());
    }
    if !name.chars().all(|c| c.is_alphanumeric() || c == '_' || c == '-') {
        return Err(format!("Invalid skill name '{}'. Only alphanumeric, '_', and '-' are allowed.", name));
    }
    Ok(())
}

pub fn get_vault_dir() -> PathBuf {
    PathBuf::from(env::var("TC_VAULT_DIR").unwrap_or_else(|_| VAULT_DIR.to_string()))
}

pub fn init_vault() -> Result<(), String> {
    let path = get_vault_dir();
    if !path.exists() {
        info!("Initializing Local Tensor Vault at {:?}", path);
        fs::create_dir_all(&path).map_err(|e| format!("Failed to create vault dir: {}", e))?;
    } else {
        let meta = fs::metadata(&path).map_err(|e| format!("Failed to read vault metadata: {}", e))?;
        if !meta.is_dir() {
            return Err(format!("Vault path {:?} exists but is not a directory", path));
        }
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
    validate_skill_name(skill_name)?;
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
    validate_skill_name(skill_name)?;
    let path = get_vault_dir().join(skill_name).join("manifest.toml");

    let content = fs::read_to_string(&path)
        .map_err(|e| format!("Failed to read manifest for '{}': {}", skill_name, e))?;

    let manifest: SkillManifest = toml::from_str(&content)
        .map_err(|e| format!("TOML parsing error in '{}': {}", skill_name, e))?;

    Ok(manifest)
}

pub fn get_weights_path(skill_name: &str) -> Result<PathBuf, String> {
    validate_skill_name(skill_name)?;
    let path = get_vault_dir().join(skill_name).join("delta.safetensors");
    Ok(path)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_validate_skill_name() {
        assert!(validate_skill_name("valid_name-123").is_ok());
        assert!(validate_skill_name("timer-isr_v2").is_ok());

        assert!(validate_skill_name("invalid name").is_err(), "Spaces should be rejected");
        assert!(validate_skill_name("../escaped").is_err(), "Directory traversal should be rejected");
        assert!(validate_skill_name("/root/skill").is_err(), "Absolute paths should be rejected");
        assert!(validate_skill_name("unicode_🚀").is_err(), "Unicode/Emojis should be rejected");
        assert!(validate_skill_name("").is_err(), "Empty names should be rejected");
    }
}
