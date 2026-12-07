// logging.ss — Leveled logger (DEBUG, INFO, WARNING, ERROR, CRITICAL)
global var LOG_DEBUG[int] = [10];
global var LOG_INFO[int] = [20];
global var LOG_WARNING[int] = [30];
global var LOG_ERROR[int] = [40];
global var LOG_CRITICAL[int] = [50];

class Logger[name, self] {
    define _loadout_ {
        self.name = name;
        self.level = 20;
    };

    define setLevel[self, lvl] {
        self.level = lvl;
    };

    define debug[self, msg] {
        if[self.level < 11] then {
            write[f"[DEBUG] [f(self.name)] f(msg)"].color["#8a8c9a"];
        };
    };

    define info[self, msg] {
        if[self.level < 21] then {
            write[f"[INFO] [f(self.name)] f(msg)"].color["#27b7ee"];
        };
    };

    define warning[self, msg] {
        if[self.level < 31] then {
            write[f"[WARNING] [f(self.name)] f(msg)"].color["#f08a24"];
        };
    };

    define error[self, msg] {
        if[self.level < 41] then {
            write[f"[ERROR] [f(self.name)] f(msg)"].color["#fc6255"];
        };
    };

    define critical[self, msg] {
        write[f"[CRITICAL] [f(self.name)] f(msg)"].color["#ff0044"];
    };
};

define getLogger[name] {
    return[Logger[name]];
};
