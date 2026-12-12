#!/usr/bin/env python3
"""
update_docs_complete.py — Master all-in-one documentation updater for SpadeScript.
Locates spadescript-docs.html, backs it up, and updates:
  1. Sidebar navigation links (Intermediate & Professional groups)
  2. 5 new comprehensive documentation sections (#attributes-metadata, #gamedev-syntax,
     #structs-stdlib, #multicore-aot-build, #godot-runner)
  3. Interactive Symbol Library JSON (#spade-symbols) with 25+ new symbols
  4. Complete Function & Keyword Index (#full-index) table
"""

import json
import shutil
import sys
from pathlib import Path


def find_docs() -> Path:
    cur = Path.cwd()
    search_dirs = [cur, *cur.parents, Path.home() / "SpadeScript"]
    for d in search_dirs:
        for name in ("spadescript-docs.html", "spadescript-docs (2).html"):
            cand = d / name
            if cand.is_file():
                return cand.resolve()
    raise FileNotFoundError("Could not locate spadescript-docs.html.")


DOCS_PATH = find_docs()
BACKUP_PATH = DOCS_PATH.with_suffix(".pre_complete.html.bak")

# ===========================================================================
# 1. New HTML Documentation Sections
# ===========================================================================

SECTION_ATTRIBUTES = r"""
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

SECTION_GAMEDEV = r"""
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

SECTION_STRUCTS = r"""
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

SECTION_MULTICORE = r"""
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

SECTION_GODOT_RUNNER = r"""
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

# ===========================================================================
# 2. Extra Symbol Cards
# ===========================================================================

SYMBOLS_TO_ADD = [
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


def update_docs_master() -> None:
    print(f"[1/4] Reading {DOCS_PATH} ...")
    content = DOCS_PATH.read_text(encoding="utf-8")

    if not BACKUP_PATH.is_file():
        shutil.copy2(DOCS_PATH, BACKUP_PATH)
        print(f"  Saved backup -> {BACKUP_PATH}")

    # 1. Update Sidebar Links
    print("[2/4] Updating sidebar links ...")
    sidebar_marker_pro = '<div class="side-group-title">Professional</div>'
    if '#attributes-metadata' not in content:
        intermediate_links = (
            '<a class="side-link" href="#attributes-metadata" data-level="intermediate">Attributes &amp; Metadata</a>\n'
            '<a class="side-link" href="#gamedev-syntax" data-level="intermediate">Game Dev &amp; Math Ops</a>\n'
            '<a class="side-link" href="#structs-stdlib" data-level="intermediate">Structs, Match &amp; Stdlib</a>\n'
        )
        content = content.replace(sidebar_marker_pro, intermediate_links + sidebar_marker_pro, 1)

    sidebar_marker_ref = '<div class="side-group-title">Reference</div>'
    if '#multicore-aot-build' not in content:
        pro_links = (
            '<a class="side-link" href="#multicore-aot-build" data-level="pro">Multicore, GC &amp; Native AOT</a>\n'
            '<a class="side-link" href="#godot-runner" data-level="pro">SpadeScriptRunner &amp; C-ABI</a>\n'
        )
        content = content.replace(sidebar_marker_ref, pro_links + sidebar_marker_ref, 1)

    # 2. Inject Documentation Sections before #full-index
    print("[3/4] Injecting documentation sections ...")
    anchor_section = '<section class="doc-section" id="full-index"'
    if anchor_section not in content:
        raise RuntimeError("Could not find #full-index section anchor.")

    sections_to_inject = []
    if 'id="attributes-metadata"' not in content:
        sections_to_inject.append(SECTION_ATTRIBUTES)
    if 'id="gamedev-syntax"' not in content:
        sections_to_inject.append(SECTION_GAMEDEV)
    if 'id="structs-stdlib"' not in content:
        sections_to_inject.append(SECTION_STRUCTS)
    if 'id="multicore-aot-build"' not in content:
        sections_to_inject.append(SECTION_MULTICORE)
    if 'id="godot-runner"' not in content:
        sections_to_inject.append(SECTION_GODOT_RUNNER)

    if sections_to_inject:
        combined_sections = "\n".join(sections_to_inject) + "\n" + anchor_section
        content = content.replace(anchor_section, combined_sections, 1)

    # 3. Update Symbol Library JSON (#spade-symbols)
    print("[4/4] Updating Symbol Library JSON & Full Index table ...")
    sym_tag_start = '<script type="application/json" id="spade-symbols">'
    sym_tag_end = '</script>'
    s_idx = content.find(sym_tag_start)
    e_idx = content.find(sym_tag_end, s_idx)
    if s_idx != -1 and e_idx != -1:
        json_raw = content[s_idx + len(sym_tag_start):e_idx].strip()
        try:
            symbols = json.loads(json_raw)
            existing_syms = {s.get("sym") for s in symbols}
            added = 0
            for ns in SYMBOLS_TO_ADD:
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
    if 'Attributes &amp; Editor' not in content and table_row_anchor in content:
        table_rows = (
            '<tr><td>Attributes &amp; Editor</td><td><code>[Export]</code>, <code>[ExportGroup]</code>, <code>[Signal]</code>, <code>[Tool]</code>, <code>[Rpc]</code>, <code>#region</code>, <code>#endregion</code>, <code>dbg</code>, <code>assert</code>, <code>///</code></td></tr>\n'
            '<tr><td>Game Dev &amp; Ops</td><td><code>+=</code>, <code>-=</code>, <code>*=</code>, <code>/=</code>, <code>**</code>, <code>%</code>, <code>? :</code>, <code>??</code>, <code>?.</code>, <code>deg</code>, <code>ms</code>, <code>for..in</code>, <code>[-1]</code>, <code>...</code>, <code>.sort</code>, <code>|&gt;</code></td></tr>\n'
            '<tr><td>Structs &amp; Rich Stdlib</td><td><code>struct</code>, <code>match</code>, <code>repeat</code>, <code>elif</code>, <code>continue</code>, <code>0b</code>, <code>0x</code>, <code>1_000_000</code>, <code>.Push</code>, <code>.Filter</code>, <code>.Map</code>, <code>.Split</code>, <code>.ToInt</code></td></tr>\n'
            '<tr><td>Concurrency &amp; AOT</td><td><code>branch</code>, <code>join</code>, <code>branch_event</code>, <code>cores</code>, <code>gc</code>, <code>spadescript build</code>, <code>emit-c</code>, <code>check --json</code>, <code>metadata</code></td></tr>\n'
            '<tr><td>Godot Runner &amp; C-ABI</td><td><code>SpadeScriptRunner</code>, <code>SpadeCValue</code>, <code>ss_vm_register_native</code>, <code>ss_get_metadata_json</code>, <code>GD.IsInstanceValid</code></td></tr>\n'
        )
        content = content.replace(table_row_anchor, table_rows + table_row_anchor, 1)

    DOCS_PATH.write_text(content, encoding="utf-8")
    print(f"\nDocumentation successfully updated at:\n  {DOCS_PATH}")


if __name__ == "__main__":
    try:
        update_docs_master()
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
