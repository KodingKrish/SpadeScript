// functools.ss — Higher-order function utilities & memoization cache
class lru_cache[maxsize, self] {
    define _loadout_ {
        self.maxsize = maxsize;
        self.cache[dic] = {};
        self.hits = 0;
        self.misses = 0;
    };

    define get[self, key] {
        var hit = [null];
        attempt {
            hit = [self.cache.dic[key]];
        } handle[error] {
            hit = [null];
        };
        if[hit != null] then {
            self.hits = self.hits + 1;
            return[hit];
        };
        self.misses = self.misses + 1;
        return[null];
    };

    define put[self, key, val] {
        self.cache.dic.add[{key: val}];
        return[val];
    };

    define clear[self] {
        self.cache = {};
        self.hits = 0;
        self.misses = 0;
    };
};
