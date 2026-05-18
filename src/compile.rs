//! MLIR to RISC-V Binary Compilation Stub
//! Simulates the LLVM backend that translates Behavioral IR into a safe .bin

use std::path::{Path, PathBuf};
use tokio::process::Command;
use tracing::{info, error};

/// Simulates compilation of MLIR into a raw RISC-V binary by shelling out to our mock LLVM script.
pub async fn compile_to_bin(workspace_dir: &Path) -> Result<PathBuf, String> {
    let input_mlir = workspace_dir.join("behavioral_ir.mlir");
    let output_bin = workspace_dir.join("firmware.bin");

    if !input_mlir.exists() {
        return Err(format!("Cannot compile to binary: MLIR not found at {:?}", input_mlir));
    }

    info!("Compiling MLIR to binary: {:?}", input_mlir);

    let script_path = Path::new("scripts/compile_backend.py");
    if !script_path.exists() {
        return Err("Compile backend script not found at scripts/compile_backend.py".to_string());
    }

    let python_bin = crate::lower::get_python_bin();

    let output = Command::new(&python_bin)
        .arg(script_path)
        .arg("--input")
        .arg(&input_mlir)
        .arg("--output")
        .arg(&output_bin)
        .output()
        .await
        .map_err(|e| format!("Failed to execute python3: {}", e))?;

    if output.status.success() {
        let stdout = String::from_utf8_lossy(&output.stdout);
        info!("Compiler Backend output:\n{}", stdout.trim());
        info!("Successfully compiled MLIR to {:?}", output_bin);
        Ok(output_bin)
    } else {
        let stderr = String::from_utf8_lossy(&output.stderr);
        error!("Compiler Backend failed:\n{}", stderr.trim());
        Err(format!("Compilation exited with status {}", output.status))
    }
}
