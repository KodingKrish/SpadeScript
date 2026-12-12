// EXPECT: 15
// EXPECT: 4
// EXPECT: 10
// EXPECT: one
// EXPECT: three
define mult[s] {
    var r = match s {
        "ice" => 15,
        "mud" => 4,
        _ => 10
    };
    return[r];
};
write[mult["ice"]];
write[mult["mud"]];
write[mult["sand"]];
set["jara"] {
    case[1] { write["one"]; };
    case[2] { write["two"]; };
    case[3] { write["three"]; };
};
jara[1];
jara[3];
