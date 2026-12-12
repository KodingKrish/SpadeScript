// EXPECT: 513590
var total = [0];
var i = [1];
while [i <= 115] then {
    total += i * i;
    i++;
};
write[total];
