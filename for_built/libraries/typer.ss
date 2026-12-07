// typer.ss — CLI app & command registry modeled after Typer
class Typer[app_name, self] {
    define _loadout_ {
        self.name = app_name;
        self.commands[dic] = {};
        self.last_command = "";
    };

    define command[self, cmd_name, desc_text] {
        self.commands.dic.add[{cmd_name: desc_text}];
        return[self];
    };

    define run_command[self, cmd_name] {
        self.last_command = cmd_name;
        var desc = [null];
        attempt {
            desc = [self.commands.dic[cmd_name]];
        } handle[error] {
            desc = [null];
        };
        if[desc = null] then {
            write[f"[typer] Unknown command 'f(cmd_name)' in f(self.name)"].color["#fc6255"];
            return[False];
        };
        write[f"[typer] Running 'f(cmd_name)' — f(desc)"].color["#22d33a"];
        return[True];
    };
};
