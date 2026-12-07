// watchtower.ss — Health checks & service probe tracker for SpadeScript
class ProbeSet[service_name, self] {
    define _loadout_ {
        self.service = service_name;
        self.checks_run = 0;
        self.failures = 0;
        self.last_status = "unknown";
    };

    define check_cmd[self, shell_cmd] {
        self.checks_run = self.checks_run + 1;
        attempt {
            terminal.command[shell_cmd | return_output: True];
            self.last_status = "healthy";
            return[True];
        } handle[error] {
            self.failures = self.failures + 1;
            self.last_status = "unhealthy";
            return[False];
        };
    };

    define report[self] {
        write[f"[watchtower:f(self.service)] status=f(self.last_status) runs=f(self.checks_run) fails=f(self.failures)"].color["#27b7ee"];
    };
};
