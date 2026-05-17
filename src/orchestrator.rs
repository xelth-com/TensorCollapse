//! TensorCollapse Orchestrator
//! Responsible for taking verified TCL ASTs and executing the corresponding
//! underlying Python/MLIR operations.

use tracing::{info, error, warn};
use crate::tcl::{TclPlan, TclStep};
use crate::storage::{self, SkillManifest};
use crate::compose;
use crate::fingerprint;
use crate::lower;
use crate::server::IngestRequest;
use std::path::{Path, PathBuf};
use std::collections::HashMap;
use std::env;
use uuid::Uuid;
use serde::Serialize;
use candle_core::{Tensor, Device};
use crate::server::TelemetryReport;

#[derive(Serialize)]
pub struct ExecutionResponse {
    pub run_id: String,
    pub status: String,
    pub message: String,
}

#[derive(Serialize, Debug)]
pub struct IngestResponse {
    pub skill_name: String,
    pub status: String,
    pub message: String,
}

pub struct ExecutionContext {
    pub retrieved_skills: Vec<String>,
    pub workspace_dir: PathBuf,
}

/// A RAII guard to automatically clean up the execution workspace upon completion or error.
pub struct WorkspaceGuard {
    pub path: PathBuf,
    pub keep: bool,
}

impl Drop for WorkspaceGuard {
    fn drop(&mut self) {
        if !self.keep && self.path.exists() {
            tracing::info!("Cleaning up temporary workspace at {:?}", self.path);
            if let Err(e) = std::fs::remove_dir_all(&self.path) {
                tracing::warn!("Failed to clean up workspace {:?}: {}", self.path, e);
            }
        } else if self.keep {
            tracing::info!("TC_KEEP_WORKSPACE is set. Retaining artifacts at {:?}", self.path);
        }
    }
}

/// Ingests a compiled binary into the Tensor Vault by generating a behavioral fingerprint.
pub async fn ingest_skill(
    req: IngestRequest,
    vault_dir: &Path,
    http_client: &reqwest::Client,
) -> Result<IngestResponse, String> {
    storage::validate_skill_name(&req.name)?;

    let bin_path = Path::new(&req.bin_path);
    if env::var("TC_MOCK_FINGERPRINT").unwrap_or_default() != "1" {
        let meta = std::fs::metadata(bin_path).map_err(|e| format!("Cannot access bin_path: {}", e))?;
        if meta.len() < 16 {
            return Err("Provided binary file is too small to be a valid artifact".to_string());
        }
    }

    info!("Ingesting skill '{}' from binary {:?}", req.name, req.bin_path);

    // 1. Run QEMU to generate trace & semantic embedding
    let fp = match fingerprint::generate_fingerprint(&req.bin_path, http_client).await {
        Ok(f) => f,
        Err(e) => {
            error!("Fingerprint generation failed: {}", e);
            return Err(format!("Fingerprint generation failed: {}", e));
        }
    };

    // 2. Create and save Manifest
    let manifest = SkillManifest {
        name: req.name.clone(),
        target_isa: req.target_isa,
        peripheral_deps: req.peripheral_deps,
        embedding: Some(fp.embedding.clone()),
    };

    storage::save_manifest(vault_dir, &req.name, &manifest)?;

    // 3. Create zero-initialized dummy delta tensors matched to base model's shape
    let device = Device::Cpu;
    let mut tensors = HashMap::new();
    let base_model_path = vault_dir.join("base_model.safetensors");

    if base_model_path.exists() {
        if let Ok(base_tensors) = candle_core::safetensors::load(&base_model_path, &device) {
            info!("Inferring delta shapes from base model and injecting semantic fingerprint...");
            for (k, v) in base_tensors.iter() {
                let elem_count = v.elem_count();
                let mut emb_data = vec![0.0f32; elem_count];

                // Project the semantic embedding into the delta tensor's shape
                for i in 0..elem_count.min(fp.embedding.len()) {
                    // Scale down the embedding so it acts as a gentle delta shift (Task Arithmetic)
                    emb_data[i] = fp.embedding[i] * 0.1;
                }

                if let Ok(delta_tensor) = Tensor::from_vec(emb_data, v.shape().clone(), &device) {
                    tensors.insert(k.clone(), delta_tensor);
                } else {
                    warn!("Failed to create tensor from embedding vector for key '{}'", k);
                }
            }
        }
    }

    if tensors.is_empty() {
        warn!("Base model not found or invalid. Falling back to default (2, 2) dummy tensor.");
        let dummy = Tensor::zeros((2, 2), candle_core::DType::F32, &device).unwrap();
        tensors.insert("layer.weight".to_string(), dummy);
    }

    let delta_path = storage::get_weights_path(vault_dir, &req.name)?;
    candle_core::safetensors::save(&tensors, &delta_path)
        .map_err(|e| format!("Failed to save delta safetensors: {}", e))?;

    info!("Skill '{}' successfully ingested and embedded.", req.name);

    Ok(IngestResponse {
        skill_name: req.name,
        status: "success".to_string(),
        message: "Skill ingested, fingerprinted, and stored successfully.".to_string(),
    })
}

#[derive(Serialize)]
pub struct TelemetryResponse {
    pub status: String,
    pub message: String,
}

/// Records a hardware telemetry report for Fleet Learning.
pub async fn record_telemetry(
    mut report: TelemetryReport,
    vault_dir: &Path,
) -> Result<TelemetryResponse, String> {
    let telemetry_dir = vault_dir.parent().unwrap_or(Path::new(".")).join("telemetry");

    if let Err(e) = tokio::fs::create_dir_all(&telemetry_dir).await {
        error!("Failed to create telemetry directory: {}", e);
        return Err(format!("Failed to create telemetry directory: {}", e));
    }

    // Security: ensure run_id is safe for filenames
    if !report.run_id.chars().all(|c| c.is_alphanumeric() || c == '-' || c == '_') {
        return Err("Invalid run_id format".to_string());
    }

    // Security: Bound the trace log size to 64KB to prevent disk exhaustion.
    // Find the largest char boundary <= max so multi-byte UTF-8 doesn't panic truncate().
    let max_trace_len = 65536;
    if report.trace_log.len() > max_trace_len {
        let mut boundary = max_trace_len;
        while boundary > 0 && !report.trace_log.is_char_boundary(boundary) {
            boundary -= 1;
        }
        report.trace_log.truncate(boundary);
        report.trace_log.push_str("\n...[TRUNCATED]");
    }

    let report_path = telemetry_dir.join(format!("{}_{}.json", report.run_id, Uuid::new_v4()));

    let json_data = serde_json::to_string_pretty(&report).map_err(|e| e.to_string())?;
    tokio::fs::write(&report_path, json_data).await.map_err(|e| format!("Failed to save telemetry: {}", e))?;

    info!("Saved telemetry report to {:?}", report_path);

    Ok(TelemetryResponse {
        status: "success".to_string(),
        message: "Telemetry recorded successfully.".to_string(),
    })
}

/// Retrieves all accumulated telemetry reports for Fleet Learning.
pub async fn get_telemetry(vault_dir: &Path) -> Result<Vec<TelemetryReport>, String> {
    let telemetry_dir = vault_dir.parent().unwrap_or(Path::new(".")).join("telemetry");
    let mut reports = Vec::new();

    if !telemetry_dir.exists() {
        return Ok(reports);
    }

    let mut entries = tokio::fs::read_dir(&telemetry_dir).await.map_err(|e| e.to_string())?;

    while let Ok(Some(entry)) = entries.next_entry().await {
        if entry.path().extension().and_then(|e| e.to_str()) == Some("json") {
            if let Ok(content) = tokio::fs::read_to_string(entry.path()).await {
                if let Ok(report) = serde_json::from_str::<TelemetryReport>(&content) {
                    reports.push(report);
                }
            }
        }
    }

    Ok(reports)
}

pub async fn execute_plan(
    plan: TclPlan,
    vault_dir: &Path,
    http_client: &reqwest::Client,
) -> Result<ExecutionResponse, String> {
    let run_id = Uuid::new_v4().to_string();

    // Create an isolated workspace directory for this execution
    // e.g., if vault_dir is "tensor_cloud/skills", workspace is "tensor_cloud/runs/<uuid>"
    let workspace_dir = vault_dir.parent().unwrap_or(Path::new(".")).join("runs").join(&run_id);

    if let Err(e) = tokio::fs::create_dir_all(&workspace_dir).await {
        let err = format!("Failed to create execution workspace {:?}: {}", workspace_dir, e);
        error!("{}", err);
        return Err(err);
    }

    // Initialize the RAII cleanup guard
    let keep_workspace = env::var("TC_KEEP_WORKSPACE").unwrap_or_else(|_| "0".to_string());
    let _workspace_guard = WorkspaceGuard {
        path: workspace_dir.clone(),
        keep: keep_workspace == "1" || keep_workspace.to_lowercase() == "true",
    };

    info!("Orchestrator executing strongly typed plan (Run ID: {}):", run_id);
    info!("  Intent: {}", plan.intent);
    info!("  Target ISA: {}", plan.target_isa);
    info!("  Steps count: {}", plan.steps.len());
    info!("  Workspace: {:?}", workspace_dir);

    let mut context = ExecutionContext {
        retrieved_skills: Vec::new(),
        workspace_dir: workspace_dir.clone(),
    };

    for (i, step) in plan.steps.iter().enumerate() {
        info!(">>> Step {}: {:?}", i + 1, step);

        match step {
            TclStep::Retrieve { query, k } => {
                let limit = k.unwrap_or(1) as usize;
                info!("    Action: Semantic Search for '{}' (Limit: {})", query, limit);

                match fingerprint::embed_text(query, http_client).await {
                    Ok(query_embedding) => {
                        match storage::search_skills(vault_dir, &query_embedding, limit) {
                            Ok(found_skills) => {
                                if found_skills.is_empty() {
                                    warn!("    No skills matched the query.");
                                } else {
                                    for s in found_skills {
                                        context.retrieved_skills.push(s.clone());
                                        info!("    Retrieved skill added to context: {}", s);
                                    }
                                }
                            }
                            Err(e) => warn!("    Skill search failed: {}", e),
                        }
                    }
                    Err(e) => {
                        warn!("    Failed to embed query '{}': {}", query, e);
                    }
                }
            }
            TclStep::Compose { method } => {
                info!("    Action: Composing latents via method '{}'", method);

                if context.retrieved_skills.is_empty() {
                    warn!("    No skills retrieved in context to compose. Skipping.");
                    continue;
                }

                let weights = vec![1.0; context.retrieved_skills.len()];

                if let Err(e) = compose::merge_skills(vault_dir, &context.workspace_dir, &context.retrieved_skills, &weights, method) {
                    error!("    Composition failed: {}", e);
                    return Err(format!("Composition step failed: {}", e));
                }
            }
            TclStep::Lower => {
                info!("    Action: Passing to Hyperdecoder & MLIR backbone");

                match lower::generate_mlir(&context.workspace_dir).await {
                    Ok(mlir_path) => {
                        info!("    Successfully lowered to MLIR: {:?}", mlir_path);
                    }
                    Err(e) => {
                        error!("    Lowering failed: {}", e);
                        return Err(format!("Lowering step failed: {}", e));
                    }
                }
            }
            TclStep::Verify { on } => {
                info!("    Action: Verifying compiled binary on simulator '{}'", on);

                match crate::compile::compile_to_bin(&context.workspace_dir).await {
                    Ok(bin_path) => {
                        let bin_str = bin_path.to_string_lossy().to_string();
                        match fingerprint::generate_fingerprint(&bin_str, http_client).await {
                            Ok(fp) => {
                                let trace_path = context.workspace_dir.join("verification_trace.json");
                                if let Ok(json) = serde_json::to_string_pretty(&fp) {
                                    if let Err(e) = tokio::fs::write(&trace_path, json).await {
                                        warn!("    Failed to write verification trace: {}", e);
                                    }
                                }
                                info!("    Successfully verified binary. QEMU trace captured and saved.");
                            }
                            Err(e) => {
                                error!("    Verification failed during QEMU execution: {}", e);
                                return Err(format!("Verify step failed: {}", e));
                            }
                        }
                    }
                    Err(e) => {
                        error!("    Verification failed during compilation: {}", e);
                        return Err(format!("Verify step failed: {}", e));
                    }
                }
            }
            TclStep::Flash { device } => {
                info!("    Action: Flashing verified binary to hardware device '{}'", device);

                if !device.chars().all(|c| c.is_alphanumeric() || c == '/' || c == '_' || c == '-') {
                    let err_msg = format!("Invalid device path '{}'. Only alphanumeric, '/', '_', and '-' are allowed.", device);
                    error!("    {}", err_msg);
                    return Err(format!("Flash step failed: {}", err_msg));
                }

                let firmware_path = context.workspace_dir.join("firmware.bin");
                if !firmware_path.exists() {
                    let err_msg = "Firmware binary not found. Did the compilation step fail or was it skipped?";
                    error!("    {}", err_msg);
                    return Err(format!("Flash step failed: {}", err_msg));
                }

                let esptool_bin = env::var("TC_ESPTOOL_BIN").unwrap_or_else(|_| "esptool.py".to_string());
                let chip = env::var("TC_ESPTOOL_CHIP").unwrap_or_else(|_| "esp32c5".to_string());
                info!("    Invoking {} (chip={}) for device {}...", esptool_bin, chip, device);

                let mut cmd = tokio::process::Command::new(&esptool_bin);
                cmd.args(&[
                    "--chip", &chip,
                    "--port", &device,
                    "write_flash",
                    "0x10000",
                    firmware_path.to_str().unwrap()
                ]);

                // Flashing can take time depending on binary size; 60 seconds is a safe upper bound
                match tokio::time::timeout(std::time::Duration::from_secs(60), cmd.output()).await {
                    Ok(Ok(out)) if out.status.success() => {
                        let stdout = String::from_utf8_lossy(&out.stdout);
                        info!("    Flashing complete to {}:\n{}", device, stdout.trim());
                    }
                    Ok(Ok(out)) => {
                        let stderr = String::from_utf8_lossy(&out.stderr);
                        error!("    Flashing failed:\n{}", stderr.trim());
                        return Err(format!("Flash step failed: {} exited with status {}", esptool_bin, out.status));
                    }
                    Ok(Err(e)) => {
                        error!("    Failed to invoke {}: {}", esptool_bin, e);
                        return Err(format!("Flash step failed: {}", e));
                    }
                    Err(_) => {
                        error!("    Flashing timed out after 60 seconds");
                        return Err("Flash step timed out".to_string());
                    }
                }
            }
        }
    }

    // Note: The `_workspace_guard` will automatically clean up the directory
    // when it falls out of scope here (unless TC_KEEP_WORKSPACE is true).

    Ok(ExecutionResponse {
        run_id: run_id.clone(),
        status: "success".to_string(),
        message: "TCL Plan successfully orchestrated.".to_string(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use crate::server::IngestRequest;
    use serial_test::serial;

    #[tokio::test]
    #[serial]
    async fn test_ingest_skill_mocked() {
        let tmp = std::env::temp_dir().join("tc_ingest_test");
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(&tmp).unwrap();

        // Ensure we bypass QEMU
        unsafe { std::env::set_var("TC_MOCK_FINGERPRINT", "1"); }

        let req = IngestRequest {
            name: "test_ingest".to_string(),
            bin_path: "dummy.bin".to_string(),
            target_isa: "rv32imc".to_string(),
            peripheral_deps: vec!["gpio".to_string()],
        };

        let client = reqwest::Client::new();
        let res = ingest_skill(req, &tmp, &client).await;

        assert!(res.is_ok(), "Ingest failed: {:?}", res);

        let manifest_path = tmp.join("test_ingest").join("manifest.toml");
        assert!(manifest_path.exists(), "Manifest should be saved");

        let delta_path = tmp.join("test_ingest").join("delta.safetensors");
        assert!(delta_path.exists(), "Delta safetensors should be saved");

        let _ = fs::remove_dir_all(&tmp);

        // Clean up environment to prevent poisoning other tests
        unsafe { std::env::remove_var("TC_MOCK_FINGERPRINT"); }
    }
}
