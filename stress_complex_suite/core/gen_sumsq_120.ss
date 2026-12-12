// EXPECT: 583220
var total = [0];
var i = [1];
while [i <= 120] then {
    total += i * i;
    i++;
};
write[total];
