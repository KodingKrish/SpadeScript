// EXPECT: 9455
var total = [0];
var i = [1];
while [i <= 30] then {
    total += i * i;
    i++;
};
write[total];
