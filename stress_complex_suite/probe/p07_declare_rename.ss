// EXPECT: 42
define customfunc[a] { return[a * 2]; };
declare[customfunc[] | name: "hai"];
write[hai[21]];
