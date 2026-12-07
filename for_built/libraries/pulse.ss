// pulse.ss — Lightweight scheduler & interval runner for SpadeScript
class Ticker[interval_secs, self] {
    define _loadout_ {
        self.interval = interval_secs;
        self.beats = 0;
        self.active = False;
    };

    define run_beats[self, max_beats, task_fn] {
        self.active = True;
        loop[max_beats] {
            if[self.active = True] then {
                self.beats = self.beats + 1;
                task_fn[self.beats];
                wait[seconds[self.interval]];
            };
        };
        self.active = False;
    };

    define stop[self] {
        self.active = False;
    };
};
