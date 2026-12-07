// webclient.ss — Configurable HTTP client with base URL & headers (httpx style)
class WebClient[base_url, self] {
    define _loadout_ {
        self.base_url = base_url;
        self.headers[dic] = {"Accept": "application/json"};
        self.last_status = 200;
        self.last_body = "";
    };

    define header[self, k, v] {
        self.headers.dic.add[{k: v}];
        return[self];
    };

    define send[self, method_name, path_str | payload: ""] {
        var full_url[str] = [f"f(self.base_url)f(path_str)"];
        var body_out[str] = [""];
        attempt {
            if[method_name = "POST"] then {
                body_out = [terminal.command[f"curl -fsSL -X POST -d 'f(payload)' \"f(full_url)\"" | return_output: True]];
            } else {
                body_out = [terminal.command[f"curl -fsSL \"f(full_url)\"" | return_output: True]];
            };
            self.last_status = 200;
        } handle[error] {
            self.last_status = 502;
            body_out = "";
        };
        self.last_body = body_out;
        return[body_out];
    };
};
