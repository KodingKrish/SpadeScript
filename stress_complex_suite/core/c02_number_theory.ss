// EXPECT: 111
// EXPECT: 21
// EXPECT: 46
define collatz[start] {
    var n = [start];
    var steps = [0];
    while [n != 1] then {
        if [n % 2 = 0] then { n = n / 2; } else { n = n * 3 + 1; };
        steps++;
    };
    return[steps];
};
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
define count_primes[limit] {
    var count = [0];
    var n = [2];
    var is_p = [1];
    var d = [2];
    while [n < limit] then {
        is_p = 1;
        d = 2;
        while [d * d <= n] then {
            if [n % d = 0] then { is_p = 0; break[]; };
            d++;
        };
        if [is_p = 1] then { count++; };
        n++;
    };
    return[count];
};
write[collatz[27]];
write[gcd[1071, 462]];
write[count_primes[200]];
