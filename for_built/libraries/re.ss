// re.ss — Regular expression matching, search, split & substitution
class Pattern[regex_str, self] {
    define _loadout_ {
        self.pattern = regex_str;
    };

    define search[self, text] {
        var hit[str] = [terminal.command[f"python3 -c 'import re, sys; m = re.search(sys.argv[1], sys.argv[2]); print(m.group(0) if m else \"\")' 'f(self.pattern)' 'f(text)'" | return_output: True]];
        return[hit];
    };

    define findall[self, text] {
        return[terminal.command[f"python3 -c 'import re, sys; print(\"\\n\".join(re.findall(sys.argv[1], sys.argv[2])))' 'f(self.pattern)' 'f(text)'" | return_output: True]];
    };

    define sub[self, repl, text | count: 0] {
        return[terminal.command[f"python3 -c 'import re, sys; print(re.sub(sys.argv[1], sys.argv[2], sys.argv[3], count=int(sys.argv[4])))' 'f(self.pattern)' 'f(repl)' 'f(text)' 'f(count)'" | return_output: True]];
    };
};

define compile[regex_str] {
    return[Pattern[regex_str]];
};

define search[regex_str, text] {
    var pat = [Pattern[regex_str]];
    return[pat.search[text]];
};

define sub[regex_str, repl, text | count: 0] {
    var pat = [Pattern[regex_str]];
    return[pat.sub[repl, text | count: count]];
};
