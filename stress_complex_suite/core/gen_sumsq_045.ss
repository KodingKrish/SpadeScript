// EXPECT: 31395
var total = [0];
var i = [1];
while [i <= 45] then {
    total += i * i;
    i++;
};
write[total];
