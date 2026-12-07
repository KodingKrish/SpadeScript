// sys.ss — Runtime arguments, exit codes, platform & environment info
global var argv[list] = [];
global var version[str] = ["SpadeScript-Std/1.0"];

define platform[] {
    return[terminal.command["uname -s" | return_output: True]];
};

define arch[] {
    return[terminal.command["uname -m" | return_output: True]];
};

define exit[code] {
    write[f"[sys.exit] Exiting with code f(code)"].color["yellow"];
    pause[];
};

define set_args[arg_list] {
    argv = arg_list;
};
