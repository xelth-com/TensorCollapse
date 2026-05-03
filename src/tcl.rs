//! TensorCollapse Language (TCL) Parser
//! TCL is an S-expression based DSL used by foundational models to interact
//! with the continuous latent space. It provides a deterministic, schema-validated
//! "safety floor" preventing raw opcode hallucination.

use lexpr::Value;
use lexpr::parse::{Options, KeywordSyntax};

#[derive(Debug, PartialEq)]
pub enum TclStep {
    Retrieve { query: String, k: Option<u32> },
    Compose { method: String },
    Lower,
}

#[derive(Debug)]
pub struct TclPlan {
    pub intent: String,
    pub target_isa: String,
    pub steps: Vec<TclStep>,
}

pub fn parse_tcl(script: &str) -> Result<TclPlan, String> {
    let options = Options::new().with_keyword_syntax(KeywordSyntax::ColonPrefix);
    let parsed_val = lexpr::parse::from_str_custom(script, options)
        .map_err(|e| format!("S-expression parse error: {}", e))?;

    let list = parsed_val.list_iter().ok_or("Root must be a list")?;
    let items: Vec<&Value> = list.collect();

    if items.is_empty() || items[0].as_symbol() != Some("plan") {
        return Err("Plan must start with 'plan' symbol".to_string());
    }

    let mut intent = String::new();
    let mut target_isa = String::new();
    let mut steps = Vec::new();

    let mut i = 1;
    while i < items.len() {
        if let Some(kw) = items[i].as_keyword() {
            match kw {
                "intent" => {
                    if i + 1 < items.len() {
                        intent = items[i + 1].as_str().unwrap_or("").to_string();
                        i += 1;
                    }
                }
                "target" => {
                    if i + 1 < items.len() {
                        if let Some(mut target_iter) = items[i + 1].list_iter() {
                            if let (Some(isa_kw), Some(isa_val)) =
                                (target_iter.next(), target_iter.next())
                            {
                                if isa_kw.as_keyword() == Some("isa") {
                                    target_isa = isa_val.as_str().unwrap_or("").to_string();
                                }
                            }
                        }
                        i += 1;
                    }
                }
                "steps" => {
                    if i + 1 < items.len() {
                        if let Some(steps_list) = items[i + 1].list_iter() {
                            for step_val in steps_list {
                                steps.push(parse_step(step_val)?);
                            }
                        }
                        i += 1;
                    }
                }
                _ => {}
            }
        }
        i += 1;
    }

    if intent.is_empty() {
        return Err("Missing :intent".to_string());
    }

    if steps.is_empty() {
        return Err("Plan must contain at least one step".to_string());
    }

    Ok(TclPlan {
        intent,
        target_isa,
        steps,
    })
}

fn parse_step(val: &Value) -> Result<TclStep, String> {
    let list: Vec<&Value> = val.list_iter().ok_or("Step must be a list")?.collect();
    if list.is_empty() {
        return Err("Empty step list".to_string());
    }

    let verb = list[0]
        .as_symbol()
        .ok_or("Step must start with a symbol verb")?;

    match verb {
        "retrieve" => {
            let mut query = String::new();
            let mut k = None;
            if list.len() >= 2 {
                for i in 1..list.len() - 1 {
                    if list[i].as_keyword() == Some("query") {
                        query = list[i + 1].as_str().unwrap_or("").to_string();
                    } else if list[i].as_keyword() == Some("k") {
                        k = list[i + 1].as_u64().map(|v| v as u32);
                    }
                }
            }
            Ok(TclStep::Retrieve { query, k })
        }
        "compose" => {
            let mut method = String::new();
            if list.len() >= 2 {
                for i in 1..list.len() - 1 {
                    if list[i].as_keyword() == Some("method") {
                        method = list[i + 1].as_str().unwrap_or("").to_string();
                    }
                }
            }
            Ok(TclStep::Compose { method })
        }
        "lower" => Ok(TclStep::Lower),
        _ => Err(format!("Unknown TCL verb: '{}'", verb)),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_valid_typed_tcl() {
        let script = r#"
            (plan
                :intent "Blink LED"
                :target (:isa "rv32imc")
                :steps (
                    (retrieve :query "timer" :k 3)
                    (compose :method "ties")
                    (lower)
                )
            )
        "#;
        let result = parse_tcl(script);
        assert!(
            result.is_ok(),
            "Failed to parse typed TCL: {:?}",
            result.err()
        );
        let plan = result.unwrap();
        assert_eq!(plan.intent, "Blink LED");
        assert_eq!(plan.target_isa, "rv32imc");
        assert_eq!(plan.steps.len(), 3);
        assert_eq!(
            plan.steps[0],
            TclStep::Retrieve {
                query: "timer".to_string(),
                k: Some(3)
            }
        );
        assert_eq!(
            plan.steps[1],
            TclStep::Compose {
                method: "ties".to_string()
            }
        );
        assert_eq!(plan.steps[2], TclStep::Lower);
    }

    #[test]
    fn test_reject_unknown_verb() {
        let script = r#"
            (plan
                :intent "Hack"
                :target (:isa "rv32imc")
                :steps (
                    (hallucinate :weights "random")
                )
            )
        "#;
        let result = parse_tcl(script);
        assert!(result.is_err());
        assert_eq!(result.unwrap_err(), "Unknown TCL verb: 'hallucinate'");
    }

    #[test]
    fn test_reject_empty_steps() {
        let script = r#"
            (plan
                :intent "Do nothing"
                :target (:isa "rv32imc")
                :steps ()
            )
        "#;
        let result = parse_tcl(script);
        assert!(result.is_err());
        assert_eq!(result.unwrap_err(), "Plan must contain at least one step");
    }
}
