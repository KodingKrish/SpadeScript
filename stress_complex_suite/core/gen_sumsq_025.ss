// EXPECT: 5525
var total = [0];
var i = [1];
while [i <= 25] then {
    total += i * i;
    i++;
};
write[total];
