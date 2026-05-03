//! TensorCollapse Orchestrator Entrypoint
//! Bootstraps the Axum server and the TCL evaluation context.

mod server;
mod tcl;
mod orchestrator;

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt::init();
    tracing::info!("Starting TensorCollapse Orchestrator...");

    server::start_server().await;
}
