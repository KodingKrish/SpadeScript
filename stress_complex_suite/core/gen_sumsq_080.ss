// EXPECT: 173880
var total = [0];
var i = [1];
while [i <= 80] then {
    total += i * i;
    i++;
};
write[total];
