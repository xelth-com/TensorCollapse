//! HTTP API Layer for TensorCollapse
//! Exposes endpoints for the LLM to submit TCL (TensorCollapse Language) plans.

use axum::{
    routing::post,
    Router,
    response::IntoResponse,
    http::StatusCode,
    body::Bytes,
    extract::State,
    Json,
};
use tokio::net::TcpListener;
use tracing::{info, error};
use std::env;
use std::path::PathBuf;
use serde::Deserialize;

use crate::tcl;
use crate::orchestrator;

#[derive(Clone)]
pub struct AppState {
    pub vault_dir: PathBuf,
    pub http_client: reqwest::Client,
}

#[derive(Deserialize)]
pub struct IngestRequest {
    pub name: String,
    pub bin_path: String,
    pub target_isa: String,
    pub peripheral_deps: Vec<String>,
}

pub async fn start_server(vault_dir: PathBuf, http_client: reqwest::Client) {
    let state = AppState {
        vault_dir,
        http_client,
    };

    let app = Router::new()
        .route("/execute", post(execute_tcl_handler))
        .route("/ingest", post(ingest_skill_handler))
        .with_state(state);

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

async fn execute_tcl_handler(
    State(state): State<AppState>,
    body: Bytes,
) -> impl IntoResponse {
    let tcl_script = match String::from_utf8(body.to_vec()) {
        Ok(s) => s,
        Err(_) => return (StatusCode::BAD_REQUEST, "Invalid UTF-8".to_string()).into_response(),
    };

    info!("Received TCL plan for execution:\n{}", tcl_script);

    let plan = match tcl::parse_tcl(&tcl_script) {
        Ok(p) => p,
        Err(e) => {
            error!("TCL Parsing Error: {}", e);
            return (StatusCode::BAD_REQUEST, format!("Parse error: {}", e)).into_response();
        }
    };

    match orchestrator::execute_plan(plan, &state.vault_dir, &state.http_client).await {
        Ok(result) => (StatusCode::OK, Json(result)).into_response(),
        Err(e) => (StatusCode::INTERNAL_SERVER_ERROR, e).into_response(),
    }
}

async fn ingest_skill_handler(
    State(state): State<AppState>,
    Json(payload): Json<IngestRequest>,
) -> impl IntoResponse {
    info!("Received ingestion request for skill '{}'", payload.name);

    match orchestrator::ingest_skill(payload, &state.vault_dir, &state.http_client).await {
        Ok(result) => (StatusCode::OK, Json(result)).into_response(),
        Err(e) => (StatusCode::INTERNAL_SERVER_ERROR, e).into_response(),
    }
}
