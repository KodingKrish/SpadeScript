// EXPECT: 93665
var total = [0];
var i = [1];
while [i <= 65] then {
    total += i * i;
    i++;
};
write[total];
