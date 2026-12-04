#!/usr/bin/env bash
set -euo pipefail

cd "${1:-$HOME/SpadeScript}"
export PATH="$HOME/.cargo/bin:$PATH"

mkdir -p stdlib

cat << 'EOF' > stdlib/math_sim.ss
# SpadeScript standard math & simulation helpers

fn clamp[x, lo, hi] {
    if x < lo { return lo }
    if x > hi { return hi }
    return x
}

fn lerp[a, b, t] {
    return a + (b - a) * clamp[t, 0, 1]
}

fn step_linear[x, rate, dt] {
    return x + rate * dt
}

fn step_decay[x, damping, dt] {
    let k = clamp[1 - damping * dt, 0, 1]
    return x * k
}

fn step_bounce[pos, vel, floor_y, restitution, dt] {
    let next_pos = pos + vel * dt
    if next_pos < floor_y {
        return [floor_y, -vel * restitution]
    }
    return [next_pos, vel]
}
EOF

ls -la stdlib/math_sim.ss
./target/release/spadescript check stdlib/math_sim.ss || true
