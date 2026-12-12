// EXPECT_RUN_FAIL
write["before"];
assert[1 = 2, "intentional failure"];
write["after"];
