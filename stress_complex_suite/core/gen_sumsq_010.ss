// EXPECT: 385
var total = [0];
var i = [1];
while [i <= 10] then {
    total += i * i;
    i++;
};
write[total];
