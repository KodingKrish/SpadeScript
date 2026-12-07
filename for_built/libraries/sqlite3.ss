// sqlite3.ss — Lightweight SQLite database wrapper via CLI/Python
class Cursor[db_path, self] {
    define _loadout_ {
        self.db_path = db_path;
        self.last_result = "";
    };

    define execute[self, sql_query] {
        var out[str] = [terminal.command[f"python3 -c 'import sqlite3, sys; con = sqlite3.connect(sys.argv[1]); cur = con.cursor(); cur.execute(sys.argv[2]); rows = cur.fetchall(); con.commit(); print(\"\\n\".join(\"|\".join(map(str, r)) for r in rows)); con.close()' 'f(self.db_path)' 'f(sql_query)'" | return_output: True]];
        self.last_result = out;
        return[out];
    };

    define fetchall[self] {
        return[self.last_result];
    };
};

class Connection[db_path, self] {
    define _loadout_ {
        self.db_path = db_path;
    };

    define cursor[self] {
        return[Cursor[self.db_path]];
    };

    define execute[self, sql_query] {
        var cur = [self.cursor[]];
        return[cur.execute[sql_query]];
    };

    define close[self] {
        return[null];
    };
};

define connect[db_path] {
    return[Connection[db_path]];
};
