// datetime.ss — Date, time, timestamps & formatting helpers
define now[] {
    return[terminal.command["date '+%Y-%m-%d %H:%M:%S'" | return_output: True]];
};

define today[] {
    return[terminal.command["date '+%Y-%m-%d'" | return_output: True]];
};

define timestamp[] {
    return[terminal.command["date +%s" | return_output: True]];
};

define strftime[fmt] {
    return[terminal.command[f"date '+f(fmt)'" | return_output: True]];
};

class DateTime[year, month, day, hour, minute, second, self] {
    define _loadout_ {
        self.year = year;
        self.month = month;
        self.day = day;
        self.hour = hour;
        self.minute = minute;
        self.second = second;
    };

    define isoformat[self] {
        return[f"f(self.year)-f(self.month)-f(self.day)T0f(self.hour):0f(self.minute):0f(self.second)"];
    };
};
