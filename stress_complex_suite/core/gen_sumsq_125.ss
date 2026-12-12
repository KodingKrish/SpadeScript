// EXPECT: 658875
var total = [0];
var i = [1];
while [i <= 125] then {
    total += i * i;
    i++;
};
write[total];
