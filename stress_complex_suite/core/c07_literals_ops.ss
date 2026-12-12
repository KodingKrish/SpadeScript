// EXPECT: 1000292
// EXPECT: in range
// EXPECT: out of range
// EXPECT: big
// EXPECT: 5
// EXPECT: 9
// EXPECT: rad ok
// EXPECT: ms ok
var m = [0b0010_0101];
var h = [0xFF];
var big = [1_000_000];
write[m + h + big];
var hp = [75];
hp -= 30;
hp -= 30;
if [0 <= hp <= 100] then { write["in range"]; } else { write["out of range"]; };
hp -= 30;
if [0 <= hp <= 100] then { write["in range"]; } else { write["out of range"]; };
var x = [5];
var size = x > 3 ? "big" : "small";
write[size];
var maybe = [null];
var got = maybe ?? 5;
write[got];
maybe ??= 9;
write[maybe];
var a = [90deg];
if [1.57 < a < 1.58] then { write["rad ok"]; };
var t = [250ms];
if [0.24 < t < 0.26] then { write["ms ok"]; };
