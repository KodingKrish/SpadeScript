// EXPECT: 14910
var total = [0];
var i = [1];
while [i <= 35] then {
    total += i * i;
    i++;
};
write[total];
