// EXPECT: 3
// EXPECT: 42
global var g_count[int] = [0];
define bump[] { g_count += 1; };
bump[];
bump[];
bump[];
write[g_count];
lock var K = [42];
write[K];
