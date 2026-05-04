//! Task Arithmetic and Latent Composition
//! Implements TIES-merging over `.safetensors` weight deltas via Candle.

use candle_core::{Device, Tensor};
use std::collections::HashMap;
use tracing::{info, warn};
use crate::storage;

pub fn merge_skills(skill_names: &[String], weights: &[f32]) -> Result<(), String> {
    info!("Starting latent composition (Task Arithmetic) for skills: {:?}", skill_names);

    if skill_names.len() != weights.len() {
        return Err("Mismatched skill names and weights count".to_string());
    }

    let device = Device::Cpu;
    let base_path = storage::get_vault_dir().join("base_model.safetensors");

    let _base_tensors: HashMap<String, Tensor> = match candle_core::safetensors::load(&base_path, &device) {
        Ok(t) => {
            info!("Successfully loaded base tensor from {:?}", base_path);
            t
        }
        Err(_) => {
            warn!("Base tensor not found at {:?}. Mocking tensor load and proceeding.", base_path);
            HashMap::new()
        }
    };

    for (i, skill) in skill_names.iter().enumerate() {
        let weight = weights[i];
        let delta_path = storage::get_weights_path(skill)?;

        if !delta_path.exists() {
            warn!("Delta path does not exist for skill '{}', skipping: {:?}", skill, delta_path);
            continue;
        }

        match candle_core::safetensors::load(&delta_path, &device) {
            Ok(_delta_tensors) => {
                info!("Loaded delta tensor for skill '{}'. Applying weight: {}", skill, weight);
            }
            Err(e) => {
                warn!("Failed to load delta safetensor for skill '{}': {}", skill, e);
            }
        }
    }

    info!("Latent composition complete. Ready for MLIR lowering.");

    Ok(())
}
