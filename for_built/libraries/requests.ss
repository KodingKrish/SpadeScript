// ============================================================================
// requests.ss — HTTP Client Library for SpadeScript (Python requests style)
// Usage: get "libraries/requests.ss" as req; (or get "requests.ss" as req;)
// ============================================================================

class Response[status_code, text, url, self] {
    define _loadout_ {
        self.status_code = status_code;
        self.text = text;
        self.url = url;
        self.ok = False;
        if[status_code > 199] then {
            if[status_code < 300] then {
                self.ok = True;
            };
        };
        self.headers[dic] = {};
    };

    define raise_for_status[self] {
        if[self.ok = False] then {
            error[f"HTTPError: status f(self.status_code) for f(self.url)"];
        };
    };

    define save_to[self, path] {
        file[m: "w" | p: path | w: self.text];
        return[self];
    };
};

class Session[self] {
    define _loadout_ {
        self.base_url = "";
        self.headers[dic] = {"User-Agent": "SpadeScript-Requests/1.0"};
        self.timeout = 15;
    };

    define set_header[self, key, val] {
        self.headers.dic.add[{key: val}];
        return[self];
    };

    define _build_url[self, endpoint] {
        if[self.base_url != ""] then {
            return[f"f(self.base_url)f(endpoint)"];
        };
        return[endpoint];
    };

    define get[self, endpoint | timeout: 15] {
        var full_url[str] = [self._build_url[endpoint]];
        var raw_out[str] = [""];
        var code[int] = [200];

        attempt {
            raw_out = [terminal.command[f"curl -fsSL -w '\n%{http_code}' --max-time f(timeout) \"f(full_url)\"" | return_output: True]];
            code = [200];
        } handle[error] {
            code = [500];
            raw_out = [""];
        };

        return[Response[code, raw_out, full_url]];
    };

    define post[self, endpoint | data: "", json_body: "", timeout: 15] {
        var full_url[str] = [self._build_url[endpoint]];
        var payload[str] = [data];
        var ctype[str] = ["application/x-www-form-urlencoded"];
        var raw_out[str] = [""];
        var code[int] = [200];

        if[json_body != ""] then {
            payload = json_body;
            ctype = "application/json";
        };

        attempt {
            raw_out = [terminal.command[f"curl -fsSL -X POST -H 'Content-Type: f(ctype)' -d 'f(payload)' --max-time f(timeout) \"f(full_url)\"" | return_output: True]];
            code = [201];
        } handle[error] {
            code = [500];
            raw_out = [""];
        };

        return[Response[code, raw_out, full_url]];
    };
};

// Top-level convenience wrappers matching requests.get(...) & requests.post(...)
define get[url | timeout: 15] {
    var s = [Session[]];
    return[s.get[url | timeout: timeout]];
};

define post[url | data: "", json_body: "", timeout: 15] {
    var s = [Session[]];
    return[s.post[url | data: data, json_body: json_body, timeout: timeout]];
};

define head[url | timeout: 10] {
    var out[str] = [""];
    attempt {
        out = [terminal.command[f"curl -fsSI --max-time f(timeout) \"f(url)\"" | return_output: True]];
    } handle[error] {
        return[Response[500, "", url]];
    };
    return[Response[200, out, url]];
};
