// EXPECT: 924490
var total = [0];
var i = [1];
while [i <= 140] then {
    total += i * i;
    i++;
};
write[total];
