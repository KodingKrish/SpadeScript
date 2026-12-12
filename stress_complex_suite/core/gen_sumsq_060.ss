// EXPECT: 73810
var total = [0];
var i = [1];
while [i <= 60] then {
    total += i * i;
    i++;
};
write[total];
