// EXPECT: 15005000
// EXPECT: 500500
// EXPECT: cores ok
// EXPECT: gc ok
define worker[n] {
    var total = [0];
    var i = [1];
    while [i <= n] then { total += i; i++; };
    return[total];
};
var t1 = [branch[worker, 1000]];
var t2 = [branch[worker, 2000]];
var t3 = [branch[worker, 3000]];
var t4 = [branch[worker, 4000]];
var r1 = [join[t1]];
var r2 = [join[t2]];
var r3 = [join[t3]];
var r4 = [join[t4]];
write[r1 + r2 + r3 + r4];
write[r1];
var c = [cores[]];
if [c >= 1] then { write["cores ok"]; };
var reclaimed = [gc[]];
write["gc ok"];
