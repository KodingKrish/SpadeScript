use crate::span::SpadeError;
use std::collections::HashMap;
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum BuiltinKind {
    Write, Input, Pause, Wait, Seconds, Len, TypeOf, Gc,
    Branch, Join, BranchEvent, Cores,
    ListAdd, ListPop, ListRemove, ListClear, ListSort, DicKeys, DicHas,
    MathSqrt, MathAbs, MathPow, MathFloor, MathCeil, MathSin, MathCos,
    StrUpper, StrLower, StrSplit, StrTrim,
}

pub fn core_builtins() -> HashMap<String, BuiltinKind> {
    HashMap::from([
        ("write".to_string(), BuiltinKind::Write), ("input".to_string(), BuiltinKind::Input),
        ("pause".to_string(), BuiltinKind::Pause), ("wait".to_string(), BuiltinKind::Wait),
        ("seconds".to_string(), BuiltinKind::Seconds), ("len".to_string(), BuiltinKind::Len),
        ("typeof".to_string(), BuiltinKind::TypeOf), ("gc".to_string(), BuiltinKind::Gc),
        ("branch".to_string(), BuiltinKind::Branch), ("join".to_string(), BuiltinKind::Join),
        ("branch_event".to_string(), BuiltinKind::BranchEvent), ("cores".to_string(), BuiltinKind::Cores),
    ])
}

pub fn stdlib_module_exports(module: &str) -> Option<Vec<(&'static str, BuiltinKind)>> {
    match module {
        "ss.math" => Some(vec![
            ("sqrt", BuiltinKind::MathSqrt), ("abs", BuiltinKind::MathAbs), ("pow", BuiltinKind::MathPow),
            ("floor", BuiltinKind::MathFloor), ("ceil", BuiltinKind::MathCeil),
            ("sin", BuiltinKind::MathSin), ("cos", BuiltinKind::MathCos),
        ]),
        "ss.str" => Some(vec![
            ("upper", BuiltinKind::StrUpper), ("lower", BuiltinKind::StrLower),
            ("split", BuiltinKind::StrSplit), ("trim", BuiltinKind::StrTrim),
        ]),
        _ => None,
    }
}

pub fn stdlib_math_constants(module: &str) -> Vec<(&'static str, f64)> {
    match module { "ss.math" => vec![("pi", std::f64::consts::PI), ("e", std::f64::consts::E)], _ => Vec::new() }
}

pub fn random_int_inclusive(rng_state: &mut u64, min: i64, max: i64) -> Result<i64, SpadeError> {
    if min > max { return Err(SpadeError::runtime(format!("random[min, max] requires min <= max ({min} > {max})"))); }
    if *rng_state == 0 {
        let nanos = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos() as u64).unwrap_or(0x9E37_79B9_7F4A_7C15);
        *rng_state = nanos ^ 0xA076_1D64_78BD_642F;
    }
    *rng_state = rng_state.wrapping_add(0x9E37_79B9_7F4A_7C15);
    let mut z = *rng_state;
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^= z >> 31;
    let span = (max as i128 - min as i128 + 1) as u128;
    Ok((min as i128 + (z as u128 % span) as i128) as i64)
}
