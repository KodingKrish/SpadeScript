// EXPECT: 829260
var total = [0];
var i = [1];
while [i <= 135] then {
    total += i * i;
    i++;
};
write[total];
