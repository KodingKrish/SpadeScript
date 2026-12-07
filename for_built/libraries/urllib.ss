// urllib.ss — URL quoting/unquoting & lightweight fetch helpers
define quote[text] {
    return[terminal.command[f"python3 -c 'import urllib.parse, sys; print(urllib.parse.quote(sys.argv[1]))' 'f(text)'" | return_output: True]];
};

define unquote[text] {
    return[terminal.command[f"python3 -c 'import urllib.parse, sys; print(urllib.parse.unquote(sys.argv[1]))' 'f(text)'" | return_output: True]];
};

define urlopen[url | timeout: 10] {
    return[terminal.command[f"curl -fsSL --max-time f(timeout) \"f(url)\"" | return_output: True]];
};
