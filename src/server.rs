//! HTTP API Layer for TensorCollapse
//! Exposes endpoints for the LLM to submit TCL (TensorCollapse Language) plans.

use axum::{
    routing::{post, get},
    Router,
    response::IntoResponse,
    http::{StatusCode, HeaderMap},
    body::Bytes,
    extract::State,
    Json,
};
use tokio::net::TcpListener;
use tracing::{info, error, warn};
use std::env;
use std::path::PathBuf;
use serde::Deserialize;

use crate::tcl;
use crate::orchestrator;

#[derive(Clone)]
pub struct AppState {
    pub vault_dir: PathBuf,
    pub http_client: reqwest::Client,
    pub admin_token: Option<String>,
}

#[derive(Deserialize)]
pub struct IngestRequest {
    pub name: String,
    pub bin_path: String,
    pub target_isa: String,
    pub peripheral_deps: Vec<String>,
}

#[derive(Deserialize, serde::Serialize)]
pub struct TelemetryReport {
    pub run_id: String,
    pub device_id: String,
    pub crash_pc: Option<String>,
    pub trace_log: String,
}

pub async fn start_server(vault_dir: PathBuf, http_client: reqwest::Client) {
    let admin_token = env::var("TC_ADMIN_TOKEN").ok().filter(|s| !s.is_empty());
    if admin_token.is_none() {
        warn!("TC_ADMIN_TOKEN is not set. The API is completely UNPROTECTED.");
    } else {
        info!("TC_ADMIN_TOKEN is set. API endpoints are secured.");
    }

    let state = AppState {
        vault_dir,
        http_client,
        admin_token,
    };

    let app = Router::new()
        .route("/execute", post(execute_tcl_handler))
        .route("/ingest", post(ingest_skill_handler))
        .route("/telemetry", post(telemetry_handler).get(get_telemetry_handler))
        .route("/skills", get(get_skills_handler))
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

use subtle::ConstantTimeEq;

fn check_auth(headers: &HeaderMap, token: &Option<String>) -> Result<(), (StatusCode, String)> {
    if let Some(expected_token) = token {
        let auth_header = headers.get("Authorization")
            .and_then(|h| h.to_str().ok())
            .unwrap_or("");

        let expected_bearer = format!("Bearer {}", expected_token);

        // Use constant-time comparison to prevent timing attacks
        if bool::from(auth_header.as_bytes().ct_eq(expected_bearer.as_bytes())) {
            return Ok(());
        } else {
            return Err((StatusCode::UNAUTHORIZED, "Invalid or missing token".to_string()));
        }
    }
    Ok(())
}

async fn execute_tcl_handler(
    State(state): State<AppState>,
    headers: HeaderMap,
    body: Bytes,
) -> impl IntoResponse {
    if let Err(err) = check_auth(&headers, &state.admin_token) {
        return err.into_response();
    }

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
    headers: HeaderMap,
    Json(payload): Json<IngestRequest>,
) -> impl IntoResponse {
    if let Err(err) = check_auth(&headers, &state.admin_token) {
        return err.into_response();
    }

    info!("Received ingestion request for skill '{}'", payload.name);

    match orchestrator::ingest_skill(payload, &state.vault_dir, &state.http_client).await {
        Ok(result) => (StatusCode::OK, Json(result)).into_response(),
        Err(e) => (StatusCode::INTERNAL_SERVER_ERROR, e).into_response(),
    }
}

async fn telemetry_handler(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(payload): Json<TelemetryReport>,
) -> impl IntoResponse {
    // Telemetry might come from untrusted devices, but we use admin token for now to prevent spam
    if let Err(err) = check_auth(&headers, &state.admin_token) {
        return err.into_response();
    }

    info!("Received telemetry report for run_id '{}' from device '{}'", payload.run_id, payload.device_id);

    match orchestrator::record_telemetry(payload, &state.vault_dir).await {
        Ok(result) => (StatusCode::OK, Json(result)).into_response(),
        Err(e) => (StatusCode::INTERNAL_SERVER_ERROR, e).into_response(),
    }
}

async fn get_telemetry_handler(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> impl IntoResponse {
    if let Err(err) = check_auth(&headers, &state.admin_token) {
        return err.into_response();
    }

    info!("Received request to retrieve fleet telemetry.");

    match orchestrator::get_telemetry(&state.vault_dir).await {
        Ok(result) => (StatusCode::OK, Json(result)).into_response(),
        Err(e) => (StatusCode::INTERNAL_SERVER_ERROR, e).into_response(),
    }
}

async fn get_skills_handler(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> impl IntoResponse {
    if let Err(err) = check_auth(&headers, &state.admin_token) {
        return err.into_response();
    }

    info!("Received request to list available skills.");

    match crate::storage::list_skills(&state.vault_dir) {
        Ok(result) => (StatusCode::OK, Json(result)).into_response(),
        Err(e) => (StatusCode::INTERNAL_SERVER_ERROR, e).into_response(),
    }
}
