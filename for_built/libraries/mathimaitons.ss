// ============================================================================
// mathimaitons.ss — All-in-One Mathematical Animation Engine for SpadeScript
// Single-file library: NodeFig curves + Mobjects + Animations + Scene Runner
// ============================================================================

get "ss.math";

// ----------------------------------------------------------------------------
// 1. NODEFIG VISUAL INTERPOLATION & EASING ENGINE
// ----------------------------------------------------------------------------
public NodeFig define MathimaitonsRate {
    MathimaitonsRate[] {
        Node[] = [MathimaitonsRate | inputs[t, mode] | output | (label: "MathimaitonsRate")];
        {
            define MathimaitonsRate[t, mode] {
                if[mode = "linear"] then {
                    output = [t];
                } else if[mode = "ease_in"] then {
                    output = [t * t];
                } else if[mode = "ease_out"] then {
                    var inv[float] = [1.0 - t];
                    output = [1.0 - (inv * inv)];
                } else {
                    // Default: smooth cubic Hermite (3t^2 - 2t^3)
                    var t2[float] = [t * t];
                    var t3[float] = [t2 * t];
                    output = [(3.0 * t2) - (2.0 * t3)];
                };
            };
        };
    };
};

NodeFig MathimaitonsLerp input[a, b, alpha] output[result] {
    [MathNode | mode: "subtract" | input1: b, input2: a | output = label[] | (label: "DeltaNode")];
    [MathNode | mode: "multiply" | input1: DeltaNode.output, input2: alpha | output = label[] | (label: "StepNode")];
    [MathNode | mode: "addition" | input1: a, input2: StepNode.output | output = Answer | (label: "SumNode")];
    [var | name: "lerp_out" | type; float | (label: "Answer")];
    [MathimaitonsLerp[a, b, alpha] | output: result = [Answer]];
};

// ----------------------------------------------------------------------------
// 2. COLOR PALETTE & GLOBAL RENDER BUFFER
// ----------------------------------------------------------------------------
global var MATHIMAITONS_PALETTE[dic] = {
    "BLUE": "#58C4DD",
    "TEAL": "#5CD0B3",
    "GREEN": "#83C167",
    "YELLOW": "#FFFF00",
    "GOLD": "#F0AC5F",
    "RED": "#FC6255",
    "MAROON": "#C55F73",
    "PURPLE": "#9A72AC",
    "WHITE": "#FFFFFF",
    "GRAY": "#8A8C9A",
    "BG": "#0E0E15"
};

global var _active_render_buffer[list] = [];

// ----------------------------------------------------------------------------
// 3. MOBJECTS (MATHEMATICAL OBJECTS)
// ----------------------------------------------------------------------------
class Mobject[self] {
    define _loadout_ {
        self.kind = "Mobject";
        self.x = 0.0;
        self.y = 0.0;
        self.z = 0.0;
        self.rotation = 0.0;
        self.scale_val = 1.0;
        self.opacity = 1.0;
        self.stroke_width = 4.0;
        self.stroke_color = "#FFFFFF";
        self.fill_color = "#58C4DD";
        self.fill_opacity = 0.0;
        self.draw_progress = 0.0;
        self.points[list] = [];
        self.children[list] = [];
    };

    define move_to[self, x, y] {
        self.x = x;
        self.y = y;
        return[self];
    };

    define shift[self, dx, dy] {
        self.x = self.x + dx;
        self.y = self.y + dy;
        return[self];
    };

    define scale[self, factor] {
        self.scale_val = self.scale_val * factor;
        return[self];
    };

    define rotate[self, angle_deg] {
        self.rotation = self.rotation + angle_deg;
        return[self];
    };

    define set_color[self, color_val] {
        self.stroke_color = color_val;
        self.fill_color = color_val;
        return[self];
    };

    define set_fill[self, color_val | opacity: 0.5] {
        self.fill_color = color_val;
        self.fill_opacity = opacity;
        return[self];
    };

    define set_stroke[self, color_val | width: 4.0] {
        self.stroke_color = color_val;
        self.stroke_width = width;
        return[self];
    };

    define next_to[self, other_mob | direction: "RIGHT", buff: 0.5] {
        if[direction = "RIGHT"] then {
            self.x = other_mob.x + buff;
            self.y = other_mob.y;
        } else if[direction = "LEFT"] then {
            self.x = other_mob.x - buff;
            self.y = other_mob.y;
        } else if[direction = "UP"] then {
            self.x = other_mob.x;
            self.y = other_mob.y + buff;
        } else {
            self.x = other_mob.x;
            self.y = other_mob.y - buff;
        };
        return[self];
    };
};

class VGroup[items, self] {
    define _loadout_ {
        self.kind = "VGroup";
        self.x = 0.0;
        self.y = 0.0;
        self.scale_val = 1.0;
        self.opacity = 1.0;
        self.stroke_color = "#FFFFFF";
        self.fill_color = "#58C4DD";
        self.fill_opacity = 0.0;
        self.draw_progress = 1.0;
        self.children[list] = items;
    };

    define add[self, mob] {
        self.children.list.add[mob];
        return[self];
    };

    define arrange[self | direction: "RIGHT", buff: 0.5] {
        var cursor[float] = [0.0];
        var idx[int] = [0];
        while [idx < 64] then {
            attempt {
                var child = [self.children.list[idx]];
                if[direction = "DOWN"] then {
                    child.y = self.y - cursor;
                    child.x = self.x;
                } else {
                    child.x = self.x + cursor;
                    child.y = self.y;
                };
                cursor = cursor + buff;
                idx = idx + 1;
            } handle[error] {
                break[];
            };
        };
        return[self];
    };
};

class Dot[x, y, self] {
    define _loadout_ {
        self.kind = "Dot";
        self.x = x;
        self.y = y;
        self.radius = 0.08;
        self.scale_val = 1.0;
        self.opacity = 1.0;
        self.stroke_color = "#FFFFFF";
        self.fill_color = "#FFFFFF";
        self.fill_opacity = 1.0;
        self.draw_progress = 1.0;
    };
};

class Line[start_x, start_y, end_x, end_y, self] {
    define _loadout_ {
        self.kind = "Line";
        self.x = start_x;
        self.y = start_y;
        self.end_x = end_x;
        self.end_y = end_y;
        self.scale_val = 1.0;
        self.opacity = 1.0;
        self.stroke_width = 4.0;
        self.stroke_color = "#FFFFFF";
        self.fill_color = "#FFFFFF";
        self.fill_opacity = 0.0;
        self.draw_progress = 0.0;
    };
};

class Arrow[start_x, start_y, end_x, end_y, self] {
    define _loadout_ {
        self.kind = "Arrow";
        self.x = start_x;
        self.y = start_y;
        self.end_x = end_x;
        self.end_y = end_y;
        self.tip_length = 0.25;
        self.scale_val = 1.0;
        self.opacity = 1.0;
        self.stroke_width = 4.0;
        self.stroke_color = "#F0AC5F";
        self.fill_color = "#F0AC5F";
        self.fill_opacity = 1.0;
        self.draw_progress = 0.0;
    };
};

class Circle[radius, self] {
    define _loadout_ {
        self.kind = "Circle";
        self.radius = radius;
        self.x = 0.0;
        self.y = 0.0;
        self.scale_val = 1.0;
        self.opacity = 1.0;
        self.stroke_width = 4.0;
        self.stroke_color = "#58C4DD";
        self.fill_color = "#58C4DD";
        self.fill_opacity = 0.0;
        self.draw_progress = 0.0;
    };
};

class Square[side_length, self] {
    define _loadout_ {
        self.kind = "Square";
        self.side_length = side_length;
        self.x = 0.0;
        self.y = 0.0;
        self.scale_val = 1.0;
        self.opacity = 1.0;
        self.stroke_width = 4.0;
        self.stroke_color = "#FC6255";
        self.fill_color = "#FC6255";
        self.fill_opacity = 0.0;
        self.draw_progress = 0.0;
    };
};

class Rectangle[width, height, self] {
    define _loadout_ {
        self.kind = "Rectangle";
        self.width = width;
        self.height = height;
        self.x = 0.0;
        self.y = 0.0;
        self.scale_val = 1.0;
        self.opacity = 1.0;
        self.stroke_width = 4.0;
        self.stroke_color = "#83C167";
        self.fill_color = "#83C167";
        self.fill_opacity = 0.0;
        self.draw_progress = 0.0;
    };
};

class Polygon[vertices, self] {
    define _loadout_ {
        self.kind = "Polygon";
        self.points[list] = vertices;
        self.x = 0.0;
        self.y = 0.0;
        self.scale_val = 1.0;
        self.opacity = 1.0;
        self.stroke_width = 4.0;
        self.stroke_color = "#9A72AC";
        self.fill_color = "#9A72AC";
        self.fill_opacity = 0.25;
        self.draw_progress = 0.0;
    };
};

class Text[content, self] {
    define _loadout_ {
        self.kind = "Text";
        self.content = content;
        self.x = 0.0;
        self.y = 0.0;
        self.font_size = 36;
        self.scale_val = 1.0;
        self.opacity = 1.0;
        self.stroke_color = "#FFFFFF";
        self.fill_color = "#FFFFFF";
        self.fill_opacity = 1.0;
        self.draw_progress = 0.0;
    };
};

class MathTex[latex_str, self] {
    define _loadout_ {
        self.kind = "MathTex";
        self.content = latex_str;
        self.x = 0.0;
        self.y = 0.0;
        self.font_size = 42;
        self.scale_val = 1.0;
        self.opacity = 1.0;
        self.stroke_color = "#FFFF00";
        self.fill_color = "#FFFF00";
        self.fill_opacity = 1.0;
        self.draw_progress = 0.0;
    };
};

class Axes[x_min, x_max, y_min, y_max, self] {
    define _loadout_ {
        self.kind = "Axes";
        self.x_min = x_min;
        self.x_max = x_max;
        self.y_min = y_min;
        self.y_max = y_max;
        self.x = 0.0;
        self.y = 0.0;
        self.scale_val = 1.0;
        self.opacity = 1.0;
        self.stroke_color = "#8A8C9A";
        self.fill_color = "#8A8C9A";
        self.fill_opacity = 0.0;
        self.draw_progress = 0.0;
    };

    define coords_to_point[self, cx, cy] {
        return[[self.x + cx, self.y + cy]];
    };

    define plot[self, expr_name | color: "#FFFF00", step: 0.1] {
        var curve_pts[list] = [];
        var cur_x[float] = [self.x_min];
        while [cur_x < self.x_max] then {
            var cur_y[float] = [0.0];
            if[expr_name = "square"] then {
                cur_y = [cur_x * cur_x];
            } else if[expr_name = "cube"] then {
                cur_y = [cur_x * cur_x * cur_x];
            } else if[expr_name = "linear"] then {
                cur_y = [cur_x];
            } else {
                // Default wave approximation: x - x^3/6
                cur_y = [cur_x - ((cur_x * cur_x * cur_x) / 6.0)];
            };
            curve_pts.list.add[[self.x + cur_x, self.y + cur_y]];
            cur_x = cur_x + step;
        };
        var graph = [Polygon[curve_pts]];
        graph.kind = "FunctionGraph";
        graph.stroke_color = color;
        graph.fill_opacity = 0.0;
        return[graph];
    };
};

// ----------------------------------------------------------------------------
// 4. ANIMATIONS & SUBFUNCTION LIFECYCLE HANDLERS
// ----------------------------------------------------------------------------
define Create[mobject | run_time: 1.0, rate_func: "smooth"] {
    return[{"anim": "Create", "target": mobject, "run_time": run_time, "rate_func": rate_func}];
}
subfunction["step"];
{
    write[f"Animation phase: f(<subfunction>)"].color["cyan"];
};

define Write[text_mob | run_time: 1.0, rate_func: "smooth"] {
    return[{"anim": "Write", "target": text_mob, "run_time": run_time, "rate_func": rate_func}];
};

define FadeIn[mobject | run_time: 0.8, shift_x: 0.0, shift_y: 0.0, rate_func: "smooth"] {
    return[{
        "anim": "FadeIn",
        "target": mobject,
        "run_time": run_time,
        "shift_x": shift_x,
        "shift_y": shift_y,
        "rate_func": rate_func
    }];
};

define FadeOut[mobject | run_time: 0.8, shift_x: 0.0, shift_y: 0.0, rate_func: "smooth"] {
    return[{
        "anim": "FadeOut",
        "target": mobject,
        "run_time": run_time,
        "shift_x": shift_x,
        "shift_y": shift_y,
        "rate_func": rate_func
    }];
};

define Transform[source_mob, target_mob | run_time: 1.2, rate_func: "smooth"] {
    return[{
        "anim": "Transform",
        "source": source_mob,
        "target": target_mob,
        "start_x": source_mob.x,
        "start_y": source_mob.y,
        "start_scale": source_mob.scale_val,
        "run_time": run_time,
        "rate_func": rate_func
    }];
};

define MoveTo[mobject, dest_x, dest_y | run_time: 1.0, rate_func: "smooth"] {
    return[{
        "anim": "MoveTo",
        "target": mobject,
        "start_x": mobject.x,
        "start_y": mobject.y,
        "dest_x": dest_x,
        "dest_y": dest_y,
        "run_time": run_time,
        "rate_func": rate_func
    }];
};

define Rotate[mobject, angle_deg | run_time: 1.0, rate_func: "smooth"] {
    return[{
        "anim": "Rotate",
        "target": mobject,
        "start_rot": mobject.rotation,
        "angle": angle_deg,
        "run_time": run_time,
        "rate_func": rate_func
    }];
};

define ScaleInPlace[mobject, factor | run_time: 0.8, rate_func: "smooth"] {
    return[{
        "anim": "Scale",
        "target": mobject,
        "start_scale": mobject.scale_val,
        "factor": factor,
        "run_time": run_time,
        "rate_func": rate_func
    }];
};

define Indicate[mobject | color: "#FFFF00", scale_factor: 1.2, run_time: 0.6] {
    return[{
        "anim": "Indicate",
        "target": mobject,
        "orig_color": mobject.stroke_color,
        "orig_scale": mobject.scale_val,
        "flash_color": color,
        "scale_factor": scale_factor,
        "run_time": run_time,
        "rate_func": "smooth"
    }];
};

// ----------------------------------------------------------------------------
// 5. INTERNAL INTERPOLATION & FRAME SERIALIZER
// ----------------------------------------------------------------------------
private define _apply_anim_step[anim_spec, alpha] {
    var kind = [anim_spec.dic["anim"]];
    var target = [anim_spec.dic["target"]];

    if[kind = "Create"] then {
        target.opacity = 1.0;
        target.draw_progress = alpha;
    } else if[kind = "Write"] then {
        target.opacity = 1.0;
        target.draw_progress = alpha;
    } else if[kind = "FadeIn"] then {
        target.opacity = alpha;
        target.draw_progress = 1.0;
    } else if[kind = "FadeOut"] then {
        target.opacity = 1.0 - alpha;
    } else if[kind = "Transform"] then {
        var src = [anim_spec.dic["source"]];
        var sx = [anim_spec.dic["start_x"]];
        var sy = [anim_spec.dic["start_y"]];
        var ss = [anim_spec.dic["start_scale"]];
        src.x = MathimaitonsLerp[sx, target.x, alpha].output[result];
        src.y = MathimaitonsLerp[sy, target.y, alpha].output[result];
        src.scale_val = MathimaitonsLerp[ss, target.scale_val, alpha].output[result];
        src.stroke_color = target.stroke_color;
        src.fill_color = target.fill_color;
        src.kind = target.kind;
    } else if[kind = "MoveTo"] then {
        var mx = [anim_spec.dic["start_x"]];
        var my = [anim_spec.dic["start_y"]];
        var dx = [anim_spec.dic["dest_x"]];
        var dy = [anim_spec.dic["dest_y"]];
        target.x = MathimaitonsLerp[mx, dx, alpha].output[result];
        target.y = MathimaitonsLerp[my, dy, alpha].output[result];
    } else if[kind = "Rotate"] then {
        var sr = [anim_spec.dic["start_rot"]];
        var ang = [anim_spec.dic["angle"]];
        target.rotation = sr + (ang * alpha);
    } else if[kind = "Scale"] then {
        var sc = [anim_spec.dic["start_scale"]];
        var fac = [anim_spec.dic["factor"]];
        target.scale_val = MathimaitonsLerp[sc, sc * fac, alpha].output[result];
    } else if[kind = "Indicate"] then {
        var osc = [anim_spec.dic["orig_scale"]];
        var sfac = [anim_spec.dic["scale_factor"]];
        var pulse[float] = [1.0 - (((2.0 * alpha) - 1.0) * ((2.0 * alpha) - 1.0))];
        target.scale_val = osc * (1.0 + ((sfac - 1.0) * pulse));
        if[pulse > 0.2] then {
            target.stroke_color = anim_spec.dic["flash_color"];
        } else {
            target.stroke_color = anim_spec.dic["orig_color"];
        };
    };
};

// Frame hook event (connects to Godot or IDE Visual Texture renderer)
event ["mathimaitons_frame"] {
    // Dispatches current _active_render_buffer state on every frame tick
};

// ----------------------------------------------------------------------------
// 6. SCENE CONTROLLER & FFMPEG / GODOT EXPORT ENGINE
// ----------------------------------------------------------------------------
class Scene[title, self] {
    define _loadout_ {
        self.title = title;
        self.mobjects[list] = [];
        self.fps = 60;
        self.width = 1920px;
        self.height = 1080px;
        self.background_color = "#0E0E15";
        self.frame_count = 0;
        self.output_dir = "renders";
        self.live_godot = False;
    };

    define add[self, mob] {
        mob.opacity = 1.0;
        mob.draw_progress = 1.0;
        self.mobjects.list.add[mob];
        return[self];
    };

    define remove[self, mob] {
        self.mobjects.list.remove[mob];
        return[self];
    };

    define clear[self] {
        self.mobjects = [];
        return[self];
    };

    define play[self, animations | run_time: 1.0, rate_func: "smooth"] {
        var a_idx[int] = [0];
        while [a_idx < 32] then {
            attempt {
                var item = [animations.list[a_idx]];
                var anim_kind = [item.dic["anim"]];
                if[anim_kind = "Transform"] then {
                    self.mobjects.list.add[item.dic["source"]];
                } else {
                    self.mobjects.list.add[item.dic["target"]];
                };
                a_idx = a_idx + 1;
            } handle[error] {
                break[];
            };
        };

        var total_frames[int] = [cast[run_time * self.fps, int]];
        if[total_frames < 1] then {
            total_frames = 1;
        };

        var f[int] = [1];
        loop[total_frames] {
            var raw_t[float] = [f / total_frames];
            var alpha[float] = [MathimaitonsRate[raw_t, rate_func].output[output]];

            var i[int] = [0];
            while [i < 32] then {
                attempt {
                    var current_anim = [animations.list[i]];
                    _apply_anim_step[current_anim, alpha];
                    i = i + 1;
                } handle[error] {
                    break[];
                };
            };

            self.frame_count = self.frame_count + 1;
            _active_render_buffer = self.mobjects;
            event mathimaitons_frame;
            f = f + 1;
        };
    };

    define wait[self, duration_sec] {
        var hold_frames[int] = [cast[duration_sec * self.fps, int]];
        loop[hold_frames] {
            self.frame_count = self.frame_count + 1;
            _active_render_buffer = self.mobjects;
            event mathimaitons_frame;
        };
        wait[seconds[duration_sec]];
    };

    define render[self | export_mp4: True] {
        var out_path[str] = [f"f(self.output_dir)/f(self.title).mp4"];
        write[f"[mathimaitons] Rendered f(self.frame_count) frames @ f(self.fps) FPS -> f(out_path)"].color["#27b7ee"];
        if[export_mp4 = True] then {
            attempt {
                terminal.command[f"ffmpeg -y -framerate f(self.fps) -i f(self.output_dir)/frame_%05d.png -pix_fmt yuv420p f(out_path)" | return_output: False];
            } handle[error] {
                warn["ffmpeg not found in PATH; frame buffer kept in memory."];
            };
        };
    };
};

// ----------------------------------------------------------------------------
// 7. BUILT-IN SHOWCASE SCENE (EXECUTES WHEN RUN DIRECTLY)
// ----------------------------------------------------------------------------
program initalize[] {
    var demo = [Scene["MathimaitonsShowcase"]];

    var title = [MathTex["e^{i\pi} + 1 = 0"]];
    title.move_to[0.0, 2.5];

    var axes = [Axes[-3.0, 3.0, -2.0, 2.0]];
    var parabola = [axes.plot["square" | color: "#58C4DD"]];

    var sq = [Square[2.0]];
    sq.set_fill["#FC6255" | opacity: 0.4];

    var circ = [Circle[1.4]];
    circ.set_fill["#83C167" | opacity: 0.5];

    demo.play[[Write[title], Create[axes]] | run_time: 1.0];
    demo.play[[Create[parabola]] | run_time: 1.0];
    demo.wait[0.5];

    demo.play[[FadeOut[axes], FadeOut[parabola]] | run_time: 0.6];
    demo.play[[Create[sq]] | run_time: 1.0];
    demo.play[[Indicate[sq]] | run_time: 0.6];
    demo.play[[Transform[sq, circ]] | run_time: 1.4];
    demo.wait[0.5];

    demo.play[[FadeOut[sq], FadeOut[title]] | run_time: 0.8];
    demo.render[export_mp4: True];
};
