#!/usr/bin/env python3
"""
stress_dom_suite.py — Comprehensive stress, fuzz, performance, and safety
test suite for SpadeScript's Web DOM v2 & JSON layer (src/dom.rs).

Tests run against `./target/release/spadescript run <file.ss> --vm` in
isolated temporary directories with strict per-test timeouts so hangs,
quadratic blow-ups, stack overflows (rc < 0), and panics are caught cleanly.
"""

import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional


def find_root() -> Path:
    cur = Path(__file__).resolve().parent
    for cand in (cur, *cur.parents):
        if (cand / "Cargo.toml").is_file() and (cand / "src" / "dom.rs").is_file():
            return cand
    raise RuntimeError("Could not locate SpadeScript root (Cargo.toml + src/dom.rs)")


ROOT = find_root()
BIN = ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")


@dataclass
class Result:
    group: str
    name: str
    status: str  # PASS, FAIL, CRASH, TIMEOUT
    ms: float
    detail: str = ""


def ss_str(s: str) -> str:
    # Safe double-quoted path literal for SpadeScript
    return json.dumps(s, ensure_ascii=False)


def run_ss(code: str, tmp: Path, tag: str, timeout: float) -> tuple[Optional[int], str, str, float]:
    f = tmp / f"{tag}.ss"
    f.write_text(code, encoding="utf-8")
    env = {**os.environ, "SPADE_VM": "1", "NO_COLOR": "1"}
    t0 = time.perf_counter()
    try:
        p = subprocess.run(
            [str(BIN), "run", str(f), "--vm"],
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=timeout,
        )
        ms = (time.perf_counter() - t0) * 1000.0
        return p.returncode, p.stdout, p.stderr, ms
    except subprocess.TimeoutExpired:
        ms = (time.perf_counter() - t0) * 1000.0
        return None, "", f"TIMEOUT after {timeout:.1f}s", ms


def eval_case(
    results: List[Result],
    group: str,
    name: str,
    code: str,
    tmp: Path,
    timeout: float,
    check: Optional[Callable[[str], Optional[str]]] = None,
    allow_clean_err: bool = False,
) -> None:
    rc, out, err, ms = run_ss(code, tmp, f"{group}_{name}".replace("/", "_"), timeout)
    if rc is None:
        results.append(Result(group, name, "TIMEOUT", ms, err))
        return
    if rc < 0:
        results.append(Result(group, name, "CRASH", ms, f"killed by signal {-rc} stderr={err.strip()[:160]!r}"))
        return
    low_err = err.lower()
    if "panicked at" in low_err or "stack overflow" in low_err:
        results.append(Result(group, name, "CRASH", ms, err.strip().splitlines()[0][:160]))
        return
    if rc != 0:
        if allow_clean_err:
            first = (err.strip() or out.strip()).splitlines()[0][:100] if (err.strip() or out.strip()) else ""
            results.append(Result(group, name, "PASS", ms, f"clean err: {first}"))
            return
        msg = (err.strip() or out.strip()).replace("\n", " | ")[:200]
        results.append(Result(group, name, "FAIL", ms, f"rc={rc} {msg}"))
        return
    if check is not None:
        bad = check(out)
        if bad is not None:
            results.append(Result(group, name, "FAIL", ms, f"{bad} (got: {out.strip()[:160]!r})"))
            return
    results.append(Result(group, name, "PASS", ms, out.strip().replace("\n", ", ")[:80]))


def expect_lines(expected: List[str]) -> Callable[[str], Optional[str]]:
    def _chk(out: str) -> Optional[str]:
        got = out.splitlines()
        if got != expected:
            return f"expected {expected!r}, got {got!r}"
        return None
    return _chk


def write_data(tmp: Path, name: str, content: str) -> str:
    p = tmp / name
    p.write_text(content, encoding="utf-8", newline="")
    return ss_str(str(p))


def run_html_tests(results: List[Result], tmp: Path, timeout: float) -> None:
    g = "HTML"

    # 1. Deep nesting bombs (MAX_DEPTH guard vs stack overflow)
    for depth in (150, 250, 500, 2000):
        html = "<div>" * depth + "<span id='leaf'>ok</span>" + "</div>" * depth
        p = write_data(tmp, f"nest_{depth}.html", html)
        code = f"""
var doc = dom.load[{p}];
write[doc.tag];
write[doc.query_all["div"].len[]];
"""
        eval_case(results, g, f"nest_{depth}", code, tmp, timeout, allow_clean_err=(depth > 200),
                  check=(None if depth > 200 else lambda o, d=depth: None if o.splitlines()[:1] == ["#document"] else "bad tag"))

    # 2. Unclosed tag storms (checks quadratic close() / rposition scanning)
    unclosed_li = "<ul>" + "<li>item" * 5000 + "</ul>"
    p = write_data(tmp, "unclosed_li.html", unclosed_li)
    eval_case(results, g, "unclosed_li_5000", f'var d = dom.load[{p}]; write[d.query_all["li"].len[]];',
              tmp, timeout, expect_lines(["5000"]))

    unclosed_p = "<div>" + "<p>para" * 3000 + "</div>"
    p = write_data(tmp, "unclosed_p.html", unclosed_p)
    eval_case(results, g, "unclosed_p_3000", f'var d = dom.load[{p}]; write[d.query_all["p"].len[]];',
              tmp, timeout, expect_lines(["3000"]))

    unclosed_td = "<table><tr>" + "<td>cell" * 3000 + "</tr></table>"
    p = write_data(tmp, "unclosed_td.html", unclosed_td)
    eval_case(results, g, "unclosed_td_3000", f'var d = dom.load[{p}]; write[d.query_all["td"].len[]];',
              tmp, timeout, expect_lines(["3000"]))

    # 3. Mismatched / interleaved tags
    mis = "<b><i></b></i>" * 500 + "<div><span><p></div></span></p>" * 500
    p = write_data(tmp, "mismatched.html", mis)
    eval_case(results, g, "mismatched_1000", f'var d = dom.load[{p}]; write[d.query_all["b"].len[]]; write[d.query_all["div"].len[]];',
              tmp, timeout, expect_lines(["500", "500"]))

    # 4. Large structured documents (5k and 15k nodes)
    for n in (5000, 15000):
        chunks = [f'<div class="item c{i % 7}" data-i="{i}"><a href="/p/{i}">T{i}</a></div>' for i in range(n)]
        p = write_data(tmp, f"big_{n}.html", "<body>" + "".join(chunks) + "</body>")
        eval_case(
            results, g, f"big_doc_{n}",
            f'var d = dom.load[{p}]; write[d.query_all["div.item"].len[]]; write[d.query_all["a"].len[]];',
            tmp, timeout, expect_lines([str(n), str(n)]),
        )

    # 5. Entity storm & malformed numeric entities
    ent = (
        "&amp;&lt;&gt;&quot;&apos;&nbsp;&copy;&mdash;&hellip;"
        "&#65;&#x42;&#x1f600;&#0;&#99999999999;&#xFFFFFFFF;&#-1;&#;&;&a;&nonexistent;"
    ) * 500
    p = write_data(tmp, "entities.html", f"<p>{ent}</p>")
    eval_case(results, g, "entity_storm_500",
              f'var d = dom.load[{p}]; var t = dom.text[d.query["p"]]; write[t.starts_with["<"] == False]; write[len[t] > 5000];',
              tmp, timeout, expect_lines(["True", "True"]))

    # 6. Comments, DOCTYPE, CDATA & raw-text traps
    traps = (
        "<!DOCTYPE html>"
        "<!-- " + ("a" * 50000) + " -->"
        "<!-- <!-- nested? --> -->"
        "<script>var x = '</div></p>'; if (a < b && c > d) { f(); }</script>"
        "<style>.a > .b::after { content: '<div>'; }</style>"
        "<textarea>&lt;b&gt;not a tag&lt;/b&gt;</textarea>"
        "<![CDATA[raw <tag> &amp; stuff]]>"
        "<p id='ok'>alive</p>"
        "<!-- unclosed comment at EOF"
    )
    p = write_data(tmp, "traps.html", traps)
    eval_case(results, g, "comments_raw_cdata",
              f'var d = dom.load[{p}]; write[dom.text[d.query["#ok"]]]; write[d.query_all["script"].len[]]; write[d.query_all["style"].len[]];',
              tmp, timeout, expect_lines(["alive", "1", "1"]))

    # 7. Unclosed <script> at EOF
    p = write_data(tmp, "unclosed_script.html", "<p>hi</p><script>var x = 1 < 2;")
    eval_case(results, g, "unclosed_script",
              f'var d = dom.load[{p}]; write[dom.text[d.query["p"]]]; write[d.query_all["script"].len[]];',
              tmp, timeout, expect_lines(["hi", "1"]))

    # 8. Weird attributes, duplicate attrs, 200 attrs, stray '<'
    many_attrs = " ".join(f'a{k}="v{k}"' for k in range(200))
    weird = (
        f'<div {many_attrs} dup="first" dup="second" flag unq=val/x bad===z q1="a\'b" q2=\'c"d\'>ok</div>'
        '<><< <<< </> </div'
    )
    p = write_data(tmp, "weird_attrs.html", weird)
    eval_case(results, g, "weird_attrs_200",
              f'var d = dom.load[{p}]; var el = d.query["div"]; write[el.attr["dup"]]; write[el.attr["a199"]]; write[el.attr["q1"]];',
              tmp, timeout, expect_lines(["first", "v199", "a'b"]))

    # 9. Unicode, emoji, CJK, RTL, embedded NUL byte
    uni = '<p id="u" title="日本語😀">\x00hello 日本語 😀 مرحبا</p>'
    p = write_data(tmp, "unicode_nul.html", uni)
    eval_case(results, g, "unicode_and_nul",
              f'var d = dom.load[{p}]; var el = d.query["#u"]; write[el.attr["title"]]; write[dom.text[el].ends_with["مرحبا"]];',
              tmp, timeout, expect_lines(["日本語😀", "True"]))

    # 10. Void / self-closing tag storm
    voids = ("<br><hr><img src='a' alt='b'/><input disabled>" * 1000) + "<p id='end'>fin</p>"
    p = write_data(tmp, "voids.html", voids)
    eval_case(results, g, "void_storm_4000",
              f'var d = dom.load[{p}]; write[d.query_all["br"].len[]]; write[dom.text[d.query["#end"]]];',
              tmp, timeout, expect_lines(["1000", "fin"]))

    # 11. Fragment parsing (multiple roots + bare text)
    p = write_data(tmp, "frag.html", 'lead <span>one</span><!-- c --><span>two</span> tail')
    eval_case(results, g, "fragment_multi_root",
              f'var h = file[m:"r" | p:{p}]; var fr = dom.fragment[h]; write[fr.query_all["span"].len[]];',
              tmp, timeout, expect_lines(["2"]))

    # 12. Deterministic HTML fuzzing (100 malformed random docs in one run)
    rng = random.Random(20261219)
    tokens = [
        "<", ">", "</", "/>", "=", '"', "'", "&", ";", "!", "--", "<!--", "-->",
        "div", "span", "p", "li", "ul", "a", "b", "i", "br", "img", "script", "style",
        "table", "tr", "td", "class", "id", "href", "src", "#x1f600", "amp", "lt",
        " ", "\n", "\t", "😀", "猫", "\x00", "<![CDATA[", "]]>", "<?", "?>",
    ]
    fuzz_paths = []
    for fi in range(100):
        sz = rng.randint(1, 180)
        blob = "".join(rng.choice(tokens) for _ in range(sz))
        fp = tmp / f"fuzz_{fi}.html"
        fp.write_text(blob, encoding="utf-8", newline="")
        fuzz_paths.append(ss_str(str(fp)))

    ss_lines = ['var ok = [0];']
    for fp_lit in fuzz_paths:
        ss_lines.append(f'var f = dom.load[{fp_lit}]; var _ = f.query_all["div, a, p"]; var __ = dom.html[f]; ok += 1;')
    ss_lines.append('write[ok];')
    eval_case(results, g, "fuzz_100_random_docs", "\n".join(ss_lines), tmp, timeout, expect_lines(["100"]))


def run_selector_tests(results: List[Result], tmp: Path, timeout: float) -> None:
    g = "CSS"

    # 1. Deep descendant backtracking
    deep = "<div>" * 80 + "<a class='target'>found</a>" + "</div>" * 80
    p = write_data(tmp, "sel_deep.html", deep)
    eval_case(results, g, "deep_descendant_backtrack",
              f'var d = dom.load[{p}]; write[d.query_all["div div div div div a.target"].len[]];',
              tmp, timeout, expect_lines(["1"]))

    # 2. Sibling combinator backtracking on 500 siblings
    sibs = "<ul>" + ("<li class='x'>a</li>" * 499) + "<li class='y'>end</li></ul>"
    p = write_data(tmp, "sel_sibs.html", sibs)
    eval_case(results, g, "sibling_chain_500",
              f'var d = dom.load[{p}]; write[d.query_all["li + li + li + li.y"].len[]]; write[d.query_all["li.x ~ li.y"].len[]];',
              tmp, timeout, expect_lines(["1", "1"]))

    # 3. Advanced v2 selectors (:has, :is, :where, :not list, :nth-of-type, :nth-last-child, case flag)
    rich = """
<html><body>
  <section id="s1">
    <h2>Title</h2>
    <p class="lead">Lead</p>
    <p class="body">Body</p>
    <div class="box"><img src="a.png" alt="A"></div>
    <div class="box skip"><span>No</span></div>
    <div class="box"><a href="HTTPS://EXAMPLE.COM">ext</a></div>
    <ul>
      <li class="a">1</li>
      <li class="b">2</li>
      <li class="c">3</li>
      <li class="d">4</li>
      <li class="e">5</li>
    </ul>
    <form>
      <input type="checkbox" checked>
      <input type="text" disabled required>
      <input type="text">
    </form>
  </section>
</body></html>
"""
    p = write_data(tmp, "sel_rich.html", rich)
    code = f"""
var d = dom.load[{p}];
write[d.query_all["div:has(> img)"].len[]];
write[d.query_all["div:has(> img):not(.skip)"].len[]];
write[d.query_all["div:not(.skip, :has(> img))"].len[]];
write[d.query_all[":is(h2, p.lead)"].len[]];
write[d.query_all[":where(input:disabled, input:checked)"].len[]];
write[d.query_all["p:first-of-type"].len[]];
write[d.query_all["p:last-of-type"].len[]];
write[d.query_all["p:nth-of-type(2)"].len[]];
write[d.query_all["li:nth-last-child(2)"].len[]];
write[d.query_all["li:nth-child(2n+1)"].len[]];
write[d.query_all["li:nth-child(-n+3)"].len[]];
write[d.query_all["a[href^='https' i]"].len[]];
write[d.query_all["input:required"].len[]];
write[d.query_all["input:enabled"].len[]];
write[d.query_all["a:link"].len[]];
write[d.query_all[":root"].len[]];
"""
    eval_case(results, g, "v2_selectors_full", code, tmp, timeout,
              expect_lines(["1", "1", "1", "2", "2", "1", "1", "1", "1", "3", "3", "1", "1", "2", "1", "1"]))

    # 4. Pathological :nth-child edge cases
    p = write_data(tmp, "sel_nth.html", "<ul>" + "<li>x</li>" * 50 + "</ul>")
    code = f"""
var d = dom.load[{p}];
write[d.query_all["li:nth-child(odd)"].len[]];
write[d.query_all["li:nth-child(even)"].len[]];
write[d.query_all["li:nth-child(0n+1)"].len[]];
write[d.query_all["li:nth-child(0n+0)"].len[]];
write[d.query_all["li:nth-child(-1n+0)"].len[]];
write[d.query_all["li:nth-child(999999n+1)"].len[]];
"""
    eval_case(results, g, "nth_child_edges", code, tmp, timeout,
              expect_lines(["25", "25", "1", "0", "0", "1"]))

    # 5. All attribute operators incl. empty values
    attr_html = '<div id="x" data-a="foo-bar baz" data-b="" lang="en-US"></div>'
    p = write_data(tmp, "sel_attr.html", attr_html)
    code = f"""
var d = dom.load[{p}];
write[d.query_all["[data-a~='baz']"].len[]];
write[d.query_all["[lang|='en']"].len[]];
write[d.query_all["[data-a^='foo']"].len[]];
write[d.query_all["[data-a$='baz']"].len[]];
write[d.query_all["[data-a*='-bar']"].len[]];
write[d.query_all["[data-b^='']"].len[]];
write[d.query_all["[data-b$='']"].len[]];
write[d.query_all["[data-b*='']"].len[]];
"""
    eval_case(results, g, "attr_ops_and_empty", code, tmp, timeout,
              expect_lines(["1", "1", "1", "1", "1", "0", "0", "0"]))

    # 6. Malformed / adversarial selectors must error cleanly via attempt/handle
    bad_sels = [
        "", "   ", "div >", "> div", "a[href", "a[href='unclosed]",
        "a:not_a_real_pseudo", ":not(", ":has()", ":nth-child(abc)",
        "div,,span", "a.", "a#", "div +", "div ~", ":nth-child(",
    ]
    ss_lines = [f'var d = dom.load[{p}];', 'var caught = [0];']
    for sel in bad_sels:
        ss_lines.append(
            f'attempt {{ var _ = d.query_all[{json.dumps(sel)}]; }} handle[e] {{ caught += 1; }};'
        )
    ss_lines.append('write[caught];')
    eval_case(results, g, "bad_selectors_16_caught", "\n".join(ss_lines), tmp, timeout,
              expect_lines([str(len(bad_sels))]))

    # 7. High-volume query storm (100 queries on 1,000 elements)
    q_html = "<div>" + "".join(f'<p class="c{i % 10}" data-k="{i}">v{i}</p>' for i in range(1000)) + "</div>"
    qp = write_data(tmp, "sel_storm.html", q_html)
    eval_case(
        results, g, "query_storm_100x1000",
        f"""
var d = dom.load[{qp}];
var total = [0];
loop[10] {{
    total += d.query_all["p.c0"].len[];
    total += d.query_all["p.c3"].len[];
    total += d.query_all["p:nth-child(2n)"].len[];
    total += d.query_all["p[data-k^='5']"].len[];
    total += d.query_all["div > p:not(.c9)"].len[];
    total += d.query_all["p.c1, p.c2"].len[];
    total += d.query_all["p[data-k='999']"].len[];
    total += d.query_all["p:first-child"].len[];
    total += d.query_all["p:last-child"].len[];
    total += d.query_all["div p.c5"].len[];
}};
write[total > 10000];
""",
        tmp, timeout, expect_lines(["True"]),
    )


def run_edit_and_extract_tests(results: List[Result], tmp: Path, timeout: float) -> None:
    g = "EDIT"

    # 1. Heavy mutation workload (create 1000 nodes, prepend 100, remove_all, refresh)
    eval_case(
        results, g, "mutate_1100_nodes",
        """
var ul = dom.create["ul", { "id": "list" }];
var i = [0];
while[i < 1000] {
    var cls = [(i % 2 = 0) ? "keep" : "drop"];
    var li = dom.create["li", { "class": cls }, f"item_f(i)"];
    ul.append_child[li];
    i += 1;
};
loop[100] {
    ul.prepend[dom.create["li", { "class": "head" }, "H"]];
};
write[ul.query_all["li"].len[]];
dom.remove_all[ul, ".drop"];
write[ul.query_all["li"].len[]];
dom.refresh[ul];
write[dom.text[ul].starts_with["H"]];
""",
        tmp, timeout, expect_lines(["1100", "600", "True"]),
    )

    # 2. Class & attr mutations + clone isolation + XSS escaping round-trip
    eval_case(
        results, g, "clone_classes_escaping",
        """
var a = dom.create["div", { "class": "one two", "title": "a&b\\"c" }, "<script>alert(1)</script>"];
var b = dom.clone[a];
b.add_class["three"];
b.remove_class["one"];
b.toggle_class["two"];
b.set_attr["data-x", 42];
b.remove_attr["title"];
write[a.classes[].join[","]];
write[b.classes[].join[","]];
write[a.attr["title"]];
write[b.attr["data-x"]];
var serialized = a.html[];
var reparsed = dom.parse[serialized];
write[dom.text[reparsed.query["div"]]];
""",
        tmp, timeout, expect_lines(["one,two", "three", 'a&b"c', "42", "<script>alert(1)</script>"]),
    )

    # 3. Extraction helpers (title, meta, links, images, forms, table, records)
    ext_html = """
<html>
  <head>
    <title>Test Page</title>
    <meta name="description" content="desc here">
  </head>
  <body>
    <a href="/home">Home</a>
    <a href="/about">About</a>
    <img src="logo.png" alt="Logo">
    <form action="/login" method="post">
      <input name="user" type="text">
      <input name="pass" type="password">
    </form>
    <table>
      <thead><tr><th>name</th><th>score</th></tr></thead>
      <tbody>
        <tr><td>Alice</td><td>10</td></tr>
        <tr><td>Bob</td><td>20</td></tr>
      </tbody>
    </table>
  </body>
</html>
"""
    ep = write_data(tmp, "extract.html", ext_html)
    eval_case(
        results, g, "extract_helpers",
        f"""
var d = dom.load[{ep}];
write[dom.title[d]];
write[dom.meta[d].len[] >= 1];
write[dom.links[d].len[]];
write[dom.images[d].len[]];
write[dom.forms[d].len[]];
write[dom.table[d.query["table"]].len[]];
var recs = dom.records[d.query["table"]];
write[recs.len[]];
write[recs[0].name];
write[recs[1].score];
""",
        tmp, timeout, expect_lines(["Test Page", "True", "2", "1", "1", "3", "2", "Alice", "20"]),
    )

    # 4. Cycle guard (self-referential node must return clean error, never stack overflow)
    eval_case(
        results, g, "cycle_guards",
        """
var n = dom.create["div"];
n.children = [n];
var caught = [0];
attempt { var _ = dom.text[n]; } handle[e] { caught += 1; };
attempt { var _ = dom.html[n]; } handle[e] { caught += 1; };
attempt { var _ = dom.query[n, "span"]; } handle[e] { caught += 1; };
attempt { var _ = n.to_json[]; } handle[e] { caught += 1; };
write[caught];
""",
        tmp, timeout, expect_lines(["4"]),
    )


def run_json_tests(results: List[Result], tmp: Path, timeout: float) -> None:
    g = "JSON"

    # 1. Deep nesting bomb (150 OK, 300 clean error)
    ok_deep = ("[" * 150) + "1" + ("]" * 150)
    p_ok = write_data(tmp, "j_deep_150.json", ok_deep)
    eval_case(results, g, "nest_150_ok",
              f'var t = file[m:"r" | p:{p_ok}]; var v = json.parse[t]; write[json.stringify[v] = t];',
              tmp, timeout, expect_lines(["True"]))

    bad_deep = ("[" * 300) + "1" + ("]" * 300)
    p_bad = write_data(tmp, "j_deep_300.json", bad_deep)
    eval_case(results, g, "nest_300_caught",
              f'var t = file[m:"r" | p:{p_bad}]; var ok = [False]; attempt {{ var _ = json.parse[t]; }} handle[e] {{ ok = True; }}; write[ok];',
              tmp, timeout, expect_lines(["True"]))

    # 2. Large JSON payload (5,000 objects round-trip)
    big_obj = [{"id": i, "name": f"n{i}", "ok": (i % 2 == 0), "score": i * 0.5} for i in range(5000)]
    p_big = write_data(tmp, "j_big.json", json.dumps(big_obj, separators=(",", ":")))
    eval_case(
        results, g, "big_5000_objects_rt",
        f'var t = file[m:"r" | p:{p_big}]; var arr = json.parse[t]; write[arr.len[]]; write[arr[4999].name]; var s = arr.to_json[]; write[json.parse[s].len[]];',
        tmp, timeout, expect_lines(["5000", "n4999", "5000"]),
    )

    # 3. Unicode, escapes, surrogate pairs, control chars
    esc_json = r'{"s":"a\nb\rc\td\"e\\f\/g\bh\fi\u00e9\ud83d\ude00\ud800","c":"x\u0001y"}'
    p_esc = write_data(tmp, "j_esc.json", esc_json)
    eval_case(
        results, g, "unicode_escapes_surrogates",
        f'var t = file[m:"r" | p:{p_esc}]; var o = json.parse[t]; var rt = json.parse[o.to_json[]]; write[o.s = rt.s]; write[rt.s.ends_with["\ufffd"]];',
        tmp, timeout, expect_lines(["True", "True"]),
    )

    # 4. Number edges (i64::MIN, i64::MAX, -0, scientific, huge overflow)
    num_json = '[0, -0, 1e5, 1.5e-3, 9223372036854775807, -9223372036854775808, 99999999999999999999999]'
    p_num = write_data(tmp, "j_num.json", num_json)
    eval_case(
        results, g, "number_edges",
        f'var t = file[m:"r" | p:{p_num}]; var a = json.parse[t]; write[a.len[]]; write[a[4]]; write[a[5]];',
        tmp, timeout, expect_lines(["7", "9223372036854775807", "-9223372036854775808"]),
    )

    # 5. Malformed JSON inputs must error cleanly
    bad_jsons = [
        "", "{", "{a:1}", '{"a":}', "[1,2,", "[1,2,]", "1 2", "truee", "nul", "'single'", '{"a":1} trailing',
        r'"\u12"', r'"\q"',
    ]
    ss_lines = ['var caught = [0];']
    for bi, bj in enumerate(bad_jsons):
        bp = write_data(tmp, f"bad_j_{bi}.json", bj)
        ss_lines.append(f'var t{bi} = file[m:"r" | p:{bp}]; attempt {{ var _ = json.parse[t{bi}]; }} handle[e] {{ caught += 1; }};')
    ss_lines.append('write[caught];')
    eval_case(results, g, "malformed_13_caught", "\n".join(ss_lines), tmp, timeout,
              expect_lines([str(len(bad_jsons))]))

    # 6. Full DOM <-> JSON lossless round-trip
    rt_html = '<div id="r" class="a b">hello <b>&amp; world</b><ul><li>1<li>2</ul></div>'
    p_rt = write_data(tmp, "j_dom_rt.html", rt_html)
    eval_case(
        results, g, "dom_json_lossless_rt",
        f"""
var d = dom.load[{p_rt}];
var j = d.to_json[];
var back = json.parse[j];
write[dom.html[d] = dom.html[back]];
write[dom.text[back.query["b"]]];
""",
        tmp, timeout, expect_lines(["True", "& world"]),
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="Stress test SpadeScript Web DOM v2 & JSON layer")
    ap.add_argument("--timeout", type=float, default=8.0, help="Per-test timeout in seconds (default: 8.0)")
    args = ap.parse_args()

    if not BIN.is_file():
        print(f"[Error] Missing release binary: {BIN} (run cargo build --release)", file=sys.stderr)
        return 1

    print(f"=== SpadeScript Web DOM v2 & JSON Stress Suite ===")
    print(f"Binary  : {BIN}")
    print(f"Timeout : {args.timeout:.1f}s per test\n")

    results: List[Result] = []
    t_all = time.perf_counter()
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        run_html_tests(results, tmp, args.timeout)
        run_selector_tests(results, tmp, args.timeout)
        run_edit_and_extract_tests(results, tmp, args.timeout)
        run_json_tests(results, tmp, args.timeout)
    total_ms = (time.perf_counter() - t_all) * 1000.0

    for r in results:
        tag = f"[{r.status:<7}]"
        extra = f" — {r.detail}" if r.status != "PASS" else ""
        print(f"  {tag} {r.group:<4} {r.name:<28} {r.ms:7.1f} ms{extra}")

    passed = sum(1 for r in results if r.status == "PASS")
    failed = sum(1 for r in results if r.status == "FAIL")
    crashed = sum(1 for r in results if r.status == "CRASH")
    timed = sum(1 for r in results if r.status == "TIMEOUT")

    print("\n=== Slowest 5 Tests ===")
    for r in sorted(results, key=lambda x: x.ms, reverse=True)[:5]:
        print(f"  {r.ms:7.1f} ms  {r.group}:{r.name} ({r.status})")

    print(f"\n=== Summary ({total_ms / 1000.0:.2f}s total) ===")
    print(f"  PASS: {passed} | FAIL: {failed} | CRASH: {crashed} | TIMEOUT: {timed}")
    return 0 if (failed == 0 and crashed == 0 and timed == 0) else 1


if __name__ == "__main__":
    sys.exit(main())
