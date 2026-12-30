// examples/mc_ping_server.ss — Stage 1 Minecraft Java Server
// Uses importable libraries/minecraft.ss (built on generic tcp.* + bin.*).

get "ss.str";
get "../libraries/tcp";
get "../libraries/minecraft";

var port_num = [25565];
attempt {
    var env_p = [trim[env_get["MC_PORT" | default: "25565"]]];
    if[len[env_p] > 0] then { port_num = cast[env_p, int]; };
} handle[_] {};

var listener = [tcp_serve[port_num]];
var pings = [0];
write["SpadeScript MC Server (library mode) listening on 0.0.0.0:" + cast[port_num, str]];

while[true] then {
    var conn = [tcp.accept[listener]];
    if[conn = null] then { break[]; };

    attempt {
        var peer = [tcp.peer[conn]];
        var hs = [mc_read_handshake[conn]];
        if[hs != null] then {
            if[hs["next_state"] = 1] then {
                var req = [mc_read_packet[conn]];
                if[req != null and req["id"] = 0] then {
                    pings = pings + 1;
                    var motd = "§b♠ SpadeScript MC Lib §7| §aPing #" + cast[pings, str] + " §7| §eZero Java!";
                    mc_send_status[conn, hs["protocol"], "SpadeScript 0.1.9", motd, 42, pings];
                    mc_echo_ping[conn];
                    write["[STATUS] " + peer + " proto=" + cast[hs["protocol"], str] + " ping=#" + cast[pings, str]];
                };
            } else if[hs["next_state"] = 2] then {
                var login = [mc_read_login_start[conn]];
                var uname = "Player";
                if[login != null] then { uname = login["username"]; };
                var msg = "§b♠ SpadeScript MC Lib\n§7Hello §f" + uname + "§7!\n§aPowered by libraries/minecraft.ss";
                mc_send_disconnect[conn, msg];
                write["[LOGIN ] " + peer + " user=" + uname];
            };
        };
    } handle[e] {
        write["[WARN  ] " + e];
    };
    tcp.close[conn];
};
