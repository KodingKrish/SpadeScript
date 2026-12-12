// EXPECT: 55
var total = [0];
var i = [1];
while [i <= 5] then {
    total += i * i;
    i++;
};
write[total];
