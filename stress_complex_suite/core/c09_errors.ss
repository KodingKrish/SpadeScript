// EXPECT: caught
// EXPECT: inner caught
// EXPECT: outer caught
// EXPECT: 1
// EXPECT: propagated
// EXPECT: file error
// EXPECT: done
attempt {
    error["boom"];
    write["unreachable"];
} handle[error] {
    write["caught"];
};
attempt {
    attempt { error["inner"]; } handle[error] { write["inner caught"]; };
    error["outer"];
    write["unreachable"];
} handle[error] {
    write["outer caught"];
};
define risky[n] {
    if [n > 2] then { error["too big"]; };
    return[n];
};
attempt {
    write[risky[1]];
    write[risky[5]];
    write["unreachable"];
} handle[error] {
    write["propagated"];
};
attempt {
    file[m:"r" | p:"/nonexistent_dir_xyz/none.txt"];
} handle[error] {
    write["file error"];
};
write["done"];
