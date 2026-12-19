use crate::span::SpadeError;
use std::collections::HashMap;
#[cfg(not(target_arch = "wasm32"))]
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum BuiltinKind {
    Write, Input, Pause, Wait, Seconds, Len, TypeOf, Gc,
    Warn, ErrorFn, Color,
    Branch, Join, BranchEvent, Cores,
    TimerSet, TimerClear,
    TerminalFile, TerminalCommand, TerminalCommandShell,
    TerminalRun, TerminalRunShell,
    TerminalGetWindowSize, TerminalSetWindowSize,
    TerminalGetLineLength, TerminalGetLineText,
    TerminalGetCurrentShell, TerminalCloseCurrentShell,
    TerminalGetCloseShell, TerminalGetOutputShell,
    ApiServe, ApiStop, ApiPasskey,
    ListAdd, ListPop, ListRemove, ListClear, ListSort, ListContains, ListFilter, ListMap,
    List1BasedGet, List1BasedInsert, List1BasedRemove,
    DicKeys, DicHas, DicValues, Dic1BasedGet, DicAdd, DicRemove, DicOverwrite, DicOrder,
    MathSqrt, MathAbs, MathPow, MathFloor, MathCeil, MathSin, MathCos,
    StrUpper, StrLower, StrSplit, StrTrim, StrContains, StrReplace, StrToInt, StrToFloat,
    GodotPrint, GodotGetNode, GodotVector2,
    SpadeScriptLoad,
    Custom(&'static str),
}

pub fn core_builtins() -> HashMap<String, BuiltinKind> {
    HashMap::from([
        ("write".to_string(), BuiltinKind::Write), ("input".to_string(), BuiltinKind::Input),
        ("pause".to_string(), BuiltinKind::Pause), ("wait".to_string(), BuiltinKind::Wait),
        ("seconds".to_string(), BuiltinKind::Seconds), ("len".to_string(), BuiltinKind::Len),
        ("typeof".to_string(), BuiltinKind::TypeOf), ("type".to_string(), BuiltinKind::TypeOf),
        ("gc".to_string(), BuiltinKind::Gc),
        ("warn".to_string(), BuiltinKind::Warn), ("error".to_string(), BuiltinKind::ErrorFn),
        ("branch".to_string(), BuiltinKind::Branch), ("join".to_string(), BuiltinKind::Join),
        ("branch_event".to_string(), BuiltinKind::BranchEvent), ("cores".to_string(), BuiltinKind::Cores),
        ("Vector2".to_string(), BuiltinKind::GodotVector2),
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
        "godot" | "godot.ss" => Some(vec![
            ("print", BuiltinKind::GodotPrint),
            ("GetNode", BuiltinKind::GodotGetNode),
            ("Vector2", BuiltinKind::GodotVector2),
        ]),
        "SpadeScript" | "spadescript" => Some(vec![
            ("load", BuiltinKind::SpadeScriptLoad),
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
        #[cfg(not(target_arch = "wasm32"))]
        let nanos = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos() as u64).unwrap_or(0x9E37_79B9_7F4A_7C15);
        #[cfg(target_arch = "wasm32")]
        let nanos = crate::wasm_bridge::host_epoch_ms().to_bits().wrapping_mul(0x9E37_79B9_7F4A_7C15);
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
