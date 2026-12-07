// collections.ss — Deque, Counter & DefaultDict structures
class deque[init_items, self] {
    define _loadout_ {
        self.items[list] = init_items;
    };

    define append[self, item] {
        self.items.list.add[item];
    };

    define appendleft[self, item] {
        self.items.list.insert[item | at: 0];
    };

    define pop[self] {
        var val = [self.items.list[0]];
        self.items.list.remove[0];
        return[val];
    };

    define clear[self] {
        self.items = [];
    };
};

class Counter[self] {
    define _loadout_ {
        self.counts[dic] = {};
    };

    define increment[self, key] {
        var cur[int] = [0];
        attempt {
            cur = [cast[self.counts.dic[key], int]];
        } handle[error] {
            cur = 0;
        };
        var next_v[int] = [cur + 1];
        self.counts.dic.add[{key: next_v}];
        return[next_v];
    };

    define get[self, key] {
        var val[int] = [0];
        attempt {
            val = [cast[self.counts.dic[key], int]];
        } handle[error] {
            val = 0;
        };
        return[val];
    };
};
