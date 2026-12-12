// EXPECT: 208335
var total = [0];
var i = [1];
while [i <= 85] then {
    total += i * i;
    i++;
};
write[total];
