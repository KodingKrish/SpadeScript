// EXPECT: deterministic
// EXPECT: bounded
var a = [<random from 0 to 128 | seed: 398427>];
var b = [<random from 0 to 128 | seed: 398427>];
if [a = b] then { write["deterministic"]; } else { write["nondeterministic"]; };
var r = [<random[1, 10]>];
if [1 <= r <= 10] then { write["bounded"]; } else { write["out of bounds"]; };
