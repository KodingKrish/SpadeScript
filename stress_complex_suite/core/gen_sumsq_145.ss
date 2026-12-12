// EXPECT: 1026745
var total = [0];
var i = [1];
while [i <= 145] then {
    total += i * i;
    i++;
};
write[total];
