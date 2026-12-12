// EXPECT: 449735
var total = [0];
var i = [1];
while [i <= 110] then {
    total += i * i;
    i++;
};
write[total];
