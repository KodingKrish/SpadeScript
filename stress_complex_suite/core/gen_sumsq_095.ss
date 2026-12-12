// EXPECT: 290320
var total = [0];
var i = [1];
while [i <= 95] then {
    total += i * i;
    i++;
};
write[total];
