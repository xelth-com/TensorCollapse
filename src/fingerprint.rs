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
        // Make the trace unique based on the bin_path so embed_text yields diverse vectors
        let mock_trace = format!("MOCK_TRACE_DATA: {}", bin_path);
        let embedding = embed_text(&mock_trace, client).await?;
        return Ok(Fingerprint {
            trace: mock_trace,
            embedding,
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

/// Requests an embedding from a local service (e.g. the Hyperdecoder daemon's
/// /embed endpoint backed by sentence-transformers). Used when TC_EMBED_URL is set.
async fn embed_text_local(url: &str, text: &str, client: &reqwest::Client) -> Result<Vec<f32>, String> {
    let max_len = 8000;
    let safe_text: String = text.chars().take(max_len).collect();

    let res = client
        .post(url)
        .timeout(Duration::from_secs(30))
        .json(&json!({ "text": safe_text }))
        .send()
        .await
        .map_err(|e| format!("Local embed request failed: {}", e))?;

    if !res.status().is_success() {
        return Err(format!("Local embed service returned {}", res.status()));
    }

    let json_body: serde_json::Value = res
        .json()
        .await
        .map_err(|e| format!("Local embed JSON parse error: {}", e))?;

    let vector: Vec<f32> = json_body["embedding"]
        .as_array()
        .ok_or("Local embed response has no 'embedding' array")?
        .iter()
        .filter_map(|v| v.as_f64().map(|f| f as f32))
        .collect();

    if vector.is_empty() {
        return Err("Local embedding vector is empty".to_string());
    }
    Ok(vector)
}

/// Converts text into a semantic vector.
/// Priority: local service (TC_EMBED_URL) -> Jina API (JINA_API_KEY) -> hash fallback.
pub async fn embed_text(text: &str, client: &reqwest::Client) -> Result<Vec<f32>, String> {
    if let Ok(url) = env::var("TC_EMBED_URL") {
        if !url.is_empty() {
            match embed_text_local(&url, text, client).await {
                Ok(v) => {
                    info!("Embedding served by local service at {}", url);
                    return Ok(v);
                }
                Err(e) => {
                    warn!("Local embedding service failed ({}). Falling back to Jina/hash.", e);
                }
            }
        }
    }

    let api_key = match env::var("JINA_API_KEY") {
        Ok(key) => key,
        Err(_) => {
            warn!("JINA_API_KEY not set. Returning a deterministic dummy embedding vector for local dev.");
            // Generate a deterministic pseudo-random vector based on the text to enable semantic search testing
            let mut emb = vec![0.1; 768];
            for (i, b) in text.bytes().enumerate() {
                emb[i % 768] += (b as f32) / 255.0;
            }
            // Normalize slightly to avoid huge values
            let norm: f32 = emb.iter().map(|x| x * x).sum::<f32>().sqrt();
            if norm > 0.0 {
                for v in emb.iter_mut() {
                    *v /= norm;
                }
            }
            return Ok(emb);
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
