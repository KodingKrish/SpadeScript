// EXPECT: 143450
var total = [0];
var i = [1];
while [i <= 75] then {
    total += i * i;
    i++;
};
write[total];
