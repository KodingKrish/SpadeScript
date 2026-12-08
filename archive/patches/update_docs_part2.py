#!/usr/bin/env python3
"""
update_docs_part2.py — Adds Structs, Match, Stdlib Methods, 0b/0x Literals,
/// Doc Comments, 8 Game-Dev Must-Haves, and the SpadeScriptRunner + C-ABI
Architecture section to ~/SpadeScript/spadescript-docs.html.
"""

import json
import shutil
import sys
from pathlib import Path


def find_docs() -> Path:
    candidates = [
        Path.home() / "SpadeScript" / "spadescript-docs.html",
        Path.cwd() / "spadescript-docs.html",
        Path.cwd().parent / "spadescript-docs.html",
        Path.cwd().parent.parent / "spadescript-docs.html",
    ]
    for c in candidates:
        if c.is_file():
            return c.resolve()
    raise FileNotFoundError("Could not locate spadescript-docs.html at repository root.")


DOCS_PATH = find_docs()
BACKUP_PATH = DOCS_PATH.with_suffix(".part2.html.bak")

STRUCTS_STDLIB_SECTION = r"""
      <section class="doc-section" id="structs-stdlib" data-level="intermediate">
        <div class="section-header">
          <h2>STRUCTS, MATCH, LITERALS &amp; RICH STDLIB</h2>
          <span class="level-badge badge-intermediate"><i></i>Intermediate</span>
        </div>
        <p>
          Build clean game data models and control flow using <code>struct</code> types, value-returning <code>match</code> blocks, <code>repeat [N]</code>, <code>elif</code>, binary/hex bitmask literals (<code>0b</code>, <code>0x</code>, <code>1_000_000</code>), array unpacking, inline lambdas, <code>///</code> Inspector doc comments, and full <code>List</code> / <code>Dic</code> / <code>Str</code> methods.
        </p>
        <div class="example-box">
          <div class="example-top">
            <span class="example-title"><span class="rn">RPG Stats &amp; Collections</span><span class="sep">|</span><b>Code Block</b><span class="fname">structs_match_stdlib.ss</span></span>
            <button class="copy-btn" onclick="copyCode(this)">COPY</button>
          </div>
          <pre><code><span class="tok-cmt">/// Tooltip shown in Godot Inspector when hovering _collisionMask</span>
<span class="tok-brk">[</span><span class="tok-fn">Export</span><span class="tok-brk">]</span> <span class="tok-kw">private var</span> <span class="tok-var">_collisionMask</span> = <span class="tok-brk">[</span><span class="tok-num">0b0010_0101</span><span class="tok-brk">]</span>;
<span class="tok-kw">var</span> <span class="tok-var">tint</span> = <span class="tok-brk">[</span><span class="tok-num">0xFF3366</span><span class="tok-brk">]</span>;
<span class="tok-kw">var</span> <span class="tok-var">xp_cap</span> = <span class="tok-brk">[</span><span class="tok-num">1_000_000</span><span class="tok-brk">]</span>;

<span class="tok-cmt">// User-defined struct for typed inventory / stats</span>
<span class="tok-kw">struct</span> <span class="tok-fn">Weapon</span> {
    <span class="tok-kw">var</span> <span class="tok-var">name</span>;
    <span class="tok-kw">var</span> <span class="tok-var">damage</span>;
};

<span class="tok-cmt">// Match expression returning a value</span>
<span class="tok-kw">var</span> <span class="tok-var">speedMult</span> = <span class="tok-kw">match</span> <span class="tok-var">surfaceType</span> {
    <span class="tok-str">"ice"</span> =&gt; <span class="tok-num">1.5</span>,
    <span class="tok-str">"mud"</span> =&gt; <span class="tok-num">0.4</span>,
    <span class="tok-var">_</span>     =&gt; <span class="tok-num">1.0</span>
};

<span class="tok-cmt">// repeat, elif, unpacking &amp; string multiplication</span>
<span class="tok-kw">repeat</span> <span class="tok-brk">[</span><span class="tok-num">5</span><span class="tok-brk">]</span> { <span class="tok-fn">SpawnParticle</span><span class="tok-brk">[]</span>; };
<span class="tok-kw">var</span> <span class="tok-brk">[</span><span class="tok-var">px</span>, <span class="tok-var">py</span>, <span class="tok-var">pz</span><span class="tok-brk">]</span> = <span class="tok-var">playerPos</span>;
<span class="tok-fn">write</span><span class="tok-brk">[</span><span class="tok-str">"="</span> * <span class="tok-num">40</span><span class="tok-brk">]</span>;

<span class="tok-cmt">// Lambdas &amp; rich List / Dic / Str methods</span>
<span class="tok-kw">var</span> <span class="tok-var">enemies</span> = <span class="tok-var">bodies</span>.<span class="tok-fn">Filter</span><span class="tok-brk">[</span><span class="tok-var">b</span> =&gt; <span class="tok-var">b</span>.<span class="tok-fn">IsInGroup</span><span class="tok-brk">[</span><span class="tok-str">"enemy"</span><span class="tok-brk">]]</span>;
<span class="tok-kw">var</span> <span class="tok-var">parts</span> = <span class="tok-str">"10,20,30"</span>.<span class="tok-fn">Split</span><span class="tok-brk">[</span><span class="tok-str">","</span><span class="tok-brk">]</span>;
<span class="tok-kw">var</span> <span class="tok-var">first_num</span> = <span class="tok-var">parts</span><span class="tok-brk">[</span><span class="tok-num">0</span><span class="tok-brk">]</span>.<span class="tok-fn">Trim</span><span class="tok-brk">[]</span>.<span class="tok-fn">ToInt</span><span class="tok-brk">[]</span>;

<span class="tok-cmt">// Multi-file import with alias</span>
<span class="tok-kw">get</span> <span class="tok-str">"stdlib/godot.ss"</span> <span class="tok-kw">as</span> <span class="tok-str">"GD"</span>;</code></pre>
        </div>
        <table>
          <thead>
            <tr><th>CATEGORY</th><th>CONSTRUCTS &amp; METHODS</th></tr>
          </thead>
          <tbody>
            <tr><td>Literals &amp; Comments</td><td><code>0b0101</code> (binary), <code>0xFF00AA</code> (hex), <code>1_000_000</code> (separators), <code>///</code> doc comments (exported to Inspector tooltips), <code>_name</code> unused param prefix</td></tr>
            <tr><td>Control Flow</td><td><code>repeat [N] { ... }</code>, <code>elif</code>, <code>continue</code>, labeled breaks (<code>break outer</code>), <code>match expr { val =&gt; res, _ =&gt; def }</code>, <code>struct</code>, <code>get "path" as "Alias"</code></td></tr>
            <tr><td>List Methods</td><td><code>.Push[x]</code>, <code>.Append[x]</code>, <code>.RemoveAt[i]</code>, <code>.Contains[x]</code>, <code>.Clear[]</code>, <code>.Count</code> / <code>.Len[]</code>, <code>.Filter[x =&gt; ...]</code>, <code>.Map[x =&gt; ...]</code></td></tr>
            <tr><td>Dictionary Methods</td><td><code>.ContainsKey[k]</code>, <code>.Remove[k]</code>, <code>.Keys[]</code>, <code>.Values[]</code>, <code>.Count</code>, <code>{...base, "k": v}</code> spread</td></tr>
            <tr><td>String Methods</td><td><code>.Split[sep]</code>, <code>.Trim[]</code>, <code>.Contains[sub]</code>, <code>.Replace[old, new]</code>, <code>.ToInt[]</code>, <code>.ToFloat[]</code>, <code>"=" * 40</code></td></tr>
          </tbody>
        </table>
      </section>
"""

GODOT_RUNNER_SECTION = r"""
      <section class="doc-section" id="godot-runner" data-level="pro">
        <div class="section-header">
          <h2>SPADESCRIPTRUNNER, C-ABI &amp; GODOT ENGINE BRIDGE</h2>
          <span class="level-badge badge-pro"><i></i>Pro</span>
        </div>
        <p>
          <code>SpadeScriptRunner</code> is the Rust <code>gdext</code> bridge node inside <code>godot_bridge</code> that lets Godot 4 execute <code>.ss</code> and <code>.ssbc</code> scripts directly inside the scene tree by hosting an isolated <code>libspadescript.so</code> VM per node instance.
        </p>
        <div class="example-box">
          <div class="example-top">
            <span class="example-title"><span class="rn">4-Layer Engine Architecture</span><span class="sep">|</span><b>Diagram</b><span class="fname">scene_tree_and_abi.txt</span></span>
            <button class="copy-btn" onclick="copyCode(this)">COPY</button>
          </div>
          <pre><code><span class="tok-cmt">// Scene Tree Attachment (targets its parent node via get_parent())</span>
Player (CharacterBody3D)          <span class="tok-cmt">&lt;-- Standard Godot node (physics, shape, mesh)</span>
 ├── CollisionShape3D
 ├── MeshInstance3D
 ├── Node3D (CameraPivot)
 │    └── Camera3D
 └── SpadeScriptRunner (Node)     <span class="tok-cmt">&lt;-- Owns isolated *mut SpadeVmHandle</span>
      └── script_path = <span class="tok-str">"res://scripts/RewriteController.ss"</span>

<span class="tok-cmt">// Frame Lifecycle Sequence (spadescript.h C-ABI)</span>
1. <span class="tok-fn">ready</span>()            -&gt; <span class="tok-fn">ss_vm_new_from_source</span>(src, base_dir)
                      -&gt; <span class="tok-fn">ss_vm_set_callbacks</span>(vm, {write_line, query_key, query_mouse})
                      -&gt; <span class="tok-fn">ss_vm_register_native</span>(vm, dispatch_fn, ctx)
                      -&gt; <span class="tok-fn">ss_vm_run_init</span>(vm) + push [Export] overrides + <span class="tok-fn">ss_vm_call_0</span>(vm, <span class="tok-str">"_ready"</span>)
2. <span class="tok-fn">input</span>(event)       -&gt; caches InputEventMouseMotion relative delta for query_mouse
3. <span class="tok-fn">physics_process</span>(dt)-&gt; <span class="tok-fn">ss_vm_call_f64</span>(vm, <span class="tok-str">"_physics_process"</span>, dt)
4. <span class="tok-fn">exit_tree</span>()        -&gt; <span class="tok-fn">ss_vm_free</span>(vm)  <span class="tok-cmt">(automatic Drop cleanup; zero leaks)</span></code></pre>
        </div>
        <table>
          <thead>
            <tr><th>C-ABI / ENGINE REQUIREMENT</th><th>PURPOSE IN GODOT 4</th></tr>
          </thead>
          <tbody>
            <tr><td><code>SpadeCValue</code> &amp; <code>ss_vm_register_native</code></td><td>Tagged C union (Int, Float, Bool, Str, Vec2/Vec3, OpaquePtr) + generic native callback dispatcher bridging <code>GD.*</code> calls into <code>libgodot_bridge.so</code>.</td></tr>
            <tr><td>Per-Instance VM Isolation</td><td>Each <code>SpadeScriptRunner</code> owns an independent <code>*mut SpadeVmHandle</code> so 20 enemies sharing <code>Enemy.ss</code> keep isolated health, timers, and state.</td></tr>
            <tr><td><code>ss_get_metadata_json</code> / <code>ss_string_free</code></td><td>Extracts <code>[Export]</code> properties, groups, and <code>///</code> tooltips for Godot Inspector <code>get_property_list()</code>, then pushes Inspector edits via <code>ss_vm_set_global_*</code>.</td></tr>
            <tr><td>Runtime Stack Traces</td><td><code>ss_vm_last_error(vm)</code> reports source file, line number, column, and call stack into Godot's debugger via <code>godot_error!()</code>.</td></tr>
            <tr><td><code>GD.IsInstanceValid[target]</code></td><td>Guards against dangling C++ Node pointers freed mid-frame via <code>GD.QueueFree[]</code>, safely returning false/<code>null</code> instead of crashing.</td></tr>
            <tr><td><code>ScriptLanguageExtension</code> (Phase 2)</td><td>Reuses the exact <code>SpadeScriptRunner</code> FFI core inside Godot's native <code>ScriptInstanceExtension</code> so <code>.ss</code> files attach directly to nodes.</td></tr>
          </tbody>
        </table>
        <div class="callout">
          <strong>Key Properties on <code>SpadeScriptRunner</code>:</strong> <code>script_path: GString</code> (path to <code>.ss</code> or <code>.ssbc</code>), <code>auto_compile_bytecode: bool</code> (loads precompiled <code>.ssbc</code> for fast startup), and cached <code>mouse_delta: Vector2</code>.
        </div>
      </section>
"""

EXTRA_SYMBOLS = [
    {
        "sym": "0b  0x",
        "name": "Binary & hex literals",
        "group": "Literals",
        "desc": "Write bitmasks (0b0101), hex colors (0xFF3366), and readable numbers (1_000_000).",
        "ex": "var mask = [0b0010_0101];\nvar color = [0xFF3366];",
        "topic": "structs-stdlib"
    },
    {
        "sym": "struct",
        "name": "Struct definition",
        "group": "Types",
        "desc": "Defines a custom data type with typed or dynamic fields instead of raw dictionaries.",
        "ex": "struct Weapon {\n    var name;\n    var damage;\n};",
        "topic": "structs-stdlib"
    },
    {
        "sym": "match",
        "name": "Match expression",
        "group": "Control Flow",
        "desc": "Pattern-matches a value and returns the matched branch expression.",
        "ex": "var mult = match surface {\n    \"ice\" => 1.5,\n    _ => 1.0\n};",
        "topic": "structs-stdlib"
    },
    {
        "sym": "repeat",
        "name": "Repeat loop",
        "group": "Control Flow",
        "desc": "Repeats a block N times without declaring a manual loop counter.",
        "ex": "repeat [5] { SpawnParticle[]; };",
        "topic": "structs-stdlib"
    },
    {
        "sym": "elif",
        "name": "Elif branch",
        "group": "Control Flow",
        "desc": "Shorthand alias for `else if`.",
        "ex": "if [hp <= 0] { die[]; } elif [hp < 20] { warn[\"low\"]; };",
        "topic": "structs-stdlib"
    },
    {
        "sym": "continue",
        "name": "Continue loop",
        "group": "Control Flow",
        "desc": "Skips to the next iteration of the enclosing loop.",
        "ex": "for [e in enemies] {\n    if [!e.active] continue;\n};",
        "topic": "structs-stdlib"
    },
    {
        "sym": "=>",
        "name": "Fat arrow",
        "group": "Operators",
        "desc": "Separates match arms or inline lambda parameters from their body expression.",
        "ex": "var hit = bodies.Filter[b => b.IsInGroup[\"enemy\"]];",
        "topic": "structs-stdlib"
    },
    {
        "sym": "///",
        "name": "Doc comment",
        "group": "Comments",
        "desc": "Documents [Export] variables so Godot displays tooltips in the Inspector.",
        "ex": "/// Base movement speed in meters/sec\n[Export] var _baseSpeed[float] = [5.0];",
        "topic": "structs-stdlib"
    },
    {
        "sym": "|>",
        "name": "Pipe chain",
        "group": "Operators",
        "desc": "Passes the left expression into the next function call.",
        "ex": "var dir = rawInput |> Normalize |> Scale[_baseSpeed];",
        "topic": "gamedev-syntax"
    },
    {
        "sym": "SpadeScriptRunner",
        "name": "Godot runner node",
        "group": "Godot Bridge",
        "desc": "gdext Node attached as a child of any Godot node to run an isolated .ss VM.",
        "ex": "// Attach SpadeScriptRunner under Player (CharacterBody3D)\nscript_path = \"res://scripts/RewriteController.ss\"",
        "topic": "godot-runner"
    },
    {
        "sym": "ss_vm_register_native",
        "name": "Native C-ABI hook",
        "group": "Godot Bridge",
        "desc": "Registers a host native dispatcher taking SpadeCValue args for live GD.* calls.",
        "ex": "ss_vm_register_native(vm, dispatch_godot_fn, ctx);",
        "topic": "godot-runner"
    },
    {
        "sym": "IsInstanceValid",
        "name": "Dangling node guard",
        "group": "Godot Bridge",
        "desc": "Safely verifies a Godot node handle has not been freed via QueueFree[].",
        "ex": "if [GD.IsInstanceValid[target]] { target.Track[]; };",
        "topic": "godot-runner"
    }
]


def update_docs() -> None:
    print(f"[1/4] Reading {DOCS_PATH} ...")
    content = DOCS_PATH.read_text(encoding="utf-8")

    if not BACKUP_PATH.is_file():
        shutil.copy2(DOCS_PATH, BACKUP_PATH)
        print(f"  Saved backup -> {BACKUP_PATH}")

    # 1. Sidebar Links
    print("[2/4] Updating sidebar links ...")
    if "#structs-stdlib" not in content:
        content = content.replace(
            '<div class="side-group-title">Professional</div>',
            '<a class="side-link" href="#structs-stdlib" data-level="intermediate">Structs, Match &amp; Stdlib</a>\n'
            '<div class="side-group-title">Professional</div>',
            1,
        )
    if "#godot-runner" not in content:
        content = content.replace(
            '<div class="side-group-title">Reference</div>',
            '<a class="side-link" href="#godot-runner" data-level="pro">SpadeScriptRunner &amp; C-ABI</a>\n'
            '<div class="side-group-title">Reference</div>',
            1,
        )

    # 2. Sections before #full-index
    print("[3/4] Injecting #structs-stdlib and #godot-runner sections ...")
    anchor = '<section class="doc-section" id="full-index"'
    if anchor not in content:
        raise RuntimeError("Could not find #full-index section anchor")
    if 'id="structs-stdlib"' not in content:
        content = content.replace(anchor, STRUCTS_STDLIB_SECTION + "\n" + anchor, 1)
    if 'id="godot-runner"' not in content:
        content = content.replace(anchor, GODOT_RUNNER_SECTION + "\n" + anchor, 1)

    # 3. Symbol Library JSON
    print("[4/4] Updating Symbol Library JSON & #full-index table ...")
    sym_start = '<script type="application/json" id="spade-symbols">'
    sym_end = '</script>'
    s_idx = content.find(sym_start)
    e_idx = content.find(sym_end, s_idx)
    if s_idx != -1 and e_idx != -1:
        raw_json = content[s_idx + len(sym_start):e_idx].strip()
        symbols = json.loads(raw_json)
        existing = {s.get("sym") for s in symbols}
        added = 0
        for ns in EXTRA_SYMBOLS:
            if ns["sym"] not in existing:
                symbols.append(ns)
                added += 1
        if added > 0:
            content = content[:s_idx + len(sym_start)] + "\n" + json.dumps(symbols, indent=1) + "\n" + content[e_idx:]
            print(f"  Added {added} new symbols to Symbol Library.")

    # 4. #full-index Master Table
    row_anchor = '<tr><td>OOP, Nodes &amp; Systems</td>'
    if 'Structs &amp; Rich Stdlib' not in content and row_anchor in content:
        extra_rows = (
            '<tr><td>Structs &amp; Rich Stdlib</td><td><code>struct</code>, <code>match</code>, <code>repeat</code>, <code>elif</code>, <code>continue</code>, <code>0b</code>, <code>0x</code>, <code>1_000_000</code>, <code>.Push</code>, <code>.Filter</code>, <code>.Map</code>, <code>.Split</code>, <code>.ToInt</code></td></tr>\n'
            '<tr><td>Godot Runner &amp; C-ABI</td><td><code>SpadeScriptRunner</code>, <code>SpadeCValue</code>, <code>ss_vm_register_native</code>, <code>ss_get_metadata_json</code>, <code>GD.IsInstanceValid</code></td></tr>\n'
        )
        content = content.replace(row_anchor, extra_rows + row_anchor, 1)

    DOCS_PATH.write_text(content, encoding="utf-8")
    print(f"\nSuccessfully updated {DOCS_PATH}")


if __name__ == "__main__":
    try:
        update_docs()
    except Exception as exc:
        print(f"Error updating docs: {exc}", file=sys.stderr)
        sys.exit(1)
