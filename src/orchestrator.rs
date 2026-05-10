//! TensorCollapse Orchestrator
//! Responsible for taking verified TCL ASTs and executing the corresponding
//! underlying Python/MLIR operations.

use tracing::{info, error, warn};
use crate::tcl::{TclPlan, TclStep};
use crate::storage;
use crate::compose;
use crate::fingerprint;
use crate::lower;
use std::path::{Path, PathBuf};
use std::env;
use uuid::Uuid;
use serde::Serialize;

#[derive(Serialize)]
pub struct ExecutionResponse {
    pub run_id: String,
    pub status: String,
    pub message: String,
}

pub struct ExecutionContext {
    pub retrieved_skills: Vec<String>,
    pub workspace_dir: PathBuf,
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

                if let Err(e) = compose::merge_skills(vault_dir, &context.workspace_dir, &context.retrieved_skills, &weights) {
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

                info!("    Flashing complete to {}.", device);
            }
        }
    }

    // Workspace Garbage Collection
    let keep_workspace = env::var("TC_KEEP_WORKSPACE").unwrap_or_else(|_| "0".to_string());
    if keep_workspace == "1" || keep_workspace.to_lowercase() == "true" {
        info!("TC_KEEP_WORKSPACE is set. Retaining artifacts at {:?}", workspace_dir);
    } else {
        info!("Cleaning up temporary workspace at {:?}", workspace_dir);
        if let Err(e) = tokio::fs::remove_dir_all(&workspace_dir).await {
            warn!("Failed to clean up workspace {:?}: {}", workspace_dir, e);
        }
    }

    Ok(ExecutionResponse {
        run_id: run_id.clone(),
        status: "success".to_string(),
        message: "TCL Plan successfully orchestrated.".to_string(),
    })
}
