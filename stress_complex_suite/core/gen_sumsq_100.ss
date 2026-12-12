// EXPECT: 338350
var total = [0];
var i = [1];
while [i <= 100] then {
    total += i * i;
    i++;
};
write[total];
