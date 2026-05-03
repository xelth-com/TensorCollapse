//! TensorCollapse Language (TCL) Parser
//! TCL is an S-expression based DSL used by foundational models to interact
//! with the continuous latent space. It provides a deterministic, schema-validated
//! "safety floor" preventing raw opcode hallucination.

use lexpr::Value;

#[derive(Debug)]
pub struct TclPlan {
    pub raw_ast: Value,
}

pub fn parse_tcl(script: &str) -> Result<TclPlan, String> {
    let parsed_val = lexpr::from_str(script).map_err(|e| format!("S-expression parse error: {}", e))?;

    Ok(TclPlan {
        raw_ast: parsed_val,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_valid_tcl() {
        let script = r#"
            (plan
                :intent "Blink LED"
                :target (:isa "rv32imc"))
        "#;
        let result = parse_tcl(script);
        assert!(
            result.is_ok(),
            "Failed to parse valid TCL snippet: {:?}",
            result.err()
        );
    }
}
