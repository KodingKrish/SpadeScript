// EXPECT: 42925
var total = [0];
var i = [1];
while [i <= 50] then {
    total += i * i;
    i++;
};
write[total];
