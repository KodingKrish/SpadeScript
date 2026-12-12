// EXPECT: 116795
var total = [0];
var i = [1];
while [i <= 70] then {
    total += i * i;
    i++;
};
write[total];
