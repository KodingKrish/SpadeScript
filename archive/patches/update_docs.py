#!/usr/bin/env python3
"""
update_docs.py — Updates ~/SpadeScript/spadescript-docs.html with:
  1. Attributes & Godot Metadata section (#attributes-metadata)
  2. Game-Dev Syntax, Expressions & Operators section (#gamedev-syntax)
  3. Multicore, GC & Native AOT Compilation section (#multicore-aot-build)
  4. Expanded Symbol Library JSON & Full Index table updates
"""

import json
import os
import re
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
BACKUP_PATH = DOCS_PATH.with_suffix(".html.bak")

# ---------------------------------------------------------------------------
# Section 1: Attributes & Godot Metadata
# ---------------------------------------------------------------------------
ATTR_SECTION = r"""
      <section class="doc-section" id="attributes-metadata" data-level="intermediate">
        <div class="section-header">
          <h2>ATTRIBUTES &amp; GODOT METADATA</h2>
          <span class="level-badge badge-intermediate"><i></i>Intermediate</span>
        </div>
        <p>
          SpadeScript supports C#-style <code>[...]</code> attributes to annotate variables, methods, events, and classes. Attributes communicate metadata directly to the Godot Inspector, GDExtension, and external code editors while executing with <b>zero runtime overhead</b> (ignored by the VM and native compiler).
        </p>
        <p>
          Organize editor scripts with <code>#region</code> and <code>#endregion</code> fold markers, export inspector properties with <code>[Export]</code> and <code>[ExportGroup]</code>, declare engine signals with <code>[Signal]</code>, and configure editor tools with <code>[Tool]</code>.
        </p>
        <div class="example-box">
          <div class="example-top">
            <span class="example-title"><span class="rn">Character Controller</span><span class="sep">|</span><b>Code Block</b><span class="fname">RewriteController.ss</span></span>
            <button class="copy-btn" onclick="copyCode(this)">COPY</button>
          </div>
          <pre><code><span class="tok-cmt">#region Movement Settings</span>
<span class="tok-brk">[</span><span class="tok-fn">ExportGroup</span><span class="tok-brk">(</span><span class="tok-str">"Movement Settings"</span><span class="tok-brk">)]</span>
<span class="tok-brk">[</span><span class="tok-fn">Export</span><span class="tok-brk">]</span> <span class="tok-kw">private var</span> <span class="tok-var">_baseSpeed</span><span class="tok-brk">[</span><span class="tok-fn">float</span><span class="tok-brk">]</span> = <span class="tok-brk">[</span><span class="tok-num">5.0</span><span class="tok-brk">]</span>;
<span class="tok-brk">[</span><span class="tok-fn">Export</span><span class="tok-brk">(</span><span class="tok-var">hint</span>: <span class="tok-str">"range"</span>, <span class="tok-var">min</span>: <span class="tok-num">1.0</span>, <span class="tok-var">max</span>: <span class="tok-num">5.0</span><span class="tok-brk">)]</span> <span class="tok-kw">private var</span> <span class="tok-var">_sprintMultiplier</span><span class="tok-brk">[</span><span class="tok-fn">float</span><span class="tok-brk">]</span> = <span class="tok-brk">[</span><span class="tok-num">1.8</span><span class="tok-brk">]</span>;
<span class="tok-brk">[</span><span class="tok-fn">Export</span><span class="tok-brk">]</span> <span class="tok-kw">public var</span> <span class="tok-var">_acceleration</span><span class="tok-brk">[</span><span class="tok-fn">float</span><span class="tok-brk">]</span> = <span class="tok-brk">[</span><span class="tok-num">15.0</span><span class="tok-brk">]</span>;
<span class="tok-cmt">#endregion</span>

<span class="tok-cmt">#region Engine Hooks</span>
<span class="tok-brk">[</span><span class="tok-fn">Signal</span><span class="tok-brk">]</span>
<span class="tok-kw">event</span> <span class="tok-brk">[</span><span class="tok-str">"player_respawned"</span><span class="tok-brk">]</span>;

<span class="tok-brk">[</span><span class="tok-fn">Tool</span><span class="tok-brk">]</span>
<span class="tok-kw">class</span> <span class="tok-fn">Player3D</span><span class="tok-brk">[</span><span class="tok-var">self</span><span class="tok-brk">]</span> {
    <span class="tok-brk">[</span><span class="tok-fn">Rpc</span><span class="tok-brk">]</span>
    <span class="tok-kw">define</span> <span class="tok-fn">sync_state</span><span class="tok-brk">[</span><span class="tok-var">pos</span>, <span class="tok-var">vel</span><span class="tok-brk">]</span> {
        <span class="tok-cmt">// Synchronized across multiplayer peers</span>
    };
};
<span class="tok-cmt">#endregion</span></code></pre>
        </div>
        <table>
          <thead>
            <tr><th>ATTRIBUTE</th><th>TARGET</th><th>FUNCTION &amp; GODOT MAPPING</th></tr>
          </thead>
          <tbody>
            <tr><td><code>[Export]</code></td><td>Variables</td><td>Exposes variable to the Godot Inspector and generates <code>PropertyInfo</code>.</td></tr>
            <tr><td><code>[ExportGroup("Name")]</code></td><td>Directive / Variables</td><td>Creates collapsible category headers in the Godot Inspector.</td></tr>
            <tr><td><code>[ExportSubgroup("Name")]</code></td><td>Directive / Variables</td><td>Creates nested subcategory headers inside an inspector group.</td></tr>
            <tr><td><code>[Signal]</code></td><td>Events</td><td>Registers the event as an engine signal callable by Godot nodes.</td></tr>
            <tr><td><code>[Tool]</code></td><td>Classes / Script</td><td>Allows the script to execute inside the Godot editor viewport.</td></tr>
            <tr><td><code>[Rpc]</code></td><td>Functions</td><td>Marks the function as callable across multiplayer peers via RPC.</td></tr>
            <tr><td><code>#region / #endregion</code></td><td>Anywhere</td><td>Code-folding block markers skipped cleanly by the lexer.</td></tr>
          </tbody>
        </table>
        <div class="callout">
          <strong>Editor &amp; FFI Metadata Extraction:</strong> Run <code>spadescript metadata &lt;file.ss&gt;</code> or <code>spadescript check &lt;file.ss&gt; --json</code> to extract the full reflection JSON payload. Inside C++, call <code>ss_get_metadata_json(src)</code> or <code>ss_vm_get_metadata_json(vm)</code> from <code>include/spadescript.h</code>.
        </div>
      </section>
"""

# ---------------------------------------------------------------------------
# Section 2: Game-Dev Syntax, Expressions & Operators
# ---------------------------------------------------------------------------
GAMEDEV_SECTION = r"""
      <section class="doc-section" id="gamedev-syntax" data-level="intermediate">
        <div class="section-header">
          <h2>GAME-DEV SYNTAX, EXPRESSIONS &amp; OPERATORS</h2>
          <span class="level-badge badge-intermediate"><i></i>Intermediate</span>
        </div>
        <p>
          SpadeScript provides specialized shorthand syntax and expressions tailored for high-frequency gameplay physics, vector manipulation, state machines, and combat calculations.
        </p>
        <div class="example-box">
          <div class="example-top">
            <span class="example-title"><span class="rn">Gameplay Math &amp; Vectors</span><span class="sep">|</span><b>Code Block</b><span class="fname">physics_and_state.ss</span></span>
            <button class="copy-btn" onclick="copyCode(this)">COPY</button>
          </div>
          <pre><code><span class="tok-cmt">// 1. Math Grouping (...) vs Call Brackets [...]</span>
<span class="tok-kw">var</span> <span class="tok-var">remap</span> = <span class="tok-brk">[((</span><span class="tok-var">val</span> - <span class="tok-var">in_min</span><span class="tok-brk">)</span> / <span class="tok-brk">(</span><span class="tok-var">in_max</span> - <span class="tok-var">in_min</span><span class="tok-brk">))</span> * <span class="tok-brk">(</span><span class="tok-var">out_max</span> - <span class="tok-var">out_min</span><span class="tok-brk">)</span> + <span class="tok-var">out_min</span><span class="tok-brk">]</span>;

<span class="tok-cmt">// 2. Compound Assignment &amp; Increments</span>
<span class="tok-var">_coyoteTimer</span> -= <span class="tok-var">delta</span>;
<span class="tok-var">velocity</span> += <span class="tok-var">accel</span> * <span class="tok-var">delta</span>;
<span class="tok-var">combo_counter</span>++;

<span class="tok-cmt">// 3. Chained Bounds &amp; Single-Statement Guards</span>
<span class="tok-kw">if</span> <span class="tok-brk">[</span>!<span class="tok-var">_canJump</span><span class="tok-brk">]</span> <span class="tok-kw">return</span>;
<span class="tok-kw">if</span> <span class="tok-brk">[</span><span class="tok-num">0.0</span> &lt;= <span class="tok-var">slope_angle</span> &lt;= <span class="tok-num">45.0deg</span><span class="tok-brk">]</span> {
    <span class="tok-var">is_grounded</span> = <span class="tok-kw">True</span>;
};

<span class="tok-cmt">// 4. Angle &amp; Time Suffixes</span>
<span class="tok-var">camera</span>.<span class="tok-fn">rotate_y</span><span class="tok-brk">[</span><span class="tok-num">90deg</span><span class="tok-brk">]</span>;        <span class="tok-cmt">// Automatically 1.570796 radians</span>
<span class="tok-fn">wait</span><span class="tok-brk">[</span><span class="tok-num">250ms</span><span class="tok-brk">]</span>;                   <span class="tok-cmt">// Automatically 0.25 seconds</span>

<span class="tok-cmt">// 5. Ternary &amp; Null-Coalescing</span>
<span class="tok-kw">var</span> <span class="tok-var">facing</span> = <span class="tok-var">_flipX</span> ? -<span class="tok-num">1.0</span> : <span class="tok-num">1.0</span>;
<span class="tok-kw">var</span> <span class="tok-var">speed</span> = <span class="tok-var">target</span>?.<span class="tok-var">speed</span> ?? <span class="tok-num">5.0</span>;
<span class="tok-var">target</span> ??= <span class="tok-var">GD</span>.<span class="tok-fn">GetNode</span><span class="tok-brk">[</span><span class="tok-str">"Player"</span><span class="tok-brk">]</span>;

<span class="tok-cmt">// 6. Vector Swizzling</span>
<span class="tok-kw">var</span> <span class="tok-var">horizontalVel</span> = <span class="tok-var">velocity</span>.<span class="tok-fn">XZ</span>;  <span class="tok-cmt">// Flattens Vector3 to Vector2(x, z)</span>

<span class="tok-cmt">// 7. Collections: For-In, Negative Indexing, Membership</span>
<span class="tok-kw">for</span> <span class="tok-brk">[</span><span class="tok-var">enemy</span> <span class="tok-kw">in</span> <span class="tok-var">nearby_enemies</span><span class="tok-brk">]</span> {
    <span class="tok-kw">if</span> <span class="tok-brk">[</span><span class="tok-str">"Boss"</span> <span class="tok-kw">in</span> <span class="tok-var">enemy</span>.<span class="tok-var">tags</span><span class="tok-brk">]</span> { <span class="tok-var">alert_music</span>[]; };
};
<span class="tok-kw">var</span> <span class="tok-var">last_checkpoint</span> = <span class="tok-var">path</span><span class="tok-brk">[</span>-<span class="tok-num">1</span><span class="tok-brk">]</span>;
<span class="tok-kw">var</span> <span class="tok-var">combined_pool</span> = <span class="tok-brk">[</span>...<span class="tok-var">local_spawns</span>, ...<span class="tok-var">global_spawns</span><span class="tok-brk">]</span>;

<span class="tok-cmt">// 8. In-place Sorting (Unboxed Native Speed)</span>
<span class="tok-var">render_queue</span>.<span class="tok-fn">sort</span><span class="tok-brk">[]</span>;

<span class="tok-cmt">// 9. Inspection &amp; Debugging</span>
<span class="tok-kw">var</span> <span class="tok-var">move_dir</span> = <span class="tok-fn">dbg</span><span class="tok-brk">[</span><span class="tok-fn">calculate_direction</span><span class="tok-brk">[]]</span>;
<span class="tok-fn">assert</span><span class="tok-brk">[</span><span class="tok-var">_col_shape</span> != <span class="tok-kw">null</span>, <span class="tok-str">"Missing CollisionShape3D!"</span><span class="tok-brk">]</span>;</code></pre>
        </div>
        <table>
          <thead>
            <tr><th>FEATURE</th><th>SYNTAX</th><th>PURPOSE</th></tr>
          </thead>
          <tbody>
            <tr><td>Compound Assign</td><td><code>+=</code>, <code>-=</code>, <code>*=</code>, <code>/=</code>, <code>%=</code></td><td>In-place update without variable repetition.</td></tr>
            <tr><td>Math Grouping</td><td><code>(a + b) * c</code></td><td>Standard mathematical operator precedence grouping.</td></tr>
            <tr><td>Chained Compare</td><td><code>0 &lt;= hp &lt;= 100</code></td><td>Concise bounds checking without repeated <code>and</code> operators.</td></tr>
            <tr><td>Angle / Time Suffix</td><td><code>90deg</code>, <code>500ms</code>, <code>5s</code></td><td>Automatic conversion to radians and fractional seconds.</td></tr>
            <tr><td>Ternary Operator</td><td><code>cond ? a : b</code></td><td>Inline conditional value selection.</td></tr>
            <tr><td>Null Coalescing</td><td><code>a ?? b</code>, <code>a ??= b</code></td><td>Fallback value selection when <code>a</code> evaluates to <code>null</code>.</td></tr>
            <tr><td>Safe Navigation</td><td><code>node?.property</code></td><td>Safe member access that returns <code>null</code> if target is <code>null</code>.</td></tr>
            <tr><td>Vector Swizzle</td><td><code>v.XZ</code>, <code>v.XY</code>, <code>v.YX</code></td><td>Direct coordinate extraction without manual Vector2 construction.</td></tr>
            <tr><td>For-In Iteration</td><td><code>for [x in list] { ... }</code></td><td>Linear traversal over arrays, paths, or node children.</td></tr>
            <tr><td>Negative Index</td><td><code>list[-1]</code></td><td>Access elements relative to the end of the list.</td></tr>
            <tr><td>Spread Operator</td><td><code>[...a, ...b]</code></td><td>Concatenates multiple lists or dictionaries inline.</td></tr>
            <tr><td>Debug Probe</td><td><code>dbg[expr]</code></td><td>Prints file, line, and value to console and returns <code>expr</code> inline.</td></tr>
            <tr><td>Runtime Assert</td><td><code>assert[cond, "msg"]</code></td><td>Emits fatal runtime error if condition evaluates to false.</td></tr>
          </tbody>
        </table>
      </section>
"""

# ---------------------------------------------------------------------------
# Section 3: Multicore, GC & Native AOT Compilation
# ---------------------------------------------------------------------------
MULTICORE_AOT_SECTION = r"""
      <section class="doc-section" id="multicore-aot-build" data-level="pro">
        <div class="section-header">
          <h2>MULTICORE CONCURRENCY, GC &amp; NATIVE AOT</h2>
          <span class="level-badge badge-pro"><i></i>Pro</span>
        </div>
        <p>
          SpadeScript combines two complementary execution models: an isolated-thread <b>Multicore Concurrency System</b> for parallel background tasks, and a <b>Standalone Native AOT Compiler</b> that compiles <code>.ss</code> source directly into native machine code running at <b>~1.5 ms</b> (matching C and Rust performance).
        </p>
        <div class="example-box">
          <div class="example-top">
            <span class="example-title"><span class="rn">Concurrency &amp; Compilation</span><span class="sep">|</span><b>Code Block</b><span class="fname">multicore_and_aot.ss</span></span>
            <button class="copy-btn" onclick="copyCode(this)">COPY</button>
          </div>
          <pre><code><span class="tok-cmt">// 1. Check Available CPU Cores</span>
<span class="tok-kw">var</span> <span class="tok-var">num_threads</span> = <span class="tok-brk">[</span><span class="tok-fn">cores</span><span class="tok-brk">[]]</span>;
<span class="tok-fn">write</span><span class="tok-brk">[</span><span class="tok-str">f"Running on f(num_threads) hardware cores"</span><span class="tok-brk">]</span>;

<span class="tok-cmt">// 2. Offload Long Tasks to Worker Threads</span>
<span class="tok-kw">define</span> <span class="tok-fn">navmesh_worker</span><span class="tok-brk">[</span><span class="tok-var">grid_size</span>, <span class="tok-var">seed_val</span><span class="tok-brk">]</span> {
    <span class="tok-cmt">// Heavy pathfinding or chunk generation on dedicated core</span>
    <span class="tok-kw">return</span><span class="tok-brk">[</span><span class="tok-var">grid_size</span> * <span class="tok-num">2</span><span class="tok-brk">]</span>;
};

<span class="tok-kw">var</span> <span class="tok-var">task1</span> = <span class="tok-brk">[</span><span class="tok-fn">branch</span><span class="tok-brk">[</span><span class="tok-var">navmesh_worker</span>, <span class="tok-num">500</span>, <span class="tok-num">1234</span><span class="tok-brk">]]</span>;
<span class="tok-kw">var</span> <span class="tok-var">task2</span> = <span class="tok-brk">[</span><span class="tok-fn">branch</span><span class="tok-brk">[</span><span class="tok-var">navmesh_worker</span>, <span class="tok-num">800</span>, <span class="tok-num">5678</span><span class="tok-brk">]]</span>;

<span class="tok-cmt">// Join background tasks to retrieve typed results</span>
<span class="tok-kw">var</span> <span class="tok-var">res1</span> = <span class="tok-brk">[</span><span class="tok-fn">join</span><span class="tok-brk">[</span><span class="tok-var">task1</span><span class="tok-brk">]]</span>;
<span class="tok-kw">var</span> <span class="tok-var">res2</span> = <span class="tok-brk">[</span><span class="tok-fn">join</span><span class="tok-brk">[</span><span class="tok-var">task2</span><span class="tok-brk">]]</span>;

<span class="tok-cmt">// 3. Fire-and-Forget Background Events</span>
<span class="tok-kw">event</span> <span class="tok-var">log_analytics</span> {
    <span class="tok-cmt">// Runs asynchronously without blocking the render frame</span>
};
<span class="tok-fn">branch_event</span><span class="tok-brk">[</span><span class="tok-var">log_analytics</span><span class="tok-brk">]</span>;

<span class="tok-cmt">// 4. Tracing Cycle Collector</span>
<span class="tok-kw">var</span> <span class="tok-var">reclaimed</span> = <span class="tok-brk">[</span><span class="tok-fn">gc</span><span class="tok-brk">[]]</span>;  <span class="tok-cmt">// Breaks cyclic references and resets scratch arena</span></code></pre>
        </div>
        <table>
          <thead>
            <tr><th>CLI COMMAND</th><th>TARGET</th><th>FUNCTION &amp; SPEED</th></tr>
          </thead>
          <tbody>
            <tr><td><code>spadescript run &lt;file.ss&gt;</code></td><td>Source</td><td>Auto-compiles to cached native executable (or runs fast VM via <code>--vm</code>).</td></tr>
            <tr><td><code>spadescript build &lt;file.ss&gt; -o &lt;exe&gt;</code></td><td>Standalone Executable</td><td>Compiles source directly to standalone native machine binary (~1.5 ms execution).</td></tr>
            <tr><td><code>spadescript emit-c &lt;file.ss&gt; -o &lt;out.c&gt;</code></td><td>C11 Source</td><td>Emits standalone C11 source file with bundled runtime preamble.</td></tr>
            <tr><td><code>spadescript check &lt;file.ss&gt; [--json]</code></td><td>Diagnostics</td><td>Fast editor syntax/type validator with machine-readable diagnostics.</td></tr>
            <tr><td><code>spadescript metadata &lt;file.ss&gt;</code></td><td>Reflection</td><td>Dumps full <code>[Export]</code>, group, signal, and class metadata as JSON.</td></tr>
            <tr><td><code>spadescript compile &lt;file.ss&gt; -o &lt;out.ssbc&gt;</code></td><td>Bytecode</td><td>Compiles source to portable binary <code>SSBC\x02</code> bytecode file.</td></tr>
          </tbody>
        </table>
        <div class="callout">
          <strong>Persistent Game-Loop C-ABI:</strong> <code>libspadescript.so</code> and <code>libspadescript.a</code> export <code>ss_vm_new_from_source</code>, <code>ss_vm_run_init</code>, and <code>ss_vm_call_f64(vm, "on_process", delta)</code>, allowing Godot GDExtension or custom engines to execute scripts continuously in-process at microsecond latencies.
        </div>
      </section>
"""

# ---------------------------------------------------------------------------
# Extra Symbol Library entries
# ---------------------------------------------------------------------------
NEW_SYMBOLS = [
    {
        "sym": "[Export]",
        "name": "Export attribute",
        "group": "Attributes",
        "desc": "Exposes a variable to the Godot Inspector and editor reflection metadata.",
        "ex": "[Export] private var speed[float] = [5.0];",
        "topic": "attributes-metadata"
    },
    {
        "sym": "[ExportGroup]",
        "name": "Export group",
        "group": "Attributes",
        "desc": "Groups exported properties under a collapsible header in the inspector.",
        "ex": "[ExportGroup(\"Movement\")]\n[Export] var walk_speed = [5.0];",
        "topic": "attributes-metadata"
    },
    {
        "sym": "[Signal]",
        "name": "Signal attribute",
        "group": "Attributes",
        "desc": "Annotates an event as an engine signal callable by host nodes.",
        "ex": "[Signal]\nevent [\"health_changed\"];",
        "topic": "attributes-metadata"
    },
    {
        "sym": "[Tool]",
        "name": "Tool attribute",
        "group": "Attributes",
        "desc": "Enables a class or script to execute live inside the editor viewport.",
        "ex": "[Tool]\nclass Gizmo[self] { };",
        "topic": "attributes-metadata"
    },
    {
        "sym": "#region",
        "name": "Region fold marker",
        "group": "Comments",
        "desc": "Collapsible code-folding block marker skipped by the compiler.",
        "ex": "#region Movement\nvar speed = [10];\n#endregion",
        "topic": "attributes-metadata"
    },
    {
        "sym": "+=  -=",
        "name": "Compound assign",
        "group": "Operators",
        "desc": "Update a variable in-place without repeating its name.",
        "ex": "velocity += accel * delta;\ntimer -= delta;",
        "topic": "gamedev-syntax"
    },
    {
        "sym": "( )",
        "name": "Math grouping",
        "group": "Operators",
        "desc": "Groups expressions for standard arithmetic precedence.",
        "ex": "var res = [((a + b) * c) - d];",
        "topic": "gamedev-syntax"
    },
    {
        "sym": "**",
        "name": "Power operator",
        "group": "Operators",
        "desc": "Calculates exponential power of numbers.",
        "ex": "var dist_sq = [dx ** 2 + dy ** 2];",
        "topic": "gamedev-syntax"
    },
    {
        "sym": "? :",
        "name": "Ternary operator",
        "group": "Operators",
        "desc": "Inline condition: evaluates to true-val if condition holds, else false-val.",
        "ex": "var dir = is_flipped ? -1.0 : 1.0;",
        "topic": "gamedev-syntax"
    },
    {
        "sym": "??  ??=",
        "name": "Null coalescing",
        "group": "Operators",
        "desc": "Returns fallback value if left side evaluates to null.",
        "ex": "var spd = target?.speed ?? 5.0;\ntarget ??= GD.GetNode[\"Player\"];",
        "topic": "gamedev-syntax"
    },
    {
        "sym": "?.",
        "name": "Safe navigation",
        "group": "Operators",
        "desc": "Accesses a member safely, returning null if receiver is null.",
        "ex": "var name = entity?.name;",
        "topic": "gamedev-syntax"
    },
    {
        "sym": "90deg",
        "name": "Angle literal",
        "group": "Units",
        "desc": "Converts degrees into radians automatically at scan time.",
        "ex": "camera.rotate_y[90deg];",
        "topic": "gamedev-syntax"
    },
    {
        "sym": "500ms",
        "name": "Millisecond literal",
        "group": "Units",
        "desc": "Converts milliseconds into fractional seconds automatically.",
        "ex": "wait[500ms];",
        "topic": "gamedev-syntax"
    },
    {
        "sym": "for [ in ]",
        "name": "For-in iteration",
        "group": "Operators",
        "desc": "Iterates sequentially through each item of a list.",
        "ex": "for [body in overlapping_bodies] {\n    body.damage[10];\n};",
        "topic": "gamedev-syntax"
    },
    {
        "sym": "[-1]",
        "name": "Negative index",
        "group": "Operators",
        "desc": "Indexes elements starting from the end of a list.",
        "ex": "var last_point = path[-1];",
        "topic": "gamedev-syntax"
    },
    {
        "sym": "in  not in",
        "name": "Membership",
        "group": "Operators",
        "desc": "Checks if an item or key exists inside a list or dictionary.",
        "ex": "if [\"Boss\" in enemy.tags] { alert[]; };",
        "topic": "gamedev-syntax"
    },
    {
        "sym": "...",
        "name": "Spread operator",
        "group": "Operators",
        "desc": "Unpacks collections into a list or dictionary inline.",
        "ex": "var combined = [...team_a, ...team_b];",
        "topic": "gamedev-syntax"
    },
    {
        "sym": ".sort[]",
        "name": "In-place sort",
        "group": "Operators",
        "desc": "Sorts a list in-place at native machine speed.",
        "ex": "render_queue.sort[];",
        "topic": "gamedev-syntax"
    },
    {
        "sym": "dbg[ ]",
        "name": "Debug probe",
        "group": "Operators",
        "desc": "Prints file, line, and value to console and returns expression inline.",
        "ex": "var vel = dbg[calculate_velocity[]];",
        "topic": "gamedev-syntax"
    },
    {
        "sym": "branch[ ]",
        "name": "Worker branch",
        "group": "Concurrency",
        "desc": "Offloads a function to run on a background CPU worker thread.",
        "ex": "var task = [branch[heavy_work, 1000]];",
        "topic": "multicore-aot-build"
    },
    {
        "sym": "join[ ]",
        "name": "Worker join",
        "group": "Concurrency",
        "desc": "Waits for a background branch task and returns its typed result.",
        "ex": "var result = [join[task]];",
        "topic": "multicore-aot-build"
    },
    {
        "sym": "gc[]",
        "name": "Cycle collector",
        "group": "Concurrency",
        "desc": "Triggers the mark-and-sweep cycle collector and resets AOT scratch arena.",
        "ex": "var freed = [gc[]];",
        "topic": "multicore-aot-build"
    }
]


def update_docs() -> None:
    print(f"[1/4] Reading {DOCS_PATH} ...")
    content = DOCS_PATH.read_text(encoding="utf-8")

    # Backup original
    if not BACKUP_PATH.is_file():
        shutil.copy2(DOCS_PATH, BACKUP_PATH)
        print(f"  Saved backup -> {BACKUP_PATH}")

    # 1. Update Sidebar Links
    print("[2/4] Updating sidebar links ...")
    sidebar_marker = '<div class="side-group-title">Professional</div>'
    if '#attributes-metadata' not in content:
        intermediate_links = (
            '<a class="side-link" href="#attributes-metadata" data-level="intermediate">Attributes &amp; Metadata</a>\n'
            '<a class="side-link" href="#gamedev-syntax" data-level="intermediate">Game Dev &amp; Math Ops</a>\n'
        )
        content = content.replace(sidebar_marker, intermediate_links + sidebar_marker, 1)

    pro_marker = '<div class="side-group-title">Reference</div>'
    if '#multicore-aot-build' not in content:
        pro_links = (
            '<a class="side-link" href="#multicore-aot-build" data-level="pro">Multicore, GC &amp; Native AOT</a>\n'
        )
        content = content.replace(pro_marker, pro_links + pro_marker, 1)

    # 2. Inject Documentation Sections
    print("[3/4] Injecting documentation sections ...")
    target_section_anchor = '<section class="doc-section" id="full-index"'
    if 'id="attributes-metadata"' not in content:
        content = content.replace(target_section_anchor, ATTR_SECTION + "\n" + GAMEDEV_SECTION + "\n" + MULTICORE_AOT_SECTION + "\n" + target_section_anchor, 1)

    # 3. Update Symbol Library JSON
    print("[4/4] Updating Symbol Library JSON & Full Index table ...")
    sym_tag_start = '<script type="application/json" id="spade-symbols">'
    sym_tag_end = '</script>'
    s_idx = content.find(sym_tag_start)
    e_idx = content.find(sym_tag_end, s_idx)
    if s_idx != -1 and e_idx != -1:
        json_str = content[s_idx + len(sym_tag_start):e_idx].strip()
        try:
            symbols = json.loads(json_str)
            existing_syms = {s.get("sym") for s in symbols}
            added = 0
            for ns in NEW_SYMBOLS:
                if ns["sym"] not in existing_syms:
                    symbols.append(ns)
                    added += 1
            if added > 0:
                new_json = json.dumps(symbols, indent=1)
                content = content[:s_idx + len(sym_tag_start)] + "\n" + new_json + "\n" + content[e_idx:]
                print(f"  Added {added} new symbols to Symbol Library.")
        except Exception as err:
            print(f"  Warning: failed to parse existing symbol JSON ({err}); skipping JSON update.")

    # 4. Update Category Table in #full-index
    table_row_anchor = '<tr><td>OOP, Nodes &amp; Systems</td>'
    if 'Attributes &amp; Editor' not in content:
        table_rows = (
            '<tr><td>Attributes &amp; Editor</td><td><code>[Export]</code>, <code>[ExportGroup]</code>, <code>[Signal]</code>, <code>[Tool]</code>, <code>[Rpc]</code>, <code>#region</code>, <code>#endregion</code>, <code>dbg</code>, <code>assert</code>, <code>///</code></td></tr>\n'
            '<tr><td>Game Dev &amp; Ops</td><td><code>+=</code>, <code>-=</code>, <code>*=</code>, <code>/=</code>, <code>**</code>, <code>%</code>, <code>? :</code>, <code>??</code>, <code>?.</code>, <code>deg</code>, <code>ms</code>, <code>for..in</code>, <code>[-1]</code>, <code>...</code>, <code>.sort</code>, <code>|&gt;</code></td></tr>\n'
            '<tr><td>Concurrency &amp; AOT</td><td><code>branch</code>, <code>join</code>, <code>branch_event</code>, <code>cores</code>, <code>gc</code>, <code>spadescript build</code>, <code>emit-c</code>, <code>check --json</code>, <code>metadata</code></td></tr>\n'
        )
        content = content.replace(table_row_anchor, table_rows + table_row_anchor, 1)

    DOCS_PATH.write_text(content, encoding="utf-8")
    print(f"\nSuccessfully updated documentation at:\n  {DOCS_PATH}")


if __name__ == "__main__":
    try:
        update_docs()
    except Exception as exc:
        print(f"Error updating docs: {exc}", file=sys.stderr)
        sys.exit(1)
