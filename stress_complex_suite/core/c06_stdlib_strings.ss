// EXPECT: 60
// EXPECT: ==========
// EXPECT: hi
// EXPECT: a+b+c
// EXPECT: member
var parts = "10,20,30".Split[","];
var sum = [0];
for [p in parts] { sum += p.Trim[].ToInt[]; };
write[sum];
write["=" * 10];
write[" hi ".Trim[]];
write["a-b-c".Replace["-", "+"]];
var animals[] = ["dog", "cat"];
if ["cat" in animals] then { write["member"]; };
