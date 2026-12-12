// EXPECT: 1
// EXPECT: 3
var d[] = {"a": 1, "b": 2};
write[d.dic["a"]];
d.dic.add[{"c": 3}];
write[d.dic["c"]];
