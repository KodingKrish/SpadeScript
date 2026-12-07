// lazyframe.ss — Queued query plan & batch execution for SpadeScript (polars style)
class LazyFrame[source_name, self] {
    define _loadout_ {
        self.source = source_name;
        self.plan[list] = [];
    };

    define filter_expr[self, expr_str] {
        self.plan.list.add[f"FILTER:f(expr_str)"];
        return[self];
    };

    define select_cols[self, cols_str] {
        self.plan.list.add[f"SELECT:f(cols_str)"];
        return[self];
    };

    define collect[self] {
        var out[str] = [f"COLLECT({self.source})"];
        var idx[int] = [0];
        while [idx < 128] then {
            attempt {
                out = out + " -> " + cast[self.plan.list[idx], str];
                idx = idx + 1;
            } handle[error] {
                break[];
            };
        };
        return[out];
    };
};
