// EXPECT: 12
define gcd[a, b] {
    var x = [a];
    var y = [b];
    var t = [0];
    while [y != 0] then {
        t = y;
        y = x % y;
        x = t;
    };
    return[x];
};
write[gcd[492, 696]];
