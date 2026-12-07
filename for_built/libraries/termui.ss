// termui.ss — Styled badges, rules & progress meters for terminals (rich / textual style)
class TermPainter[self] {
    define _loadout_ {
        self.accent = "#27b7ee";
        self.ok_color = "#22d33a";
        self.warn_color = "#f08a24";
        self.err_color = "#fc6255";
    };

    define banner[self, title_str] {
        write[f"=== f(title_str) ==="].color[self.accent];
    };

    define meter[self, label_str, cur_val, max_val] {
        var pct[int] = [cast[(cur_val * 100) / max_val, int]];
        write[f"[f(label_str)] f(cur_val)/f(max_val) (f(pct)%) "].color[self.ok_color];
    };
};
