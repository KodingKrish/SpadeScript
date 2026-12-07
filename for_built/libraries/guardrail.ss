// guardrail.ss — Field checks & validation rules for SpadeScript data records
class RecordSchema[schema_name, self] {
    define _loadout_ {
        self.schema_name = schema_name;
        self.data[dic] = {};
        self.violations[list] = [];
    };

    define put[self, key_name, val] {
        self.data.dic.add[{key_name: val}];
        return[self];
    };

    define fetch[self, key_name] {
        return[self.data.dic[key_name]];
    };

    define must_have[self, key_name] {
        var v = [self.data.dic[key_name]];
        if[v = null] then {
            self.violations.list.add[f"Missing required field 'f(key_name)'"];
        } else if[v = ""] then {
            self.violations.list.add[f"Empty required field 'f(key_name)'"];
        };
        return[self];
    };

    define passes[self] {
        var found_err[int] = [0];
        attempt {
            var item = [self.violations.list[0]];
            if[item != null] then {
                found_err = 1;
            };
        } handle[error] {
            found_err = 0;
        };
        if[found_err = 1] then {
            return[False];
        };
        return[True];
    };
};
