//! HTTP API Layer for TensorCollapse
//! Exposes endpoints for the LLM to submit TCL (TensorCollapse Language) plans.

use axum::{
    routing::post,
    Router,
    response::IntoResponse,
    http::StatusCode,
    body::Bytes,
};
use tokio::net::TcpListener;
use tracing::{info, error};
use std::env;

use crate::tcl;
use crate::orchestrator;

pub async fn start_server() {
    let app = Router::new()
        .route("/execute", post(execute_tcl_handler));

    let bind_addr = env::var("TC_BIND_ADDR").unwrap_or_else(|_| "0.0.0.0:3000".to_string());

    match TcpListener::bind(&bind_addr).await {
        Ok(listener) => {
            info!("Server listening on {}", listener.local_addr().unwrap());
            axum::serve(listener, app).await.unwrap();
        }
        Err(e) => {
            error!("Failed to bind to {}: {}", bind_addr, e);
            std::process::exit(1);
        }
    }
}

async fn execute_tcl_handler(body: Bytes) -> impl IntoResponse {
    let tcl_script = match String::from_utf8(body.to_vec()) {
        Ok(s) => s,
        Err(_) => return (StatusCode::BAD_REQUEST, "Invalid UTF-8".to_string()),
    };

    info!("Received TCL plan for execution:\n{}", tcl_script);

    let plan = match tcl::parse_tcl(&tcl_script) {
        Ok(p) => p,
        Err(e) => {
            error!("TCL Parsing Error: {}", e);
            return (StatusCode::BAD_REQUEST, format!("Parse error: {}", e));
        }
    };

    match orchestrator::execute_plan(plan).await {
        Ok(result) => (StatusCode::OK, result),
        Err(e) => (StatusCode::INTERNAL_SERVER_ERROR, e),
    }
}
