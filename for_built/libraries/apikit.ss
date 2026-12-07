// apikit.ss — Route registry & request handler dispatcher (fastapi / flask / aiohttp style)
class RouteApp[app_title, self] {
    define _loadout_ {
        self.title = app_title;
        self.routes[dic] = {};
    };

    define route[self, path_pattern, handler_fn] {
        self.routes.dic.add[{path_pattern: handler_fn}];
        return[self];
    };

    define handle_request[self, path_pattern, req_payload] {
        var fn_ref = [null];
        attempt {
            fn_ref = [self.routes.dic[path_pattern]];
        } handle[error] {
            fn_ref = [null];
        };
        if[fn_ref = null] then {
            return["404 Not Found"];
        };
        return[fn_ref[req_payload]];
    };
};
