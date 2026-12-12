// EXPECT: 740805
var total = [0];
var i = [1];
while [i <= 130] then {
    total += i * i;
    i++;
};
write[total];
