// EXPECT: i am gopa, age 7, next 8
// EXPECT: abcdef
// EXPECT: raw\n stays
// EXPECT: ababababab
var name = ["gopa"];
var age = [7];
write[f"i am f(name), age f(age), next f(age + 1)"];
write["ab" + "cd" + "ef"];
write[r"raw\n stays"];
var s = [""];
loop[5] { s = s + "ab"; };
write[s];
