// EXPECT: 247065
var total = [0];
var i = [1];
while [i <= 90] then {
    total += i * i;
    i++;
};
write[total];
