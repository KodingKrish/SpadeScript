// db_mapper.ss — Table mapping & schema version runner (sqlalchemy / alembic style)
class TableRepo[db_file, table_name, self] {
    define _loadout_ {
        self.db_file = db_file;
        self.table_name = table_name;
        self.revision = 0;
    };

    define create_table[self, cols_sql] {
        terminal.command[f"python3 -c 'import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); c.execute(f\"CREATE TABLE IF NOT EXISTS {sys.argv[2]} ({sys.argv[3]})\"); c.commit(); c.close()' 'f(self.db_file)' 'f(self.table_name)' 'f(cols_sql)'" | return_output: False];
        self.revision = self.revision + 1;
        return[self];
    };

    define insert_values[self, vals_sql] {
        terminal.command[f"python3 -c 'import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); c.execute(f\"INSERT INTO {sys.argv[2]} VALUES ({sys.argv[3]})\"); c.commit(); c.close()' 'f(self.db_file)' 'f(self.table_name)' 'f(vals_sql)'" | return_output: False];
        return[self];
    };

    define query_all[self] {
        return[terminal.command[f"python3 -c 'import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); rows = c.execute(f\"SELECT * FROM {sys.argv[2]}\").fetchall(); print(\"\\n\".join(\"|\".join(map(str, r)) for r in rows)); c.close()' 'f(self.db_file)' 'f(self.table_name)'" | return_output: True]];
    };
};
