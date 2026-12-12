// EXPECT: 2870
var total = [0];
var i = [1];
while [i <= 20] then {
    total += i * i;
    i++;
};
write[total];
