// inkwell.ss — Styled terminal banners, dividers & status tags for SpadeScript
class Inkwell[self] {
    define _loadout_ {
        self.accent = "#27b7ee";
        self.dim = "#8a8c9a";
    };

    define divider[self | label_txt: ""] {
        if[label_txt != ""] then {
            write[f"---[ f(label_txt) ]---------------------------------"].color[self.accent];
        } else {
            write["------------------------------------------------"].color[self.dim];
        };
    };

    define box[self, body_txt | header_txt: "Box", edge_color: "#5b8cff"] {
        write[f"+-- f(header_txt) --------------------------+"].color[edge_color];
        write[f"| f(body_txt)"].color["#e9eaf2"];
        write["+--------------------------------------+"].color[edge_color];
    };

    define badge[self, tag_txt, msg_txt | tone: "info"] {
        var col[str] = ["#27b7ee"];
        if[tone = "ok"] then { col = "#22d33a"; };
        if[tone = "warn"] then { col = "#f08a24"; };
        if[tone = "bad"] then { col = "#fc6255"; };
        write[f"[f(tag_txt)] f(msg_txt)"].color[col];
    };
};
