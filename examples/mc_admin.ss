// examples/mc_admin.ss — Pure SpadeScript + DOM Minecraft Java Server Manager
// Manages any Java `server.jar` via:
//   1. Live Status Ping (port 25565) & Source RCON (port 25575) over TCP
//   2. Managed local shell launcher (java -Xmx... -jar server.jar nogui)
//   3. Live JSON APIs (/api/status, /api/rcon, /api/console)

get "ss.str";
get "../libraries/tcp";
get "../libraries/minecraft";

var cfg_host = [env_get["MC_HOST" | default: "127.0.0.1"]];
var cfg_mc_port = [cast[env_get["MC_PORT" | default: "25565"], int]];
var cfg_rcon_port = [cast[env_get["RCON_PORT" | default: "25575"], int]];
var cfg_rcon_pass = [env_get["RCON_PASS" | default: "spade"]];
var cfg_jar_path = [env_get["MC_JAR" | default: "server.jar"]];
var cfg_ram = [env_get["MC_RAM" | default: "2G"]];

var last_status = [mc_ping[cfg_host, cfg_mc_port]];
var rcon_log[list] = [];
var shell_running = [false];
var shell_log[list] = ["Managed shell idle. Set JAR path and click 'Start server.jar' (or use RCON on an existing server)."];

var CSS = "body{margin:0;background:#0a0a0c;color:#e9eaf2;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:13px;line-height:1.5;padding:24px 16px}"
    + "*{box-sizing:border-box}"
    + ".wrap{max-width:1100px;margin:0 auto}"
    + ".top{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;padding-bottom:14px;border-bottom:1px solid #262632;margin-bottom:18px}"
    + "h1{margin:0;font-size:19px;color:#fff}"
    + ".sub{color:#8a8c9a;font-size:12px;margin-top:3px}"
    + ".kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:12px;margin-bottom:16px}"
    + ".kpi{background:#131318;border:1px solid #262632;padding:12px 14px}"
    + ".kl{color:#8a8c9a;font-size:11px;text-transform:uppercase}"
    + ".kv{color:#fff;font-size:20px;font-weight:700;margin-top:4px}"
    + ".grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}"
    + "@media (max-width:880px){.grid{grid-template-columns:1fr}}"
    + ".panel{background:#131318;border:1px solid #262632;padding:14px 16px;margin-bottom:16px}"
    + ".panel h2{margin:0 0 10px;font-size:13px;color:#cfd2e1;text-transform:uppercase;letter-spacing:.4px}"
    + ".row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}"
    + "form{margin:0}"
    + "input{background:#0b0b0f;color:#fff;border:1px solid #2e2e3b;padding:7px 9px;font:inherit;font-size:12.5px}"
    + "input:focus{outline:none;border-color:#27b7ee}"
    + "button{background:#0d2540;color:#8fb2ff;border:1px solid #17407a;padding:7px 12px;font:inherit;font-size:12px;font-weight:700;cursor:pointer}"
    + "button:hover{background:#143f73;color:#fff;border-color:#27b7ee}"
    + "button.primary{background:#143f73;color:#fff;border-color:#27b7ee}"
    + "button.danger{background:#2a1214;border-color:#7a2a2f;color:#ff8a8a}"
    + ".pill{display:inline-block;padding:2px 8px;font-size:11px;font-weight:700;border:1px solid #2e3446;background:#151822}"
    + ".ok{border-color:#1e6b34;background:#0e2616;color:#5fe07c}"
    + ".bad{border-color:#7a2a2f;background:#2a1214;color:#ff8a8a}"
    + "pre{margin:10px 0 0;background:#0b0b0f;border:1px solid #24242f;padding:10px;max-height:240px;overflow:auto;color:#5fe07c;font-size:12px;white-space:pre-wrap}"
    + ".chip{color:#7fa4ff;text-decoration:none;border:1px solid #17407a;background:#0d1c33;padding:4px 9px;font-size:12px}";

define push_rcon_log[line] {
    rcon_log.add[line];
    while[len[rcon_log] > 40] then { rcon_log.remove[0]; };
};

define drain_shell[] {
    if[not shell_running] then { return[]; };
    attempt {
        var out = [terminal.get.output.shell[1]];
        if[len[trim[out]] > 0] then {
            var lines = [split[out, "\n"]];
            var i = [0];
            while[i < len[lines]] then {
                var ln = [trim[lines[i]]];
                if[len[ln] > 0] then { shell_log.add[ln]; };
                i = i + 1;
            };
            while[len[shell_log] > 60] then { shell_log.remove[0]; };
        };
    } handle[e] {
        shell_log.add["[shell err] " + cast[e, str]];
    };
};

define join_lines[arr] {
    var out = "";
    var i = [0];
    while[i < len[arr]] then {
        if[i > 0] then { out = out + "\n"; };
        out = out + cast[arr[i], str];
        i = i + 1;
    };
    return[out];
};

define render_admin[] {
    var doc = dom.create["html", {"lang": "en"}];
    var head = dom.create["head"];
    dom.append[head,
        dom.create["meta", {"charset": "UTF-8"}],
        dom.create["meta", {"name": "viewport", "content": "width=device-width, initial-scale=1.0"}],
        dom.create["title", "SpadeScript Minecraft Server Manager"],
        dom.create["style", CSS]
    ];

    var body = dom.create["body"];
    var wrap = dom.create["div", {"class": "wrap"}];

    var top = dom.create["div", {"class": "top"}];
    var tl = dom.create["div"];
    dom.append[tl,
        dom.create["h1", "♠ SpadeScript Minecraft Java Manager"],
        dom.create["div", {"class": "sub"}, "Pure SpadeScript + dom.* — manages any running server.jar via Status Ping + RCON or local shell"]
    ];
    var tr = dom.create["div", {"class": "row"}];
    var st_pill = dom.create["span", {"class": "pill bad"}, "OFFLINE"];
    if[last_status["ok"]] then { st_pill = dom.create["span", {"class": "pill ok"}, "ONLINE"]; };
    var pf = dom.create["form", {"method": "POST", "action": "/"}];
    dom.append[pf, dom.create["input", {"type": "hidden", "name": "action", "value": "ping"}], dom.create["button", {"type": "submit", "class": "primary"}, "Ping Server"]];
    dom.append[tr, st_pill, pf, dom.create["a", {"href": "/api/status", "class": "chip"}, "/api/status"]];
    dom.append[top, tl, tr];
    dom.append[wrap, top];

    // KPI row
    var kpis = dom.create["div", {"class": "kpis"}];
    var ver_str = "-";
    var ply_str = "0 / 0";
    var rtt_str = "-";
    var motd_str = last_status["error"];
    if[last_status["ok"]] then {
        ver_str = last_status["version"];
        ply_str = cast[last_status["online"], str] + " / " + cast[last_status["max"], str];
        rtt_str = cast[last_status["latency_ms"], str] + " ms";
        motd_str = last_status["motd"];
    };
    var k1 = dom.create["div", {"class": "kpi"}];
    dom.append[k1, dom.create["div", {"class": "kl"}, "Players"], dom.create["div", {"class": "kv"}, ply_str]];
    var k2 = dom.create["div", {"class": "kpi"}];
    dom.append[k2, dom.create["div", {"class": "kl"}, "Version"], dom.create["div", {"class": "kv"}, ver_str]];
    var k3 = dom.create["div", {"class": "kpi"}];
    dom.append[k3, dom.create["div", {"class": "kl"}, "Ping RTT"], dom.create["div", {"class": "kv"}, rtt_str]];
    var k4 = dom.create["div", {"class": "kpi"}];
    dom.append[k4, dom.create["div", {"class": "kl"}, "Target"], dom.create["div", {"class": "kv"}, cfg_host + ":" + cast[cfg_mc_port, str]]];
    dom.append[kpis, k1, k2, k3, k4];
    dom.append[wrap, kpis];

    // Target Config panel
    var cp = dom.create["div", {"class": "panel"}];
    dom.append[cp, dom.create["h2", "Target Java Server (server.properties: enable-rcon=true)"],
        dom.create["div", {"class": "sub", "style": "margin-bottom:8px"}, "MOTD / Last Ping: " + motd_str]];
    var cf = dom.create["form", {"method": "POST", "action": "/", "class": "row"}];
    dom.append[cf,
        dom.create["input", {"type": "hidden", "name": "action", "value": "config"}],
        dom.create["span", "Host:"], dom.create["input", {"name": "host", "value": cfg_host, "style": "width:130px"}],
        dom.create["span", "MC Port:"], dom.create["input", {"name": "mc_port", "value": cast[cfg_mc_port, str], "style": "width:78px"}],
        dom.create["span", "RCON Port:"], dom.create["input", {"name": "rcon_port", "value": cast[cfg_rcon_port, str], "style": "width:78px"}],
        dom.create["span", "RCON Pass:"], dom.create["input", {"type": "password", "name": "rcon_pass", "value": cfg_rcon_pass, "style": "width:120px"}],
        dom.create["button", {"type": "submit"}, "Save & Ping"]
    ];
    dom.append[cp, cf];
    dom.append[wrap, cp];

    var grid = dom.create["div", {"class": "grid"}];

    // Left: RCON Control Panel
    var rp = dom.create["div", {"class": "panel"}];
    dom.append[rp, dom.create["h2", "RCON Remote Console (TCP port " + cast[cfg_rcon_port, str] + ")"]];
    var qrow = dom.create["div", {"class": "row", "style": "margin-bottom:10px"}];
    var qcmds[list] = ["list", "time set day", "weather clear", "save-all", "say Hello from SpadeScript!"];
    var qi = [0];
    while[qi < len[qcmds]] then {
        var qc = [qcmds[qi]];
        var qf = dom.create["form", {"method": "POST", "action": "/"}];
        dom.append[qf, dom.create["input", {"type": "hidden", "name": "action", "value": "rcon"}], dom.create["input", {"type": "hidden", "name": "cmd", "value": qc}], dom.create["button", {"type": "submit"}, qc]];
        dom.append[qrow, qf];
        qi = qi + 1;
    };
    var rf = dom.create["form", {"method": "POST", "action": "/", "class": "row"}];
    dom.append[rf,
        dom.create["input", {"type": "hidden", "name": "action", "value": "rcon"}],
        dom.create["input", {"name": "cmd", "placeholder": "RCON command (e.g. op Steve, gamemode creative ...)", "style": "flex:1", "autocomplete": "off"}],
        dom.create["button", {"type": "submit", "class": "primary"}, "Send RCON"]
    ];
    var rtxt = "No RCON commands sent yet.";
    if[len[rcon_log] > 0] then { rtxt = join_lines[rcon_log]; };
    dom.append[rp, qrow, rf, dom.create["pre", rtxt]];

    // Right: Local Shell server.jar Process Manager
    var sp = dom.create["div", {"class": "panel"}];
    dom.append[sp, dom.create["h2", "Local server.jar Launcher (terminal.shell)"]];
    var sf = dom.create["form", {"method": "POST", "action": "/", "class": "row", "style": "margin-bottom:8px"}];
    dom.append[sf,
        dom.create["input", {"type": "hidden", "name": "action", "value": "shell_start"}],
        dom.create["input", {"name": "jar", "value": cfg_jar_path, "placeholder": "server.jar", "style": "flex:1"}],
        dom.create["input", {"name": "ram", "value": cfg_ram, "style": "width:65px"}],
        dom.create["button", {"type": "submit", "class": "primary"}, "Start server.jar"]
    ];
    var sc_row = dom.create["div", {"class": "row", "style": "margin-bottom:8px"}];
    var sref = dom.create["form", {"method": "POST", "action": "/"}];
    dom.append[sref, dom.create["input", {"type": "hidden", "name": "action", "value": "shell_refresh"}], dom.create["button", {"type": "submit"}, "Refresh Output"]];
    var sstp = dom.create["form", {"method": "POST", "action": "/"}];
    dom.append[sstp, dom.create["input", {"type": "hidden", "name": "action", "value": "shell_stop"}], dom.create["button", {"type": "submit", "class": "danger"}, "Stop Process"]];
    var sh_badge = dom.create["span", {"class": "pill bad"}, "STOPPED"];
    if[shell_running] then { sh_badge = dom.create["span", {"class": "pill ok"}, "RUNNING"]; };
    dom.append[sc_row, sh_badge, sref, sstp];

    var scmd = dom.create["form", {"method": "POST", "action": "/", "class": "row"}];
    dom.append[scmd,
        dom.create["input", {"type": "hidden", "name": "action", "value": "shell_cmd"}],
        dom.create["input", {"name": "cmd", "placeholder": "Stdin command to server.jar (e.g. list, stop)", "style": "flex:1", "autocomplete": "off"}],
        dom.create["button", {"type": "submit"}, "Send Stdin"]
    ];
    dom.append[sp, sf, sc_row, scmd, dom.create["pre", join_lines[shell_log]]];

    dom.append[grid, rp, sp];
    dom.append[wrap, grid];
    dom.append[body, wrap];
    dom.append[doc, head, body];
    return["<!DOCTYPE html>\n" + dom.html[doc]];
};

// ---------------------------------------------------------------------------
// Start HTTP Web Admin Server
// ---------------------------------------------------------------------------
var web_port = [8080];
attempt {
    var ep = [trim[env_get["PORT" | default: "8080"]]];
    if[len[ep] > 0] then { web_port = cast[ep, int]; };
} handle[_] {};

var bound = [server.start[web_port | host: "0.0.0.0", wasm_dir: "web"]];
write["SpadeScript MC Admin Dashboard live on 0.0.0.0:" + cast[bound, str]];
write["  Target MC  : " + cfg_host + ":" + cast[cfg_mc_port, str] + " (RCON " + cast[cfg_rcon_port, str] + ")"];

while[true] then {
    var req = [server.next[]];
    if[req = null] then { break[]; };

    attempt {
        var method = [req["method"]];
        var path = [req["path"]];

        if[path = "/api/status"] then {
            last_status = mc_ping[cfg_host, cfg_mc_port];
            server.json[req, last_status];
        } else if[path = "/api/rcon" and method = "POST"] then {
            var body = [req["form"]];
            var raw = [trim[req["body"]]];
            if[len[raw] > 0 and not body.has["cmd"]] then {
                attempt { body = json.parse[raw]; } handle[_] {};
            };
            var cmd = "";
            if[body.has["cmd"]] then { cmd = trim[body["cmd"]]; };
            var res = [mc_rcon_exec[cfg_host, cfg_rcon_port, cfg_rcon_pass, cmd]];
            server.json[req, res];
        } else if[path = "/api/console"] then {
            drain_shell[];
            server.json[req, {"running": shell_running, "rcon_log": rcon_log, "shell_log": shell_log}];
        } else if[path = "/" and method = "POST"] then {
            var fm = [req["form"]];
            var act = "";
            if[fm.has["action"]] then { act = fm["action"]; };

            if[act = "ping"] then {
                last_status = mc_ping[cfg_host, cfg_mc_port];
            } else if[act = "config"] then {
                if[fm.has["host"] and len[trim[fm["host"]]] > 0] then { cfg_host = trim[fm["host"]]; };
                if[fm.has["mc_port"]] then { attempt { cfg_mc_port = cast[trim[fm["mc_port"]], int]; } handle[_] {}; };
                if[fm.has["rcon_port"]] then { attempt { cfg_rcon_port = cast[trim[fm["rcon_port"]], int]; } handle[_] {}; };
                if[fm.has["rcon_pass"]] then { cfg_rcon_pass = fm["rcon_pass"]; };
                last_status = mc_ping[cfg_host, cfg_mc_port];
            } else if[act = "rcon" and fm.has["cmd"]] then {
                var c = [trim[fm["cmd"]]];
                if[len[c] > 0] then {
                    push_rcon_log["> " + c];
                    var rr = [mc_rcon_exec[cfg_host, cfg_rcon_port, cfg_rcon_pass, c]];
                    if[rr["ok"]] then {
                        if[len[trim[rr["output"]]] > 0] then { push_rcon_log[rr["output"]]; }
                        else { push_rcon_log["(ok, empty output)"]; };
                    } else {
                        push_rcon_log["[ERR] " + rr["error"]];
                    };
                };
            } else if[act = "shell_start"] then {
                if[fm.has["jar"] and len[trim[fm["jar"]]] > 0] then { cfg_jar_path = trim[fm["jar"]]; };
                if[fm.has["ram"] and len[trim[fm["ram"]]] > 0] then { cfg_ram = trim[fm["ram"]]; };
                terminal.run.shell[1];
                shell_running = true;
                var launch_cmd = "java -Xmx" + cfg_ram + " -jar " + cfg_jar_path + " nogui";
                terminal.command.shell[shell: 1 | launch_cmd];
                shell_log.add["$ " + launch_cmd];
                drain_shell[];
            } else if[act = "shell_cmd" and fm.has["cmd"]] then {
                var sc = [trim[fm["cmd"]]];
                if[shell_running and len[sc] > 0] then {
                    shell_log.add["> " + sc];
                    terminal.command.shell[shell: 1 | sc];
                    drain_shell[];
                };
            } else if[act = "shell_refresh"] then {
                drain_shell[];
            } else if[act = "shell_stop"] then {
                if[shell_running] then {
                    attempt { terminal.command.shell[shell: 1 | "stop"]; } handle[_] {};
                    attempt { terminal.get.close.shell[1]; } handle[_] {};
                    shell_running = false;
                    shell_log.add["[stopped]"];
                };
            };
            server.redirect[req, "/"];
        } else if[path = "/"] then {
            drain_shell[];
            server.html[req, render_admin[]];
        } else {
            server.text[req, "404 Not Found" | status: 404];
        };
    } handle[e] {
        attempt { server.text[req, "500 Error: " + cast[e, str] | status: 500]; } handle[_] {};
    };
};
