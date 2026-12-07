// tensorgrid.ss — N-dimensional array & vectorized math helpers for SpadeScript (numpy style)
class TensorGrid[shape_list, self] {
    define _loadout_ {
        self.shape = shape_list;
        self.data[list] = [];
    };

    define fill[self, count, val] {
        self.data = [];
        var i[int] = [0];
        loop[count] {
            self.data.list.add[val];
            i = i + 1;
        };
        return[self];
    };

    define scale[self, factor] {
        var out[list] = [];
        var idx[int] = [0];
        while [idx < 512] then {
            attempt {
                var v[float] = [cast[self.data.list[idx], float]];
                out.list.add[v * factor];
                idx = idx + 1;
            } handle[error] {
                break[];
            };
        };
        self.data = out;
        return[self];
    };

    define sum[self] {
        var total[float] = [0.0];
        var idx[int] = [0];
        while [idx < 512] then {
            attempt {
                total = total + cast[self.data.list[idx], float];
                idx = idx + 1;
            } handle[error] {
                break[];
            };
        };
        return[total];
    };
};
