// EXPECT: 4181
define fib[n] {
    if [n < 2] then { return[n]; };
    return[fib[n - 1] + fib[n - 2]];
};
write[fib[19]];
