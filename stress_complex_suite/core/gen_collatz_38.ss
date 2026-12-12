// EXPECT: 21
var n = [38];
var steps = [0];
while [n != 1] then {
    if [n % 2 = 0] then { n = n / 2; } else { n = n * 3 + 1; };
    steps++;
};
write[steps];
