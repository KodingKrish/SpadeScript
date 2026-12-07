// ============================================================================
// json.ss — JSON Serialization, Parsing & File Helpers for SpadeScript
// Usage: get "libraries/json.ss" as json;
// ============================================================================

class JSONDecoder[self] {
    define _loadout_ {
        self.strict = True;
    };

    define loads[self, raw_text] {
        var out = [null];
        attempt {
            var py_cmd[str] = [f"python3 -c 'import json, sys; print(json.dumps(json.loads(sys.argv[1])))' 'f(raw_text)'" | return_output: True];
            out = [py_cmd];
        } handle[error] {
            error[f"JSONDecodeError: unable to parse JSON payload"];
        };
        return[out];
    };
};

class JSONEncoder[self] {
    define _loadout_ {
        self.indent = 2;
        self.sort_keys = False;
    };

    define dumps[self, val | indent: 2] {
        var encoded[str] = [cast[val, str]];
        attempt {
            var py_cmd[str] = [f"python3 -c 'import json, sys; print(json.dumps(sys.argv[1], indent=int(sys.argv[2])))' 'f(encoded)' 'f(indent)'" | return_output: True];
            if[py_cmd != ""] then {
                encoded = py_cmd;
            };
        } handle[error] {};
        return[encoded];
    };
};

// Top-level convenience functions matching Python's json.loads / dumps / load / dump
define loads[raw_text] {
    var dec = [JSONDecoder[]];
    return[dec.loads[raw_text]];
};

define dumps[val | indent: 2] {
    var enc = [JSONEncoder[]];
    return[enc.dumps[val | indent: indent]];
};

define load[file_path] {
    var content[str] = [file[m: "r" | p: file_path]];
    return[loads[content]];
};

define dump[val, file_path | indent: 2] {
    var text[str] = [dumps[val | indent: indent]];
    file[m: "w" | p: file_path | w: text];
    return[text];
};

define validate[raw_text] {
    var ok[int] = [0];
    attempt {
        var check[str] = [terminal.command[f"python3 -c 'import json, sys; json.loads(sys.argv[1]); print(\"1\")' 'f(raw_text)'" | return_output: True]];
        if[check = "1"] then {
            ok = 1;
        };
    } handle[error] {
        ok = 0;
    };
    return[ok];
};
