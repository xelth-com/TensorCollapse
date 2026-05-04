//! TensorCollapse Orchestrator
//! Responsible for taking verified TCL ASTs and executing the corresponding
//! underlying Python/MLIR operations.

use tracing::{info, error};
use crate::tcl::{TclPlan, TclStep};
use crate::storage;
use crate::compose;

pub async fn execute_plan(plan: TclPlan) -> Result<String, String> {
    info!("Orchestrator executing strongly typed plan:");
    info!("  Intent: {}", plan.intent);
    info!("  Target ISA: {}", plan.target_isa);
    info!("  Steps count: {}", plan.steps.len());

    for (i, step) in plan.steps.iter().enumerate() {
        info!(">>> Step {}: {:?}", i + 1, step);

        match step {
            TclStep::Retrieve { query, k } => {
                info!("    Action: Querying Tensor Vault for '{}' (Limit: {:?})", query, k);
                let local_skills = storage::list_skills()?;
                info!("    Available local skills: {:?}", local_skills);
            }
            TclStep::Compose { method } => {
                info!("    Action: Composing latents via method '{}'", method);

                let base_path = storage::get_vault_dir().join("base_model.safetensors");
                let mock_delta = storage::get_weights_path("mock_skill").unwrap_or_default();

                if let Err(e) = compose::merge_skills(&base_path, &[&mock_delta], &[1.0]) {
                    error!("    Composition failed: {}", e);
                    return Err(format!("Composition step failed: {}", e));
                }
            }
            TclStep::Lower => {
                info!("    Action: Passing to Hyperdecoder & MLIR backbone");
            }
        }
    }

    Ok("TCL Plan successfully orchestrated.".to_string())
}
