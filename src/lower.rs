//! Lowering Pipeline (Hyperdecoder & MLIR)
//! Shells out to the external Python Hyperdecoder to translate
//! composed latent tensors into executable Behavioral IR.

use tokio::process::Command;
use tracing::{info, error};
use std::path::{Path, PathBuf};

/// Invokes the Python Hyperdecoder to translate the composite safetensors into MLIR.
pub async fn generate_mlir(workspace_dir: &Path) -> Result<PathBuf, String> {
    let input_tensor = workspace_dir.join("composite_output.safetensors");
    let output_mlir = workspace_dir.join("behavioral_ir.mlir");

    if !input_tensor.exists() {
        return Err(format!("Cannot lower to MLIR: composite tensor not found at {:?}", input_tensor));
    }

    info!("Invoking Hyperdecoder on {:?}", input_tensor);

    // We assume the script is run from the project root.
    let script_path = Path::new("scripts/hyperdecoder.py");
    if !script_path.exists() {
        return Err("Hyperdecoder script not found at scripts/hyperdecoder.py".to_string());
    }

    let output = Command::new("python3")
        .arg(script_path)
        .arg("--input")
        .arg(&input_tensor)
        .arg("--output")
        .arg(&output_mlir)
        .output()
        .await
        .map_err(|e| format!("Failed to execute python3: {}", e))?;

    if output.status.success() {
        let stdout = String::from_utf8_lossy(&output.stdout);
        info!("Hyperdecoder output:\n{}", stdout.trim());
        info!("Successfully generated MLIR at {:?}", output_mlir);
        Ok(output_mlir)
    } else {
        let stderr = String::from_utf8_lossy(&output.stderr);
        error!("Hyperdecoder failed:\n{}", stderr.trim());
        Err(format!("Hyperdecoder exited with status {}", output.status))
    }
}
