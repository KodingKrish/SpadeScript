// os.ss — Environment, working directory & path helpers for SpadeScript
class PathOps[self] {
    define _loadout_ {
        self.sep = "/";
    };

    define getcwd[self] {
        return[terminal.command["pwd" | return_output: True]];
    };

    define chdir[self, dir_path] {
        terminal.command[f"cd 'f(dir_path)'" | return_output: False];
        return[self.getcwd[]];
    };

    define listdir[self | path: "."] {
        return[terminal.command[f"ls -la 'f(path)'" | return_output: True]];
    };

    define mkdir[self, dir_path | parents: True] {
        if[parents = True] then {
            terminal.command[f"mkdir -p 'f(dir_path)'" | return_output: False];
        } else {
            terminal.command[f"mkdir 'f(dir_path)'" | return_output: False];
        };
        return[dir_path];
    };

    define exists[self, target_path] {
        var res[str] = [terminal.command[f"test -e 'f(target_path)' && echo '1' || echo '0'" | return_output: True]];
        return[res];
    };

    define remove[self, target_path] {
        terminal.command[f"rm -f 'f(target_path)'" | return_output: False];
    };
};

define getenv[key | default_val: ""] {
    var val[str] = [terminal.command[f"printf '%s' \"${f(key):-}\"" | return_output: True]];
    if[val = ""] then {
        return[default_val];
    };
    return[val];
};

define setenv[key, val] {
    terminal.command[f"export f(key)='f(val)'" | return_output: False];
};

define getcwd[] {
    var ops = [PathOps[]];
    return[ops.getcwd[]];
};

define mkdir[dir_path | parents: True] {
    var ops = [PathOps[]];
    return[ops.mkdir[dir_path | parents: parents]];
};

define exists[target_path] {
    var ops = [PathOps[]];
    return[ops.exists[target_path]];
};
