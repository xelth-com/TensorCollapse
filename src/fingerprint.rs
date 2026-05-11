//! Behavioral Fingerprint Encoder
//! Runs RISC-V binaries in QEMU and captures execution traces for behavioral embeddings.

use tokio::process::Command;
use tokio::time::{timeout, Duration};
use tracing::{info, warn, error};
use std::path::Path;
use std::env;
use serde_json::json;

use serde::{Serialize, Deserialize};

#[derive(Debug, Serialize, Deserialize)]
pub struct Fingerprint {
    pub trace: String,
    pub embedding: Vec<f32>,
}

pub async fn generate_fingerprint(bin_path: &str, client: &reqwest::Client) -> Result<Fingerprint, String> {
    if env::var("TC_MOCK_FINGERPRINT").unwrap_or_default() == "1" {
        info!("TC_MOCK_FINGERPRINT=1 detected. Returning mock fingerprint without running QEMU.");
        return Ok(Fingerprint {
            trace: "MOCK_TRACE_DATA".to_string(),
            embedding: vec![0.1; 768],
        });
    }

    if !Path::new(bin_path).exists() {
        return Err(format!("Binary not found at path: {}", bin_path));
    }

    info!("Running QEMU trace for binary: {}", bin_path);

    let mut cmd = Command::new("qemu-system-riscv32");
    cmd.args(&[
        "-nographic",
        "-machine", "virt",
        "-bios", "none",
        "-kernel", bin_path,
        "-d", "in_asm,cpu",
    ]);

    let execution_result = timeout(Duration::from_secs(5), cmd.output()).await;

    let trace = match execution_result {
        Ok(Ok(out)) => {
            if out.status.success() {
                String::from_utf8_lossy(&out.stderr).to_string()
            } else {
                let stderr = String::from_utf8_lossy(&out.stderr);
                error!("QEMU execution failed: {}", stderr);
                return Err(format!("QEMU execution failed. Exit code: {}", out.status));
            }
        }
        Ok(Err(e)) => {
            error!("Failed to invoke QEMU: {}", e);
            return Err(format!("QEMU invocation error: {}", e));
        }
        Err(_) => {
            error!("QEMU execution timed out after 5 seconds");
            return Err("QEMU execution timed out".to_string());
        }
    };

    let embedding = embed_text(&trace, client).await?;

    Ok(Fingerprint { trace, embedding })
}

/// Converts text into a semantic vector using Jina Embeddings API.
pub async fn embed_text(text: &str, client: &reqwest::Client) -> Result<Vec<f32>, String> {
    let api_key = match env::var("JINA_API_KEY") {
        Ok(key) => key,
        Err(_) => {
            warn!("JINA_API_KEY not set. Returning a dummy embedding vector for local dev.");
            // Return 0.1 instead of 0.0 to prevent division by zero in cosine similarity
            return Ok(vec![0.1; 768]);
        }
    };

    let max_len = 8000;
    let safe_text: String = text.chars().take(max_len).collect();

    info!("Requesting embedding from Jina API...");
    let res = client
        .post("https://api.jina.ai/v1/embeddings")
        .header("Authorization", format!("Bearer {}", api_key))
        .json(&json!({
            "model": "jina-embeddings-v2-base-en",
            "input":[safe_text]
        }))
        .send()
        .await
        .map_err(|e| format!("Reqwest failed: {}", e))?;

    if !res.status().is_success() {
        return Err(format!("Jina API error: {}", res.status()));
    }

    let json_body: serde_json::Value = res
        .json()
        .await
        .map_err(|e| format!("JSON parse error: {}", e))?;

    let embedding_array = json_body["data"][0]["embedding"]
        .as_array()
        .ok_or("Failed to parse embedding array from Jina response")?;

    let vector: Vec<f32> = embedding_array
        .iter()
        .filter_map(|v| v.as_f64().map(|f| f as f32))
        .collect();

    if vector.is_empty() {
        return Err("Parsed embedding vector is empty".to_string());
    }

    Ok(vector)
}
