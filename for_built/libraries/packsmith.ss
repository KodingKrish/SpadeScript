// packsmith.ss — Project manifest & build step runner for SpadeScript
class PackManifest[pkg_name, version_str, self] {
    define _loadout_ {
        self.name = pkg_name;
        self.version = version_str;
        self.steps[list] = [];
    };

    define add_step[self, step_name, cmd_str] {
        self.steps.list.add[{"name": step_name, "cmd": cmd_str}];
        return[self];
    };

    define run_all[self] {
        write[f"[packsmith] Building f(self.name) v(self.version)..."].color["#5b8cff"];
        var idx[int] = [0];
        while [idx < 64] then {
            attempt {
                var st = [self.steps.list[idx]];
                var s_name = [st.dic["name"]];
                var s_cmd = [st.dic["cmd"]];
                write[f"  -> f(s_name)"].color["#22d33a"];
                terminal.command[s_cmd | return_output: False];
                idx = idx + 1;
            } handle[error] {
                break[];
            };
        };
        return[True];
    };
};
