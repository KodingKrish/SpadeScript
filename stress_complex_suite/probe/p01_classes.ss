// EXPECT: 13
class Counter[start, self] {
    define _loadout_ { self.n = start; };
    define inc[self] { self.n = self.n + 1; };
    define value[self] { return[self.n]; };
};
var c = [Counter[10]];
c.inc[];
c.inc[];
c.inc[];
write[c.value[]];
