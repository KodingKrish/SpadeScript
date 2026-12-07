// cliapp.ss — Subcommand & option runner for command-line tools (typer / click style)
class CliApp[name_str, self] {
    define _loadout_ {
        self.name = name_str;
        self.tasks[dic] = {};
    };

    define register_task[self, cmd_name, action_fn] {
        self.tasks.dic.add[{cmd_name: action_fn}];
        return[self];
    };

    define run_task[self, cmd_name, arg_val] {
        var fn_ref = [null];
        attempt {
            fn_ref = [self.tasks.dic[cmd_name]];
        } handle[error] {
            fn_ref = [null];
        };
        if[fn_ref = null] then {
            write[f"[f(self.name)] Unknown command: f(cmd_name)"].color["#fc6255"];
            return[False];
        };
        fn_ref[arg_val];
        return[True];
    };
};
