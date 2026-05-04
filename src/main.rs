//! TensorCollapse Orchestrator Entrypoint
//! Bootstraps the Axum server and the TCL evaluation context.

mod server;
mod tcl;
mod orchestrator;
mod fingerprint;
mod storage;
mod compose;

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt::init();
    tracing::info!("Starting TensorCollapse Orchestrator...");

    if let Err(e) = storage::init_vault() {
        tracing::error!("Failed to initialize Tensor Vault: {}", e);
        std::process::exit(1);
    }

    server::start_server().await;
}
