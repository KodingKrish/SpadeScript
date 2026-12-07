// vaultkey.ss — Simple in-memory secret store & masking helper for SpadeScript
class Vault[vault_name, self] {
    define _loadout_ {
        self.name = vault_name;
        self.secrets[dic] = {};
    };

    define store_secret[self, key_name, secret_val] {
        self.secrets.dic.add[{key_name: secret_val}];
        return[self];
    };

    define reveal[self, key_name] {
        return[self.secrets.dic[key_name]];
    };

    define masked[self, key_name] {
        var v = [null];
        attempt {
            v = [self.secrets.dic[key_name]];
        } handle[error] {
            return["<missing>"];
        };
        if[v = null] then {
            return["<empty>"];
        };
        return["********"];
    };
};
