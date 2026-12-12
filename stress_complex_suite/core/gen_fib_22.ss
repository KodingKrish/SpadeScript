// EXPECT: 17711
define fib[n] {
    if [n < 2] then { return[n]; };
    return[fib[n - 1] + fib[n - 2]];
};
write[fib[22]];
