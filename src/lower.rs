//! Lowering Pipeline (Hyperdecoder & MLIR)
//! Now delegates to the persistent PyTorch FastAPI daemon for instant execution.

use tokio::fs;
use tracing::{info, error};
use std::path::{Path, PathBuf};
use serde::Serialize;

#[derive(Serialize)]
struct DecodeRequest {
    input_path: String,
}

/// Intelligently resolves the Python executable name (Kept for backward compat with other scripts).
pub fn get_python_bin() -> String {
    if let Ok(val) = std::env::var("TC_PYTHON_BIN") {
        return val;
    }
    if std::process::Command::new("python3").arg("--version").output().is_ok() {
        "python3".to_string()
    } else {
        "python".to_string()
    }
}

/// Sends the composite safetensors to the local Hyperdecoder daemon.
pub async fn generate_mlir(workspace_dir: &Path) -> Result<PathBuf, String> {
    let input_tensor = workspace_dir.join("composite_output.safetensors");
    let output_mlir = workspace_dir.join("behavioral_ir.mlir");

    if !input_tensor.exists() {
        return Err(format!("Cannot lower: composite tensor not found at {:?}", input_tensor));
    }

    info!("Requesting MLIR generation from Hyperdecoder Daemon...");

    let client = reqwest::Client::new();
    let req_body = DecodeRequest {
        input_path: input_tensor.to_string_lossy().to_string(),
    };

    // The daemon is hardcoded to port 8000 for now.
    let res = client.post("http://127.0.0.1:8000/decode")
        .json(&req_body)
        .send()
        .await
        .map_err(|e| format!("Failed to connect to Hyperdecoder Daemon (Is it running?): {}", e))?;

    if !res.status().is_success() {
        let err_msg = res.text().await.unwrap_or_default();
        error!("Hyperdecoder HTTP Error: {}", err_msg);
        return Err(format!("Hyperdecoder HTTP Error: {}", err_msg));
    }

    let mlir_content = res.text().await.map_err(|e| format!("Failed to read MLIR response: {}", e))?;

    fs::write(&output_mlir, mlir_content).await.map_err(|e| format!("Failed to write MLIR file: {}", e))?;

    info!("Successfully received neural-driven MLIR at {:?}", output_mlir);
    Ok(output_mlir)
}
