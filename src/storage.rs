//! Local Tensor Vault
//! Manages the filesystem layout for `.safetensors`, fingerprints, and manifests.
//! Forms the retrieval base for the Tensor Cloud.

use std::fs;
use std::path::{Path, PathBuf};
use std::env;
use tracing::{info, warn};
use serde::{Serialize, Deserialize};

const VAULT_DIR: &str = "tensor_cloud/skills";

#[derive(Debug, Serialize, Deserialize)]
pub struct SkillManifest {
    pub name: String,
    pub target_isa: String,
    pub peripheral_deps: Vec<String>,
    pub embedding: Option<Vec<f32>>,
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

pub fn init_vault(vault_dir: &Path) -> Result<(), String> {
    if !vault_dir.exists() {
        info!("Initializing Local Tensor Vault at {:?}", vault_dir);
        fs::create_dir_all(vault_dir).map_err(|e| format!("Failed to create vault dir: {}", e))?;
    } else {
        let meta = fs::metadata(vault_dir).map_err(|e| format!("Failed to read vault metadata: {}", e))?;
        if !meta.is_dir() {
            return Err(format!("Vault path {:?} exists but is not a directory", vault_dir));
        }
    }
    Ok(())
}

pub fn list_skills(vault_dir: &Path) -> Result<Vec<String>, String> {
    if !vault_dir.exists() {
        return Ok(vec![]);
    }

    let mut skills = Vec::new();
    let entries = fs::read_dir(vault_dir).map_err(|e| e.to_string())?;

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

pub fn save_manifest(vault_dir: &Path, skill_name: &str, manifest: &SkillManifest) -> Result<(), String> {
    validate_skill_name(skill_name)?;
    let dir = vault_dir.join(skill_name);
    if !dir.exists() {
        fs::create_dir_all(&dir).map_err(|e| format!("Failed to create skill directory: {}", e))?;
    }

    let path = dir.join("manifest.toml");
    let toml_string = toml::to_string(manifest).map_err(|e| format!("TOML serialization error: {}", e))?;

    fs::write(&path, toml_string).map_err(|e| format!("Failed to write manifest: {}", e))?;
    info!("Saved manifest for skill '{}'", skill_name);
    Ok(())
}

pub fn load_manifest(vault_dir: &Path, skill_name: &str) -> Result<SkillManifest, String> {
    validate_skill_name(skill_name)?;
    let path = vault_dir.join(skill_name).join("manifest.toml");

    let content = fs::read_to_string(&path)
        .map_err(|e| format!("Failed to read manifest for '{}': {}", skill_name, e))?;

    let manifest: SkillManifest = toml::from_str(&content)
        .map_err(|e| format!("TOML parsing error in '{}': {}", skill_name, e))?;

    Ok(manifest)
}

pub fn get_weights_path(vault_dir: &Path, skill_name: &str) -> Result<PathBuf, String> {
    validate_skill_name(skill_name)?;
    let path = vault_dir.join(skill_name).join("delta.safetensors");
    Ok(path)
}

/// Calculates cosine similarity between two vectors.
fn cosine_similarity(a: &[f32], b: &[f32]) -> f32 {
    let dot: f32 = a.iter().zip(b.iter()).map(|(x, y)| x * y).sum();
    let norm_a: f32 = a.iter().map(|x| x * x).sum::<f32>().sqrt();
    let norm_b: f32 = b.iter().map(|x| x * x).sum::<f32>().sqrt();
    if norm_a == 0.0 || norm_b == 0.0 {
        return 0.0;
    }
    dot / (norm_a * norm_b)
}

/// Performs semantic search across all skills in the vault, returning the top-k matches.
pub fn search_skills(vault_dir: &Path, query_embedding: &[f32], k: usize) -> Result<Vec<String>, String> {
    let mut scored_skills: Vec<(String, f32)> = Vec::new();
    let entries = fs::read_dir(vault_dir).map_err(|e| e.to_string())?;

    for entry in entries.flatten() {
        if let Ok(file_type) = entry.file_type() {
            if file_type.is_dir() {
                if let Ok(skill_name) = entry.file_name().into_string() {
                    if let Ok(manifest) = load_manifest(vault_dir, &skill_name) {
                        if let Some(emb) = manifest.embedding {
                            let score = cosine_similarity(query_embedding, &emb);
                            // Safety guard against NaN or Inf values corrupting the sort
                            if score.is_finite() {
                                scored_skills.push((skill_name, score));
                            } else {
                                warn!("Invalid cosine similarity score ({}) for skill '{}'", score, skill_name);
                            }
                        }
                    }
                }
            }
        }
    }

    scored_skills.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap_or(std::cmp::Ordering::Equal));
    Ok(scored_skills.into_iter().take(k).map(|(name, _)| name).collect())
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
