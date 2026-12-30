// examples/dashboard.ss — Complex Pure-SpadeScript & Pure-DOM Ops + API Dashboard
//   Zero Python, Zero JS charting libs. Both SSR (Mode 1) and WASM (Mode 2).
//   Default port: 8080 (override with PORT=9000). Binds 0.0.0.0 for LAN access.

get "ss.str";

// ---------------------------------------------------------------------------
// State (in-memory SpadeScript collections)
// ---------------------------------------------------------------------------
var boot_ms = [now_ms[]];
var total_requests = [0];
var total_api_calls = [0];
var total_errors = [0];
var next_svc_id = [6];
var next_inc_id = [4];

var services[list] = [];
services.add[{"id": 1, "name": "auth-gateway", "region": "ap-south", "status": "ONLINE", "latency": 18, "cpu": 31, "mem": 240, "restarts": 0}];
services.add[{"id": 2, "name": "dom-renderer", "region": "ap-south", "status": "ONLINE", "latency": 11, "cpu": 44, "mem": 380, "restarts": 1}];
services.add[{"id": 3, "name": "wasm-cdn", "region": "eu-west", "status": "ONLINE", "latency": 27, "cpu": 22, "mem": 190, "restarts": 0}];
services.add[{"id": 4, "name": "api-router", "region": "us-east", "status": "DEGRADED", "latency": 142, "cpu": 79, "mem": 610, "restarts": 3}];
services.add[{"id": 5, "name": "telemetry-db", "region": "eu-west", "status": "ONLINE", "latency": 34, "cpu": 58, "mem": 890, "restarts": 0}];

var incidents[list] = [];
incidents.add[{"id": 1, "severity": "WARN", "service": "api-router", "title": "Elevated p95 latency in us-east", "state": "OPEN", "ts": boot_ms - 180000}];
incidents.add[{"id": 2, "severity": "INFO", "service": "dom-renderer", "title": "Routine rolling restart completed", "state": "RESOLVED", "ts": boot_ms - 420000}];
incidents.add[{"id": 3, "severity": "CRITICAL", "service": "api-router", "title": "Retry spike on upstream timeout", "state": "OPEN", "ts": boot_ms - 60000}];

var metrics[list] = [];
metrics.add[{"tick": 1, "cpu": 34, "latency": 28, "rps": 110}];
metrics.add[{"tick": 2, "cpu": 41, "latency": 32, "rps": 135}];
metrics.add[{"tick": 3, "cpu": 38, "latency": 25, "rps": 128}];
metrics.add[{"tick": 4, "cpu": 52, "latency": 44, "rps": 162}];
metrics.add[{"tick": 5, "cpu": 47, "latency": 36, "rps": 154}];
metrics.add[{"tick": 6, "cpu": 61, "latency": 58, "rps": 188}];
metrics.add[{"tick": 7, "cpu": 55, "latency": 49, "rps": 171}];
metrics.add[{"tick": 8, "cpu": 46, "latency": 39, "rps": 149}];
var metric_tick = [9];

var logs[list] = [];

// Cached result for the interactive /api console view
var last_api_endpoint = ["/api/overview"];
var last_api_method = ["GET"];
var last_api_status = [200];
var last_api_ms = [0];
var last_api_json = ["Click 'Execute Request' to test any live SpadeScript API endpoint."];

// ---------------------------------------------------------------------------
// CSS (no > combinators or double quotes so dom.create escapes cleanly)
// ---------------------------------------------------------------------------
var DASH_CSS = "body{margin:0;background:#0a0a0c;color:#e9eaf2;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:13px;line-height:1.5}"
    + "*{box-sizing:border-box}"
    + ".layout{display:grid;grid-template-columns:230px 1fr;min-height:100vh}"
    + "@media (max-width:860px){.layout{grid-template-columns:1fr}.side{border-right:0;border-bottom:1px solid #24242f}}"
    + ".side{background:#0e0e14;border-right:1px solid #24242f;padding:18px 14px;display:flex;flex-direction:column;gap:8px}"
    + ".brand{color:#fff;font-weight:700;font-size:15px;padding:4px 8px 12px;border-bottom:1px solid #24242f;margin-bottom:6px}"
    + ".brand span{color:#27b7ee}"
    + ".nav-a{display:block;padding:8px 10px;color:#8fb2ff;text-decoration:none;border:1px solid #1b2d4d;background:#0d1c33;font-size:12.5px}"
    + ".nav-a:hover{background:#143f73;color:#fff;border-color:#27b7ee}"
    + ".nav-active{background:#143f73;color:#fff;border-left:3px solid #f08a24;border-color:#27b7ee}"
    + ".side-meta{margin-top:auto;padding-top:12px;border-top:1px solid #24242f;color:#72768a;font-size:11.5px}"
    + ".main{padding:22px 24px 40px;max-width:1220px;width:100%}"
    + ".topbar{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:18px;padding-bottom:12px;border-bottom:1px solid #24242f}"
    + ".topbar h1{margin:0;font-size:19px;color:#fff}"
    + ".sub{color:#8a8c9a;font-size:12px;margin-top:3px}"
    + ".grid-kpi{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:12px;margin-bottom:18px}"
    + ".kpi{background:#131318;border:1px solid #262632;padding:12px 14px}"
    + ".kpi-lbl{color:#8a8c9a;font-size:11px;text-transform:uppercase;letter-spacing:.4px}"
    + ".kpi-val{color:#fff;font-size:21px;font-weight:700;margin-top:4px}"
    + ".kpi-sub{color:#5fe07c;font-size:11px;margin-top:2px}"
    + ".kpi-warn{color:#f08a24}"
    + ".kpi-bad{color:#ff7b7b}"
    + ".grid-2{display:grid;grid-template-columns:1.25fr 1fr;gap:16px;margin-bottom:16px}"
    + "@media (max-width:980px){.grid-2{grid-template-columns:1fr}}"
    + ".panel{background:#131318;border:1px solid #262632;padding:14px 16px;margin-bottom:16px}"
    + ".panel-h{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:12px}"
    + ".panel h2{margin:0;font-size:13px;color:#cfd2e1;text-transform:uppercase;letter-spacing:.5px}"
    + ".chart{display:flex;align-items:flex-end;gap:8px;height:130px;padding:10px 6px 0;background:#0b0b0f;border:1px solid #20202b}"
    + ".bar-col{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%;gap:4px}"
    + ".bar{width:100%;min-height:4px;background:#5b8cff}"
    + ".bar-lat{background:#f08a24}"
    + ".bar-rps{background:#5fe07c}"
    + ".bar-lbl{font-size:10px;color:#7d8094}"
    + "table{width:100%;border-collapse:collapse;font-size:12.5px}"
    + "th,td{border:1px solid #24242f;padding:7px 9px;text-align:left;vertical-align:middle}"
    + "th{background:#191922;color:#fff;font-size:11.5px;text-transform:uppercase}"
    + ".pill{display:inline-block;padding:2px 7px;font-size:11px;font-weight:700;border:1px solid #2e3446;background:#151822;color:#cfd2e1}"
    + ".p-online,.p-resolved,.p-info{border-color:#1e6b34;background:#0e2616;color:#5fe07c}"
    + ".p-degraded,.p-warn{border-color:#7a4b15;background:#291a0a;color:#f08a24}"
    + ".p-down,.p-critical,.p-open{border-color:#7a2a2f;background:#2a1214;color:#ff8a8a}"
    + ".row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}"
    + "form{margin:0}"
    + "input,select,textarea{background:#0b0b0f;color:#fff;border:1px solid #2e2e3b;padding:7px 9px;font:inherit;font-size:12.5px}"
    + "input:focus,select:focus,textarea:focus{outline:none;border-color:#27b7ee}"
    + "button{background:#0d2540;color:#8fb2ff;border:1px solid #17407a;padding:6px 11px;font:inherit;font-size:12px;font-weight:700;cursor:pointer}"
    + "button:hover{background:#143f73;color:#fff;border-color:#27b7ee}"
    + "button.primary{background:#143f73;color:#fff;border-color:#27b7ee}"
    + "button.warn{background:#291a0a;border-color:#7a4b15;color:#f08a24}"
    + "button.danger{background:#2a1214;border-color:#7a2a2f;color:#ff8a8a}"
    + "button.mini{padding:3px 8px;font-size:11px}"
    + "pre{margin:0;background:#0b0b0f;border:1px solid #24242f;padding:12px;overflow:auto;max-height:360px;color:#5fe07c;font-size:12px;white-space:pre-wrap}"
    + ".chip{display:inline-block;padding:3px 9px;border:1px solid #2e2e3b;background:#101016;color:#b8bcd0;text-decoration:none;font-size:11.5px}"
    + ".chip:hover,.chip-on{border-color:#27b7ee;background:#143f73;color:#fff}"
    + ".code-line{background:#0b0b0f;border:1px solid #24242f;padding:6px 9px;color:#7cd4f8;font-size:12px;margin-top:6px}";

// ---------------------------------------------------------------------------
// Helpers & API data builders
// ---------------------------------------------------------------------------
define add_log[method, path, status, detail] {
    var entry = {"ts": now_ms[], "method": method, "path": path, "status": status, "detail": detail};
    logs.add[entry];
    while[len[logs] > 60] then {
        logs.remove[0];
    };
};

define find_svc_idx[sid] {
    var i = [0];
    while[i < len[services]] then {
        var s = [services[i]];
        if[s["id"] = sid] then { return[i]; };
        i = i + 1;
    };
    return[-1];
};

define find_inc_idx[iid] {
    var i = [0];
    while[i < len[incidents]] then {
        var it = [incidents[i]];
        if[it["id"] = iid] then { return[i]; };
        i = i + 1;
    };
    return[-1];
};

define compute_overview[] {
    var online = [0];
    var degraded = [0];
    var down = [0];
    var lat_sum = [0];
    var cpu_sum = [0];
    var mem_sum = [0];
    var i = [0];
    while[i < len[services]] then {
        var s = [services[i]];
        var st = [s["status"]];
        if[st = "ONLINE"] then { online = online + 1; }
        else if[st = "DEGRADED"] then { degraded = degraded + 1; }
        else { down = down + 1; };
        lat_sum = lat_sum + s["latency"];
        cpu_sum = cpu_sum + s["cpu"];
        mem_sum = mem_sum + s["mem"];
        i = i + 1;
    };
    var scount = [len[services]];
    var avg_lat = [0];
    var avg_cpu = [0];
    if[scount > 0] then {
        avg_lat = lat_sum / scount;
        avg_cpu = cpu_sum / scount;
    };
    var open_inc = [0];
    var crit_inc = [0];
    var j = [0];
    while[j < len[incidents]] then {
        var inc = [incidents[j]];
        if[inc["state"] = "OPEN"] then {
            open_inc = open_inc + 1;
            if[inc["severity"] = "CRITICAL"] then { crit_inc = crit_inc + 1; };
        };
        j = j + 1;
    };
    var up_sec = [(now_ms[] - boot_ms) / 1000];
    var healthy_pct = [0];
    if[scount > 0] then { healthy_pct = (online * 100) / scount; };
    return[{
        "uptime_sec": up_sec,
        "total_requests": total_requests,
        "total_api_calls": total_api_calls,
        "total_errors": total_errors,
        "service_count": scount,
        "online": online,
        "degraded": degraded,
        "down": down,
        "healthy_pct": healthy_pct,
        "avg_latency_ms": avg_lat,
        "avg_cpu_pct": avg_cpu,
        "total_mem_mb": mem_sum,
        "open_incidents": open_inc,
        "critical_incidents": crit_inc,
        "metric_samples": len[metrics]
    }];
};

define sample_metrics[] {
    var cpu = [<random[18, 92]>];
    var lat = [<random[10, 165]>];
    var rps = [<random[85, 290]>];
    metrics.add[{"tick": metric_tick, "cpu": cpu, "latency": lat, "rps": rps}];
    metric_tick = metric_tick + 1;
    while[len[metrics] > 12] then {
        metrics.remove[0];
    };
    // Nudge service telemetry slightly so Overview & Services stay alive
    var i = [0];
    while[i < len[services]] then {
        var s = [services[i]];
        var n_lat = [<random[8, 55]>];
        if[s["status"] = "DEGRADED"] then { n_lat = <random[95, 210]>; };
        if[s["status"] = "DOWN"] then { n_lat = 0; };
        var n_cpu = [<random[15, 88]>];
        if[s["status"] = "DOWN"] then { n_cpu = 0; };
        services[i] = {
            "id": s["id"], "name": s["name"], "region": s["region"],
            "status": s["status"], "latency": n_lat, "cpu": n_cpu,
            "mem": s["mem"], "restarts": s["restarts"]
        };
        i = i + 1;
    };
    return[{"tick": metric_tick - 1, "cpu": cpu, "latency": lat, "rps": rps}];
};

define ping_all_services[] {
    var i = [0];
    while[i < len[services]] then {
        var s = [services[i]];
        var lat = [<random[7, 42]>];
        if[s["status"] = "DEGRADED"] then { lat = <random[90, 180]>; };
        if[s["status"] = "DOWN"] then { lat = 0; };
        services[i] = {
            "id": s["id"], "name": s["name"], "region": s["region"],
            "status": s["status"], "latency": lat, "cpu": s["cpu"],
            "mem": s["mem"], "restarts": s["restarts"]
        };
        i = i + 1;
    };
    return[services];
};

define get_payload[req] {
    var data = [req["form"]];
    var raw = [trim[req["body"]]];
    if[len[raw] > 0 and not data.has["action"] and not data.has["name"] and not data.has["title"]] then {
        attempt {
            var parsed = [json.parse[raw]];
            if[type[parsed] = "dic"] then { data = parsed; };
        } handle[e] {};
    };
    return[data];
};

define status_pill[st] {
    var cls = "pill";
    if[st = "ONLINE" or st = "RESOLVED" or st = "INFO"] then { cls = "pill p-online"; }
    else if[st = "DEGRADED" or st = "WARN"] then { cls = "pill p-degraded"; }
    else if[st = "DOWN" or st = "CRITICAL" or st = "OPEN"] then { cls = "pill p-down"; };
    return[dom.create["span", {"class": cls}, st]];
};

// ---------------------------------------------------------------------------
// Pure-DOM Layout Shell & Components
// ---------------------------------------------------------------------------
define build_shell[active_path, page_title, page_sub, content_node] {
    var doc = dom.create["html", {"lang": "en"}];
    var head = dom.create["head"];
    dom.append[head,
        dom.create["meta", {"charset": "UTF-8"}],
        dom.create["meta", {"name": "viewport", "content": "width=device-width, initial-scale=1.0"}],
        dom.create["title", f"f(page_title) — SpadeScript Ops"],
        dom.create["style", DASH_CSS]
    ];

    var body = dom.create["body"];
    var layout = dom.create["div", {"class": "layout"}];
    var side = dom.create["aside", {"class": "side"}];
    var brand = dom.create["div", {"class": "brand"}];
    dom.append[brand, dom.create["span", "♠ "], "SpadeScript Ops"];
    dom.append[side, brand];

    var nav_items[list] = [
        {"href": "/", "label": "Overview"},
        {"href": "/services", "label": f"Services (f(len[services]))"},
        {"href": "/incidents", "label": f"Incidents (f(len[incidents]))"},
        {"href": "/logs", "label": f"Audit Logs (f(len[logs]))"},
        {"href": "/api", "label": "API Console"},
        {"href": "/app", "label": "WASM Mode 2"}
    ];
    var ni = [0];
    while[ni < len[nav_items]] then {
        var nv = [nav_items[ni]];
        var acls = "nav-a";
        if[nv["href"] = active_path] then { acls = "nav-a nav-active"; };
        dom.append[side, dom.create["a", {"href": nv["href"], "class": acls}, nv["label"]]];
        ni = ni + 1;
    };

    var ov = [compute_overview[]];
    var sm = dom.create["div", {"class": "side-meta"}];
    dom.append[sm,
        dom.create["div", "Runtime: Pure SpadeScript"],
        dom.create["div", "UI Engine: Pure dom.* (0 JS)"],
        dom.create["div", "Uptime: " + cast[ov["uptime_sec"], str] + "s"],
        dom.create["div", f"API hits: f(total_api_calls)"]
    ];
    dom.append[side, sm];

    var main = dom.create["main", {"class": "main"}];
    var topbar = dom.create["div", {"class": "topbar"}];
    var tleft = dom.create["div"];
    dom.append[tleft, dom.create["h1", page_title], dom.create["div", {"class": "sub"}, page_sub]];

    var tright = dom.create["div", {"class": "row"}];
    var f_sample = dom.create["form", {"method": "POST", "action": "/services"}];
    dom.append[f_sample,
        dom.create["input", {"type": "hidden", "name": "action", "value": "sample"}],
        dom.create["input", {"type": "hidden", "name": "back", "value": active_path}],
        dom.create["button", {"type": "submit", "class": "primary"}, "Sample Metrics"]
    ];
    var f_ping = dom.create["form", {"method": "POST", "action": "/services"}];
    dom.append[f_ping,
        dom.create["input", {"type": "hidden", "name": "action", "value": "ping_all"}],
        dom.create["input", {"type": "hidden", "name": "back", "value": active_path}],
        dom.create["button", {"type": "submit"}, "Ping Fleet"]
    ];
    dom.append[tright, f_sample, f_ping, dom.create["a", {"class": "chip", "href": "/api/export"}, "Export JSON"]];

    dom.append[topbar, tleft, tright];
    dom.append[main, topbar, content_node];
    dom.append[layout, side, main];
    dom.append[body, layout];
    dom.append[doc, head, body];
    return["<!DOCTYPE html>\n" + dom.html[doc]];
};

define build_bar_chart[title, field, bar_cls, max_val, suffix] {
    var p = dom.create["div", {"class": "panel"}];
    var h = dom.create["div", {"class": "panel-h"}];
    dom.append[h, dom.create["h2", title], dom.create["span", {"class": "pill"}, f"f(len[metrics]) samples"]];
    var chart = dom.create["div", {"class": "chart"}];
    var i = [0];
    while[i < len[metrics]] then {
        var m = [metrics[i]];
        var val = [m[field]];
        var pct = [0];
        if[max_val > 0] then { pct = (val * 100) / max_val; };
        if[pct > 100] then { pct = 100; };
        if[pct < 6] then { pct = 6; };
        var col = dom.create["div", {"class": "bar-col", "title": "t " + cast[m["tick"], str] + ": " + cast[val, str] + suffix}];
        var bar = dom.create["div", {"class": f"bar f(bar_cls)", "style": f"height:f(pct)%"}];
        var lbl = dom.create["span", {"class": "bar-lbl"}, f"f(val)"];
        dom.append[col, bar, lbl];
        dom.append[chart, col];
        i = i + 1;
    };
    dom.append[p, h, chart];
    return[p];
};

define render_overview[] {
    var wrap = dom.create["div"];
    var ov = [compute_overview[]];

    var kpis = dom.create["div", {"class": "grid-kpi"}];
    var cards[list] = [
        {"l": "Total Requests", "v": cast[ov["total_requests"], str], "s": "API: " + cast[ov["total_api_calls"], str], "c": "kpi-sub"},
        {"l": "Healthy Services", "v": cast[ov["online"], str] + "/" + cast[ov["service_count"], str], "s": cast[ov["healthy_pct"], str] + "% online", "c": "kpi-sub"},
        {"l": "Avg Latency", "v": cast[ov["avg_latency_ms"], str] + " ms", "s": "fleet average", "c": "kpi-sub kpi-warn"},
        {"l": "Avg CPU Load", "v": cast[ov["avg_cpu_pct"], str] + "%", "s": "Mem: " + cast[ov["total_mem_mb"], str] + " MB", "c": "kpi-sub"},
        {"l": "Open Incidents", "v": cast[ov["open_incidents"], str], "s": "Critical: " + cast[ov["critical_incidents"], str], "c": "kpi-sub kpi-bad"},
        {"l": "Uptime", "v": cast[ov["uptime_sec"], str] + "s", "s": "Errors: " + cast[ov["total_errors"], str], "c": "kpi-sub"}
    ];
    var ci = [0];
    while[ci < len[cards]] then {
        var c = [cards[ci]];
        var card = dom.create["div", {"class": "kpi"}];
        dom.append[card,
            dom.create["div", {"class": "kpi-lbl"}, c["l"]],
            dom.create["div", {"class": "kpi-val"}, c["v"]],
            dom.create["div", {"class": c["c"]}, c["s"]]
        ];
        dom.append[kpis, card];
        ci = ci + 1;
    };
    dom.append[wrap, kpis];

    var charts = dom.create["div", {"class": "grid-2"}];
    dom.append[charts,
        build_bar_chart["CPU Telemetry (%)", "cpu", "", 100, "%"],
        build_bar_chart["Latency Telemetry (ms)", "latency", "bar-lat", 180, "ms"]
    ];
    dom.append[wrap, charts];
    dom.append[wrap, build_bar_chart["Throughput (RPS)", "rps", "bar-rps", 300, " rps"]];

    var bottom = dom.create["div", {"class": "grid-2"}];

    var sp = dom.create["div", {"class": "panel"}];
    var sh = dom.create["div", {"class": "panel-h"}];
    dom.append[sh, dom.create["h2", "Service Health"], dom.create["a", {"class": "chip", "href": "/services"}, "Manage all"]];
    var stbl = dom.create["table"];
    var sth = dom.create["thead"];
    var shr = dom.create["tr"];
    dom.append[shr, dom.create["th", "Service"], dom.create["th", "Region"], dom.create["th", "Status"], dom.create["th", "Latency"]];
    dom.append[sth, shr];
    var stb = dom.create["tbody"];
    var si = [0];
    while[si < len[services]] then {
        var s = [services[si]];
        var tr = dom.create["tr"];
        var td_st = dom.create["td"];
        dom.append[td_st, status_pill[s["status"]]];
        dom.append[tr, dom.create["td", s["name"]], dom.create["td", s["region"]], td_st, dom.create["td", cast[s["latency"], str] + " ms"]];
        dom.append[stb, tr];
        si = si + 1;
    };
    dom.append[stbl, sth, stb];
    dom.append[sp, sh, stbl];

    var ip = dom.create["div", {"class": "panel"}];
    var ih = dom.create["div", {"class": "panel-h"}];
    dom.append[ih, dom.create["h2", "Recent Incidents"], dom.create["a", {"class": "chip", "href": "/incidents"}, "View all"]];
    var itbl = dom.create["table"];
    var ith = dom.create["thead"];
    var ihr = dom.create["tr"];
    dom.append[ihr, dom.create["th", "Severity"], dom.create["th", "Title"], dom.create["th", "State"]];
    dom.append[ith, ihr];
    var itb = dom.create["tbody"];
    var ii = [0];
    while[ii < len[incidents] and ii < 5] then {
        var inc = [incidents[ii]];
        var itr = dom.create["tr"];
        var td_sev = dom.create["td"];
        dom.append[td_sev, status_pill[inc["severity"]]];
        var td_state = dom.create["td"];
        dom.append[td_state, status_pill[inc["state"]]];
        dom.append[itr, td_sev, dom.create["td", inc["title"]], td_state];
        dom.append[itb, itr];
        ii = ii + 1;
    };
    dom.append[itbl, ith, itb];
    dom.append[ip, ih, itbl];

    dom.append[bottom, sp, ip];
    dom.append[wrap, bottom];
    return[build_shell["/", "Overview Dashboard", "Pure SpadeScript HTTP server + live JSON APIs + pure dom.* charts", wrap]];
};

define render_services[filter_status, filter_region] {
    var wrap = dom.create["div"];

    // Add Service POST form
    var add_p = dom.create["div", {"class": "panel"}];
    dom.append[add_p, dom.create["h2", "Register New Service (POST -> /services)"]];
    var af = dom.create["form", {"method": "POST", "action": "/services", "class": "row", "style": "margin-top:10px"}];
    dom.append[af,
        dom.create["input", {"type": "hidden", "name": "action", "value": "add"}],
        dom.create["input", {"type": "text", "name": "name", "placeholder": "service-name", "autocomplete": "off"}],
        dom.create["select", {"name": "region"},
            dom.create["option", {"value": "ap-south"}, "ap-south"],
            dom.create["option", {"value": "eu-west"}, "eu-west"],
            dom.create["option", {"value": "us-east"}, "us-east"],
            dom.create["option", {"value": "us-west"}, "us-west"]
        ],
        dom.create["input", {"type": "text", "name": "mem", "value": "256", "style": "width:86px", "placeholder": "MB"}],
        dom.create["button", {"type": "submit", "class": "primary"}, "Add Service"]
    ];
    dom.append[add_p, af];
    dom.append[wrap, add_p];

    // Filter bar
    var fp = dom.create["div", {"class": "panel"}];
    var fh = dom.create["div", {"class": "panel-h"}];
    dom.append[fh, dom.create["h2", "Service Fleet"]];
    var frow = dom.create["div", {"class": "row"}];
    var statuses[list] = ["ALL", "ONLINE", "DEGRADED", "DOWN"];
    var si = [0];
    while[si < len[statuses]] then {
        var sv = [statuses[si]];
        var ccls = "chip";
        if[sv = filter_status] then { ccls = "chip chip-on"; };
        var href = "/services";
        if[sv != "ALL"] then { href = f"/services?status=f(sv)"; };
        dom.append[frow, dom.create["a", {"href": href, "class": ccls}, sv]];
        si = si + 1;
    };
    dom.append[fh, frow];

    var tbl = dom.create["table"];
    var th = dom.create["thead"];
    var hr = dom.create["tr"];
    dom.append[hr,
        dom.create["th", "ID"], dom.create["th", "Name"], dom.create["th", "Region"],
        dom.create["th", "Status"], dom.create["th", "Latency"], dom.create["th", "CPU"],
        dom.create["th", "Mem"], dom.create["th", "Restarts"], dom.create["th", "Actions"]
    ];
    dom.append[th, hr];
    var tb = dom.create["tbody"];
    var shown = [0];
    var i = [0];
    while[i < len[services]] then {
        var s = [services[i]];
        var ok_st = [filter_status = "ALL" or s["status"] = filter_status];
        var ok_rg = [filter_region = "ALL" or s["region"] = filter_region];
        if[ok_st and ok_rg] then {
            shown = shown + 1;
            var tr = dom.create["tr"];
            var td_st = dom.create["td"];
            dom.append[td_st, status_pill[s["status"]]];
            var td_act = dom.create["td"];
            var arow = dom.create["div", {"class": "row"}];
            var sid_s = [cast[s["id"], str]];

            var f1 = dom.create["form", {"method": "POST", "action": "/services"}];
            dom.append[f1, dom.create["input", {"type": "hidden", "name": "action", "value": "ping"}], dom.create["input", {"type": "hidden", "name": "id", "value": sid_s}], dom.create["button", {"type": "submit", "class": "mini"}, "Ping"]];
            var f2 = dom.create["form", {"method": "POST", "action": "/services"}];
            dom.append[f2, dom.create["input", {"type": "hidden", "name": "action", "value": "cycle"}], dom.create["input", {"type": "hidden", "name": "id", "value": sid_s}], dom.create["button", {"type": "submit", "class": "mini warn"}, "Cycle"]];
            var f3 = dom.create["form", {"method": "POST", "action": "/services"}];
            dom.append[f3, dom.create["input", {"type": "hidden", "name": "action", "value": "restart"}], dom.create["input", {"type": "hidden", "name": "id", "value": sid_s}], dom.create["button", {"type": "submit", "class": "mini"}, "Restart"]];
            var f4 = dom.create["form", {"method": "POST", "action": "/services"}];
            dom.append[f4, dom.create["input", {"type": "hidden", "name": "action", "value": "delete"}], dom.create["input", {"type": "hidden", "name": "id", "value": sid_s}], dom.create["button", {"type": "submit", "class": "mini danger"}, "Delete"]];

            dom.append[arow, f1, f2, f3, f4];
            dom.append[td_act, arow];
            dom.append[tr,
                dom.create["td", "#" + cast[s["id"], str]],
                dom.create["td", s["name"]],
                dom.create["td", s["region"]],
                td_st,
                dom.create["td", cast[s["latency"], str] + " ms"],
                dom.create["td", cast[s["cpu"], str] + "%"],
                dom.create["td", cast[s["mem"], str] + " MB"],
                dom.create["td", cast[s["restarts"], str]],
                td_act
            ];
            dom.append[tb, tr];
        };
        i = i + 1;
    };
    if[shown = 0] then {
        var er = dom.create["tr"];
        dom.append[er, dom.create["td", {"colspan": "9", "style": "color:#8a8c9a;text-align:center"}, "No services match filter."]];
        dom.append[tb, er];
    };
    dom.append[tbl, th, tb];
    dom.append[fp, fh, tbl];
    dom.append[wrap, fp];
    return[build_shell["/services", "Service Fleet", "POST-based mutations with 303 redirect — URL stays clean", wrap]];
};

define render_incidents[filter_state] {
    var wrap = dom.create["div"];

    var cp = dom.create["div", {"class": "panel"}];
    dom.append[cp, dom.create["h2", "Report Incident (POST -> /incidents)"]];
    var cf = dom.create["form", {"method": "POST", "action": "/incidents", "class": "row", "style": "margin-top:10px"}];
    dom.append[cf,
        dom.create["input", {"type": "hidden", "name": "action", "value": "add"}],
        dom.create["select", {"name": "severity"},
            dom.create["option", {"value": "CRITICAL"}, "CRITICAL"],
            dom.create["option", {"value": "WARN"}, "WARN"],
            dom.create["option", {"value": "INFO"}, "INFO"]
        ],
        dom.create["input", {"type": "text", "name": "service", "placeholder": "service (e.g. api-router)", "autocomplete": "off"}],
        dom.create["input", {"type": "text", "name": "title", "placeholder": "Incident summary", "autocomplete": "off", "style": "min-width:220px"}],
        dom.create["button", {"type": "submit", "class": "primary"}, "Create"]
    ];
    dom.append[cp, cf];
    dom.append[wrap, cp];

    var lp = dom.create["div", {"class": "panel"}];
    var lh = dom.create["div", {"class": "panel-h"}];
    dom.append[lh, dom.create["h2", "Incident Feed"]];
    var frow = dom.create["div", {"class": "row"}];
    var states[list] = ["ALL", "OPEN", "RESOLVED"];
    var si = [0];
    while[si < len[states]] then {
        var st = [states[si]];
        var ccls = "chip";
        if[st = filter_state] then { ccls = "chip chip-on"; };
        var href = "/incidents";
        if[st != "ALL"] then { href = f"/incidents?state=f(st)"; };
        dom.append[frow, dom.create["a", {"href": href, "class": ccls}, st]];
        si = si + 1;
    };
    dom.append[lh, frow];

    var tbl = dom.create["table"];
    var th = dom.create["thead"];
    var hr = dom.create["tr"];
    dom.append[hr, dom.create["th", "ID"], dom.create["th", "Severity"], dom.create["th", "Service"], dom.create["th", "Title"], dom.create["th", "State"], dom.create["th", "Actions"]];
    dom.append[th, hr];
    var tb = dom.create["tbody"];
    var i = [len[incidents] - 1];
    while[i >= 0] then {
        var inc = [incidents[i]];
        if[filter_state = "ALL" or inc["state"] = filter_state] then {
            var tr = dom.create["tr"];
            var td_sev = dom.create["td"]; dom.append[td_sev, status_pill[inc["severity"]]];
            var td_st = dom.create["td"]; dom.append[td_st, status_pill[inc["state"]]];
            var td_act = dom.create["td"];
            var arow = dom.create["div", {"class": "row"}];
            var iid_s = [cast[inc["id"], str]];
            var tlbl = "Resolve";
            if[inc["state"] = "RESOLVED"] then { tlbl = "Reopen"; };
            var f1 = dom.create["form", {"method": "POST", "action": "/incidents"}];
            dom.append[f1, dom.create["input", {"type": "hidden", "name": "action", "value": "toggle"}], dom.create["input", {"type": "hidden", "name": "id", "value": iid_s}], dom.create["button", {"type": "submit", "class": "mini"}, tlbl]];
            var f2 = dom.create["form", {"method": "POST", "action": "/incidents"}];
            dom.append[f2, dom.create["input", {"type": "hidden", "name": "action", "value": "delete"}], dom.create["input", {"type": "hidden", "name": "id", "value": iid_s}], dom.create["button", {"type": "submit", "class": "mini danger"}, "Delete"]];
            dom.append[arow, f1, f2];
            dom.append[td_act, arow];
            dom.append[tr, dom.create["td", "#" + cast[inc["id"], str]], td_sev, dom.create["td", inc["service"]], dom.create["td", inc["title"]], td_st, td_act];
            dom.append[tb, tr];
        };
        i = i - 1;
    };
    dom.append[tbl, th, tb];
    dom.append[lp, lh, tbl];
    dom.append[wrap, lp];
    return[build_shell["/incidents", "Incident Center", "Track, resolve, and audit service incidents purely in SpadeScript", wrap]];
};

define render_logs[] {
    var wrap = dom.create["div"];
    var p = dom.create["div", {"class": "panel"}];
    var h = dom.create["div", {"class": "panel-h"}];
    dom.append[h, dom.create["h2", f"HTTP & API Audit Log (f(len[logs]) entries)"]];
    var cf = dom.create["form", {"method": "POST", "action": "/logs"}];
    dom.append[cf, dom.create["input", {"type": "hidden", "name": "action", "value": "clear"}], dom.create["button", {"type": "submit", "class": "danger"}, "Clear Logs"]];
    dom.append[h, cf];

    var tbl = dom.create["table"];
    var th = dom.create["thead"];
    var hr = dom.create["tr"];
    dom.append[hr, dom.create["th", "Age (s)"], dom.create["th", "Method"], dom.create["th", "Path"], dom.create["th", "Status"], dom.create["th", "Detail"]];
    dom.append[th, hr];
    var tb = dom.create["tbody"];
    var now = [now_ms[]];
    var i = [len[logs] - 1];
    while[i >= 0] then {
        var lg = [logs[i]];
        var age = [(now - lg["ts"]) / 1000];
        var tr = dom.create["tr"];
        var td_s = dom.create["td"];
        var sc = "pill p-online";
        if[lg["status"] >= 400] then { sc = "pill p-down"; }
        else if[lg["status"] >= 300] then { sc = "pill p-degraded"; };
        dom.append[td_s, dom.create["span", {"class": sc}, cast[lg["status"], str]]];
        dom.append[tr, dom.create["td", f"f(age)s"], dom.create["td", lg["method"]], dom.create["td", lg["path"]], td_s, dom.create["td", lg["detail"]]];
        dom.append[tb, tr];
        i = i - 1;
    };
    dom.append[tbl, th, tb];
    dom.append[p, h, tbl];
    dom.append[wrap, p];
    return[build_shell["/logs", "Audit & Request Logs", "Every SSR page load and JSON API request recorded live", wrap]];
};

define render_api_console[] {
    var wrap = dom.create["div"];

    var tp = dom.create["div", {"class": "panel"}];
    dom.append[tp, dom.create["h2", "Live API Tester (Pure Server-Side Execution)"]];
    var tf = dom.create["form", {"method": "POST", "action": "/api", "class": "row", "style": "margin-top:10px"}];
    dom.append[tf,
        dom.create["select", {"name": "endpoint"},
            dom.create["option", {"value": "/api/overview"}, "GET /api/overview"],
            dom.create["option", {"value": "/api/services"}, "GET /api/services"],
            dom.create["option", {"value": "/api/incidents"}, "GET /api/incidents"],
            dom.create["option", {"value": "/api/metrics"}, "GET /api/metrics"],
            dom.create["option", {"value": "/api/logs"}, "GET /api/logs"],
            dom.create["option", {"value": "/api/export"}, "GET /api/export"],
            dom.create["option", {"value": "POST:/api/metrics"}, "POST /api/metrics (new sample)"]
        ],
        dom.create["button", {"type": "submit", "class": "primary"}, "Execute Request"]
    ];
    dom.append[tp, tf];
    dom.append[wrap, tp];

    var rp = dom.create["div", {"class": "panel"}];
    var rh = dom.create["div", {"class": "panel-h"}];
    dom.append[rh,
        dom.create["h2", f"Response — f(last_api_method) f(last_api_endpoint)"],
        dom.create["div", {"class": "row"},
            dom.create["span", {"class": "pill p-online"}, f"HTTP f(last_api_status)"],
            dom.create["span", {"class": "pill"}, f"f(last_api_ms) ms"]
        ]
    ];
    dom.append[rp, rh, dom.create["pre", last_api_json]];
    dom.append[wrap, rp];

    var dp = dom.create["div", {"class": "panel"}];
    dom.append[dp,
        dom.create["h2", "REST Endpoint Reference"],
        dom.create["div", {"class": "code-line"}, "GET  /api/overview  — KPI metrics & uptime"],
        dom.create["div", {"class": "code-line"}, "GET  /api/services  — Service fleet JSON"],
        dom.create["div", {"class": "code-line"}, "POST /api/services  — {\"name\":\"cache\",\"region\":\"eu-west\",\"mem\":128}"],
        dom.create["div", {"class": "code-line"}, "GET  /api/incidents — Incident list JSON"],
        dom.create["div", {"class": "code-line"}, "POST /api/incidents — {\"severity\":\"WARN\",\"service\":\"cache\",\"title\":\"Spike\"}"],
        dom.create["div", {"class": "code-line"}, "GET  /api/metrics   — Telemetry series JSON"],
        dom.create["div", {"class": "code-line"}, "POST /api/metrics   — Record new CPU/Latency/RPS sample"],
        dom.create["div", {"class": "code-line"}, "GET  /api/export    — Full dashboard JSON snapshot"]
    ];
    dom.append[wrap, dp];
    return[build_shell["/api", "Interactive API Console", "Inspect live JSON payloads produced by SpadeScript json.stringify", wrap]];
};

// ---------------------------------------------------------------------------
// Mode 2: Browser WASM Client Dashboard (zero hand-written JavaScript)
// ---------------------------------------------------------------------------
var CLIENT_DASH_SS = "var series[list] = [28, 46, 35, 62, 54, 78];\n"
    + "var rps_input = [\"180\"];\n"
    + "var latency_input = [\"24\"];\n"
    + "var last_inspect = [\"Click 'Inspect DOM + JSON' to serialize the live chart tree.\"];\n"
    + "var cycle_status = [\"not run\"];\n"
    + "\n"
    + "define render_wasm_dash[] {\n"
    + "    var layout = dom.create[\"div\", {\"class\": \"layout\"}];\n"
    + "    var side = dom.create[\"aside\", {\"class\": \"side\"}];\n"
    + "    var brand = dom.create[\"div\", {\"class\": \"brand\"}];\n"
    + "    dom.append[brand, dom.create[\"span\", \"♠ \"], \"SpadeScript WASM\"];\n"
    + "    dom.append[side, brand,\n"
    + "        dom.create[\"a\", {\"href\": \"/\", \"class\": \"nav-a\"}, \"Overview (SSR)\"],\n"
    + "        dom.create[\"a\", {\"href\": \"/services\", \"class\": \"nav-a\"}, \"Services (SSR)\"],\n"
    + "        dom.create[\"a\", {\"href\": \"/incidents\", \"class\": \"nav-a\"}, \"Incidents (SSR)\"],\n"
    + "        dom.create[\"a\", {\"href\": \"/logs\", \"class\": \"nav-a\"}, \"Audit Logs (SSR)\"],\n"
    + "        dom.create[\"a\", {\"href\": \"/api\", \"class\": \"nav-a\"}, \"API Console (SSR)\"],\n"
    + "        dom.create[\"a\", {\"href\": \"/app\", \"class\": \"nav-a nav-active\"}, \"WASM Mode 2\"]\n"
    + "    ];\n"
    + "\n"
    + "    var main = dom.create[\"main\", {\"class\": \"main\"}];\n"
    + "    var tb = dom.create[\"div\", {\"class\": \"topbar\"}];\n"
    + "    var tl = dom.create[\"div\"];\n"
    + "    dom.append[tl, dom.create[\"h1\", \"Mode 2 — Client-Side WASM Dashboard\"],\n"
    + "        dom.create[\"div\", {\"class\": \"sub\"}, \"Zero hand-written JS: live dom.* rendering & state inside WebAssembly\"]];\n"
    + "    dom.append[tb, tl, dom.create[\"span\", {\"class\": \"pill p-online\"}, \"WASM LIVE\"]];\n"
    + "    dom.append[main, tb];\n"
    + "\n"
    + "    var sum = [0];\n"
    + "    var peak = [0];\n"
    + "    var i = [0];\n"
    + "    while[i < len[series]] then {\n"
    + "        var v = [series[i]];\n"
    + "        sum = sum + v;\n"
    + "        if[v > peak] then { peak = v; };\n"
    + "        i = i + 1;\n"
    + "    };\n"
    + "    var avg = [0];\n"
    + "    if[len[series] > 0] then { avg = sum / len[series]; };\n"
    + "\n"
    + "    var rps_n = [180];\n"
    + "    var lat_n = [24];\n"
    + "    attempt { rps_n = cast[rps_input, int]; } handle[_] {};\n"
    + "    attempt { lat_n = cast[latency_input, int]; } handle[_] {};\n"
    + "    var cap_min = [rps_n * 60];\n"
    + "    var budget = [100];\n"
    + "    if[lat_n > 100] then { budget = 95; } else if[lat_n > 50] then { budget = 98; };\n"
    + "\n"
    + "    var kpis = dom.create[\"div\", {\"class\": \"grid-kpi\"}];\n"
    + "    var k1 = dom.create[\"div\", {\"class\": \"kpi\"}];\n"
    + "    dom.append[k1, dom.create[\"div\", {\"class\": \"kpi-lbl\"}, \"Samples\"], dom.create[\"div\", {\"class\": \"kpi-val\"}, cast[len[series], str]]];\n"
    + "    var k2 = dom.create[\"div\", {\"class\": \"kpi\"}];\n"
    + "    dom.append[k2, dom.create[\"div\", {\"class\": \"kpi-lbl\"}, \"Avg Load\"], dom.create[\"div\", {\"class\": \"kpi-val\"}, f\"f(avg)%\"]];\n"
    + "    var k3 = dom.create[\"div\", {\"class\": \"kpi\"}];\n"
    + "    dom.append[k3, dom.create[\"div\", {\"class\": \"kpi-lbl\"}, \"Peak Load\"], dom.create[\"div\", {\"class\": \"kpi-val\"}, f\"f(peak)%\"]];\n"
    + "    var k4 = dom.create[\"div\", {\"class\": \"kpi\"}];\n"
    + "    dom.append[k4, dom.create[\"div\", {\"class\": \"kpi-lbl\"}, \"Est Req/Min\"], dom.create[\"div\", {\"class\": \"kpi-val\"}, cast[cap_min, str]]];\n"
    + "    var k5 = dom.create[\"div\", {\"class\": \"kpi\"}];\n"
    + "    dom.append[k5, dom.create[\"div\", {\"class\": \"kpi-lbl\"}, \"SLA Target\"], dom.create[\"div\", {\"class\": \"kpi-val\"}, f\"f(budget)%\"]];\n"
    + "    dom.append[kpis, k1, k2, k3, k4, k5];\n"
    + "    dom.append[main, kpis];\n"
    + "\n"
    + "    var cp = dom.create[\"div\", {\"class\": \"panel\"}];\n"
    + "    var ch = dom.create[\"div\", {\"class\": \"panel-h\"}];\n"
    + "    var crows = dom.create[\"div\", {\"class\": \"row\"}];\n"
    + "    dom.append[crows,\n"
    + "        dom.create[\"button\", {\"id\": \"w-add\", \"class\": \"primary\"}, \"+ Random Sample\"],\n"
    + "        dom.create[\"button\", {\"id\": \"w-pop\"}, \"Remove Last\"],\n"
    + "        dom.create[\"button\", {\"id\": \"w-clear\", \"class\": \"danger\"}, \"Reset\"],\n"
    + "        dom.create[\"button\", {\"id\": \"w-inspect\"}, \"Inspect DOM + JSON\"],\n"
    + "        dom.create[\"button\", {\"id\": \"w-cycle\"}, \"Test Cycle Guards\"]\n"
    + "    ];\n"
    + "    dom.append[ch, dom.create[\"h2\", \"Interactive Pure-DOM Chart (WASM)\"], crows];\n"
    + "    var chart = dom.create[\"div\", {\"class\": \"chart\"}];\n"
    + "    var j = [0];\n"
    + "    while[j < len[series]] then {\n"
    + "        var pct = [series[j]];\n"
    + "        if[pct < 6] then { pct = 6; };\n"
    + "        if[pct > 100] then { pct = 100; };\n"
    + "        var col = dom.create[\"div\", {\"class\": \"bar-col\"}];\n"
    + "        var bcls = \"bar\";\n"
    + "        if[pct >= 75] then { bcls = \"bar bar-lat\"; };\n"
    + "        dom.append[col, dom.create[\"div\", {\"class\": bcls, \"style\": f\"height:f(pct)%\"}], dom.create[\"span\", {\"class\": \"bar-lbl\"}, cast[series[j], str]]];\n"
    + "        dom.append[chart, col];\n"
    + "        j = j + 1;\n"
    + "    };\n"
    + "    dom.append[cp, ch, chart];\n"
    + "    dom.append[main, cp];\n"
    + "\n"
    + "    var sp = dom.create[\"div\", {\"class\": \"panel\"}];\n"
    + "    dom.append[sp, dom.create[\"h2\", \"Instant Capacity / SLA Calculator\"]];\n"
    + "    var sf = dom.create[\"form\", {\"id\": \"w-calc-form\", \"class\": \"row\", \"style\": \"margin-top:10px\"}];\n"
    + "    dom.append[sf,\n"
    + "        dom.create[\"span\", \"RPS:\"], dom.create[\"input\", {\"id\": \"w-rps\", \"type\": \"text\", \"value\": rps_input, \"style\": \"width:90px\"}],\n"
    + "        dom.create[\"span\", \"Latency (ms):\"], dom.create[\"input\", {\"id\": \"w-lat\", \"type\": \"text\", \"value\": latency_input, \"style\": \"width:90px\"}],\n"
    + "        dom.create[\"button\", {\"type\": \"submit\", \"class\": \"primary\"}, \"Recalculate\"],\n"
    + "        dom.create[\"span\", {\"class\": \"pill\"}, f\"Cycle Guards: f(cycle_status)\"]\n"
    + "    ];\n"
    + "    dom.append[sp, sf];\n"
    + "    dom.append[main, sp];\n"
    + "\n"
    + "    var ip = dom.create[\"div\", {\"class\": \"panel\"}];\n"
    + "    dom.append[ip, dom.create[\"h2\", \"Live DOM / JSON Inspector\"], dom.create[\"pre\", last_inspect]];\n"
    + "    dom.append[main, ip];\n"
    + "\n"
    + "    dom.append[layout, side, main];\n"
    + "    web.set_html[\"#app\", dom.html[layout]];\n"
    + "    web.on[\"#w-add\", \"click\", \"on_add\"];\n"
    + "    web.on[\"#w-pop\", \"click\", \"on_pop\"];\n"
    + "    web.on[\"#w-clear\", \"click\", \"on_clear\"];\n"
    + "    web.on[\"#w-inspect\", \"click\", \"on_inspect\"];\n"
    + "    web.on[\"#w-cycle\", \"click\", \"on_cycle\"];\n"
    + "    web.on[\"#w-calc-form\", \"submit\", \"on_calc\"];\n"
    + "};\n"
    + "\n"
    + "define on_add[] {\n"
    + "    var v = [<random[12, 98]>];\n"
    + "    series.add[v];\n"
    + "    while[len[series] > 16] then { series.remove[0]; };\n"
    + "    write[f\"added sample: f(v)%\"];\n"
    + "    render_wasm_dash[];\n"
    + "};\n"
    + "define on_pop[] {\n"
    + "    if[len[series] > 0] then { series.remove[len[series] - 1]; };\n"
    + "    render_wasm_dash[];\n"
    + "};\n"
    + "define on_clear[] {\n"
    + "    series = [25, 50];\n"
    + "    render_wasm_dash[];\n"
    + "};\n"
    + "define on_calc[] {\n"
    + "    rps_input = web.get_value[\"#w-rps\"];\n"
    + "    latency_input = web.get_value[\"#w-lat\"];\n"
    + "    write[f\"recalc rps=f(rps_input) lat=f(latency_input)ms\"];\n"
    + "    render_wasm_dash[];\n"
    + "};\n"
    + "define on_inspect[] {\n"
    + "    var node = dom.create[\"section\", {\"id\": \"snapshot\"},\n"
    + "        dom.create[\"h3\", \"SpadeScript DOM Tree\"],\n"
    + "        dom.create[\"p\", f\"samples=f(len[series])\"]\n"
    + "    ];\n"
    + "    last_inspect = f\"HTML:\\nf(dom.html[node])\\n\\nJSON:\\nf(node.to_json[])\";\n"
    + "    write[\"inspected DOM + JSON\"];\n"
    + "    render_wasm_dash[];\n"
    + "};\n"
    + "define on_cycle[] {\n"
    + "    var cyc = dom.create[\"div\"];\n"
    + "    cyc.children = [[cyc]];\n"
    + "    var caught = [0];\n"
    + "    attempt { var _a = dom.text[cyc]; } handle[_] { caught = caught + 1; };\n"
    + "    attempt { var _b = dom.html[cyc]; } handle[_] { caught = caught + 1; };\n"
    + "    attempt { var _c = dom.query[cyc, \"span\"]; } handle[_] { caught = caught + 1; };\n"
    + "    attempt { var _d = cyc.to_json[]; } handle[_] { caught = caught + 1; };\n"
    + "    cycle_status = f\"f(caught)/4 caught\";\n"
    + "    write[f\"cycle guards: f(cycle_status)\"];\n"
    + "    render_wasm_dash[];\n"
    + "};\n"
    + "render_wasm_dash[];\n";

// ---------------------------------------------------------------------------
// Server startup & router
// ---------------------------------------------------------------------------
var port_num = [8080];
attempt {
    var env_p = [trim[env_get["PORT" | default: "8080"]]];
    if[len[env_p] > 0] then { port_num = cast[env_p, int]; };
} handle[_] {};

var bound = [server.start[port_num | host: "0.0.0.0", wasm_dir: "web"]];
add_log["BOOT", "/", 200, f"SpadeScript Ops Dashboard started on 0.0.0.0:f(bound)"];
write[f"SpadeScript Ops Dashboard live on 0.0.0.0:f(bound)"];
write[f"  Overview  : http://127.0.0.1:f(bound)/"];
write[f"  Services  : http://127.0.0.1:f(bound)/services"];
write[f"  Incidents : http://127.0.0.1:f(bound)/incidents"];
write[f"  Audit Logs: http://127.0.0.1:f(bound)/logs"];
write[f"  API Console: http://127.0.0.1:f(bound)/api"];
write[f"  WASM Mode2: http://127.0.0.1:f(bound)/app"];

while[true] then {
    var req = [server.next[]];
    if[req = null] then { break[]; };

    attempt {
        var method = [req["method"]];
        var path = [req["path"]];
        var query = [req["query"]];
        total_requests = total_requests + 1;

        // ---------------- JSON REST APIs ----------------
        if[path = "/api/overview"] then {
            total_api_calls = total_api_calls + 1;
            var ov = [compute_overview[]];
            add_log[method, path, 200, "overview json"];
            server.json[req, ov];
        } else if[path = "/api/services" and method = "GET"] then {
            total_api_calls = total_api_calls + 1;
            add_log[method, path, 200, f"f(len[services]) services"];
            server.json[req, services];
        } else if[path = "/api/services" and method = "POST"] then {
            total_api_calls = total_api_calls + 1;
            var body = [get_payload[req]];
            var sname = [""];
            if[body.has["name"]] then { sname = trim[body["name"]]; };
            var reg = ["ap-south"];
            if[body.has["region"]] then { reg = trim[body["region"]]; };
            var mem = [256];
            if[body.has["mem"]] then { attempt { mem = cast[body["mem"], int]; } handle[_] {}; };
            if[len[sname] = 0] then {
                total_errors = total_errors + 1;
                add_log[method, path, 400, "missing name"];
                server.json[req, {"error": "field 'name' is required"} | status: 400];
            } else {
                var item = {"id": next_svc_id, "name": sname, "region": reg, "status": "ONLINE", "latency": <random[10, 40]>, "cpu": <random[18, 55]>, "mem": mem, "restarts": 0};
                next_svc_id = next_svc_id + 1;
                services.add[item];
                add_log[method, path, 201, f"created f(sname)"];
                server.json[req, item | status: 201];
            };
        } else if[path = "/api/incidents" and method = "GET"] then {
            total_api_calls = total_api_calls + 1;
            add_log[method, path, 200, f"f(len[incidents]) incidents"];
            server.json[req, incidents];
        } else if[path = "/api/incidents" and method = "POST"] then {
            total_api_calls = total_api_calls + 1;
            var ib = [get_payload[req]];
            var ititle = [""];
            if[ib.has["title"]] then { ititle = trim[ib["title"]]; };
            var isev = ["WARN"];
            if[ib.has["severity"]] then { isev = upper[trim[ib["severity"]]]; };
            var isvc = ["system"];
            if[ib.has["service"]] then { isvc = trim[ib["service"]]; };
            if[len[ititle] = 0] then {
                total_errors = total_errors + 1;
                server.json[req, {"error": "field 'title' is required"} | status: 400];
            } else {
                var inc_new = {"id": next_inc_id, "severity": isev, "service": isvc, "title": ititle, "state": "OPEN", "ts": now_ms[]};
                next_inc_id = next_inc_id + 1;
                incidents.add[inc_new];
                add_log[method, path, 201, f"reported f(isev): f(ititle)"];
                server.json[req, inc_new | status: 201];
            };
        } else if[path = "/api/metrics" and method = "POST"] then {
            total_api_calls = total_api_calls + 1;
            var mp = [sample_metrics[]];
            add_log[method, path, 201, "sampled metrics"];
            server.json[req, mp | status: 201];
        } else if[path = "/api/metrics"] then {
            total_api_calls = total_api_calls + 1;
            add_log[method, path, 200, f"f(len[metrics]) samples"];
            server.json[req, metrics];
        } else if[path = "/api/logs"] then {
            total_api_calls = total_api_calls + 1;
            server.json[req, logs];
        } else if[path = "/api/export"] then {
            total_api_calls = total_api_calls + 1;
            add_log[method, path, 200, "full export"];
            server.json[req, {"overview": compute_overview[], "services": services, "incidents": incidents, "metrics": metrics}];

        // ---------------- Mode 2: Browser WASM App ----------------
        } else if[path = "/app"] then {
            add_log[method, path, 200, "served WASM Mode 2 dashboard"];
            server.app[req, "SpadeScript Ops — WASM Mode 2", CLIENT_DASH_SS | mount_id: "app", css: DASH_CSS];

        // ---------------- Mode 1: Pure DOM SSR Views ----------------
        } else if[path = "/"] then {
            add_log[method, path, 200, "render overview"];
            server.html[req, render_overview[]];

        } else if[path = "/services" and method = "POST"] then {
            var fm = [req["form"]];
            var act = [""];
            if[fm.has["action"]] then { act = fm["action"]; };
            var back = ["/services"];
            if[fm.has["back"]] then { back = fm["back"]; };

            if[act = "sample"] then {
                sample_metrics[];
                add_log[method, path, 303, "sampled fleet metrics"];
            } else if[act = "ping_all"] then {
                ping_all_services[];
                add_log[method, path, 303, "pinged all services"];
            } else if[act = "add"] then {
                var nm = [""];
                if[fm.has["name"]] then { nm = trim[fm["name"]]; };
                var rg = ["ap-south"];
                if[fm.has["region"]] then { rg = trim[fm["region"]]; };
                var mm = [256];
                if[fm.has["mem"]] then { attempt { mm = cast[trim[fm["mem"]], int]; } handle[_] {}; };
                if[len[nm] > 0] then {
                    services.add[{"id": next_svc_id, "name": nm, "region": rg, "status": "ONLINE", "latency": <random[9, 45]>, "cpu": <random[15, 60]>, "mem": mm, "restarts": 0}];
                    next_svc_id = next_svc_id + 1;
                    add_log[method, path, 303, f"added service f(nm)"];
                };
            } else if[act = "ping" and fm.has["id"]] then {
                var idx = [find_svc_idx[cast[fm["id"], int]]];
                if[idx >= 0] then {
                    var s = [services[idx]];
                    var nl = [<random[7, 38]>];
                    if[s["status"] = "DEGRADED"] then { nl = <random[95, 190]>; };
                    if[s["status"] = "DOWN"] then { nl = 0; };
                    services[idx] = {"id": s["id"], "name": s["name"], "region": s["region"], "status": s["status"], "latency": nl, "cpu": s["cpu"], "mem": s["mem"], "restarts": s["restarts"]};
                    add_log[method, path, 303, "pinged " + s["name"] + " -> " + cast[nl, str] + "ms"];
                };
            } else if[act = "cycle" and fm.has["id"]] then {
                var idx = [find_svc_idx[cast[fm["id"], int]]];
                if[idx >= 0] then {
                    var s = [services[idx]];
                    var nst = "ONLINE";
                    if[s["status"] = "ONLINE"] then { nst = "DEGRADED"; }
                    else if[s["status"] = "DEGRADED"] then { nst = "DOWN"; };
                    var nlat = [s["latency"]];
                    if[nst = "DOWN"] then { nlat = 0; } else if[nst = "ONLINE"] then { nlat = <random[10, 35]>; } else { nlat = <random[110, 195]>; };
                    services[idx] = {"id": s["id"], "name": s["name"], "region": s["region"], "status": nst, "latency": nlat, "cpu": s["cpu"], "mem": s["mem"], "restarts": s["restarts"]};
                    add_log[method, path, 303, "cycled " + s["name"] + " -> " + nst];
                };
            } else if[act = "restart" and fm.has["id"]] then {
                var idx = [find_svc_idx[cast[fm["id"], int]]];
                if[idx >= 0] then {
                    var s = [services[idx]];
                    services[idx] = {"id": s["id"], "name": s["name"], "region": s["region"], "status": "ONLINE", "latency": <random[8, 28]>, "cpu": <random[18, 45]>, "mem": s["mem"], "restarts": s["restarts"] + 1};
                    add_log[method, path, 303, "restarted " + s["name"]];
                };
            } else if[act = "delete" and fm.has["id"]] then {
                var idx = [find_svc_idx[cast[fm["id"], int]]];
                if[idx >= 0] then {
                    var nm = [services[idx]["name"]];
                    services.remove[idx];
                    add_log[method, path, 303, f"deleted f(nm)"];
                };
            };
            server.redirect[req, back];

        } else if[path = "/services"] then {
            var fst = ["ALL"];
            if[query.has["status"]] then { fst = upper[query["status"]]; };
            var frg = ["ALL"];
            if[query.has["region"]] then { frg = query["region"]; };
            add_log[method, path, 200, f"render services (f(fst))"];
            server.html[req, render_services[fst, frg]];

        } else if[path = "/incidents" and method = "POST"] then {
            var fm = [req["form"]];
            var act = [""];
            if[fm.has["action"]] then { act = fm["action"]; };
            if[act = "add"] then {
                var sev = ["WARN"];
                if[fm.has["severity"]] then { sev = upper[trim[fm["severity"]]]; };
                var svc = ["system"];
                if[fm.has["service"] and len[trim[fm["service"]]] > 0] then { svc = trim[fm["service"]]; };
                var ttl = [""];
                if[fm.has["title"]] then { ttl = trim[fm["title"]]; };
                if[len[ttl] > 0] then {
                    incidents.add[{"id": next_inc_id, "severity": sev, "service": svc, "title": ttl, "state": "OPEN", "ts": now_ms[]}];
                    next_inc_id = next_inc_id + 1;
                    add_log[method, path, 303, f"created incident f(sev)"];
                };
            } else if[act = "toggle" and fm.has["id"]] then {
                var idx = [find_inc_idx[cast[fm["id"], int]]];
                if[idx >= 0] then {
                    var inc = [incidents[idx]];
                    var nst = "RESOLVED";
                    if[inc["state"] = "RESOLVED"] then { nst = "OPEN"; };
                    incidents[idx] = {"id": inc["id"], "severity": inc["severity"], "service": inc["service"], "title": inc["title"], "state": nst, "ts": inc["ts"]};
                    add_log[method, path, 303, "incident #" + cast[inc["id"], str] + " -> " + nst];
                };
            } else if[act = "delete" and fm.has["id"]] then {
                var idx = [find_inc_idx[cast[fm["id"], int]]];
                if[idx >= 0] then {
                    incidents.remove[idx];
                    add_log[method, path, 303, "deleted incident"];
                };
            };
            server.redirect[req, "/incidents"];

        } else if[path = "/incidents"] then {
            var fst = ["ALL"];
            if[query.has["state"]] then { fst = upper[query["state"]]; };
            add_log[method, path, 200, f"render incidents (f(fst))"];
            server.html[req, render_incidents[fst]];

        } else if[path = "/logs" and method = "POST"] then {
            logs.clear[];
            add_log[method, path, 303, "logs cleared"];
            server.redirect[req, "/logs"];

        } else if[path = "/logs"] then {
            server.html[req, render_logs[]];

        } else if[path = "/api" and method = "POST"] then {
            var fm = [req["form"]];
            var ep = ["/api/overview"];
            if[fm.has["endpoint"]] then { ep = fm["endpoint"]; };
            start_timer<"api_t">[];
            var res_val = [null];
            last_api_method = "GET";
            last_api_endpoint = ep;
            last_api_status = 200;
            if[ep = "/api/overview"] then { res_val = compute_overview[]; }
            else if[ep = "/api/services"] then { res_val = services; }
            else if[ep = "/api/incidents"] then { res_val = incidents; }
            else if[ep = "/api/metrics"] then { res_val = metrics; }
            else if[ep = "/api/logs"] then { res_val = logs; }
            else if[ep = "/api/export"] then { res_val = {"overview": compute_overview[], "services": services, "incidents": incidents, "metrics": metrics}; }
            else if[ep = "POST:/api/metrics"] then {
                last_api_method = "POST";
                last_api_endpoint = "/api/metrics";
                last_api_status = 201;
                res_val = sample_metrics[];
            };
            var elapsed = [<timer | "api_t">];
            timer<"api_t">[clear];
            last_api_ms = cast[elapsed * 1000, int];
            last_api_json = json.stringify[res_val | indent: 2];
            total_api_calls = total_api_calls + 1;
            add_log[last_api_method, last_api_endpoint, last_api_status, "executed via API console"];
            server.redirect[req, "/api"];

        } else if[path = "/api"] then {
            server.html[req, render_api_console[]];

        } else {
            total_errors = total_errors + 1;
            add_log[method, path, 404, "not found"];
            server.text[req, f"404 Not Found: f(path)" | status: 404];
        };
    } handle[req_err] {
        total_errors = total_errors + 1;
        write[f"[500] f(req_err)"];
        attempt { server.text[req, f"500 Error: f(req_err)" | status: 500]; } handle[_] {};
    };
};
