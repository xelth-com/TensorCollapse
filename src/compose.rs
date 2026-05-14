//! Task Arithmetic and Latent Composition
//! Implements tensor math over `.safetensors` weight deltas via Candle.

use candle_core::{Device, Tensor};
use std::collections::HashMap;
use std::path::Path;
use tracing::{info, warn};
use crate::storage;

/// Merges multiple skill weight deltas using the requested method.
pub fn merge_skills(vault_dir: &Path, workspace_dir: &Path, skill_names: &[String], weights: &[f32], method: &str) -> Result<(), String> {
    info!("Starting latent composition (Method: '{}') for skills: {:?}", method, skill_names);

    let is_ties = method.to_lowercase() == "ties";
    if is_ties {
        info!("TIES-Merging requested. Sign-consensus masking will be applied.");
    }

    if skill_names.len() != weights.len() {
        return Err("Mismatched skill names and weights count".to_string());
    }

    let device = Device::Cpu;
    let base_path = vault_dir.join("base_model.safetensors");

    let base_tensors: HashMap<String, Tensor> = match candle_core::safetensors::load(&base_path, &device) {
        Ok(t) => {
            info!("Successfully loaded base tensor from {:?}", base_path);
            t
        }
        Err(e) => {
            warn!("Base tensor not found at {:?} ({}). Mocking empty base and proceeding.", base_path, e);
            HashMap::new()
        }
    };

    let mut loaded_deltas: Vec<HashMap<String, Tensor>> = Vec::new();
    for (i, skill) in skill_names.iter().enumerate() {
        let delta_path = storage::get_weights_path(vault_dir, skill)?;

        if !delta_path.exists() {
            warn!("Delta path does not exist for skill '{}', skipping: {:?}", skill, delta_path);
            continue;
        }

        match candle_core::safetensors::load(&delta_path, &device) {
            Ok(delta_tensors) => {
                info!("Loaded delta tensor for skill '{}'. Applying weight: {}", skill, weights[i]);
                loaded_deltas.push(delta_tensors);
            }
            Err(e) => {
                warn!("Failed to load delta safetensor for skill '{}': {}", skill, e);
            }
        }
    }

    if base_tensors.is_empty() && loaded_deltas.is_empty() {
        info!("No real tensors loaded. Skipping math operations.");
        return Ok(());
    }

    info!("Executing Tensor Math");
    let mut merged_tensors: HashMap<String, Tensor> = HashMap::new();

    // 1. Gather all unique keys across base and all deltas
    let mut all_keys = std::collections::HashSet::new();
    for k in base_tensors.keys() {
        all_keys.insert(k.clone());
    }
    for delta_map in &loaded_deltas {
        for k in delta_map.keys() {
            all_keys.insert(k.clone());
        }
    }

    // 2. Process each key
    for name in all_keys {
        let base_opt = base_tensors.get(&name);

        // Find the shape from the base tensor or the first delta that has it
        let shape_and_type = base_opt
            .map(|t| (t.shape().clone(), t.dtype()))
            .or_else(|| {
                loaded_deltas.iter().find_map(|d| d.get(&name).map(|t| (t.shape().clone(), t.dtype())))
            });

        if shape_and_type.is_none() {
            continue;
        }
        let (shape, _dtype) = shape_and_type.unwrap();

        // Extract raw f32 vectors to perform operations (Fallback for limited Candle masking support)
        let num_elements = shape.elem_count();
        let mut delta_vectors: Vec<Vec<f32>> = Vec::new();
        let mut active_weights: Vec<f32> = Vec::new();

        for (idx, delta_map) in loaded_deltas.iter().enumerate() {
            if let Some(delta_tensor) = delta_map.get(&name) {
                if shape != *delta_tensor.shape() {
                    warn!("Shape mismatch for tensor '{}' in delta {}. Skipping.", name, idx);
                    continue;
                }

                let flat_vals = delta_tensor.flatten_all().map_err(|e| e.to_string())?
                    .to_vec1::<f32>().map_err(|e| e.to_string())?;
                delta_vectors.push(flat_vals);
                active_weights.push(weights[idx]);
            }
        }

        let mut accumulated_vec = vec![0.0f32; num_elements];

        if is_ties && !delta_vectors.is_empty() {
            // TIES-Merging Step 1: Density Trim (Top K% magnitude)
            let trim_ratio_str = std::env::var("TC_TIES_TRIM_RATIO").unwrap_or_else(|_| "0.2".to_string());
            let trim_ratio = match trim_ratio_str.parse::<f32>() {
                Ok(v) if !v.is_nan() => {
                    let clamped = v.clamp(0.0, 1.0);
                    if clamped != v {
                        warn!("TC_TIES_TRIM_RATIO ({}) out of bounds. Clamped to {}", v, clamped);
                    }
                    clamped
                }
                _ => {
                    warn!("Invalid TC_TIES_TRIM_RATIO ('{}'). Falling back to 0.2", trim_ratio_str);
                    0.2
                }
            };

            let keep_count = ((num_elements as f32) * trim_ratio).max(1.0) as usize;

            if keep_count < num_elements {
                for delta_vec in delta_vectors.iter_mut() {
                    let mut mags: Vec<f32> = delta_vec.iter().map(|x| x.abs()).collect();
                    // Sort descending
                    mags.sort_by(|a, b| b.partial_cmp(a).unwrap_or(std::cmp::Ordering::Equal));
                    let threshold = mags[keep_count - 1];

                    for val in delta_vec.iter_mut() {
                        if val.abs() < threshold {
                            *val = 0.0;
                        }
                    }
                }
            }

            // TIES-Merging Step 2 & 3: Sign Consensus & Disjoint Merge
            for j in 0..num_elements {
                // Elect consensus sign by summing pruned deltas
                let mut sign_sum = 0.0f32;
                for delta_vec in &delta_vectors {
                    sign_sum += delta_vec[j];
                }
                let consensus_sign = if sign_sum >= 0.0 { 1.0f32 } else { -1.0f32 };

                // Disjoint merge: Mask out deltas that disagree with consensus sign
                let mut merged_val = 0.0f32;
                for (d_idx, delta_vec) in delta_vectors.iter().enumerate() {
                    let val = delta_vec[j];
                    let val_sign = if val >= 0.0 { 1.0f32 } else { -1.0f32 };

                    if val_sign == consensus_sign || val == 0.0 {
                        merged_val += val * active_weights[d_idx];
                    }
                }
                accumulated_vec[j] = merged_val;
            }
        } else {
            // Linear Task Arithmetic (Weighted Sum)
            for j in 0..num_elements {
                let mut merged_val = 0.0f32;
                for (d_idx, delta_vec) in delta_vectors.iter().enumerate() {
                    merged_val += delta_vec[j] * active_weights[d_idx];
                }
                accumulated_vec[j] = merged_val;
            }
        }

        let accumulated_delta = Tensor::from_vec(accumulated_vec, shape.clone(), &device)
            .map_err(|e| e.to_string())?;

        let final_tensor = if let Some(base_tensor) = base_opt {
            base_tensor.add(&accumulated_delta).map_err(|e| e.to_string())?
        } else {
            accumulated_delta
        };

        merged_tensors.insert(name.clone(), final_tensor);
    }

    let output_path = workspace_dir.join("composite_output.safetensors");
    info!("Saving composite tensor to {:?}", output_path);

    if !merged_tensors.is_empty() {
        candle_core::safetensors::save(&merged_tensors, &output_path)
            .map_err(|e| format!("Failed to save composite safetensors: {}", e))?;
        info!("Latent composition complete and artifact saved. Ready for MLIR lowering.");
    } else {
        warn!("Merged tensors hashmap is empty. Nothing to save.");
    }

    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn test_merge_skills_weighted_sum() {
        let tmp = std::env::temp_dir().join("tc_compose_linear_test");
        let workspace = tmp.join("workspace");
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(&tmp).unwrap();
        fs::create_dir_all(&workspace).unwrap();

        let device = Device::Cpu;

        let base = Tensor::from_vec(vec![1.0f32, 1.0, 1.0, 1.0], (2, 2), &device).unwrap();
        let mut base_map = HashMap::new();
        base_map.insert("layer.weight".to_string(), base);
        candle_core::safetensors::save(&base_map, tmp.join("base_model.safetensors")).unwrap();

        let delta = Tensor::from_vec(vec![0.5f32, 0.5, 0.5, 0.5], (2, 2), &device).unwrap();
        let mut delta_map = HashMap::new();
        delta_map.insert("layer.weight".to_string(), delta);
        let skill_dir = tmp.join("test_skill");
        fs::create_dir_all(&skill_dir).unwrap();
        candle_core::safetensors::save(&delta_map, skill_dir.join("delta.safetensors")).unwrap();

        merge_skills(&tmp, &workspace, &["test_skill".to_string()], &[2.0], "linear").expect("merge should succeed");

        let composite = candle_core::safetensors::load(
            workspace.join("composite_output.safetensors"),
            &device,
        )
        .expect("composite should load");

        let result = composite.get("layer.weight").expect("layer.weight present");
        let values: Vec<f32> = result.flatten_all().unwrap().to_vec1().unwrap();

        for v in &values {
            assert!((v - 2.0).abs() < 1e-6, "expected 2.0, got {}", v);
        }

        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn test_merge_skills_ties_consensus() {
        let tmp = std::env::temp_dir().join("tc_compose_ties_test");
        let workspace = tmp.join("workspace");
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(&tmp).unwrap();
        fs::create_dir_all(&workspace).unwrap();

        let device = Device::Cpu;

        let base = Tensor::from_vec(vec![1.0f32, 1.0, 1.0, 1.0], (2, 2), &device).unwrap();
        let mut base_map = HashMap::new();
        base_map.insert("layer.weight".to_string(), base);
        candle_core::safetensors::save(&base_map, tmp.join("base_model.safetensors")).unwrap();

        // Delta 1 pushes positive
        let delta1 = Tensor::from_vec(vec![0.5f32, 0.5, 0.5, 0.5], (2, 2), &device).unwrap();
        let mut delta1_map = HashMap::new();
        delta1_map.insert("layer.weight".to_string(), delta1);
        let skill1_dir = tmp.join("skill1");
        fs::create_dir_all(&skill1_dir).unwrap();
        candle_core::safetensors::save(&delta1_map, skill1_dir.join("delta.safetensors")).unwrap();

        // Delta 2 pushes strongly negative (should win consensus and mask out Delta 1)
        let delta2 = Tensor::from_vec(vec![-2.0f32, -2.0, -2.0, -2.0], (2, 2), &device).unwrap();
        let mut delta2_map = HashMap::new();
        delta2_map.insert("layer.weight".to_string(), delta2);
        let skill2_dir = tmp.join("skill2");
        fs::create_dir_all(&skill2_dir).unwrap();
        candle_core::safetensors::save(&delta2_map, skill2_dir.join("delta.safetensors")).unwrap();

        merge_skills(&tmp, &workspace, &["skill1".to_string(), "skill2".to_string()], &[1.0, 1.0], "ties").expect("merge should succeed");

        let composite = candle_core::safetensors::load(
            workspace.join("composite_output.safetensors"),
            &device,
        ).unwrap();

        let result = composite.get("layer.weight").unwrap();
        let values: Vec<f32> = result.flatten_all().unwrap().to_vec1().unwrap();

        // Consensus sign is negative (-2.0 + 0.5 = -1.5 < 0).
        // Delta 1 (positive) is masked out.
        // Base (1.0) + Delta2 (-2.0) = -1.0.
        for v in &values {
            assert!((v - (-1.0)).abs() < 1e-6, "expected -1.0 due to TIES masking, got {}", v);
        }

        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn test_merge_skills_shape_mismatch() {
        let tmp = std::env::temp_dir().join("tc_compose_shape_test");
        let workspace = tmp.join("workspace");
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(&tmp).unwrap();
        fs::create_dir_all(&workspace).unwrap();

        let device = Device::Cpu;

        // Base is (2, 2)
        let base = Tensor::from_vec(vec![1.0f32, 1.0, 1.0, 1.0], (2, 2), &device).unwrap();
        let mut base_map = HashMap::new();
        base_map.insert("layer.weight".to_string(), base);
        candle_core::safetensors::save(&base_map, tmp.join("base_model.safetensors")).unwrap();

        // Delta is (1, 3) - SHAPE MISMATCH
        let delta = Tensor::from_vec(vec![0.5f32, 0.5, 0.5], (1, 3), &device).unwrap();
        let mut delta_map = HashMap::new();
        delta_map.insert("layer.weight".to_string(), delta);
        let skill_dir = tmp.join("test_skill_mismatch");
        fs::create_dir_all(&skill_dir).unwrap();
        candle_core::safetensors::save(&delta_map, skill_dir.join("delta.safetensors")).unwrap();

        // Should succeed but skip the delta, resulting in just the base tensor
        merge_skills(&tmp, &workspace, &["test_skill_mismatch".to_string()], &[2.0], "linear").expect("merge should succeed");

        let composite = candle_core::safetensors::load(
            workspace.join("composite_output.safetensors"),
            &device,
        ).expect("composite should load");

        let result = composite.get("layer.weight").expect("layer.weight present");
        let values: Vec<f32> = result.flatten_all().unwrap().to_vec1().unwrap();

        // Since the delta was rejected due to shape mismatch, it should be purely the base values (1.0)
        for v in &values {
            assert!((v - 1.0).abs() < 1e-6, "expected 1.0 due to shape mismatch skip, got {}", v);
        }

        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn test_merge_skills_non_square() {
        let tmp = std::env::temp_dir().join("tc_compose_non_square_test");
        let workspace = tmp.join("workspace");
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(&tmp).unwrap();
        fs::create_dir_all(&workspace).unwrap();

        let device = Device::Cpu;

        // Base is (1, 4)
        let base = Tensor::from_vec(vec![1.0f32, 2.0, 3.0, 4.0], (1, 4), &device).unwrap();
        let mut base_map = HashMap::new();
        base_map.insert("layer.weight".to_string(), base);
        candle_core::safetensors::save(&base_map, tmp.join("base_model.safetensors")).unwrap();

        // Delta is (1, 4)
        let delta = Tensor::from_vec(vec![0.1f32, 0.2, 0.3, 0.4], (1, 4), &device).unwrap();
        let mut delta_map = HashMap::new();
        delta_map.insert("layer.weight".to_string(), delta);
        let skill_dir = tmp.join("test_skill_rect");
        fs::create_dir_all(&skill_dir).unwrap();
        candle_core::safetensors::save(&delta_map, skill_dir.join("delta.safetensors")).unwrap();

        merge_skills(&tmp, &workspace, &["test_skill_rect".to_string()], &[1.0], "linear").expect("merge should succeed");

        let composite = candle_core::safetensors::load(
            workspace.join("composite_output.safetensors"),
            &device,
        ).expect("composite should load");

        let result = composite.get("layer.weight").expect("layer.weight present");
        let values: Vec<f32> = result.flatten_all().unwrap().to_vec1().unwrap();

        assert!((values[0] - 1.1).abs() < 1e-6);
        assert!((values[1] - 2.2).abs() < 1e-6);
        assert!((values[2] - 3.3).abs() < 1e-6);
        assert!((values[3] - 4.4).abs() < 1e-6);

        let _ = fs::remove_dir_all(&tmp);
    }
}
