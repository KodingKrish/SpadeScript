// specrun.ss — Test assertions & suite runner for SpadeScript (pytest style)
class SpecSuite[suite_label, self] {
    define _loadout_ {
        self.label = suite_label;
        self.passed = 0;
        self.failed = 0;
    };

    define check_eq[self, got, want] {
        if[got = want] then {
            self.passed = self.passed + 1;
        } else {
            self.failed = self.failed + 1;
            write[f"[FAIL] f(self.label): got 'f(got)' != 'f(want)'"].color["#fc6255"];
        };
    };

    define report[self] {
        write[f"[f(self.label)] passed=f(self.passed) failed=f(self.failed)"].color["#27b7ee"];
    };
};
