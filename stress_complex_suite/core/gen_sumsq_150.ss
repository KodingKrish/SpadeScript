// EXPECT: 1136275
var total = [0];
var i = [1];
while [i <= 150] then {
    total += i * i;
    i++;
};
write[total];
