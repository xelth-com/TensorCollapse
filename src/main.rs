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

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt::init();
    tracing::info!("Starting TensorCollapse Orchestrator...");

    let vault_dir = storage::get_vault_dir();
    if let Err(e) = storage::init_vault(&vault_dir) {
        tracing::error!("Failed to initialize Tensor Vault: {}", e);
        std::process::exit(1);
    }

    let http_client = reqwest::Client::new();

    server::start_server(vault_dir, http_client).await;
}
