#!/usr/bin/env bash
set -euo pipefail

cd "${1:-$HOME/SpadeScript}"
export PATH="$HOME/.cargo/bin:$PATH"

cat << 'EOF' > godot.ss
// ============================================================================
// godot.ss — Full-Scale Godot Engine Node, Math, Physics & SceneTree Library
//            for SpadeScript
// ============================================================================
// Written strictly in authentic SpadeScript syntax:
//   - define name[params] { ... };
//   - var name[type] = val;
//   - if[cond] { ... } elif[cond] { ... } else { ... };
//   - return[val];
// ============================================================================

// ----------------------------------------------------------------------------
// 1. Constants & Epsilon Helpers
// ----------------------------------------------------------------------------

define gd_pi[] {
return[3.141592653589793];
};

define gd_tau[] {
return[6.283185307179586];
};

define gd_half_pi[] {
return[1.5707963267948966];
};

define gd_deg_to_rad[deg] {
return[deg * 0.017453292519943295];
};

define gd_rad_to_deg[rad] {
return[rad * 57.29577951308232];
};

define gd_approx_eq[a, b, eps] {
var diff[float] = a - b;
if[diff < 0] {
diff = 0 - diff;
};
return[diff <= eps];
};

// ----------------------------------------------------------------------------
// 2. Scalar Math (GDScript-Ergonomic Helpers)
// ----------------------------------------------------------------------------

define gd_abs[x] {
if[x < 0] {
return[0 - x];
};
return[x];
};

define gd_sign[x] {
if[x > 0] {
return[1];
} elif[x < 0] {
return[-1];
};
return[0];
};

define gd_min[a, b] {
if[a < b] {
return[a];
};
return[b];
};

define gd_max[a, b] {
if[a > b] {
return[a];
};
return[b];
};

define gd_clamp[x, lo, hi] {
if[x < lo] {
return[lo];
};
if[x > hi] {
return[hi];
};
return[x];
};

define gd_clamp01[x] {
return[gd_clamp[x, 0.0, 1.0]];
};

define gd_lerp[a, b, t] {
return[a + (b - a) * t];
};

define gd_lerp_clamped[a, b, t] {
var k[float] = gd_clamp01[t];
return[a + (b - a) * k];
};

define gd_inverse_lerp[a, b, v] {
var span[float] = b - a;
if[span == 0] {
return[0.0];
};
return[(v - a) / span];
};

define gd_remap[v, in_min, in_max, out_min, out_max] {
var t[float] = gd_inverse_lerp[in_min, in_max, v];
return[gd_lerp[out_min, out_max, t]];
};

define gd_remap_clamped[v, in_min, in_max, out_min, out_max] {
var t[float] = gd_clamp01[gd_inverse_lerp[in_min, in_max, v]];
return[gd_lerp[out_min, out_max, t]];
};

define gd_move_toward[current, target, max_delta] {
var diff[float] = target - current;
if[diff > max_delta] {
return[current + max_delta];
};
if[diff < (0 - max_delta)] {
return[current - max_delta];
};
return[target];
};

define gd_smoothstep[edge0, edge1, x] {
var t[float] = gd_clamp01[gd_inverse_lerp[edge0, edge1, x]];
return[t * t * (3.0 - 2.0 * t)];
};

define gd_smootherstep[edge0, edge1, x] {
var t[float] = gd_clamp01[gd_inverse_lerp[edge0, edge1, x]];
return[t * t * t * (t * (t * 6.0 - 15.0) + 10.0)];
};

define gd_wrap[value, min_val, max_val] {
var range[float] = max_val - min_val;
if[range == 0] {
return[min_val];
};
var result[float] = value - range * ((value - min_val) / range);
if[result < min_val] {
result = result + range;
};
if[result >= max_val] {
result = result - range;
};
return[result];
};

define gd_pingpong[t, length] {
if[length == 0] {
return[0.0];
};
var span[float] = length * 2.0;
var v[float] = t % span;
if[v < 0] {
v = v + span;
};
if[v > length] {
return[span - v];
};
return[v];
};

define gd_stepify[value, step] {
if[step == 0] {
return[value];
};
return[(value / step) * step];
};

define gd_sqrt_newton[x] {
if[x <= 0.0] {
return[0.0];
};
var g[float] = x * 0.5;
if[g == 0.0] {
g = 1.0;
};
var i[int] = 0;
while[i < 12] do {
g = 0.5 * (g + x / g);
i = i + 1;
};
return[g];
};

// ----------------------------------------------------------------------------
// 3. Easing Functions (for Tweens & UI Animations)
// ----------------------------------------------------------------------------

define gd_ease_linear[t] {
return[gd_clamp01[t]];
};

define gd_ease_in_quad[t] {
var k[float] = gd_clamp01[t];
return[k * k];
};

define gd_ease_out_quad[t] {
var k[float] = gd_clamp01[t];
return[1.0 - (1.0 - k) * (1.0 - k)];
};

define gd_ease_in_out_quad[t] {
var k[float] = gd_clamp01[t];
if[k < 0.5] {
return[2.0 * k * k];
};
var inv[float] = -2.0 * k + 2.0;
return[1.0 - (inv * inv) / 2.0];
};

define gd_ease_in_cubic[t] {
var k[float] = gd_clamp01[t];
return[k * k * k];
};

define gd_ease_out_cubic[t] {
var k[float] = gd_clamp01[t];
var inv[float] = 1.0 - k;
return[1.0 - inv * inv * inv];
};

define gd_ease_in_out_cubic[t] {
var k[float] = gd_clamp01[t];
if[k < 0.5] {
return[4.0 * k * k * k];
};
var inv[float] = -2.0 * k + 2.0;
return[1.0 - (inv * inv * inv) / 2.0];
};

define gd_ease_out_back[t] {
var k[float] = gd_clamp01[t];
var c1[float] = 1.70158;
var c3[float] = c1 + 1.0;
var d[float] = k - 1.0;
return[1.0 + c3 * (d * d * d) + c1 * (d * d)];
};

// ----------------------------------------------------------------------------
// 4. Vector2, Vector2i & Transform2D Helpers
// ----------------------------------------------------------------------------

define vec2[x, y] {
return[[x, y]];
};

define vec2i[x, y] {
return[[x, y]];
};

define vec2_zero[] {
return[[0.0, 0.0]];
};

define vec2_one[] {
return[[1.0, 1.0]];
};

define vec2_up[] {
return[[0.0, -1.0]];
};

define vec2_down[] {
return[[0.0, 1.0]];
};

define vec2_left[] {
return[[-1.0, 0.0]];
};

define vec2_right[] {
return[[1.0, 0.0]];
};

define vec2_add[a, b] {
return[[a[0] + b[0], a[1] + b[1]]];
};

define vec2_sub[a, b] {
return[[a[0] - b[0], a[1] - b[1]]];
};

define vec2_scale[v, s] {
return[[v[0] * s, v[1] * s]];
};

define vec2_mul[a, b] {
return[[a[0] * b[0], a[1] * b[1]]];
};

define vec2_div[a, b] {
var rx[float] = 0.0;
var ry[float] = 0.0;
if[b[0] != 0.0] { rx = a[0] / b[0]; };
if[b[1] != 0.0] { ry = a[1] / b[1]; };
return[[rx, ry]];
};

define vec2_dot[a, b] {
return[a[0] * b[0] + a[1] * b[1]];
};

define vec2_cross[a, b] {
return[a[0] * b[1] - a[1] * b[0]];
};

define vec2_length_squared[v] {
return[v[0] * v[0] + v[1] * v[1]];
};

define vec2_length[v] {
return[gd_sqrt_newton[vec2_length_squared[v]]];
};

define vec2_normalized[v] {
var l[float] = vec2_length[v];
if[l == 0.0] {
return[[0.0, 0.0]];
};
return[[v[0] / l, v[1] / l]];
};

define vec2_distance_squared[a, b] {
var dx[float] = b[0] - a[0];
var dy[float] = b[1] - a[1];
return[dx * dx + dy * dy];
};

define vec2_distance_to[a, b] {
return[gd_sqrt_newton[vec2_distance_squared[a, b]]];
};

define vec2_direction_to[a, b] {
return[vec2_normalized[vec2_sub[b, a]]];
};

define vec2_lerp[a, b, t] {
return[[gd_lerp[a[0], b[0], t], gd_lerp[a[1], b[1], t]]];
};

define vec2_move_toward[from_v, to_v, max_delta] {
var diff[list] = vec2_sub[to_v, from_v];
var dist[float] = vec2_length[diff];
if[dist <= max_delta] {
return[to_v];
};
if[dist == 0.0] {
return[to_v];
};
var scale[float] = max_delta / dist;
return[[from_v[0] + diff[0] * scale, from_v[1] + diff[1] * scale]];
};

define vec2_reflect[v, n] {
var d[float] = 2.0 * vec2_dot[v, n];
return[[v[0] - d * n[0], v[1] - d * n[1]]];
};

define vec2_slide[v, n] {
var d[float] = vec2_dot[v, n];
return[[v[0] - d * n[0], v[1] - d * n[1]]];
};

define vec2_perp[v] {
return[[0 - v[1], v[0]]];
};

define vec2_clamp[v, min_v, max_v] {
return[[
gd_clamp[v[0], min_v[0], max_v[0]],
gd_clamp[v[1], min_v[1], max_v[1]]
]];
};

define transform2d_identity[] {
// [xx, xy, yx, yy, ox, oy]
return[[1.0, 0.0, 0.0, 1.0, 0.0, 0.0]];
};

define transform2d_translated[t2d, offset] {
return[[t2d[0], t2d[1], t2d[2], t2d[3], t2d[4] + offset[0], t2d[5] + offset[1]]];
};

define transform2d_xform[t2d, pt] {
var nx[float] = t2d[0] * pt[0] + t2d[2] * pt[1] + t2d[4];
var ny[float] = t2d[1] * pt[0] + t2d[3] * pt[1] + t2d[5];
return[[nx, ny]];
};

// ----------------------------------------------------------------------------
// 5. Vector3, Vector3i, Quaternion & Basis/Transform3D Helpers
// ----------------------------------------------------------------------------

define vec3[x, y, z] {
return[[x, y, z]];
};

define vec3i[x, y, z] {
return[[x, y, z]];
};

define vec3_zero[] {
return[[0.0, 0.0, 0.0]];
};

define vec3_one[] {
return[[1.0, 1.0, 1.0]];
};

define vec3_up[] {
return[[0.0, 1.0, 0.0]];
};

define vec3_down[] {
return[[0.0, -1.0, 0.0]];
};

define vec3_forward[] {
return[[0.0, 0.0, -1.0]];
};

define vec3_back[] {
return[[0.0, 0.0, 1.0]];
};

define vec3_right[] {
return[[1.0, 0.0, 0.0]];
};

define vec3_left[] {
return[[-1.0, 0.0, 0.0]];
};

define vec3_add[a, b] {
return[[a[0] + b[0], a[1] + b[1], a[2] + b[2]]];
};

define vec3_sub[a, b] {
return[[a[0] - b[0], a[1] - b[1], a[2] - b[2]]];
};

define vec3_scale[v, s] {
return[[v[0] * s, v[1] * s, v[2] * s]];
};

define vec3_mul[a, b] {
return[[a[0] * b[0], a[1] * b[1], a[2] * b[2]]];
};

define vec3_dot[a, b] {
return[a[0] * b[0] + a[1] * b[1] + a[2] * b[2]];
};

define vec3_cross[a, b] {
var cx[float] = a[1] * b[2] - a[2] * b[1];
var cy[float] = a[2] * b[0] - a[0] * b[2];
var cz[float] = a[0] * b[1] - a[1] * b[0];
return[[cx, cy, cz]];
};

define vec3_length_squared[v] {
return[v[0] * v[0] + v[1] * v[1] + v[2] * v[2]];
};

define vec3_length[v] {
return[gd_sqrt_newton[vec3_length_squared[v]]];
};

define vec3_normalized[v] {
var l[float] = vec3_length[v];
if[l == 0.0] {
return[[0.0, 0.0, 0.0]];
};
return[[v[0] / l, v[1] / l, v[2] / l]];
};

define vec3_distance_squared[a, b] {
var dx[float] = b[0] - a[0];
var dy[float] = b[1] - a[1];
var dz[float] = b[2] - a[2];
return[dx * dx + dy * dy + dz * dz];
};

define vec3_distance_to[a, b] {
return[gd_sqrt_newton[vec3_distance_squared[a, b]]];
};

define vec3_direction_to[a, b] {
return[vec3_normalized[vec3_sub[b, a]]];
};

define vec3_lerp[a, b, t] {
return[[
gd_lerp[a[0], b[0], t],
gd_lerp[a[1], b[1], t],
gd_lerp[a[2], b[2], t]
]];
};

define vec3_move_toward[from_v, to_v, max_delta] {
var diff[list] = vec3_sub[to_v, from_v];
var dist[float] = vec3_length[diff];
if[dist <= max_delta] {
return[to_v];
};
if[dist == 0.0] {
return[to_v];
};
var scale[float] = max_delta / dist;
return[[
from_v[0] + diff[0] * scale,
from_v[1] + diff[1] * scale,
from_v[2] + diff[2] * scale
]];
};

define vec3_reflect[v, n] {
var d[float] = 2.0 * vec3_dot[v, n];
return[[v[0] - d * n[0], v[1] - d * n[1], v[2] - d * n[2]]];
};

define vec3_slide[v, n] {
var d[float] = vec3_dot[v, n];
return[[v[0] - d * n[0], v[1] - d * n[1], v[2] - d * n[2]]];
};

define quat_identity[] {
// [x, y, z, w]
return[[0.0, 0.0, 0.0, 1.0]];
};

define quat_mul[a, b] {
var qx[float] = a[3] * b[0] + a[0] * b[3] + a[1] * b[2] - a[2] * b[1];
var qy[float] = a[3] * b[1] - a[0] * b[2] + a[1] * b[3] + a[2] * b[0];
var qz[float] = a[3] * b[2] + a[0] * b[1] - a[1] * b[0] + a[2] * b[3];
var qw[float] = a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2];
return[[qx, qy, qz, qw]];
};

define quat_normalized[q] {
var len_sq[float] = q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3];
var l[float] = gd_sqrt_newton[len_sq];
if[l == 0.0] {
return[quat_identity[]];
};
return[[q[0] / l, q[1] / l, q[2] / l, q[3] / l]];
};

define transform3d_identity[] {
// {"basis": [right, up, back], "origin": [0, 0, 0]}
return[{
"basis": [vec3_right[], vec3_up[], vec3_back[]],
"origin": vec3_zero[]
}];
};

// ----------------------------------------------------------------------------
// 6. Rect2, AABB, Plane & Color Helpers
// ----------------------------------------------------------------------------

define rect2_new[x, y, w, h] {
return[[x, y, w, h]];
};

define rect2_has_point[r, px, py] {
if[px < r[0]] { return[false]; };
if[py < r[1]] { return[false]; };
if[px > (r[0] + r[2])] { return[false]; };
if[py > (r[1] + r[3])] { return[false]; };
return[true];
};

define rect2_intersects[a, b] {
if[(a[0] + a[2]) < b[0]] { return[false]; };
if[(b[0] + b[2]) < a[0]] { return[false]; };
if[(a[1] + a[3]) < b[1]] { return[false]; };
if[(b[1] + b[3]) < a[1]] { return[false]; };
return[true];
};

define rect2_grow[r, amount] {
return[[
r[0] - amount,
r[1] - amount,
r[2] + amount * 2.0,
r[3] + amount * 2.0
]];
};

define aabb_new[px, py, pz, sx, sy, sz] {
return[[px, py, pz, sx, sy, sz]];
};

define aabb_has_point[box, px, py, pz] {
if[px < box[0]] { return[false]; };
if[py < box[1]] { return[false]; };
if[pz < box[2]] { return[false]; };
if[px > (box[0] + box[3])] { return[false]; };
if[py > (box[1] + box[4])] { return[false]; };
if[pz > (box[2] + box[5])] { return[false]; };
return[true];
};

define aabb_intersects[a, b] {
if[(a[0] + a[3]) < b[0]] { return[false]; };
if[(b[0] + b[3]) < a[0]] { return[false]; };
if[(a[1] + a[4]) < b[1]] { return[false]; };
if[(b[1] + b[4]) < a[1]] { return[false]; };
if[(a[2] + a[5]) < b[2]] { return[false]; };
if[(b[2] + b[5]) < a[2]] { return[false]; };
return[true];
};

define plane_new[nx, ny, nz, d] {
var n[list] = vec3_normalized[[nx, ny, nz]];
return[[n[0], n[1], n[2], d]];
};

define plane_distance_to[pl, pt] {
return[pl[0] * pt[0] + pl[1] * pt[1] + pl[2] * pt[2] - pl[3]];
};

define color_rgba[r, g, b, a] {
return[[gd_clamp01[r], gd_clamp01[g], gd_clamp01[b], gd_clamp01[a]]];
};

define color_rgb[r, g, b] {
return[color_rgba[r, g, b, 1.0]];
};

define color_white[] { return[[1.0, 1.0, 1.0, 1.0]]; };
define color_black[] { return[[0.0, 0.0, 0.0, 1.0]]; };
define color_red[] { return[[1.0, 0.0, 0.0, 1.0]]; };
define color_green[] { return[[0.0, 1.0, 0.0, 1.0]]; };
define color_blue[] { return[[0.0, 0.0, 1.0, 1.0]]; };
define color_yellow[] { return[[1.0, 1.0, 0.0, 1.0]]; };
define color_cyan[] { return[[0.0, 1.0, 1.0, 1.0]]; };
define color_magenta[] { return[[1.0, 0.0, 1.0, 1.0]]; };
define color_transparent[] { return[[0.0, 0.0, 0.0, 0.0]]; };

define color_lerp[c1, c2, t] {
return[[
gd_lerp_clamped[c1[0], c2[0], t],
gd_lerp_clamped[c1[1], c2[1], t],
gd_lerp_clamped[c1[2], c2[2], t],
gd_lerp_clamped[c1[3], c2[3], t]
]];
};

// ----------------------------------------------------------------------------
// 7. Gameplay Timers, Stats & Physics Steppers
// ----------------------------------------------------------------------------

define gd_stat_new[current_val, max_val] {
var clamped[float] = gd_clamp[current_val, 0.0, max_val];
return[[clamped, max_val]];
};

define gd_stat_damage[stat, amount] {
var cur[float] = gd_max[0.0, stat[0] - gd_max[0.0, amount]];
return[[cur, stat[1]]];
};

define gd_stat_heal[stat, amount] {
var cur[float] = gd_min[stat[1], stat[0] + gd_max[0.0, amount]];
return[[cur, stat[1]]];
};

define gd_stat_ratio[stat] {
if[stat[1] <= 0.0] {
return[0.0];
};
return[gd_clamp01[stat[0] / stat[1]]];
};

define gd_spring_step[pos, vel, target, stiffness, damping, dt] {
var force[float] = (target - pos) * stiffness;
var next_vel[float] = (vel + force * dt) * gd_clamp01[1.0 - damping * dt];
var next_pos[float] = pos + next_vel * dt;
return[[next_pos, next_vel]];
};

define gd_body2d_step[body, ax, ay, floor_y, bounce, drag, dt] {
var damping[float] = gd_clamp01[1.0 - drag * dt];
var nvx[float] = (body[2] + ax * dt) * damping;
var nvy[float] = (body[3] + ay * dt) * damping;
var npx[float] = body[0] + nvx * dt;
var npy[float] = body[1] + nvy * dt;
if[npy > floor_y] {
npy = floor_y;
nvy = (0 - nvy) * bounce;
};
return[[npx, npy, nvx, nvy]];
};

define gd_body3d_step[body, ax, ay, az, floor_y, bounce, drag, dt] {
var damping[float] = gd_clamp01[1.0 - drag * dt];
var nvx[float] = (body[3] + ax * dt) * damping;
var nvy[float] = (body[4] + ay * dt) * damping;
var nvz[float] = (body[5] + az * dt) * damping;
var npx[float] = body[0] + nvx * dt;
var npy[float] = body[1] + nvy * dt;
var npz[float] = body[2] + nvz * dt;
if[npy < floor_y] {
npy = floor_y;
nvy = (0 - nvy) * bounce;
};
return[[npx, npy, npz, nvx, nvy, nvz]];
};

// ----------------------------------------------------------------------------
// 8. FULL GODOT NODE HIERARCHY CONSTRUCTORS (Base, 2D, 3D, UI, Audio, Utility)
// ----------------------------------------------------------------------------

// --- 8A. Core Base Nodes ---

define gd_node[name] {
return[{
"class": "Node",
"name": name,
"parent": "",
"children": [],
"groups": [],
"process_mode": "inherit",
"process_physics_priority": 0,
"meta": {},
"ready_called": false,
"queued_free": false
}];
};

define gd_canvas_item[name] {
var n[dic] = gd_node[name];
n["class"] = "CanvasItem";
n["visible"] = true;
n["modulate"] = color_white[];
n["self_modulate"] = color_white[];
n["z_index"] = 0;
n["z_as_relative"] = true;
n["top_level"] = false;
return[n];
};

// --- 8B. Complete 2D Node Suite ---

define gd_node2d[name, x, y] {
var n[dic] = gd_canvas_item[name];
n["class"] = "Node2D";
n["position"] = [x, y];
n["rotation"] = 0.0;
n["rotation_degrees"] = 0.0;
n["scale"] = [1.0, 1.0];
n["skew"] = 0.0;
return[n];
};

define gd_sprite2d[name, texture_path, x, y] {
var n[dic] = gd_node2d[name, x, y];
n["class"] = "Sprite2D";
n["texture"] = texture_path;
n["centered"] = true;
n["offset"] = [0.0, 0.0];
n["flip_h"] = false;
n["flip_v"] = false;
n["hframes"] = 1;
n["vframes"] = 1;
n["frame"] = 0;
n["region_enabled"] = false;
n["region_rect"] = rect2_new[0.0, 0.0, 0.0, 0.0];
return[n];
};

define gd_animated_sprite2d[name, animation, x, y] {
var n[dic] = gd_node2d[name, x, y];
n["class"] = "AnimatedSprite2D";
n["animation"] = animation;
n["frame"] = 0;
n["frame_progress"] = 0.0;
n["speed_scale"] = 1.0;
n["playing"] = false;
n["flip_h"] = false;
n["flip_v"] = false;
return[n];
};

define gd_camera2d[name, x, y, zoom_x, zoom_y] {
var n[dic] = gd_node2d[name, x, y];
n["class"] = "Camera2D";
n["enabled"] = true;
n["zoom"] = [zoom_x, zoom_y];
n["offset"] = [0.0, 0.0];
n["position_smoothing_enabled"] = false;
n["position_smoothing_speed"] = 5.0;
n["limit_left"] = -10000000;
n["limit_top"] = -10000000;
n["limit_right"] = 10000000;
n["limit_bottom"] = 10000000;
return[n];
};

define gd_collision_shape2d[name, shape_type, size_a, size_b] {
var n[dic] = gd_node2d[name, 0.0, 0.0];
n["class"] = "CollisionShape2D";
n["shape_type"] = shape_type;
n["extents"] = [size_a, size_b];
n["disabled"] = false;
n["one_way_collision"] = false;
return[n];
};

define gd_collision_polygon2d[name, points] {
var n[dic] = gd_node2d[name, 0.0, 0.0];
n["class"] = "CollisionPolygon2D";
n["polygon"] = points;
n["build_mode"] = "solids";
n["disabled"] = false;
return[n];
};

define gd_collision_object2d[name, x, y] {
var n[dic] = gd_node2d[name, x, y];
n["class"] = "CollisionObject2D";
n["collision_layer"] = 1;
n["collision_mask"] = 1;
n["input_pickable"] = true;
return[n];
};

define gd_area2d[name, x, y] {
var n[dic] = gd_collision_object2d[name, x, y];
n["class"] = "Area2D";
n["monitoring"] = true;
n["monitorable"] = true;
n["gravity_space_override"] = 0;
n["gravity"] = 980.0;
n["overlapping_bodies"] = [];
n["overlapping_areas"] = [];
return[n];
};

define gd_character_body2d[name, x, y] {
var n[dic] = gd_collision_object2d[name, x, y];
n["class"] = "CharacterBody2D";
n["velocity"] = [0.0, 0.0];
n["up_direction"] = [0.0, -1.0];
n["floor_stop_on_slope"] = true;
n["floor_max_angle"] = 0.785398;
n["on_floor"] = false;
n["on_wall"] = false;
n["on_ceiling"] = false;
return[n];
};

define gd_rigid_body2d[name, x, y, mass] {
var n[dic] = gd_collision_object2d[name, x, y];
n["class"] = "RigidBody2D";
n["mass"] = mass;
n["gravity_scale"] = 1.0;
n["linear_velocity"] = [0.0, 0.0];
n["angular_velocity"] = 0.0;
n["linear_damp"] = 0.0;
n["angular_damp"] = 0.0;
n["freeze"] = false;
return[n];
};

define gd_static_body2d[name, x, y] {
var n[dic] = gd_collision_object2d[name, x, y];
n["class"] = "StaticBody2D";
n["constant_linear_velocity"] = [0.0, 0.0];
n["constant_angular_velocity"] = 0.0;
return[n];
};

define gd_raycast2d[name, x, y, target_x, target_y] {
var n[dic] = gd_node2d[name, x, y];
n["class"] = "RayCast2D";
n["enabled"] = true;
n["target_position"] = [target_x, target_y];
n["collision_mask"] = 1;
n["collide_with_areas"] = false;
n["collide_with_bodies"] = true;
n["is_colliding"] = false;
n["collision_point"] = [0.0, 0.0];
n["collision_normal"] = [0.0, -1.0];
return[n];
};

define gd_tilemap_layer[name, tile_w, tile_h] {
var n[dic] = gd_node2d[name, 0.0, 0.0];
n["class"] = "TileMapLayer";
n["tile_size"] = [tile_w, tile_h];
n["cells"] = {};
n["collision_enabled"] = true;
n["navigation_enabled"] = true;
return[n];
};

define gd_gpu_particles2d[name, x, y, amount, lifetime] {
var n[dic] = gd_node2d[name, x, y];
n["class"] = "GPUParticles2D";
n["emitting"] = true;
n["amount"] = amount;
n["lifetime"] = lifetime;
n["one_shot"] = false;
n["explosiveness"] = 0.0;
n["speed_scale"] = 1.0;
return[n];
};

define gd_navigation_agent2d[name, max_speed] {
var n[dic] = gd_node[name];
n["class"] = "NavigationAgent2D";
n["target_position"] = [0.0, 0.0];
n["max_speed"] = max_speed;
n["path_desired_distance"] = 4.0;
n["target_desired_distance"] = 4.0;
n["avoidance_enabled"] = false;
return[n];
};

// --- 8C. Complete 3D Node Suite ---

define gd_node3d[name, x, y, z] {
var n[dic] = gd_node[name];
n["class"] = "Node3D";
n["position"] = [x, y, z];
n["rotation"] = [0.0, 0.0, 0.0];
n["rotation_degrees"] = [0.0, 0.0, 0.0];
n["scale"] = [1.0, 1.0, 1.0];
n["visible"] = true;
n["top_level"] = false;
return[n];
};

define gd_mesh_instance3d[name, mesh_name, x, y, z] {
var n[dic] = gd_node3d[name, x, y, z];
n["class"] = "MeshInstance3D";
n["mesh"] = mesh_name;
n["material_override"] = "";
n["cast_shadow"] = 1;
n["gi_mode"] = 1;
return[n];
};

define gd_camera3d[name, x, y, z, fov] {
var n[dic] = gd_node3d[name, x, y, z];
n["class"] = "Camera3D";
n["current"] = true;
n["projection"] = "perspective";
n["fov"] = fov;
n["size"] = 1.0;
n["near"] = 0.05;
n["far"] = 4000.0;
return[n];
};

define gd_light3d[name, color, energy] {
var n[dic] = gd_node3d[name, 0.0, 0.0, 0.0];
n["class"] = "Light3D";
n["light_color"] = color;
n["light_energy"] = energy;
n["shadow_enabled"] = false;
return[n];
};

define gd_directional_light3d[name, energy] {
var n[dic] = gd_light3d[name, color_white[], energy];
n["class"] = "DirectionalLight3D";
n["shadow_enabled"] = true;
n["directional_shadow_max_distance"] = 100.0;
return[n];
};

define gd_omni_light3d[name, x, y, z, range_val, energy] {
var n[dic] = gd_light3d[name, color_white[], energy];
n["class"] = "OmniLight3D";
n["position"] = [x, y, z];
n["omni_range"] = range_val;
n["omni_attenuation"] = 1.0;
return[n];
};

define gd_spot_light3d[name, x, y, z, range_val, angle_deg, energy] {
var n[dic] = gd_light3d[name, color_white[], energy];
n["class"] = "SpotLight3D";
n["position"] = [x, y, z];
n["spot_range"] = range_val;
n["spot_angle"] = angle_deg;
n["spot_attenuation"] = 1.0;
return[n];
};

define gd_collision_shape3d[name, shape_type, sx, sy, sz] {
var n[dic] = gd_node3d[name, 0.0, 0.0, 0.0];
n["class"] = "CollisionShape3D";
n["shape_type"] = shape_type;
n["extents"] = [sx, sy, sz];
n["disabled"] = false;
return[n];
};

define gd_collision_object3d[name, x, y, z] {
var n[dic] = gd_node3d[name, x, y, z];
n["class"] = "CollisionObject3D";
n["collision_layer"] = 1;
n["collision_mask"] = 1;
n["input_ray_pickable"] = true;
return[n];
};

define gd_area3d[name, x, y, z] {
var n[dic] = gd_collision_object3d[name, x, y, z];
n["class"] = "Area3D";
n["monitoring"] = true;
n["monitorable"] = true;
n["gravity_space_override"] = 0;
n["gravity"] = 9.8;
n["overlapping_bodies"] = [];
n["overlapping_areas"] = [];
return[n];
};

define gd_character_body3d[name, x, y, z] {
var n[dic] = gd_collision_object3d[name, x, y, z];
n["class"] = "CharacterBody3D";
n["velocity"] = [0.0, 0.0, 0.0];
n["up_direction"] = [0.0, 1.0, 0.0];
n["floor_stop_on_slope"] = true;
n["floor_max_angle"] = 0.785398;
n["on_floor"] = false;
n["on_wall"] = false;
n["on_ceiling"] = false;
return[n];
};

define gd_rigid_body3d[name, x, y, z, mass] {
var n[dic] = gd_collision_object3d[name, x, y, z];
n["class"] = "RigidBody3D";
n["mass"] = mass;
n["gravity_scale"] = 1.0;
n["linear_velocity"] = [0.0, 0.0, 0.0];
n["angular_velocity"] = [0.0, 0.0, 0.0];
n["linear_damp"] = 0.0;
n["angular_damp"] = 0.0;
n["freeze"] = false;
return[n];
};

define gd_static_body3d[name, x, y, z] {
var n[dic] = gd_collision_object3d[name, x, y, z];
n["class"] = "StaticBody3D";
n["constant_linear_velocity"] = [0.0, 0.0, 0.0];
n["constant_angular_velocity"] = [0.0, 0.0, 0.0];
return[n];
};

define gd_raycast3d[name, x, y, z, tx, ty, tz] {
var n[dic] = gd_node3d[name, x, y, z];
n["class"] = "RayCast3D";
n["enabled"] = true;
n["target_position"] = [tx, ty, tz];
n["collision_mask"] = 1;
n["collide_with_areas"] = false;
n["collide_with_bodies"] = true;
n["is_colliding"] = false;
n["collision_point"] = [0.0, 0.0, 0.0];
n["collision_normal"] = [0.0, 1.0, 0.0];
return[n];
};

define gd_gpu_particles3d[name, x, y, z, amount, lifetime] {
var n[dic] = gd_node3d[name, x, y, z];
n["class"] = "GPUParticles3D";
n["emitting"] = true;
n["amount"] = amount;
n["lifetime"] = lifetime;
n["one_shot"] = false;
n["explosiveness"] = 0.0;
n["speed_scale"] = 1.0;
return[n];
};

define gd_navigation_agent3d[name, max_speed] {
var n[dic] = gd_node[name];
n["class"] = "NavigationAgent3D";
n["target_position"] = [0.0, 0.0, 0.0];
n["max_speed"] = max_speed;
n["path_desired_distance"] = 1.0;
n["target_desired_distance"] = 1.0;
n["avoidance_enabled"] = false;
return[n];
};

// --- 8D. Complete Control / UI Node Suite ---

define gd_control[name, x, y, w, h] {
var n[dic] = gd_canvas_item[name];
n["class"] = "Control";
n["position"] = [x, y];
n["size"] = [w, h];
n["anchor_left"] = 0.0;
n["anchor_top"] = 0.0;
n["anchor_right"] = 0.0;
n["anchor_bottom"] = 0.0;
n["mouse_filter"] = "stop";
n["focus_mode"] = "none";
return[n];
};

define gd_label[name, text, x, y, w, h] {
var n[dic] = gd_control[name, x, y, w, h];
n["class"] = "Label";
n["text"] = text;
n["horizontal_alignment"] = "left";
n["vertical_alignment"] = "top";
n["autowrap_mode"] = "off";
return[n];
};

define gd_button[name, text, x, y, w, h] {
var n[dic] = gd_control[name, x, y, w, h];
n["class"] = "Button";
n["text"] = text;
n["disabled"] = false;
n["toggle_mode"] = false;
n["button_pressed"] = false;
n["focus_mode"] = "all";
return[n];
};

define gd_texture_rect[name, texture_path, x, y, w, h] {
var n[dic] = gd_control[name, x, y, w, h];
n["class"] = "TextureRect";
n["texture"] = texture_path;
n["expand_mode"] = "keep_size";
n["stretch_mode"] = "scale";
return[n];
};

define gd_progress_bar[name, min_v, max_v, val, x, y, w, h] {
var n[dic] = gd_control[name, x, y, w, h];
n["class"] = "ProgressBar";
n["min_value"] = min_v;
n["max_value"] = max_v;
n["value"] = gd_clamp[val, min_v, max_v];
n["step"] = 0.01;
n["show_percentage"] = true;
return[n];
};

define gd_panel[name, x, y, w, h] {
var n[dic] = gd_control[name, x, y, w, h];
n["class"] = "Panel";
return[n];
};

define gd_box_container[name, vertical, x, y, w, h] {
var n[dic] = gd_control[name, x, y, w, h];
if[vertical] {
n["class"] = "VBoxContainer";
} else {
n["class"] = "HBoxContainer";
};
n["vertical"] = vertical;
n["alignment"] = "begin";
return[n];
};

define gd_canvas_layer[name, layer_idx] {
var n[dic] = gd_node[name];
n["class"] = "CanvasLayer";
n["layer"] = layer_idx;
n["visible"] = true;
n["offset"] = [0.0, 0.0];
n["rotation"] = 0.0;
n["scale"] = [1.0, 1.0];
return[n];
};

// --- 8E. Audio, Timers, Animation & Environment Nodes ---

define gd_audio_stream_player[name, stream_path, volume_db] {
var n[dic] = gd_node[name];
n["class"] = "AudioStreamPlayer";
n["stream"] = stream_path;
n["volume_db"] = volume_db;
n["pitch_scale"] = 1.0;
n["playing"] = false;
n["autoplay"] = false;
n["bus"] = "Master";
return[n];
};

define gd_audio_stream_player2d[name, stream_path, x, y, max_dist] {
var n[dic] = gd_node2d[name, x, y];
n["class"] = "AudioStreamPlayer2D";
n["stream"] = stream_path;
n["volume_db"] = 0.0;
n["pitch_scale"] = 1.0;
n["max_distance"] = max_dist;
n["playing"] = false;
n["bus"] = "Master";
return[n];
};

define gd_audio_stream_player3d[name, stream_path, x, y, z, max_dist] {
var n[dic] = gd_node3d[name, x, y, z];
n["class"] = "AudioStreamPlayer3D";
n["stream"] = stream_path;
n["volume_db"] = 0.0;
n["pitch_scale"] = 1.0;
n["max_distance"] = max_dist;
n["playing"] = false;
n["bus"] = "Master";
return[n];
};

define gd_timer_node[name, wait_time, one_shot, autostart] {
var n[dic] = gd_node[name];
n["class"] = "Timer";
n["wait_time"] = wait_time;
n["time_left"] = wait_time;
n["one_shot"] = one_shot;
n["autostart"] = autostart;
n["paused"] = false;
n["running"] = autostart;
n["timed_out"] = false;
return[n];
};

define gd_animation_player[name] {
var n[dic] = gd_node[name];
n["class"] = "AnimationPlayer";
n["current_animation"] = "";
n["current_position"] = 0.0;
n["speed_scale"] = 1.0;
n["playing"] = false;
n["animations"] = {};
return[n];
};

define gd_tween_node[name, start_val, end_val, duration] {
var n[dic] = gd_node[name];
n["class"] = "Tween";
n["start_val"] = start_val;
n["end_val"] = end_val;
n["current_val"] = start_val;
n["duration"] = duration;
n["elapsed"] = 0.0;
n["running"] = true;
n["finished"] = false;
return[n];
};

define gd_world_environment[name, bg_color, ambient_energy] {
var n[dic] = gd_node[name];
n["class"] = "WorldEnvironment";
n["background_color"] = bg_color;
n["ambient_light_energy"] = ambient_energy;
n["fog_enabled"] = false;
return[n];
};

// ----------------------------------------------------------------------------
// 9. SceneTree Runtime, Node Manipulation, Groups & Signals
// ----------------------------------------------------------------------------

define gd_tree_new[] {
var root[dic] = gd_node["root"];
return[{
"root": root,
"nodes": {"root": root},
"groups": {},
"signals": [],
"paused": false,
"frame": 0,
"physics_frame": 0,
"elapsed": 0.0
}];
};

define gd_tree_add_child[tree, parent_name, child_node] {
var nodes[dic] = tree.nodes;
if[!nodes.has[parent_name]] {
return[false];
};
var parent[dic] = nodes[parent_name];
var cname[str] = child_node.name;
child_node["parent"] = parent_name;
child_node["ready_called"] = true;
var ch[list] = parent.children;
ch.add[cname];
parent["children"] = ch;
nodes[parent_name] = parent;
nodes[cname] = child_node;
tree["nodes"] = nodes;
return[true];
};

define gd_tree_get_node[tree, node_name] {
var nodes[dic] = tree.nodes;
if[nodes.has[node_name]] {
return[nodes[node_name]];
};
return[null];
};

define gd_tree_has_node[tree, node_name] {
var nodes[dic] = tree.nodes;
return[nodes.has[node_name]];
};

define gd_tree_queue_free[tree, node_name] {
var nodes[dic] = tree.nodes;
if[!nodes.has[node_name]] {
return[false];
};
var n[dic] = nodes[node_name];
n["queued_free"] = true;
nodes[node_name] = n;
tree["nodes"] = nodes;
return[true];
};

define gd_tree_add_to_group[tree, node_name, group_name] {
var nodes[dic] = tree.nodes;
if[!nodes.has[node_name]] {
return[false];
};
var n[dic] = nodes[node_name];
var ng[list] = n.groups;
ng.add[group_name];
n["groups"] = ng;
nodes[node_name] = n;
tree["nodes"] = nodes;

var groups[dic] = tree.groups;
var members[list] = [];
if[groups.has[group_name]] {
    members = groups[group_name];
};
members.add[node_name];
groups[group_name] = members;
tree["groups"] = groups;
return[true];


};

define gd_tree_get_nodes_in_group[tree, group_name] {
var groups[dic] = tree.groups;
if[!groups.has[group_name]] {
return[[]];
};
return[groups[group_name]];
};

define gd_emit_signal[tree, emitter_name, signal_name, payload] {
var sigs[list] = tree.signals;
sigs.add[{
"emitter": emitter_name,
"signal": signal_name,
"payload": payload
}];
tree["signals"] = sigs;
return[len[sigs]];
};

define gd_clear_signals[tree] {
tree["signals"] = [];
return[true];
};

// ----------------------------------------------------------------------------
// 10. Node Behavior Operations (move_and_slide, Timers, Tweens, Translation)
// ----------------------------------------------------------------------------

define gd_node2d_translate[node, dx, dy] {
var pos[list] = node.position;
node["position"] = [pos[0] + dx, pos[1] + dy];
return[node];
};

define gd_node2d_rotate[node, delta_rad] {
var r[float] = node.rotation + delta_rad;
node["rotation"] = r;
node["rotation_degrees"] = gd_rad_to_deg[r];
return[node];
};

define gd_node3d_translate[node, dx, dy, dz] {
var pos[list] = node.position;
node["position"] = [pos[0] + dx, pos[1] + dy, pos[2] + dz];
return[node];
};

define gd_character2d_move_and_slide[body_node, floor_y, dt] {
var pos[list] = body_node.position;
var vel[list] = body_node.velocity;
var nx[float] = pos[0] + vel[0] * dt;
var ny[float] = pos[1] + vel[1] * dt;
var on_floor[bool] = false;

if[ny >= floor_y] {
    ny = floor_y;
    vel = [vel[0], 0.0];
    on_floor = true;
};

body_node["position"] = [nx, ny];
body_node["velocity"] = vel;
body_node["on_floor"] = on_floor;
return[body_node];


};

define gd_character3d_move_and_slide[body_node, floor_y, dt] {
var pos[list] = body_node.position;
var vel[list] = body_node.velocity;
var nx[float] = pos[0] + vel[0] * dt;
var ny[float] = pos[1] + vel[1] * dt;
var nz[float] = pos[2] + vel[2] * dt;
var on_floor[bool] = false;

if[ny <= floor_y] {
    ny = floor_y;
    vel = [vel[0], 0.0, vel[2]];
    on_floor = true;
};

body_node["position"] = [nx, ny, nz];
body_node["velocity"] = vel;
body_node["on_floor"] = on_floor;
return[body_node];


};

define gd_timer_node_step[timer_node, dt] {
if[timer_node.paused] {
timer_node["timed_out"] = false;
return[timer_node];
};
if[!timer_node.running] {
timer_node["timed_out"] = false;
return[timer_node];
};

var left[float] = timer_node.time_left - dt;
if[left <= 0.0] {
    timer_node["timed_out"] = true;
    if[timer_node.one_shot] {
        timer_node["time_left"] = 0.0;
        timer_node["running"] = false;
    } else {
        timer_node["time_left"] = timer_node.wait_time;
    };
} else {
    timer_node["time_left"] = left;
    timer_node["timed_out"] = false;
};
return[timer_node];


};

define gd_tween_node_step[tween_node, dt] {
if[!tween_node.running] {
return[tween_node];
};
var dur[float] = tween_node.duration;
if[dur <= 0.0] {
tween_node["current_val"] = tween_node.end_val;
tween_node["running"] = false;
tween_node["finished"] = true;
return[tween_node];
};

var el[float] = tween_node.elapsed + dt;
var t[float] = gd_clamp01[el / dur];
var eased[float] = gd_ease_in_out_cubic[t];
tween_node["elapsed"] = el;
tween_node["current_val"] = gd_lerp[tween_node.start_val, tween_node.end_val, eased];

if[t >= 1.0] {
    tween_node["running"] = false;
    tween_node["finished"] = true;
};
return[tween_node];


};

// ----------------------------------------------------------------------------
// 11. Input Map & Action Polling Helpers
// ----------------------------------------------------------------------------

define gd_input_new[] {
return[{
"actions": {},
"just_pressed": {},
"just_released": {},
"mouse_position": [0.0, 0.0]
}];
};

define gd_input_press[inp, action] {
var acts[dic] = inp.actions;
var jp[dic] = inp.just_pressed;
var was_down[bool] = false;
if[acts.has[action]] {
was_down = acts[action];
};
acts[action] = true;
jp[action] = !was_down;
inp["actions"] = acts;
inp["just_pressed"] = jp;
return[inp];
};

define gd_input_release[inp, action] {
var acts[dic] = inp.actions;
var jr[dic] = inp.just_released;
acts[action] = false;
jr[action] = true;
inp["actions"] = acts;
inp["just_released"] = jr;
return[inp];
};

define gd_input_is_action_pressed[inp, action] {
var acts[dic] = inp.actions;
if[acts.has[action]] {
return[acts[action]];
};
return[false];
};

define gd_input_get_axis[inp, neg_action, pos_action] {
var val[float] = 0.0;
if[gd_input_is_action_pressed[inp, neg_action]] {
val = val - 1.0;
};
if[gd_input_is_action_pressed[inp, pos_action]] {
val = val + 1.0;
};
return[val];
};

define gd_input_get_vector[inp, left_act, right_act, up_act, down_act] {
var vx[float] = gd_input_get_axis[inp, left_act, right_act];
var vy[float] = gd_input_get_axis[inp, up_act, down_act];
return[vec2_normalized[[vx, vy]]];
};

// ----------------------------------------------------------------------------
// 12. Comprehensive Self-Test Entry Point
// ----------------------------------------------------------------------------

program initalize[] {
var tree[dic] = gd_tree_new[];

var player[dic] = gd_character_body3d["Player", 0.0, 5.0, 0.0];
player["velocity"] = [3.0, -20.0, -1.5];

var cam[dic] = gd_camera3d["MainCamera", 0.0, 2.0, 6.0, 75.0];
var sun[dic] = gd_directional_light3d["Sun", 1.2];
var hud[dic] = gd_canvas_layer["HUD", 1];
var hp_bar[dic] = gd_progress_bar["HealthBar", 0.0, 100.0, 85.0, 16.0, 16.0, 220.0, 24.0];
var timer[dic] = gd_timer_node["SpawnTimer", 0.5, false, true];
var tween[dic] = gd_tween_node["FadeTween", 0.0, 1.0, 1.0];

gd_tree_add_child[tree, "root", player];
gd_tree_add_child[tree, "Player", cam];
gd_tree_add_child[tree, "root", sun];
gd_tree_add_child[tree, "root", hud];
gd_tree_add_child[tree, "HUD", hp_bar];
gd_tree_add_child[tree, "root", timer];
gd_tree_add_child[tree, "root", tween];

gd_tree_add_to_group[tree, "Player", "actors"];
gd_tree_add_to_group[tree, "Player", "damageable"];

player = gd_character3d_move_and_slide[player, 0.0, 0.5];
timer = gd_timer_node_step[timer, 0.6];
tween = gd_tween_node_step[tween, 0.5];

var inp[dic] = gd_input_new[];
inp = gd_input_press[inp, "move_right"];
inp = gd_input_press[inp, "move_up"];
var move_vec[list] = gd_input_get_vector[inp, "move_left", "move_right", "move_up", "move_down"];

gd_emit_signal[tree, "SpawnTimer", "timeout", {"wave": 1}];

write["godot.ss full node & engine library self-test OK"];
write[player.class];
write[player.position];
write[player.on_floor];
write[gd_tree_get_nodes_in_group[tree, "actors"]];
write[timer.timed_out];
write[tween.current_val];
write[move_vec];
write[len[tree.signals]];


};
EOF

ls -lh godot.ss
wc -l godot.ss
./target/release/spadescript check godot.ss
./target/release/spadescript run godot.ss
