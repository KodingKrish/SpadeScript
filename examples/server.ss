// examples/server.ss — Pure SpadeScript 2-Mode Web Server (ZERO Python!)
//   Mode 1 (PHP / SSR, zero JS, URL never changes): http://127.0.0.1:8080/
//   Mode 2 (WASM client replacing JavaScript)     : http://127.0.0.1:8080/app
//   JSON API                                      : http://127.0.0.1:8080/api/tasks

get "ss.str";

var tasks[list] = [];
tasks.add[{"text": "Learn SpadeScript", "done": false}];
tasks.add[{"text": "Run pure Rust SSR (Mode 1)", "done": true}];
tasks.add[{"text": "Try WASM client app (Mode 2)", "done": false}];

var SHARED_CSS = "body{font-family:ui-monospace,Menlo,Consolas,monospace;background:#0a0a0c;color:#e9eaf2;margin:0;padding:36px 16px;display:flex;justify-content:center}"
    + ".card{background:#131318;border:1px solid #2c2c38;padding:24px;width:100%;max-width:660px}"
    + "h1{margin:0 0 8px;color:#5b8cff;font-size:20px}"
    + ".nav{display:flex;gap:10px;margin:0 0 18px;flex-wrap:wrap}"
    + ".nav a{color:#7fa4ff;text-decoration:none;border:1px solid #17407a;background:#0d2540;padding:5px 10px;font-size:12px}"
    + ".nav a:hover{background:#143f73;color:#fff}"
    + ".muted{color:#8a8c9a;font-size:12.5px;margin:0 0 16px}"
    + "ul{list-style:none;padding:0;margin:0 0 16px}"
    + "li{background:#191922;border:1px solid #2b2b36;padding:10px 12px;margin-bottom:8px;display:flex;align-items:center;justify-content:space-between;gap:10px}"
    + ".done{text-decoration:line-through;color:#6f7386}"
    + ".row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}"
    + "form{margin:0}"
    + "input[type=text]{flex:1;min-width:180px;background:#0b0b0f;border:1px solid #2e2e3b;color:#fff;padding:8px 10px;font:inherit}"
    + "input[type=text]:focus{outline:none;border-color:#27b7ee}"
    + "button{background:#0d2540;color:#8fb2ff;border:1px solid #17407a;padding:7px 12px;font:inherit;font-weight:700;cursor:pointer}"
    + "button:hover{background:#143f73;color:#fff;border-color:#27b7ee}"
    + "button.danger{background:#2a1214;border-color:#7a2a2f;color:#ff8a8a}"
    + ".pill{background:#0f1c33;border:1px solid #17407a;color:#7cd4f8;padding:4px 10px;font-size:12px}";

// Mode 1: Builds real HTML via SpadeScript's dom.* engine on every request
define render_php_mode[] {
    var doc = dom.create["html", {"lang": "en"}];
    var head = dom.create["head"];
    dom.append[head,
        dom.create["meta", {"charset": "UTF-8"}],
        dom.create["title", "SpadeScript Mode 1 — PHP/SSR"],
        dom.create["style", SHARED_CSS]
    ];

    var body = dom.create["body"];
    var card = dom.create["div", {"class": "card"}];

    var nav = dom.create["div", {"class": "nav"}];
    dom.append[nav,
        dom.create["a", {"href": "/"}, "Mode 1: PHP/SSR (Zero JS)"],
        dom.create["a", {"href": "/app"}, "Mode 2: Browser WASM (Replaces JS)"],
        dom.create["a", {"href": "/api/tasks"}, "JSON API (/api/tasks)"]
    ];

    var h1 = dom.create["h1", "SpadeScript Mode 1 — PHP / SSR"];
    var sub = dom.create["p", {"class": "muted"}, "Pure SpadeScript HTTP server + dom.* templates. Forms use POST + 303 redirect so the URL never changes."];

    var ul = dom.create["ul"];
    var i = [0];
    while[i < len[tasks]] then {
        var t = [tasks[i]];
        var is_done = [t["done"]];
        var span_cls = "task";
        if[is_done] then { span_cls = "done"; };

        var li = dom.create["li"];
        var txt = dom.create["span", {"class": span_cls}, t["text"]];

        var actions = dom.create["div", {"class": "row"}];

        var toggle_form = dom.create["form", {"method": "POST", "action": "/"}];
        var t_label = "Done";
        if[is_done] then { t_label = "Undo"; };
        dom.append[toggle_form,
            dom.create["input", {"type": "hidden", "name": "action", "value": "toggle"}],
            dom.create["input", {"type": "hidden", "name": "idx", "value": cast[i, str]}],
            dom.create["button", {"type": "submit"}, t_label]
        ];

        var del_form = dom.create["form", {"method": "POST", "action": "/"}];
        dom.append[del_form,
            dom.create["input", {"type": "hidden", "name": "action", "value": "delete"}],
            dom.create["input", {"type": "hidden", "name": "idx", "value": cast[i, str]}],
            dom.create["button", {"type": "submit", "class": "danger"}, "Delete"]
        ];

        dom.append[actions, toggle_form, del_form];
        dom.append[li, txt, actions];
        dom.append[ul, li];
        i = i + 1;
    };

    var add_form = dom.create["form", {"method": "POST", "action": "/", "class": "row"}];
    dom.append[add_form,
        dom.create["input", {"type": "hidden", "name": "action", "value": "add"}],
        dom.create["input", {"type": "text", "name": "task", "placeholder": "New task (POST body, URL stays /)", "autocomplete": "off"}],
        dom.create["button", {"type": "submit"}, "Add Task"]
    ];

    dom.append[card, nav, h1, sub, ul, add_form];
    dom.append[body, card];
    dom.append[doc, head, body];
    return["<!DOCTYPE html>\n" + dom.html[doc]];
};

// Mode 2: Client-side SpadeScript code that runs inside Firefox/Chrome WASM
var CLIENT_APP_SS = "var count = [0];\n"
    + "var greeting = [\"World\"];\n"
    + "define render_client[] {\n"
    + "    var card = dom.create[\"div\", {\"class\": \"card\"}];\n"
    + "    var nav = dom.create[\"div\", {\"class\": \"nav\"}];\n"
    + "    dom.append[nav,\n"
    + "        dom.create[\"a\", {\"href\": \"/\"}, \"Mode 1: PHP/SSR (Zero JS)\"],\n"
    + "        dom.create[\"a\", {\"href\": \"/app\"}, \"Mode 2: Browser WASM (Replaces JS)\"],\n"
    + "        dom.create[\"a\", {\"href\": \"/api/tasks\"}, \"JSON API (/api/tasks)\"]\n"
    + "    ];\n"
    + "    var h1 = dom.create[\"h1\", \"SpadeScript Mode 2 — Browser WASM\"];\n"
    + "    var sub = dom.create[\"p\", {\"class\": \"muted\"}, \"Running SpadeScript directly in your browser via WebAssembly — zero hand-written JS.\"];\n"
    + "    var row1 = dom.create[\"div\", {\"class\": \"row\", \"style\": \"margin-bottom:14px\"}];\n"
    + "    dom.append[row1,\n"
    + "        dom.create[\"span\", {\"class\": \"pill\"}, f\"Count: f(count)\"],\n"
    + "        dom.create[\"button\", {\"id\": \"btn-inc\"}, \"+1\"],\n"
    + "        dom.create[\"button\", {\"id\": \"btn-dec\"}, \"-1\"],\n"
    + "        dom.create[\"button\", {\"id\": \"btn-rst\"}, \"Reset\"]\n"
    + "    ];\n"
    + "    var row2 = dom.create[\"form\", {\"id\": \"greet-form\", \"class\": \"row\"}];\n"
    + "    dom.append[row2,\n"
    + "        dom.create[\"input\", {\"id\": \"name-in\", \"type\": \"text\", \"value\": greeting, \"placeholder\": \"Your name\"}],\n"
    + "        dom.create[\"button\", {\"type\": \"submit\"}, \"Greet\"]\n"
    + "    ];\n"
    + "    var msg = dom.create[\"p\", {\"id\": \"greet-out\", \"style\": \"margin-top:12px;color:#5fe07c\"}, f\"Hello, f(greeting)!\"];\n"
    + "    dom.append[card, nav, h1, sub, row1, row2, msg];\n"
    + "    web.set_html[\"#app\", dom.html[card]];\n"
    + "    web.on[\"#btn-inc\", \"click\", \"on_inc\"];\n"
    + "    web.on[\"#btn-dec\", \"click\", \"on_dec\"];\n"
    + "    web.on[\"#btn-rst\", \"click\", \"on_rst\"];\n"
    + "    web.on[\"#greet-form\", \"submit\", \"on_greet\"];\n"
    + "};\n"
    + "define on_inc[] { count = count + 1; write[f\"Count: f(count)\"]; render_client[]; };\n"
    + "define on_dec[] { count = count - 1; write[f\"Count: f(count)\"]; render_client[]; };\n"
    + "define on_rst[] { count = 0; write[\"Count reset to 0\"]; render_client[]; };\n"
    + "define on_greet[] {\n"
    + "    greeting = web.get_value[\"#name-in\"];\n"
    + "    write[f\"Hello, f(greeting)!\"];\n"
    + "    render_client[];\n"
    + "};\n"
    + "render_client[];\n";

var port = [server.start[8080 | host: "0.0.0.0", wasm_dir: "web"]];
write[f"SpadeScript Web Control System live on 0.0.0.0:f(port) (LAN + localhost)"];
write["  Mode 1 (PHP/SSR, POST forms, clean URL): http://127.0.0.1:8080/"];
write["  Mode 2 (WASM browser app, replaces JS) : http://127.0.0.1:8080/app"];
write["  JSON API                               : http://127.0.0.1:8080/api/tasks"];

while[true] then {
    var req = [server.next[]];
    if[req = null] then { break[]; };

    attempt {
    var method = [req["method"]];
    var path = [req["path"]];

    if[path = "/api/tasks"] then {
        server.json[req, tasks];
    } else if[path = "/app"] then {
        server.app[req, "SpadeScript Mode 2 — Browser WASM", CLIENT_APP_SS | mount_id: "app", css: SHARED_CSS];
    } else if[path = "/" and method = "POST"] then {
        var form = [req["form"]];
        var action = [""];
        if[form.has["action"]] then { action = form["action"]; };

        if[action = "add" and form.has["task"]] then {
            var new_text = [trim[form["task"]]];
            if[len[new_text] > 0] then {
                tasks.add[{"text": new_text, "done": false}];
                write[f"[POST /] added: f(new_text)"];
            };
        } else if[action = "toggle" and form.has["idx"]] then {
            attempt {
                var idx = [cast[form["idx"], int]];
                if[idx >= 0 and idx < len[tasks]] then {
                    var cur = [tasks[idx]];
                    var next_done = [not cur["done"]];
                    tasks[idx] = {"text": cur["text"], "done": next_done};
                };
            } handle[e] { write[f"[toggle err] f(e)"]; };
        } else if[action = "delete" and form.has["idx"]] then {
            attempt {
                var didx = [cast[form["idx"], int]];
                if[didx >= 0 and didx < len[tasks]] then {
                    tasks.remove[didx];
                };
            } handle[e] { write[f"[delete err] f(e)"]; };
        };

        // 303 See Other -> browser stays on "/" and never re-submits on refresh!
        server.redirect[req, "/"];
    } else if[path = "/"] then {
        server.html[req, render_php_mode[]];
    } else {
        server.text[req, f"404 Not Found: f(path)" | status: 404];
    };
    } handle[req_err] {
        write[f"[500] f(req_err)"];
        attempt { server.text[req, f"500 Internal Server Error: f(req_err)" | status: 500]; } handle[_] {};
    };
};
