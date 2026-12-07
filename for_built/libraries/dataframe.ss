// dataframe.ss — Tabular rows, column projection & filtering for SpadeScript (pandas style)
class DataFrame[columns_list, self] {
    define _loadout_ {
        self.columns = columns_list;
        self.rows[list] = [];
    };

    define append_row[self, row_map] {
        self.rows.list.add[row_map];
        return[self];
    };

    define row_count[self] {
        var n[int] = [0];
        while [n < 1024] then {
            attempt {
                var check = [self.rows.list[n]];
                if[check = null] then { break[]; };
                n = n + 1;
            } handle[error] {
                break[];
            };
        };
        return[n];
    };

    define head[self, limit_n] {
        var shown[int] = [0];
        while [shown < limit_n] then {
            attempt {
                write[f"[row f(shown)] f(self.rows.list[shown])"];
                shown = shown + 1;
            } handle[error] {
                break[];
            };
        };
    };
};
