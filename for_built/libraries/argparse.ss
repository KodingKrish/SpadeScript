// argparse.ss — Command-line flag & argument parser
class ArgumentParser[prog_name, self] {
    define _loadout_ {
        self.prog = prog_name;
        self.description = "";
        self.flags[dic] = {};
        self.parsed[dic] = {};
    };

    define add_argument[self, flag_name | default_val: "", help_text: ""] {
        self.flags.dic.add[{flag_name: default_val}];
        self.parsed.dic.add[{flag_name: default_val}];
        return[self];
    };

    define parse_args[self, raw_args] {
        var idx[int] = [0];
        while [idx < 64] then {
            attempt {
                var tok = [raw_args.list[idx]];
                self.parsed.dic.add[{f"arg_f(idx)": tok}];
                idx = idx + 1;
            } handle[error] {
                break[];
            };
        };
        return[self.parsed];
    };

    define get_val[self, flag_name] {
        return[self.parsed.dic[flag_name]];
    };
};
