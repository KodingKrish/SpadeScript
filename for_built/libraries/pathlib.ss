// pathlib.ss — Object-oriented path manipulation & file I/O
class Path[raw_path, self] {
    define _loadout_ {
        self.path = raw_path;
    };

    define name[self] {
        return[terminal.command[f"basename 'f(self.path)'" | return_output: True]];
    };

    define parent[self] {
        return[terminal.command[f"dirname 'f(self.path)'" | return_output: True]];
    };

    define joinpath[self, part] {
        var joined[str] = [f"f(self.path)/f(part)"];
        return[Path[joined]];
    };

    define exists[self] {
        return[terminal.command[f"test -e 'f(self.path)' && echo '1' || echo '0'" | return_output: True]];
    };

    define is_file[self] {
        return[terminal.command[f"test -f 'f(self.path)' && echo '1' || echo '0'" | return_output: True]];
    };

    define is_dir[self] {
        return[terminal.command[f"test -d 'f(self.path)' && echo '1' || echo '0'" | return_output: True]];
    };

    define read_text[self] {
        return[file[m: "r" | p: self.path]];
    };

    define write_text[self, content] {
        file[m: "w" | p: self.path | w: content];
        return[self];
    };

    define mkdir[self | parents: True] {
        if[parents = True] then {
            terminal.command[f"mkdir -p 'f(self.path)'" | return_output: False];
        } else {
            terminal.command[f"mkdir 'f(self.path)'" | return_output: False];
        };
        return[self];
    };
};
