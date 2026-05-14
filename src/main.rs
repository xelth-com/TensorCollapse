//! TensorCollapse Orchestrator Entrypoint
//! Bootstraps the Axum server and the TCL evaluation context.

mod server;
mod tcl;
mod orchestrator;
mod fingerprint;
mod storage;
mod compose;
mod lower;
mod compile;

use tokio::process::Command;
use std::env;

/// Checks for required external dependencies to assist in debugging deployment.
async fn check_environment() {
    if Command::new("qemu-system-riscv32").arg("--version").output().await.is_err() {
        tracing::warn!("qemu-system-riscv32 not found on PATH. The 'Verify' step will fail.");
    }

    let python_bin = lower::get_python_bin();
    if Command::new(&python_bin).arg("--version").output().await.is_err() {
        tracing::warn!("'{}' not found on PATH. The 'Lower' step will fail. (Override with TC_PYTHON_BIN)", python_bin);
    }

    let esptool_bin = env::var("TC_ESPTOOL_BIN").unwrap_or_else(|_| "esptool.py".to_string());
    if Command::new(&esptool_bin).arg("version").output().await.is_err() {
        tracing::warn!("'{}' not found on PATH. The 'Flash' step will fail. (Override with TC_ESPTOOL_BIN)", esptool_bin);
    }
}

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt::init();
    tracing::info!("Starting TensorCollapse Orchestrator...");

    check_environment().await;

    let vault_dir = storage::get_vault_dir();
    if let Err(e) = storage::init_vault(&vault_dir) {
        tracing::error!("Failed to initialize Tensor Vault: {}", e);
        std::process::exit(1);
    }

    let http_client = reqwest::Client::new();

    server::start_server(vault_dir, http_client).await;
}
