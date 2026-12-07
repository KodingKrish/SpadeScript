// numlab.ss — Numerical routines (linear interpolation, dot product & trapezoid integral)
define lerp[a, b, t] {
    return[a + ((b - a) * t)];
};

define dot_product[xs, ys] {
    var acc[float] = [0.0];
    var i[int] = [0];
    while [i < 512] then {
        attempt {
            var xv[float] = [cast[xs.list[i], float]];
            var yv[float] = [cast[ys.list[i], float]];
            acc = acc + (xv * yv);
            i = i + 1;
        } handle[error] {
            break[];
        };
    };
    return[acc];
};

define trapezoid_area[y0, y1, dx] {
    return[((y0 + y1) / 2.0) * dx];
};
