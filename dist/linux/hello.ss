get "ss.math";
define greet[who | mood: feel] { return[f"Hello f(who)! Mood: f(feel)"]; };
program initalize[] {
    var items[list] = ["spade", "script"]; items.add["rust"];
    write[greet["World" | mood: "awesome"]];
    write[f"sqrt(25) = f(sqrt[25]), items = f(items)"];
};
