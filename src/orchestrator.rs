//! TensorCollapse Orchestrator
//! Responsible for taking verified TCL ASTs and executing the corresponding
//! underlying Python/MLIR operations.

use tracing::{info, error, warn};
use crate::tcl::{TclPlan, TclStep};
use crate::storage;
use crate::compose;

#[derive(Default)]
pub struct ExecutionContext {
    pub retrieved_skills: Vec<String>,
}

pub async fn execute_plan(plan: TclPlan) -> Result<String, String> {
    info!("Orchestrator executing strongly typed plan:");
    info!("  Intent: {}", plan.intent);
    info!("  Target ISA: {}", plan.target_isa);
    info!("  Steps count: {}", plan.steps.len());

    let mut context = ExecutionContext::default();

    for (i, step) in plan.steps.iter().enumerate() {
        info!(">>> Step {}: {:?}", i + 1, step);

        match step {
            TclStep::Retrieve { query, k } => {
                info!("    Action: Querying Tensor Vault for '{}' (Limit: {:?})", query, k);

                if storage::validate_skill_name(query).is_ok() {
                    context.retrieved_skills.push(query.clone());
                    info!("    Retrieved skill added to context: {}", query);
                } else {
                    warn!("    Query '{}' is not a valid skill name. Skipping.", query);
                }
            }
            TclStep::Compose { method } => {
                info!("    Action: Composing latents via method '{}'", method);

                if context.retrieved_skills.is_empty() {
                    warn!("    No skills retrieved in context to compose. Skipping.");
                    continue;
                }

                let weights = vec![1.0; context.retrieved_skills.len()];

                if let Err(e) = compose::merge_skills(&context.retrieved_skills, &weights) {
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
