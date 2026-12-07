// dotenv.ss — .env file loader & environment variable reader
class DotEnv[env_path, self] {
    define _loadout_ {
        self.path = env_path;
        self.values[dic] = {};
    };

    define load[self] {
        var raw[str] = [""];
        attempt {
            raw = [file[m: "r" | p: self.path]];
        } handle[error] {
            return[self];
        };
        var parsed[str] = [terminal.command[f"python3 -c 'import sys; d={{}}; [d.__setitem__(k.strip(), v.strip().strip(\"\\\"\").strip(\"'\''\")) for ln in sys.argv[1].splitlines() if \"=\" in ln and not ln.strip().startswith(\"#\") for k,v in [ln.split(\"=\",1)]]; print(\";\".join(f\"{k}={v}\" for k,v in d.items()))' 'f(raw)'" | return_output: True]];
        self.values.dic.add[{"_raw_pairs": parsed}];
        return[self];
    };

    define set[self, key, val] {
        self.values.dic.add[{key: val}];
        return[self];
    };

    define get[self, key | default_val: ""] {
        var hit = [null];
        attempt {
            hit = [self.values.dic[key]];
        } handle[error] {
            hit = [null];
        };
        if[hit != null] then {
            return[hit];
        };
        return[default_val];
    };
};

define load_dotenv[| env_path: ".env"] {
    var loader = [DotEnv[env_path]];
    return[loader.load[]];
};
