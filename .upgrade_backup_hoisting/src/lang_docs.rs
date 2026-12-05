use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone)]
pub struct LangFuncDoc {
    pub name: String,
    pub category: String,
    pub syntax: String,
    pub explanation: String,
}

pub fn default_lang_doc_path(project_root: &Path) -> PathBuf {
    project_root.join("docs").join("SPADESCRIPT_LANGUAGE.md")
}

/// Automatically builds or updates SpadeScript language docs whenever compiling finishes.
pub fn sync_language_docs_on_compile(
    project_root: &Path,
    compiled_script: Option<&Path>,
) -> Result<PathBuf, String> {
    let out_path = default_lang_doc_path(project_root);
    if let Some(parent) = out_path.parent() {
        fs::create_dir_all(parent)
            .map_err(|e| format!("Failed to create docs dir '{}': {e}", parent.display()))?;
    }

    let mut entries: BTreeMap<String, LangFuncDoc> = BTreeMap::new();
    for item in seed_language_builtins() {
        entries.insert(item.name.clone(), item);
    }

    let src_dir = project_root.join("src");
    if src_dir.is_dir() {
        scan_rust_source(&src_dir, &mut entries);
    }

    if let Some(script) = compiled_script {
        if let Ok(code) = fs::read_to_string(script) {
            scan_script_defines(&code, &mut entries);
        }
    }

    let markdown = if out_path.exists() {
        let existing = fs::read_to_string(&out_path)
            .map_err(|e| format!("Failed to read '{}': {e}", out_path.display()))?;
        merge_new_entries(&existing, &entries)
    } else {
        render_initial_doc(&entries)
    };

    fs::write(&out_path, markdown)
        .map_err(|e| format!("Failed to write '{}': {e}", out_path.display()))?;

    Ok(out_path)
}

fn seed_language_builtins() -> Vec<LangFuncDoc> {
    vec![
        LangFuncDoc {
            name: "define".into(),
            category: "Core Syntax".into(),
            syntax: "define name[arg1, arg2] { ... }".into(),
            explanation: "Declares a SpadeScript function with bracketed parameters and a braced body.".into(),
        },
        LangFuncDoc {
            name: "return".into(),
            category: "Core Syntax".into(),
            syntax: "return[expr] | [type]".into(),
            explanation: "Returns a value from a function and optionally casts it to a target type.".into(),
        },
        LangFuncDoc {
            name: "write".into(),
            category: "I/O".into(),
            syntax: "write[value]".into(),
            explanation: "Prints values and strings (including ANSI escape codes like \"\\x1b[1;32m\") to the console.".into(),
        },
        LangFuncDoc {
            name: "cast".into(),
            category: "Types".into(),
            syntax: "cast[value, target_type]".into(),
            explanation: "Converts a value into another type such as str, int, float, list, dic, or raw.".into(),
        },
        LangFuncDoc {
            name: "lock".into(),
            category: "Variables".into(),
            syntax: "lock var name = [val];  // or lock name;".into(),
            explanation: "Prevents a variable from being changed later in the script.".into(),
        },
        LangFuncDoc {
            name: "loop".into(),
            category: "Control Flow".into(),
            syntax: "loop[count] { ... }".into(),
            explanation: "Runs a block a set number of times.".into(),
        },
        LangFuncDoc {
            name: "while".into(),
            category: "Control Flow".into(),
            syntax: "while [cond] then { ... }".into(),
            explanation: "Repeats a block while a condition holds true.".into(),
        },
        LangFuncDoc {
            name: "set".into(),
            category: "Control Flow".into(),
            syntax: "set[\"name\"] { case[1] { ... }; }".into(),
            explanation: "Defines a case-based block for branching or lookup.".into(),
        },
        LangFuncDoc {
            name: "attempt".into(),
            category: "Error Handling".into(),
            syntax: "attempt { ... } handle[err] { ... }".into(),
            explanation: "Runs code safely and handles errors inside a handle block.".into(),
        },
    ]
}

fn humanize_ident(name: &str) -> String {
    let stripped = name
        .strip_prefix("builtin_")
        .or_else(|| name.strip_prefix("fn_"))
        .or_else(|| name.strip_prefix("op_"))
        .unwrap_or(name)
        .trim_start_matches('_');
    stripped.replace('_', " ")
}

fn explain_from_name(name: &str, comment_hint: &str) -> String {
    if !comment_hint.is_empty() {
        return comment_hint.to_string();
    }
    let words = humanize_ident(name);
    if name.starts_with("gd_") {
        format!("Godot bridge helper for {words} inside SpadeScript.")
    } else if name.contains("parse") || name.starts_with("lex") {
        format!("Handles {words} while reading and structuring SpadeScript source.")
    } else if name.contains("eval") || name.contains("exec") || name.contains("run") {
        format!("Executes {words} during SpadeScript program evaluation.")
    } else if name.contains("compile") || name.contains("emit") || name.contains("build") {
        format!("Generates or compiles output for {words}.")
    } else {
        format!("Performs {words} in the SpadeScript runtime/language.")
    }
}

fn scan_rust_source(dir: &Path, out: &mut BTreeMap<String, LangFuncDoc>) {
    let Ok(rd) = fs::read_dir(dir) else { return; };
    for entry in rd.flatten() {
        let path = entry.path();
        if path.is_dir() {
            scan_rust_source(&path, out);
        } else if path.extension().and_then(|e| e.to_str()) == Some("rs") {
            let Ok(text) = fs::read_to_string(&path) else { continue; };
            let lines: Vec<&str> = text.lines().collect();
            for (idx, raw) in lines.iter().enumerate() {
                let t = raw.trim();

                // Explicit override marker: `// @ss-builtin: name | syntax | easy explanation`
                if let Some(rest) = t.strip_prefix("// @ss-builtin:") {
                    let parts: Vec<&str> = rest.split('|').map(str::trim).collect();
                    if parts.len() >= 3 && !parts[0].is_empty() {
                        out.insert(
                            parts[0].to_string(),
                            LangFuncDoc {
                                name: parts[0].to_string(),
                                category: "Built-in".into(),
                                syntax: parts[1].to_string(),
                                explanation: parts[2..].join(" | "),
                            },
                        );
                    }
                    continue;
                }

                // Automatically detect `builtin_*` or `gd_*` Rust functions as new language functions
                let fn_sig = t
                    .strip_prefix("pub async fn ")
                    .or_else(|| t.strip_prefix("async fn "))
                    .or_else(|| t.strip_prefix("pub fn "))
                    .or_else(|| t.strip_prefix("fn "));

                if let Some(after_fn) = fn_sig {
                    if let Some(paren) = after_fn.find('(') {
                        let fn_name = after_fn[..paren].trim();
                        if fn_name.starts_with("builtin_") || fn_name.starts_with("gd_") {
                            let prev = if idx > 0 {
                                lines[idx - 1].trim().strip_prefix("//").map(str::trim).unwrap_or("")
                            } else {
                                ""
                            };
                            let params = after_fn[paren + 1..].split(')').next().unwrap_or("").trim();
                            let ss_name = fn_name.strip_prefix("builtin_").unwrap_or(fn_name);
                            out.entry(ss_name.to_string()).or_insert_with(|| LangFuncDoc {
                                name: ss_name.to_string(),
                                category: if fn_name.starts_with("gd_") { "Godot API" } else { "Built-in Function" }.into(),
                                syntax: format!("{ss_name}[{params}]"),
                                explanation: explain_from_name(ss_name, prev),
                            });
                        }
                    }
                }
            }
        }
    }
}

fn scan_script_defines(source: &str, out: &mut BTreeMap<String, LangFuncDoc>) {
    let lines: Vec<&str> = source.lines().collect();
    for (idx, raw) in lines.iter().enumerate() {
        let mut s = raw.trim();
        for mod_kw in ["public ", "private ", "global "] {
            if let Some(rest) = s.strip_prefix(mod_kw) {
                s = rest.trim_start();
            }
        }
        if let Some(after_def) = s.strip_prefix("define ") {
            if let Some(open_b) = after_def.find('[') {
                let name = after_def[..open_b].trim();
                if !name.is_empty() && name.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') {
                    let args = after_def[open_b + 1..].split(']').next().unwrap_or("").trim();
                    let prev = if idx > 0 {
                        lines[idx - 1].trim().strip_prefix("//").map(str::trim).unwrap_or("")
                    } else {
                        ""
                    };
                    out.entry(name.to_string()).or_insert_with(|| LangFuncDoc {
                        name: name.to_string(),
                        category: "Script Function".into(),
                        syntax: format!("define {name}[{args}] {{ ... }}"),
                        explanation: explain_from_name(name, prev),
                    });
                }
            }
        }
    }
}

fn render_initial_doc(entries: &BTreeMap<String, LangFuncDoc>) -> String {
    let mut md = String::new();
    md.push_str("# SpadeScript Language Documentation\n\n");
    md.push_str("Automatically generated and updated whenever SpadeScript finishes compiling.\n\n");
    md.push_str("## Language Overview\n\n");
    md.push_str("- **Functions:** Defined with `define name[args] { ... }` and called with `[...]`.\n");
    md.push_str("- **String Escapes:** Supports `\\n`, `\\t`, `\\r`, `\\0`, `\\\"`, `\\\\`, and hex byte escapes like `\\x1b` (ESC) for ANSI colors.\n");
    md.push_str("- **Types & Variables:** Supports `var name = [val];`, typed `var name[type] = [val];`, `lock`, and `cast[val, type]`.\n\n");
    md.push_str("## Functions & Keywords\n\n");
    for doc in entries.values() {
        md.push_str(&format_doc(doc));
    }
    md
}

fn merge_new_entries(existing: &str, entries: &BTreeMap<String, LangFuncDoc>) -> String {
    let mut already_present: HashSet<String> = HashSet::new();
    for line in existing.lines() {
        if let Some(rest) = line.trim().strip_prefix("### `") {
            if let Some(end_tick) = rest.find('`') {
                already_present.insert(rest[..end_tick].trim().to_string());
            }
        }
    }

    let new_ones: Vec<&LangFuncDoc> = entries
        .values()
        .filter(|d| !already_present.contains(&d.name))
        .collect();

    if new_ones.is_empty() {
        return existing.to_string();
    }

    let mut out = existing.to_string();
    if !out.ends_with('\n') {
        out.push('\n');
    }
    out.push_str("\n## Added Functions\n\n");
    for doc in new_ones {
        out.push_str(&format_doc(doc));
    }
    out
}

fn format_doc(doc: &LangFuncDoc) -> String {
    format!(
        "### `{}`\n\n- **Category:** {}\n- **Syntax:** `{}`\n- **Easy explanation:** {}\n\n",
        doc.name, doc.category, doc.syntax, doc.explanation
    )
}
