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
    Verify { on: String },
    Flash { device: String },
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
                        let val = items[i + 1].as_str().unwrap_or("");
                        if val.is_empty() {
                            return Err(":intent cannot be empty".to_string());
                        }
                        intent = val.to_string();
                        i += 1;
                    } else {
                        return Err("Missing value for :intent".to_string());
                    }
                }
                "target" => {
                    if i + 1 < items.len() {
                        if let Some(mut target_iter) = items[i + 1].list_iter() {
                            if let (Some(isa_kw), Some(isa_val)) =
                                (target_iter.next(), target_iter.next())
                            {
                                if isa_kw.as_keyword() == Some("isa") {
                                    let val = isa_val.as_str().unwrap_or("");
                                    if val.is_empty() {
                                        return Err(":isa cannot be empty".to_string());
                                    }
                                    target_isa = val.to_string();
                                }
                            }
                        }
                        i += 1;
                    } else {
                        return Err("Missing value for :target".to_string());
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
                    } else {
                        return Err("Missing value for :steps".to_string());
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

    if target_isa.is_empty() {
        return Err("Missing :target".to_string());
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
            let mut i = 1;
            while i < list.len() {
                if let Some(kw) = list[i].as_keyword() {
                    match kw {
                        "query" => {
                            if i + 1 < list.len() {
                                let val = list[i + 1].as_str().unwrap_or("");
                                if val.is_empty() {
                                    return Err(":query cannot be empty".to_string());
                                }
                                query = val.to_string();
                                i += 1;
                            } else {
                                return Err("Missing value for :query".to_string());
                            }
                        }
                        "k" => {
                            if i + 1 < list.len() {
                                let val = list[i + 1].as_u64().ok_or("Invalid value for :k")? as u32;
                                if val == 0 || val > 100 {
                                    return Err(":k must be between 1 and 100".to_string());
                                }
                                k = Some(val);
                                i += 1;
                            } else {
                                return Err("Missing value for :k".to_string());
                            }
                        }
                        _ => {}
                    }
                }
                i += 1;
            }
            if query.is_empty() {
                return Err("Missing :query in retrieve step".to_string());
            }
            Ok(TclStep::Retrieve { query, k })
        }
        "compose" => {
            let mut method = String::new();
            let mut i = 1;
            while i < list.len() {
                if let Some(kw) = list[i].as_keyword() {
                    if kw == "method" {
                        if i + 1 < list.len() {
                            let val = list[i + 1].as_str().unwrap_or("");
                            if val.is_empty() {
                                return Err(":method cannot be empty".to_string());
                            }
                            method = val.to_string();
                            i += 1;
                        } else {
                            return Err("Missing value for :method".to_string());
                        }
                    }
                }
                i += 1;
            }
            if method.is_empty() {
                return Err("Missing :method in compose step".to_string());
            }
            Ok(TclStep::Compose { method })
        }
        "lower" => Ok(TclStep::Lower),
        "verify" => {
            let mut on = String::new();
            let mut i = 1;
            while i < list.len() {
                if let Some(kw) = list[i].as_keyword() {
                    if kw == "on" {
                        if i + 1 < list.len() {
                            let val = list[i + 1].as_str().unwrap_or("");
                            if val.is_empty() {
                                return Err(":on cannot be empty".to_string());
                            }
                            on = val.to_string();
                            i += 1;
                        } else {
                            return Err("Missing value for :on".to_string());
                        }
                    }
                }
                i += 1;
            }
            if on.is_empty() {
                return Err("Missing :on in verify step".to_string());
            }
            Ok(TclStep::Verify { on })
        }
        "flash" => {
            let mut device = String::new();
            let mut i = 1;
            while i < list.len() {
                if let Some(kw) = list[i].as_keyword() {
                    if kw == "device" {
                        if i + 1 < list.len() {
                            let val = list[i + 1].as_str().unwrap_or("");
                            if val.is_empty() {
                                return Err(":device cannot be empty".to_string());
                            }
                            device = val.to_string();
                            i += 1;
                        } else {
                            return Err("Missing value for :device".to_string());
                        }
                    }
                }
                i += 1;
            }
            if device.is_empty() {
                return Err("Missing :device in flash step".to_string());
            }
            Ok(TclStep::Flash { device })
        }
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
                    (verify :on "qemu-rv32")
                    (flash :device "/dev/ttyACM0")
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
        assert_eq!(plan.steps.len(), 5);
        if let TclStep::Verify { on } = &plan.steps[3] {
            assert_eq!(on, "qemu-rv32");
        } else {
            panic!("Expected Verify step");
        }
        if let TclStep::Flash { device } = &plan.steps[4] {
            assert_eq!(device, "/dev/ttyACM0");
        } else {
            panic!("Expected Flash step");
        }
    }

    #[test]
    fn test_reject_missing_target() {
        let script = r#"
            (plan
                :intent "Test"
                :steps (
                    (lower)
                )
            )
        "#;
        let result = parse_tcl(script);
        assert!(result.is_err());
        assert_eq!(result.unwrap_err(), "Missing :target");
    }

    #[test]
    fn test_reject_empty_string_values() {
        let script = r#"
            (plan
                :intent ""
                :target (:isa "rv32imc")
                :steps ((lower))
            )
        "#;
        let result = parse_tcl(script);
        assert_eq!(result.unwrap_err(), ":intent cannot be empty");
    }

    #[test]
    fn test_reject_dangling_keyword() {
        let script = r#"
            (plan
                :intent "Test"
                :target (:isa "rv32imc")
                :steps (
                    (retrieve :query)
                )
            )
        "#;
        let result = parse_tcl(script);
        assert!(result.is_err());
        assert_eq!(result.unwrap_err(), "Missing value for :query");
    }

    #[test]
    fn test_reject_invalid_k() {
        let script = r#"
            (plan
                :intent "Test"
                :target (:isa "rv32imc")
                :steps (
                    (retrieve :query "timer" :k 1000)
                )
            )
        "#;
        let result = parse_tcl(script);
        assert_eq!(result.unwrap_err(), ":k must be between 1 and 100");
    }
}
