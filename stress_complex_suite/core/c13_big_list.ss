// EXPECT: 100000
// EXPECT: 100000
var l[list] = [1, 1];
loop[99998] { l.Push[1]; };
write[l.Len[]];
var s = [0];
for [v in l] { s += v; };
write[s];
