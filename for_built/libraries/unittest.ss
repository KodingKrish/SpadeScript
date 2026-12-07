// unittest.ss — Lightweight assertion & test runner for SpadeScript
class TestCase[suite_name, self] {
    define _loadout_ {
        self.name = suite_name;
        self.passed = 0;
        self.failed = 0;
    };

    define assertEqual[self, actual, expected | msg: ""] {
        if[actual = expected] then {
            self.passed = self.passed + 1;
        } else {
            self.failed = self.failed + 1;
            write[f"[FAIL] f(self.name): expected 'f(expected)' but got 'f(actual)' f(msg)"].color["#fc6255"];
        };
    };

    define assertNotEqual[self, a, b | msg: ""] {
        if[a != b] then {
            self.passed = self.passed + 1;
        } else {
            self.failed = self.failed + 1;
            write[f"[FAIL] f(self.name): expected values to differ f(msg)"].color["#fc6255"];
        };
    };

    define assertTrue[self, cond | msg: ""] {
        if[cond = True] then {
            self.passed = self.passed + 1;
        } else {
            self.failed = self.failed + 1;
            write[f"[FAIL] f(self.name): expected True f(msg)"].color["#fc6255"];
        };
    };

    define summary[self] {
        if[self.failed = 0] then {
            write[f"[PASS] f(self.name): f(self.passed) passed, 0 failed"].color["#22d33a"];
        } else {
            write[f"[DONE] f(self.name): f(self.passed) passed, f(self.failed) failed"].color["#f08a24"];
        };
    };
};
