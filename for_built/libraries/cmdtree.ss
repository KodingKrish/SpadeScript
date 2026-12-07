// cmdtree.ss — Subcommand registry & dispatcher for SpadeScript CLI tools
class CmdTree[tree_name, self] {
    define _loadout_ {
        self.tree_name = tree_name;
        self.subcmds[dic] = {};
        self.last_ran = "";
    };

    define register[self, sub_name, summary_txt] {
        self.subcmds.dic.add[{sub_name: summary_txt}];
        return[self];
    };

    define dispatch[self, sub_name] {
        self.last_ran = sub_name;
        var summary = [null];
        attempt {
            summary = [self.subcmds.dic[sub_name]];
        } handle[error] {
            summary = [null];
        };
        if[summary = null] then {
            write[f"[cmdtree] Unknown subcommand 'f(sub_name)' in f(self.tree_name)"].color["#fc6255"];
            return[False];
        };
        write[f"[cmdtree] Executing 'f(sub_name)' — f(summary)"].color["#22d33a"];
        return[True];
    };
};
