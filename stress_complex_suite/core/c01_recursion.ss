// EXPECT: 6765
// EXPECT: 3628800
// EXPECT: 9
// EXPECT: 65535
define fib[n] {
    if [n < 2] then { return[n]; };
    return[fib[n - 1] + fib[n - 2]];
};
define fact[n] {
    if [n <= 1] then { return[1]; };
    return[n * fact[n - 1]];
};
define ack[m, n] {
    if [m = 0] then { return[n + 1]; };
    if [n = 0] then { return[ack[m - 1, 1]]; };
    return[ack[m - 1, ack[m, n - 1]]];
};
define hanoi[n] {
    if [n = 0] then { return[0]; };
    return[hanoi[n - 1] + 1 + hanoi[n - 1]];
};
write[fib[20]];
write[fact[10]];
write[ack[2, 3]];
write[hanoi[16]];
