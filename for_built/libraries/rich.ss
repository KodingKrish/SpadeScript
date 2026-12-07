// rich.ss — Styled panels, rules, status badges & formatted tables for SpadeScript
class Console[self] {
    define _loadout_ {
        self.theme_color = "#27b7ee";
        self.muted_color = "#8a8c9a";
    };

    define rule[self | title: ""] {
        if[title != ""] then {
            write[f"---[ f(title) ]---------------------------------"].color[self.theme_color];
        } else {
            write["------------------------------------------------"].color[self.muted_color];
        };
    };

    define panel[self, body_text | title: "Panel", border_color: "#5b8cff"] {
        write[f"+-- f(title) --------------------------+"].color[border_color];
        write[f"| f(body_text)"].color["#e9eaf2"];
        write["+--------------------------------------+"].color[border_color];
    };

    define status[self, label_txt, detail_txt | kind: "info"] {
        var col[str] = ["#27b7ee"];
        if[kind = "success"] then { col = "#22d33a"; };
        if[kind = "warning"] then { col = "#f08a24"; };
        if[kind = "error"] then { col = "#fc6255"; };
        write[f"[f(label_txt)] f(detail_txt)"].color[col];
    };
};
