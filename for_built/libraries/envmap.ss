// envmap.ss — Environment & config key-value store (python-dotenv / pyyaml style)
class ConfigStore[source_path, self] {
    define _loadout_ {
        self.path = source_path;
        self.pairs[dic] = {};
    };

    define read_kv[self] {
        var raw[str] = [""];
        attempt {
            raw = [file[m: "r" | p: self.path]];
        } handle[error] {
            return[self];
        };
        var lines_out[str] = [terminal.command[f"python3 -c 'import sys; out=[]; [out.append(ln.strip()) for ln in sys.argv[1].splitlines() if ln.strip() and not ln.strip().startswith(\"#\")]; print(\"\\n\".join(out))' 'f(raw)'" | return_output: True]];
        self.pairs.dic.add[{"_raw": lines_out}];
        return[self];
    };

    define put[self, k, v] {
        self.pairs.dic.add[{k: v}];
        return[self];
    };

    define fetch[self, k | fallback: ""] {
        var hit = [null];
        attempt {
            hit = [self.pairs.dic[k]];
        } handle[error] {
            hit = [null];
        };
        if[hit != null] then { return[hit]; };
        return[fallback];
    };
};
