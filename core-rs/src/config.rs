//! Utilidades para leer la config (dict JSON) con la semantica de Python
//! (`cfg.get(k, default)`, veracidad de valores, `int(x or d)`).

use serde_json::Value;

pub fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().map(|f| f != 0.0).unwrap_or(true),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

/// `cfg.get(key, default)` evaluado como booleano.
pub fn get_bool(cfg: &Value, key: &str, default: bool) -> bool {
    match cfg.get(key) {
        Some(v) => truthy(v),
        None => default,
    }
}

pub fn as_f64(v: &Value) -> Option<f64> {
    match v {
        Value::Number(n) => n.as_f64(),
        Value::Bool(b) => Some(*b as i64 as f64),
        Value::String(s) => s.trim().parse::<f64>().ok(),
        _ => None,
    }
}

pub fn get_f64(cfg: &Value, key: &str, default: f64) -> f64 {
    cfg.get(key).and_then(as_f64).unwrap_or(default)
}

/// `int(cfg.get(key, default))` (trunca hacia cero).
pub fn get_i64(cfg: &Value, key: &str, default: i64) -> i64 {
    cfg.get(key).and_then(as_f64).map(|f| f as i64).unwrap_or(default)
}

/// `int(cfg.get(key, default) or default)`: 0/null/ausente -> default.
pub fn get_i64_or(cfg: &Value, key: &str, default: i64) -> i64 {
    match cfg.get(key) {
        Some(v) if truthy(v) => as_f64(v).map(|f| f as i64).unwrap_or(default),
        _ => default,
    }
}

pub fn get_str<'a>(cfg: &'a Value, key: &str, default: &'a str) -> &'a str {
    cfg.get(key).and_then(Value::as_str).unwrap_or(default)
}

/// `[r, g, b]` como f64 (si falta o es invalido: 0,0,0).
pub fn get_color(cfg: &Value, key: &str) -> [f64; 3] {
    let mut out = [0.0; 3];
    if let Some(Value::Array(a)) = cfg.get(key) {
        for (i, v) in a.iter().take(3).enumerate() {
            out[i] = as_f64(v).unwrap_or(0.0);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn semantica_python() {
        let c = json!({"a": 0, "b": 5.9, "c": null, "d": true, "e": [1,2,3]});
        assert_eq!(get_i64_or(&c, "a", 20), 20);
        assert_eq!(get_i64_or(&c, "b", 20), 5);
        assert_eq!(get_i64_or(&c, "c", 20), 20);
        assert_eq!(get_i64_or(&c, "zz", 20), 20);
        assert!(get_bool(&c, "d", false));
        assert!(!get_bool(&c, "a", true));
        assert!(get_bool(&c, "zz", true));
        assert_eq!(get_color(&c, "e"), [1.0, 2.0, 3.0]);
        assert_eq!(get_color(&c, "zz"), [0.0; 3]);
    }
}
