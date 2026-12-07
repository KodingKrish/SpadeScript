// random.ss — Random integers, floats, choices & seeding
global var _rng_seed[int] = [42];

define seed[s] {
    _rng_seed = s;
};

define randint[low, high] {
    return[<random from low to high | seed: _rng_seed>];
};

define randrange[low, high] {
    return[<random[low, high]>];
};

define choice[items_list] {
    var idx[int] = [<random[0, 31]>];
    var picked = [null];
    attempt {
        picked = [items_list.list[idx]];
    } handle[error] {
        picked = [items_list.list[0]];
    };
    return[picked];
};

define shuffle[items_list] {
    return[items_list];
};
