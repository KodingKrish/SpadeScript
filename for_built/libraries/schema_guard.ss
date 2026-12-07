// schema_guard.ss — Field validation & structured records (pydantic style)
class SchemaRecord[schema_title, self] {
    define _loadout_ {
        self.title = schema_title;
        self.values[dic] = {};
        self.issues[list] = [];
    };

    define set[self, field_k, field_v] {
        self.values.dic.add[{field_k: field_v}];
        return[self];
    };

    define get[self, field_k] {
        return[self.values.dic[field_k]];
    };

    define require_present[self, field_k] {
        var v = [self.values.dic[field_k]];
        if[v = null] then {
            self.issues.list.add[f"Missing 'f(field_k)'"];
        } else if[v = ""] then {
            self.issues.list.add[f"Blank 'f(field_k)'"];
        };
        return[self];
    };

    define valid[self] {
        var bad[int] = [0];
        attempt {
            var first_issue = [self.issues.list[0]];
            if[first_issue != null] then { bad = 1; };
        } handle[error] {
            bad = 0;
        };
        if[bad = 1] then { return[False]; };
        return[True];
    };
};
