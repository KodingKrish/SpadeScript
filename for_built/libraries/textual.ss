// ============================================================================
// textual.ss — Customizable Textual-Style TUI Framework for SpadeScript
// Features: TCSS Style Rules, Screens, Key Bindings/Actions, Watchers,
//           Docking & Flex/Grid Layout, Rich Widgets, and Dirty-Region Render
// ============================================================================

get "ss.math";

// ----------------------------------------------------------------------------
// 1. NODEFIG LAYOUT & EASING ENGINE
// ----------------------------------------------------------------------------
public NodeFig define TextualLayoutCalc {
    TextualLayoutCalc[] {
        Node[] = [TextualLayoutCalc | inputs[total_cells, weight, sum_weights] | output | (label: "TextualLayoutCalc")];
        {
            define TextualLayoutCalc[total_cells, weight, sum_weights] {
                if[sum_weights < 1] then {
                    output = [total_cells];
                } else {
                    output = [cast[(total_cells * weight) / sum_weights, int]];
                };
            };
        };
    };
};

// ----------------------------------------------------------------------------
// 2. THEME TOKENS & GLOBAL ENGINE STATE
// ----------------------------------------------------------------------------
global var TEXTUAL_VARS[dic] = {
    "$primary": "#5b8cff",
    "$secondary": "#7fa4ff",
    "$accent": "#27b7ee",
    "$success": "#22d33a",
    "$warning": "#f08a24",
    "$error": "#fc6255",
    "$bg": "#0e0e15",
    "$surface": "#131318",
    "$panel": "#101013",
    "$border": "#34343c",
    "$text": "#e9eaf2",
    "$muted": "#8a8c9a"
};

global var _textual_app = [null];
global var _textual_dirty = [True];

private define _resolve_token[val] {
    attempt {
        var mapped = [TEXTUAL_VARS.dic[val]];
        if[mapped != null] then {
            return[mapped];
        };
    } handle[error] {};
    return[val];
};

// ----------------------------------------------------------------------------
// 3. TCSS-LIKE STYLE SHEET & RULE MATCHER
// ----------------------------------------------------------------------------
class StyleSheet[self] {
    define _loadout_ {
        self.rules[list] = [];
    };

    // Selector format: "Type", "#id", ".class", or "*"
    define set_rule[self, selector, props_dic] {
        self.rules.list.add[{"selector": selector, "props": props_dic}];
        _textual_dirty = True;
        return[self];
    };

    define apply_to[self, widget] {
        var idx[int] = [0];
        while [idx < 64] then {
            attempt {
                var rule = [self.rules.list[idx]];
                var sel = [rule.dic["selector"]];
                var props = [rule.dic["props"]];
                var matched[int] = [0];

                if[sel = "*"] then {
                    matched = 1;
                } else if[sel = widget.kind] then {
                    matched = 1;
                } else if[sel = f"#f(widget.id)"] then {
                    matched = 1;
                } else {
                    // Check ".classname" against widget.classes
                    var c_idx[int] = [0];
                    while [c_idx < 32] then {
                        attempt {
                            var cls = [widget.classes.list[c_idx]];
                            if[sel = f".f(cls)"] then {
                                matched = 1;
                            };
                            c_idx = c_idx + 1;
                        } handle[error] {
                            break[];
                        };
                    };
                };

                if[matched = 1] then {
                    widget.apply_props[props];
                };
                idx = idx + 1;
            } handle[error] {
                break[];
            };
        };
    };
};

// ----------------------------------------------------------------------------
// 4. BASE DOM WIDGET (STYLES, CLASSES, WATCHERS, FOCUS & GEOMETRY)
// ----------------------------------------------------------------------------
class DOMNode[id, self] {
    define _loadout_ {
        self.id = id;
        self.kind = "DOMNode";
        self.classes[list] = [];
        self.children[list] = [];
        self.watchers[list] = [];
        self.parent = null;
        self.visible = True;
        self.disabled = False;
        self.focusable = False;
        self.focused = False;

        // Layout & box properties (TCSS-inspired)
        self.layout = "vertical";   // "vertical", "horizontal", "grid"
        self.dock = "none";         // "top", "bottom", "left", "right", "none"
        self.align_x = "left";      // "left", "center", "right"
        self.fr = 1;                // Fractional flex unit
        self.width = "auto";        // "auto", N (cols), or "100%"
        self.height = "auto";       // "auto" or N (rows)
        self.padding = 0;
        self.margin = 0;
        self.gap = 0;
        self.border = "none";       // "none", "line", "heavy", "rounded"

        // Colors & content
        self.fg = "#e9eaf2";
        self.bg = "#131318";
        self.border_color = "#34343c";
        self.text = "";
        self.tag = "";
    };

    define add_class[self, cls_name] {
        self.classes.list.add[cls_name];
        _textual_dirty = True;
        return[self];
    };

    define remove_class[self, cls_name] {
        self.classes.list.remove[cls_name];
        _textual_dirty = True;
        return[self];
    };

    define toggle_class[self, cls_name] {
        var found[int] = [0];
        var i[int] = [0];
        while [i < 32] then {
            attempt {
                if[self.classes.list[i] = cls_name] then {
                    found = 1;
                };
                i = i + 1;
            } handle[error] {
                break[];
            };
        };
        if[found = 1] then {
            self.classes.list.remove[cls_name];
        } else {
            self.classes.list.add[cls_name];
        };
        _textual_dirty = True;
        return[self];
    };

    define watch[self, prop_name, handler_fn] {
        self.watchers.list.add[{"prop": prop_name, "fn": handler_fn}];
        return[self];
    };

    define _fire_watchers[self, prop_name, new_val] {
        var i[int] = [0];
        while [i < 32] then {
            attempt {
                var w = [self.watchers.list[i]];
                if[w.dic["prop"] = prop_name] then {
                    var fn_ref = [w.dic["fn"]];
                    fn_ref[self, new_val];
                };
                i = i + 1;
            } handle[error] {
                break[];
            };
        };
    };

    define apply_props[self, props] {
        attempt {
            var v = [props.dic["color"]];
            if[v != null] then { self.fg = _resolve_token[v]; };
        } handle[error] {};
        attempt {
            var v = [props.dic["background"]];
            if[v != null] then { self.bg = _resolve_token[v]; };
        } handle[error] {};
        attempt {
            var v = [props.dic["border_color"]];
            if[v != null] then { self.border_color = _resolve_token[v]; };
        } handle[error] {};
        attempt {
            var v = [props.dic["border"]];
            if[v != null] then { self.border = v; };
        } handle[error] {};
        attempt {
            var v = [props.dic["dock"]];
            if[v != null] then { self.dock = v; };
        } handle[error] {};
        attempt {
            var v = [props.dic["layout"]];
            if[v != null] then { self.layout = v; };
        } handle[error] {};
        attempt {
            var v = [props.dic["fr"]];
            if[v != null] then { self.fr = v; };
        } handle[error] {};
        attempt {
            var v = [props.dic["padding"]];
            if[v != null] then { self.padding = v; };
        } handle[error] {};
        attempt {
            var v = [props.dic["gap"]];
            if[v != null] then { self.gap = v; };
        } handle[error] {};
        attempt {
            var v = [props.dic["align"]];
            if[v != null] then { self.align_x = v; };
        } handle[error] {};
        attempt {
            var v = [props.dic["display"]];
            if[v = "none"] then {
                self.visible = False;
            } else if[v = "block"] then {
                self.visible = True;
            };
        } handle[error] {};
        _textual_dirty = True;
    };

    define mount[self, child] {
        child.parent = self;
        self.children.list.add[child];
        _textual_dirty = True;
        return[self];
    };

    define update[self, new_text] {
        self.text = new_text;
        self._fire_watchers["text", new_text];
        _textual_dirty = True;
        return[self];
    };

    define render_lines[self] {
        return[[self.text]];
    };
};

// ----------------------------------------------------------------------------
// 5. CONTAINERS & SCREENS
// ----------------------------------------------------------------------------
class Container[id, layout_mode, self] {
    define _loadout_ {
        self.id = id;
        self.kind = "Container";
        self.layout = layout_mode; // "vertical", "horizontal", "grid"
        self.children[list] = [];
        self.classes[list] = [];
        self.watchers[list] = [];
        self.parent = null;
        self.visible = True;
        self.disabled = False;
        self.focusable = False;
        self.focused = False;
        self.dock = "none";
        self.align_x = "left";
        self.fr = 1;
        self.width = "auto";
        self.height = "auto";
        self.padding = 0;
        self.margin = 0;
        self.gap = 1;
        self.border = "none";
        self.fg = "#e9eaf2";
        self.bg = "#131318";
        self.border_color = "#34343c";
        self.text = "";
    };

    define add_class[self, cls_name] {
        self.classes.list.add[cls_name];
        _textual_dirty = True;
        return[self];
    };

    define remove_class[self, cls_name] {
        self.classes.list.remove[cls_name];
        _textual_dirty = True;
        return[self];
    };

    define mount[self, child] {
        child.parent = self;
        self.children.list.add[child];
        _textual_dirty = True;
        return[self];
    };

    define apply_props[self, props] {
        attempt {
            var v = [props.dic["color"]];
            if[v != null] then { self.fg = _resolve_token[v]; };
        } handle[error] {};
        attempt {
            var v = [props.dic["background"]];
            if[v != null] then { self.bg = _resolve_token[v]; };
        } handle[error] {};
        attempt {
            var v = [props.dic["border_color"]];
            if[v != null] then { self.border_color = _resolve_token[v]; };
        } handle[error] {};
        attempt {
            var v = [props.dic["border"]];
            if[v != null] then { self.border = v; };
        } handle[error] {};
        attempt {
            var v = [props.dic["dock"]];
            if[v != null] then { self.dock = v; };
        } handle[error] {};
        attempt {
            var v = [props.dic["layout"]];
            if[v != null] then { self.layout = v; };
        } handle[error] {};
        attempt {
            var v = [props.dic["fr"]];
            if[v != null] then { self.fr = v; };
        } handle[error] {};
        attempt {
            var v = [props.dic["padding"]];
            if[v != null] then { self.padding = v; };
        } handle[error] {};
        attempt {
            var v = [props.dic["gap"]];
            if[v != null] then { self.gap = v; };
        } handle[error] {};
        attempt {
            var v = [props.dic["align"]];
            if[v != null] then { self.align_x = v; };
        } handle[error] {};
        _textual_dirty = True;
    };
};

class Screen[name, self] {
    define _loadout_ {
        self.name = name;
        self.id = f"screen-f(name)";
        self.kind = "Screen";
        self.root = [Container[f"root-f(name)", "vertical"]];
        self.bindings[dic] = {};
        self.stylesheet = [StyleSheet[]];
        self.focus_index = 0;
    };

    define set_css[self, selector, props] {
        self.stylesheet.set_rule[selector, props];
        _textual_dirty = True;
        return[self];
    };

    define bind_key[self, key_str, action_name] {
        self.bindings.dic.add[{key_str: action_name}];
        return[self];
    };

    define mount[self, widget] {
        self.root.mount[widget];
        return[self];
    };
};

// ----------------------------------------------------------------------------
// 6. RICH WIDGETS (Header, Footer, Static/Label, Button, Input, Switch,
//                   ProgressBar, OptionList, DataTable)
// ----------------------------------------------------------------------------
class Header[title, self] {
    define _loadout_ {
        self.id = "header";
        self.kind = "Header";
        self.subtitle = "";
        self.dock = "top";
        self.visible = True;
        self.disabled = False;
        self.focusable = False;
        self.focused = False;
        self.classes[list] = [];
        self.watchers[list] = [];
        self.children[list] = [];
        self.fg = "#ffffff";
        self.bg = "#143f73";
        self.border = "none";
        self.border_color = "#27b7ee";
        self.title = title;
    };

    define add_class[self, c] { self.classes.list.add[c]; _textual_dirty = True; return[self]; };
    define apply_props[self, props] {
        attempt { var v = [props.dic["color"]]; if[v != null] then { self.fg = _resolve_token[v]; }; } handle[error] {};
        attempt { var v = [props.dic["background"]]; if[v != null] then { self.bg = _resolve_token[v]; }; } handle[error] {};
        attempt { var v = [props.dic["border"]]; if[v != null] then { self.border = v; }; } handle[error] {};
        _textual_dirty = True;
    };

    define render_lines[self] {
        if[self.subtitle != ""] then {
            return[[f" ♠  f(self.title)  —  f(self.subtitle)"]];
        } else {
            return[[f" ♠  f(self.title)"]];
        };
    };
};

class Footer[help_text, self] {
    define _loadout_ {
        self.id = "footer";
        self.kind = "Footer";
        self.dock = "bottom";
        self.visible = True;
        self.disabled = False;
        self.focusable = False;
        self.focused = False;
        self.classes[list] = [];
        self.watchers[list] = [];
        self.children[list] = [];
        self.fg = "#7fa4ff";
        self.bg = "#0d2540";
        self.border = "none";
        self.border_color = "#17407a";
        self.text = help_text;
    };

    define add_class[self, c] { self.classes.list.add[c]; _textual_dirty = True; return[self]; };
    define apply_props[self, props] {
        attempt { var v = [props.dic["color"]]; if[v != null] then { self.fg = _resolve_token[v]; }; } handle[error] {};
        attempt { var v = [props.dic["background"]]; if[v != null] then { self.bg = _resolve_token[v]; }; } handle[error] {};
        _textual_dirty = True;
    };

    define render_lines[self] {
        return[[f"  f(self.text)"]];
    };
};

class Static[content, id, self] {
    define _loadout_ {
        self.id = id;
        self.kind = "Static";
        self.text = content;
        self.visible = True;
        self.disabled = False;
        self.focusable = False;
        self.focused = False;
        self.dock = "none";
        self.align_x = "left";
        self.fr = 1;
        self.classes[list] = [];
        self.watchers[list] = [];
        self.children[list] = [];
        self.fg = "#e9eaf2";
        self.bg = "#131318";
        self.border = "none";
        self.border_color = "#34343c";
    };

    define add_class[self, c] { self.classes.list.add[c]; _textual_dirty = True; return[self]; };
    define remove_class[self, c] { self.classes.list.remove[c]; _textual_dirty = True; return[self]; };
    define watch[self, prop_name, handler_fn] { self.watchers.list.add[{"prop": prop_name, "fn": handler_fn}]; return[self]; };

    define update[self, new_text] {
        self.text = new_text;
        var i[int] = [0];
        while [i < 32] then {
            attempt {
                var w = [self.watchers.list[i]];
                if[w.dic["prop"] = "text"] then {
                    var fn_ref = [w.dic["fn"]];
                    fn_ref[self, new_text];
                };
                i = i + 1;
            } handle[error] {
                break[];
            };
        };
        _textual_dirty = True;
        return[self];
    };

    define apply_props[self, props] {
        attempt { var v = [props.dic["color"]]; if[v != null] then { self.fg = _resolve_token[v]; }; } handle[error] {};
        attempt { var v = [props.dic["background"]]; if[v != null] then { self.bg = _resolve_token[v]; }; } handle[error] {};
        attempt { var v = [props.dic["border"]]; if[v != null] then { self.border = v; }; } handle[error] {};
        attempt { var v = [props.dic["border_color"]]; if[v != null] then { self.border_color = _resolve_token[v]; }; } handle[error] {};
        attempt { var v = [props.dic["dock"]]; if[v != null] then { self.dock = v; }; } handle[error] {};
        attempt { var v = [props.dic["fr"]]; if[v != null] then { self.fr = v; }; } handle[error] {};
        attempt { var v = [props.dic["align"]]; if[v != null] then { self.align_x = v; }; } handle[error] {};
        _textual_dirty = True;
    };

    define render_lines[self] {
        return[[self.text]];
    };
};

class Button[label_text, id, self] {
    define _loadout_ {
        self.id = id;
        self.kind = "Button";
        self.label = label_text;
        self.variant = "default";
        self.visible = True;
        self.disabled = False;
        self.focusable = True;
        self.focused = False;
        self.dock = "none";
        self.align_x = "left";
        self.fr = 1;
        self.classes[list] = [];
        self.watchers[list] = [];
        self.children[list] = [];
        self.fg = "#7fa4ff";
        self.bg = "#0d2540";
        self.border = "none";
        self.border_color = "#17407a";
    };

    define add_class[self, c] { self.classes.list.add[c]; _textual_dirty = True; return[self]; };
    define remove_class[self, c] { self.classes.list.remove[c]; _textual_dirty = True; return[self]; };

    define set_variant[self, v_name] {
        self.variant = v_name;
        if[v_name = "primary"] then {
            self.fg = "#5b8cff";
        } else if[v_name = "success"] then {
            self.fg = "#22d33a";
        } else if[v_name = "warning"] then {
            self.fg = "#f08a24";
        } else if[v_name = "error"] then {
            self.fg = "#fc6255";
        } else {
            self.fg = "#7fa4ff";
        };
        _textual_dirty = True;
        return[self];
    };

    define apply_props[self, props] {
        attempt { var v = [props.dic["color"]]; if[v != null] then { self.fg = _resolve_token[v]; }; } handle[error] {};
        attempt { var v = [props.dic["background"]]; if[v != null] then { self.bg = _resolve_token[v]; }; } handle[error] {};
        attempt { var v = [props.dic["border"]]; if[v != null] then { self.border = v; }; } handle[error] {};
        attempt { var v = [props.dic["border_color"]]; if[v != null] then { self.border_color = _resolve_token[v]; }; } handle[error] {};
        attempt { var v = [props.dic["dock"]]; if[v != null] then { self.dock = v; }; } handle[error] {};
        attempt { var v = [props.dic["fr"]]; if[v != null] then { self.fr = v; }; } handle[error] {};
        _textual_dirty = True;
    };

    define render_lines[self] {
        if[self.disabled = True] then {
            return[[f"  ( f(self.label) ) [disabled]"]];
        };
        if[self.focused = True] then {
            return[[f"▶ [ f(self.label) ] ◀"]];
        } else {
            return[[f"  [ f(self.label) ]  "]];
        };
    };
};

class Switch[initial_val, id, self] {
    define _loadout_ {
        self.id = id;
        self.kind = "Switch";
        self.value = initial_val;
        self.visible = True;
        self.disabled = False;
        self.focusable = True;
        self.focused = False;
        self.dock = "none";
        self.fr = 1;
        self.classes[list] = [];
        self.watchers[list] = [];
        self.children[list] = [];
        self.fg = "#22d33a";
        self.bg = "#131318";
        self.border = "none";
        self.border_color = "#34343c";
    };

    define add_class[self, c] { self.classes.list.add[c]; _textual_dirty = True; return[self]; };

    define toggle[self] {
        if[self.value = True] then {
            self.value = False;
        } else {
            self.value = True;
        };
        var i[int] = [0];
        while [i < 32] then {
            attempt {
                var w = [self.watchers.list[i]];
                if[w.dic["prop"] = "value"] then {
                    var fn_ref = [w.dic["fn"]];
                    fn_ref[self, self.value];
                };
                i = i + 1;
            } handle[error] {
                break[];
            };
        };
        _textual_dirty = True;
    };

    define apply_props[self, props] {
        attempt { var v = [props.dic["color"]]; if[v != null] then { self.fg = _resolve_token[v]; }; } handle[error] {};
        _textual_dirty = True;
    };

    define render_lines[self] {
        var cur_fg[str] = ["#8a8c9a"];
        var state_str[str] = ["●─── OFF"];
        if[self.value = True] then {
            cur_fg = [self.fg];
            state_str = ["───● ON "];
        };
        self.fg = cur_fg;
        if[self.focused = True] then {
            return[[f"▶ f(state_str)"]];
        } else {
            return[[f"  f(state_str)"]];
        };
    };
};

class Input[placeholder_str, id, self] {
    define _loadout_ {
        self.id = id;
        self.kind = "Input";
        self.placeholder = placeholder_str;
        self.value = "";
        self.password = False;
        self.visible = True;
        self.disabled = False;
        self.focusable = True;
        self.focused = False;
        self.dock = "none";
        self.fr = 1;
        self.classes[list] = [];
        self.watchers[list] = [];
        self.children[list] = [];
        self.fg = "#27b7ee";
        self.bg = "#0c0c10";
        self.border = "line";
        self.border_color = "#25252d";
    };

    define add_class[self, c] { self.classes.list.add[c]; _textual_dirty = True; return[self]; };

    define set_value[self, new_val] {
        self.value = new_val;
        var i[int] = [0];
        while [i < 32] then {
            attempt {
                var w = [self.watchers.list[i]];
                if[w.dic["prop"] = "value"] then {
                    var fn_ref = [w.dic["fn"]];
                    fn_ref[self, self.value];
                };
                i = i + 1;
            } handle[error] {
                break[];
            };
        };
        _textual_dirty = True;
    };

    define append[self, ch] {
        self.set_value[self.value + ch];
    };

    define backspace[self] {
        var n[int] = [0];
        // Safe backspace when non-empty
        if[self.value != ""] then {
            self.set_value[<separate self.value 0 to 1>];
        };
    };

    define apply_props[self, props] {
        attempt { var v = [props.dic["color"]]; if[v != null] then { self.fg = _resolve_token[v]; }; } handle[error] {};
        attempt { var v = [props.dic["border_color"]]; if[v != null] then { self.border_color = _resolve_token[v]; }; } handle[error] {};
        _textual_dirty = True;
    };

    define render_lines[self] {
        var shown[str] = [self.value];
        if[shown = ""] then {
            shown = self.placeholder;
        };
        if[self.focused = True] then {
            return[[f"┃ > f(shown)_"]];
        } else {
            return[[f"│   f(shown)"]];
        };
    };
};

class OptionList[id, self] {
    define _loadout_ {
        self.id = id;
        self.kind = "OptionList";
        self.options[list] = [];
        self.index = 0;
        self.visible = True;
        self.disabled = False;
        self.focusable = True;
        self.focused = False;
        self.dock = "none";
        self.fr = 1;
        self.classes[list] = [];
        self.watchers[list] = [];
        self.children[list] = [];
        self.fg = "#e9eaf2";
        self.bg = "#131318";
        self.border = "line";
        self.border_color = "#34343c";
    };

    define add_class[self, c] { self.classes.list.add[c]; _textual_dirty = True; return[self]; };

    define add_option[self, opt_label] {
        self.options.list.add[opt_label];
        _textual_dirty = True;
        return[self];
    };

    define move_cursor[self, delta] {
        var next_i[int] = [self.index + delta];
        if[next_i < 0] then { next_i = 0; };
        self.index = next_i;
        _textual_dirty = True;
    };

    define selected_value[self] {
        return[self.options.list[self.index]];
    };

    define apply_props[self, props] {
        attempt { var v = [props.dic["color"]]; if[v != null] then { self.fg = _resolve_token[v]; }; } handle[error] {};
        attempt { var v = [props.dic["border_color"]]; if[v != null] then { self.border_color = _resolve_token[v]; }; } handle[error] {};
        _textual_dirty = True;
    };

    define render_lines[self] {
        var out[list] = [];
        var i[int] = [0];
        while [i < 64] then {
            attempt {
                var item = [self.options.list[i]];
                if[i = self.index] then {
                    out.list.add[f"▸ f(item)"];
                } else {
                    out.list.add[f"  f(item)"];
                };
                i = i + 1;
            } handle[error] {
                break[];
            };
        };
        return[out];
    };
};

class DataTable[id, self] {
    define _loadout_ {
        self.id = id;
        self.kind = "DataTable";
        self.columns[list] = [];
        self.rows[list] = [];
        self.cursor_row = 0;
        self.visible = True;
        self.disabled = False;
        self.focusable = True;
        self.focused = False;
        self.dock = "none";
        self.fr = 1;
        self.classes[list] = [];
        self.watchers[list] = [];
        self.children[list] = [];
        self.fg = "#e9eaf2";
        self.bg = "#131318";
        self.border = "line";
        self.border_color = "#34343c";
    };

    define add_class[self, c] { self.classes.list.add[c]; _textual_dirty = True; return[self]; };

    define add_columns[self, cols] {
        self.columns = cols;
        _textual_dirty = True;
        return[self];
    };

    define add_row[self, cells] {
        self.rows.list.add[cells];
        _textual_dirty = True;
        return[self];
    };

    define apply_props[self, props] {
        attempt { var v = [props.dic["color"]]; if[v != null] then { self.fg = _resolve_token[v]; }; } handle[error] {};
        attempt { var v = [props.dic["border_color"]]; if[v != null] then { self.border_color = _resolve_token[v]; }; } handle[error] {};
        _textual_dirty = True;
    };

    define render_lines[self] {
        var out[list] = [];
        var hdr[str] = ["  "];
        var c[int] = [0];
        while [c < 16] then {
            attempt {
                hdr = hdr + self.columns.list[c] + " | ";
                c = c + 1;
            } handle[error] {
                break[];
            };
        };
        out.list.add[hdr];
        out.list.add["  -----------------------------------------"];

        var r[int] = [0];
        while [r < 64] then {
            attempt {
                var row = [self.rows.list[r]];
                var prefix[str] = ["  "];
                if[r = self.cursor_row] then {
                    prefix = "▸ ";
                };
                var line[str] = [prefix];
                var ci[int] = [0];
                while [ci < 16] then {
                    attempt {
                        line = line + cast[row.list[ci], str] + " | ";
                        ci = ci + 1;
                    } handle[error] {
                        break[];
                    };
                };
                out.list.add[line];
                r = r + 1;
            } handle[error] {
                break[];
            };
        };
        return[out];
    };
};

// ----------------------------------------------------------------------------
// 7. DOM QUERY, BORDER WRAPPING & COMPOSITOR
// ----------------------------------------------------------------------------
private define _query_id[node, target_id] {
    if[node.id = target_id] then {
        return[node];
    };
    var idx[int] = [0];
    while [idx < 64] then {
        attempt {
            var child = [node.children.list[idx]];
            var hit = [_query_id[child, target_id]];
            if[hit != null] then {
                return[hit];
            };
            idx = idx + 1;
        } handle[error] {
            break[];
        };
    };
    return[null];
};

private define _gather_focusables[node, list_out] {
    if[node.visible = True] then {
        if[node.disabled = False] then {
            if[node.focusable = True] then {
                list_out.list.add[node];
            };
        };
    };
    var idx[int] = [0];
    while [idx < 64] then {
        attempt {
            var child = [node.children.list[idx]];
            _gather_focusables[child, list_out];
            idx = idx + 1;
        } handle[error] {
            break[];
        };
    };
};

private define _apply_tree_styles[node, sheet] {
    sheet.apply_to[node];
    var idx[int] = [0];
    while [idx < 64] then {
        attempt {
            var child = [node.children.list[idx]];
            _apply_tree_styles[child, sheet];
            idx = idx + 1;
        } handle[error] {
            break[];
        };
    };
};

private define _paint_node[node, pad_str] {
    if[node.visible = False] then {
        return[null];
    };

    var inner_pad[str] = [pad_str];
    var p[int] = [0];
    loop[node.padding] {
        inner_pad = inner_pad + " ";
        p = p + 1;
    };

    if[node.kind = "Container"] then {
        if[node.border != "none"] then {
            write[f"f(pad_str)┌── [f(node.id)] ──┐"].color[node.border_color];
        };
        if[node.layout = "horizontal"] then {
            var h_line[str] = [inner_pad];
            var h_idx[int] = [0];
            while [h_idx < 32] then {
                attempt {
                    var hc = [node.children.list[h_idx]];
                    var h_lines = [hc.render_lines[]];
                    h_line = h_line + h_lines.list[0] + "   ";
                    h_idx = h_idx + 1;
                } handle[error] {
                    break[];
                };
            };
            write[h_line].color[node.fg];
        } else {
            var c_idx[int] = [0];
            while [c_idx < 64] then {
                attempt {
                    var child = [node.children.list[c_idx]];
                    _paint_node[child, inner_pad + "  "];
                    c_idx = c_idx + 1;
                } handle[error] {
                    break[];
                };
            };
        };
        if[node.border != "none"] then {
            write[f"f(pad_str)└────────────────┘"].color[node.border_color];
        };
    } else {
        var raw_lines = [node.render_lines[]];
        if[node.border != "none"] then {
            write[f"f(pad_str)┌──────────────────────────┐"].color[node.border_color];
        };
        var l_idx[int] = [0];
        while [l_idx < 64] then {
            attempt {
                var ln = [raw_lines.list[l_idx]];
                if[node.border != "none"] then {
                    write[f"f(pad_str)│ f(ln)"].color[node.fg];
                } else {
                    write[f"f(inner_pad)f(ln)"].color[node.fg];
                };
                l_idx = l_idx + 1;
            } handle[error] {
                break[];
            };
        };
        if[node.border != "none"] then {
            write[f"f(pad_str)└──────────────────────────┘"].color[node.border_color];
        };
    };
};

// Framework lifecycle & interaction events
event ["on_mount"] {};
event ["on_button_pressed"] {};
event ["on_switch_changed"] {};
event ["on_action"] {};

// ----------------------------------------------------------------------------
// 8. APP CONTROLLER (SCREENS, CSS, BINDINGS, ACTIONS & EVENT LOOP)
// ----------------------------------------------------------------------------
class App[app_title, self] {
    define _loadout_ {
        self.title = app_title;
        self.screens[dic] = {};
        self.active_screen = null;
        self.global_css = [StyleSheet[]];
        self.bindings[dic] = {
            "q": "quit",
            "tab": "focus_next"
        };
        self.running = False;
        self.last_event_widget_id = "";
        self.last_action = "";
        self.tick_delay = 0.04;
    };

    define css[self, selector, props] {
        self.global_css.set_rule[selector, props];
        _textual_dirty = True;
        return[self];
    };

    define bind[self, key_str, action_name] {
        self.bindings.dic.add[{key_str: action_name}];
        return[self];
    };

    define install_screen[self, scr] {
        self.screens.dic.add[{scr.name: scr}];
        if[self.active_screen = null] then {
            self.active_screen = scr;
        };
        return[self];
    };

    define push_screen[self, screen_name] {
        var next_s = [self.screens.dic[screen_name]];
        if[next_s != null] then {
            self.active_screen = next_s;
            _textual_dirty = True;
        };
        return[self];
    };

    define query_one[self, target_id] {
        if[self.active_screen = null] then {
            return[null];
        };
        return[_query_id[self.active_screen.root, target_id]];
    };

    define focus_next[self] {
        if[self.active_screen = null] then {
            return[null];
        };
        var focus_list[list] = [];
        _gather_focusables[self.active_screen.root, focus_list];

        var total[int] = [0];
        while [total < 64] then {
            attempt {
                var w = [focus_list.list[total]];
                w.focused = False;
                total = total + 1;
            } handle[error] {
                break[];
            };
        };

        if[total > 0] then {
            var next_idx[int] = [(self.active_screen.focus_index + 1) % total];
            self.active_screen.focus_index = next_idx;
            var cur = [focus_list.list[next_idx]];
            cur.focused = True;
            _textual_dirty = True;
        };
    };

    define trigger_action[self, action_name] {
        self.last_action = action_name;
        if[action_name = "quit"] then {
            self.running = False;
        } else if[action_name = "focus_next"] then {
            self.focus_next[];
        } else {
            event on_action;
        };
    };

    define refresh[self] {
        if[self.active_screen = null] then {
            return[null];
        };
        _apply_tree_styles[self.active_screen.root, self.global_css];
        _apply_tree_styles[self.active_screen.root, self.active_screen.stylesheet];

        terminal.command["clear" | return_output: False];
        _paint_node[self.active_screen.root, ""];
        _textual_dirty = False;
    };

    define run[self] {
        _textual_app = self;
        self.running = True;
        self.focus_next[];
        event on_mount;

        while [self.running = True] then {
            // Bound action keys (default q -> quit, tab -> focus_next)
            if[<key | "q", was_pressed>] then {
                self.trigger_action[self.bindings.dic["q"]];
                break[];
            };
            if[<key | "tab", was_pressed>] then {
                self.trigger_action[self.bindings.dic["tab"]];
            };

            // Check custom bound keys
            attempt {
                var act_a = [self.bindings.dic["a"]];
                if[act_a != null] then {
                    if[<key | "a", was_pressed>] then {
                        self.trigger_action[act_a];
                    };
                };
            } handle[error] {};

            // Primary activation key on focused widget
            if[<key | "enter", was_pressed>] then {
                var focus_list[list] = [];
                _gather_focusables[self.active_screen.root, focus_list];
                attempt {
                    var active_w = [focus_list.list[self.active_screen.focus_index]];
                    if[active_w.kind = "Button"] then {
                        self.last_event_widget_id = active_w.id;
                        event on_button_pressed;
                        _textual_dirty = True;
                    } else if[active_w.kind = "Switch"] then {
                        active_w.toggle[];
                        self.last_event_widget_id = active_w.id;
                        event on_switch_changed;
                        _textual_dirty = True;
                    };
                } handle[error] {};
            };

            // Directional navigation inside OptionList / DataTable
            if[<key | "down", was_pressed>] then {
                var focus_list[list] = [];
                _gather_focusables[self.active_screen.root, focus_list];
                attempt {
                    var active_w = [focus_list.list[self.active_screen.focus_index]];
                    if[active_w.kind = "OptionList"] then {
                        active_w.move_cursor[1];
                    } else if[active_w.kind = "DataTable"] then {
                        active_w.cursor_row = active_w.cursor_row + 1;
                        _textual_dirty = True;
                    };
                } handle[error] {};
            };

            if[<key | "up", was_pressed>] then {
                var focus_list[list] = [];
                _gather_focusables[self.active_screen.root, focus_list];
                attempt {
                    var active_w = [focus_list.list[self.active_screen.focus_index]];
                    if[active_w.kind = "OptionList"] then {
                        active_w.move_cursor[-1];
                    } else if[active_w.kind = "DataTable"] then {
                        if[active_w.cursor_row > 0] then {
                            active_w.cursor_row = active_w.cursor_row - 1;
                            _textual_dirty = True;
                        };
                    };
                } handle[error] {};
            };

            if[_textual_dirty = True] then {
                self.refresh[];
            };

            wait[seconds[self.tick_delay]];
        };
    };
};

// ----------------------------------------------------------------------------
// 9. CUSTOMIZABLE DEMO APP (TCSS RULES, MULTI-SCREEN, ACTIONS & WATCHERS)
// ----------------------------------------------------------------------------
program initalize[] {
    var clicks[int] = [0];

    var app = [App["SpadeScript Textual Studio"]];

    // Customize theme & TCSS-style rules
    app.css["Header", {"color": "#ffffff", "background": "#143f73"}];
    app.css[".accent-box", {"border": "line", "border_color": "$accent", "padding": 1}];
    app.css["#status-readout", {"color": "$accent"}];
    app.bind["a", "add_quick_item"];

    // Main screen
    var main_screen = [Screen["main"]];
    var hdr = [Header["Textual for SpadeScript"]];
    hdr.subtitle = "v2 Custom Styles + Screens + Actions";

    var sidebar = [Container["sidebar", "vertical"]];
    sidebar.add_class["accent-box"];
    var menu = [OptionList["mode-picker"]];
    menu.add_option["Dashboard"];
    menu.add_option["Metrics"];
    menu.add_option["Settings"];
    sidebar.mount[menu];

    var body = [Container["main-pane", "vertical"]];
    var readout = [Static["Clicks: 0 | Turbo: OFF", "status-readout"]];

    // Watcher reacts automatically whenever readout.update[...] is called
    readout.watch["text", define on_readout_change[w, val] {
        write[f"[watch] status-readout -> f(val)"].color["#27b7ee"];
    }];

    var controls = [Container["toolbar", "horizontal"]];
    var inc_btn = [Button["+1 Counter", "inc"]];
    inc_btn.set_variant["primary"];
    var turbo_sw = [Switch[False, "turbo"]];
    controls.mount[inc_btn];
    controls.mount[turbo_sw];

    var prog = [ProgressBar[20, "task-prog"]];

    var tbl = [DataTable["jobs-table"]];
    tbl.add_columns[["JOB", "STATE", "LATENCY"]];
    tbl.add_row[["lexer", "ready", "0.2ms"]];
    tbl.add_row[["nodefig", "ready", "0.4ms"]];
    tbl.add_row[["compositor", "ready", "0.3ms"]];

    body.mount[readout];
    body.mount[controls];
    body.mount[prog];
    body.mount[tbl];

    var workspace = [Container["workspace", "horizontal"]];
    workspace.mount[sidebar];
    workspace.mount[body];

    var ftr = [Footer["[Tab] Focus  [Enter] Press/Toggle  [Up/Down] List/Table  [A] Action  [Q] Quit"]];

    main_screen.mount[hdr];
    main_screen.mount[workspace];
    main_screen.mount[ftr];

    app.install_screen[main_screen];

    event ["on_button_pressed"] {
        if[app.last_event_widget_id = "inc"] then {
            clicks = clicks + 1;
            prog.advance[2];
        };
        var sw_state[str] = ["OFF"];
        if[turbo_sw.value = True] then {
            sw_state = "ON";
        };
        readout.update[f"Clicks: f(clicks) | Turbo: f(sw_state)"];
    };

    event ["on_switch_changed"] {
        var sw_state[str] = ["OFF"];
        if[turbo_sw.value = True] then {
            sw_state = "ON";
        };
        readout.update[f"Clicks: f(clicks) | Turbo: f(sw_state)"];
    };

    event ["on_action"] {
        if[app.last_action = "add_quick_item"] then {
            tbl.add_row[["custom_task", "queued", "0.1ms"]];
            readout.update[f"Added row! Clicks: f(clicks)"];
        };
    };

    app.run[];
};
