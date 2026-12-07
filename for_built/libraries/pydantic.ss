// pydantic.ss — Schema definition & field validation helpers for SpadeScript
class BaseModel[model_name, self] {
    define _loadout_ {
        self.model_name = model_name;
        self.fields[dic] = {};
        self.errors[list] = [];
    };

    define set_field[self, field_name, val] {
        self.fields.dic.add[{field_name: val}];
        return[self];
    };

    define get_field[self, field_name] {
        return[self.fields.dic[field_name]];
    };

    define require_non_empty[self, field_name] {
        var v = [self.fields.dic[field_name]];
        if[v = null] then {
            self.errors.list.add[f"Field 'f(field_name)' is required"];
        } else if[v = ""] then {
            self.errors.list.add[f"Field 'f(field_name)' cannot be empty"];
        };
        return[self];
    };

    define is_valid[self] {
        var has_err[int] = [0];
        attempt {
            var first_e = [self.errors.list[0]];
            if[first_e != null] then {
                has_err = 1;
            };
        } handle[error] {
            has_err = 0;
        };
        if[has_err = 1] then {
            return[False];
        };
        return[True];
    };
};
