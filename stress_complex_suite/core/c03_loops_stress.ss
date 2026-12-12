// EXPECT: 500500
// EXPECT: 100
// EXPECT: 1000000
var total = [0];
var i = [1];
while [i <= 1000] then { total += i; i++; };
write[total];
var cells = [0];
loop[10] { loop[10] { cells++; }; };
write[cells];
var n = [0];
loop[1000000] { n++; };
write[n];
