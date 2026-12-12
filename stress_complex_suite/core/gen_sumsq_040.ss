// EXPECT: 22140
var total = [0];
var i = [1];
while [i <= 40] then {
    total += i * i;
    i++;
};
write[total];
