// EXPECT: two
// EXPECT: r
// EXPECT: r
// EXPECT: r
// EXPECT: 6
struct Weapon {
    var name;
    var damage;
};
var lvl = [2];
if [lvl = 1] then { write["one"]; } elif [lvl = 2] then { write["two"]; } else { write["many"]; };
repeat [3] { write["r"]; };
var coords[] = [1, 2, 3];
var [px, py, pz] = coords;
write[px + py + pz];
