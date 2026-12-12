// EXPECT: 20100
define sumto[n] {
    if [n = 0] then { return[0]; };
    return[n + sumto[n - 1]];
};
write[sumto[200]];
