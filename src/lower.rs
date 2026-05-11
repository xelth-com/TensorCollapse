//! Lowering Pipeline (Hyperdecoder & MLIR)
//! Shells out to the external Python Hyperdecoder to translate
//! composed latent tensors into executable Behavioral IR.

use tokio::process::Command;
use tokio::time::{timeout, Duration};
use tracing::{info, error};
use std::path::{Path, PathBuf};
use std::env;

/// Intelligently resolves the Python executable name.
pub fn get_python_bin() -> String {
    if let Ok(val) = env::var("TC_PYTHON_BIN") {
        return val;
    }

    // Fallback logic for Windows where `python3` might not exist but `python` does.
    if std::process::Command::new("python3").arg("--version").output().is_ok() {
        "python3".to_string()
    } else {
        "python".to_string()
    }
}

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

    let python_bin = get_python_bin();

    let mut cmd = Command::new(&python_bin);
    cmd.arg(script_path)
        .arg("--input")
        .arg(&input_tensor)
        .arg("--output")
        .arg(&output_mlir);

    // Apply a 60-second timeout to the hyperdecoder execution
    let execution_result = timeout(Duration::from_secs(60), cmd.output()).await;

    let output = match execution_result {
        Ok(Ok(out)) => out,
        Ok(Err(e)) => {
            return Err(format!("Failed to execute '{}': {}", python_bin, e));
        }
        Err(_) => {
            error!("Hyperdecoder execution timed out after 60 seconds");
            return Err("Hyperdecoder execution timed out".to_string());
        }
    };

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
