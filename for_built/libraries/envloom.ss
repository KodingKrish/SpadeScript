// envloom.ss — Key-value environment file reader & override map for SpadeScript
class EnvBag[file_path, self] {
    define _loadout_ {
        self.file_path = file_path;
        self.entries[dic] = {};
    };

    define read_file[self] {
        var raw[str] = [""];
        attempt {
            raw = [file[m: "r" | p: self.file_path]];
        } handle[error] {
            return[self];
        };
        var flattened[str] = [terminal.command[f"python3 -c 'import sys; d={{}}; [d.__setitem__(k.strip(), v.strip().strip(\"\\\"\").strip(\"'\''\")) for ln in sys.argv[1].splitlines() if \"=\" in ln and not ln.strip().startswith(\"#\") for k,v in [ln.split(\"=\",1)]]; print(\";\".join(f\"{k}={v}\" for k,v in d.items()))' 'f(raw)'" | return_output: True]];
        self.entries.dic.add[{"_loaded": flattened}];
        return[self];
    };

    define set_override[self, key_name, val] {
        self.entries.dic.add[{key_name: val}];
        return[self];
    };

    define read_key[self, key_name | fallback: ""] {
        var hit = [null];
        attempt {
            hit = [self.entries.dic[key_name]];
        } handle[error] {
            hit = [null];
        };
        if[hit != null] then {
            return[hit];
        };
        return[fallback];
    };
};

define open_env[| file_path: ".env"] {
    var bag = [EnvBag[file_path]];
    return[bag.read_file[]];
};
