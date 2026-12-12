// EXPECT: 1240
var total = [0];
var i = [1];
while [i <= 15] then {
    total += i * i;
    i++;
};
write[total];
