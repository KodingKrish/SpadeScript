// csv.ss — CSV reader, writer & DictReader/DictWriter helpers for SpadeScript
class writer[file_path, self] {
    define _loadout_ {
        self.path = file_path;
        self.delimiter = ",";
        self.lines[list] = [];
    };

    define writerow[self, row_items] {
        var line[str] = [""];
        var idx[int] = [0];
        while [idx < 64] then {
            attempt {
                var cell[str] = [cast[row_items.list[idx], str]];
                if[idx > 0] then {
                    line = line + self.delimiter + cell;
                } else {
                    line = cell;
                };
                idx = idx + 1;
            } handle[error] {
                break[];
            };
        };
        self.lines.list.add[line];
        return[line];
    };

    define flush[self] {
        var body[str] = [""];
        var i[int] = [0];
        while [i < 256] then {
            attempt {
                var ln[str] = [self.lines.list[i]];
                if[i > 0] then {
                    body = body + "\n" + ln;
                } else {
                    body = ln;
                };
                i = i + 1;
            } handle[error] {
                break[];
            };
        };
        file[m: "w" | p: self.path | w: body];
        return[self.path];
    };
};

class reader[file_path, self] {
    define _loadout_ {
        self.path = file_path;
        self.delimiter = ",";
        self.raw = [file[m: "r" | p: file_path]];
    };

    define rows_as_tsv[self] {
        return[terminal.command[f"python3 -c 'import csv, sys; r = csv.reader(open(sys.argv[1], newline=\"\"), delimiter=sys.argv[2]); print(\"\\n\".join(\"\\t\".join(row) for row in r))' 'f(self.path)' 'f(self.delimiter)'" | return_output: True]];
    };
};
