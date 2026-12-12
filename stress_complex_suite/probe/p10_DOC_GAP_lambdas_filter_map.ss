// EXPECT: 56
var nums[list] = [1, 2, 3, 4, 5, 6];
var ev = nums.Filter[x => x % 2 = 0];
var sq = ev.Map[x => x * x];
var total = [0];
for [v in sq] { total += v; };
write[total];
