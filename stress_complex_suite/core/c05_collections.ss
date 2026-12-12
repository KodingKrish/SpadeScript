// EXPECT: 56
// EXPECT: 6
// EXPECT: 6
// EXPECT: 1
// EXPECT: 9
var nums[list] = [1, 2, 3, 4, 5, 6];
var total = [0];
for [v in nums] {
    if [v % 2 = 0] then { total += v * v; };
};
write[total];
write[nums.Len[]];
write[nums[-1]];
var s[list] = [5, 3, 9, 1, 7];
s.sort[];
write[s[0]];
write[s[-1]];
