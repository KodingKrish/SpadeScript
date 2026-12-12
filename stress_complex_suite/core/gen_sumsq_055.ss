// EXPECT: 56980
var total = [0];
var i = [1];
while [i <= 55] then {
    total += i * i;
    i++;
};
write[total];
