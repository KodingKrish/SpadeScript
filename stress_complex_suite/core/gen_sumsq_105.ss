// EXPECT: 391405
var total = [0];
var i = [1];
while [i <= 105] then {
    total += i * i;
    i++;
};
write[total];
