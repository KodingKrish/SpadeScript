// libraries/minecraft.ss — Pure SpadeScript Minecraft Java Protocol & RCON Library
// Usage: get "../libraries/minecraft";
// Built purely on generic tcp.* and bin.* primitives (zero MC logic in Rust core).

// --- Packet framing ---

global define mc_frame[packet_id, payload] {
    var body = [bin.concat[bin.pack_varint[packet_id], payload]];
    return[bin.concat[bin.pack_varint[bin.len[body]], body]];
};

global define mc_read_packet[conn] {
    var plen = [tcp.read_varint[conn | timeout_ms: 4000]];
    if[plen = null or plen <= 0] then {
        return[null];
    };
    var buf = [tcp.read_exact[conn, plen | timeout_ms: 4000]];
    var id_r = [bin.read_varint[buf]];
    return[{
        "id": id_r["value"],
        "buf": buf,
        "offset": id_r["next"],
        "len": bin.len[buf]
    }];
};

// --- Server-side helpers ---

global define mc_read_handshake[conn] {
    var pkt = [mc_read_packet[conn]];
    if[pkt = null or pkt["id"] != 0] then { return[null]; };
    var buf = [pkt["buf"]];
    var proto_r = [bin.read_varint[buf | offset: pkt["offset"]]];
    var addr_r = [bin.read_str[buf | offset: proto_r["next"]]];
    var port_r = [bin.read_u16[buf | offset: addr_r["next"]]];
    var state_r = [bin.read_varint[buf | offset: port_r["next"]]];
    return[{
        "protocol": proto_r["value"],
        "address": addr_r["value"],
        "port": port_r["value"],
        "next_state": state_r["value"]
    }];
};

global define mc_send_status[conn, proto_ver, version_name, motd_text, max_players, online_players] {
    var motd = {
        "version": {"name": version_name, "protocol": proto_ver},
        "players": {"max": max_players, "online": online_players, "sample": []},
        "description": {"text": motd_text}
    };
    var pkt = [mc_frame[0, bin.pack_str[json.stringify[motd]]]];
    return[tcp.write[conn, pkt]];
};

global define mc_echo_ping[conn] {
    var pkt = [mc_read_packet[conn]];
    if[pkt = null or pkt["id"] != 1] then { return[false]; };
    var ts_bytes = [bin.slice[pkt["buf"], pkt["offset"], pkt["len"]]];
    tcp.write[conn, mc_frame[1, ts_bytes]];
    return[true];
};

global define mc_read_login_start[conn] {
    var pkt = [mc_read_packet[conn]];
    if[pkt = null or pkt["id"] != 0] then { return[null]; };
    var un_r = [bin.read_str[pkt["buf"] | offset: pkt["offset"]]];
    return[{"username": un_r["value"]}];
};

global define mc_send_disconnect[conn, reason_text] {
    var pkt = [mc_frame[0, bin.pack_str[json.stringify[{"text": reason_text}]]]];
    return[tcp.write[conn, pkt]];
};

// --- Client Status Ping (connect to any running Java server.jar) ---

global define mc_extract_text[desc] {
    if[type[desc] = "str"] then { return[desc]; };
    if[type[desc] = "dic"] then {
        var out = "";
        if[desc.has["text"]] then { out = cast[desc["text"], str]; };
        if[desc.has["extra"] and type[desc["extra"]] = "list"] then {
            var ex = [desc["extra"]];
            var i = [0];
            while[i < len[ex]] then {
                out = out + mc_extract_text[ex[i]];
                i = i + 1;
            };
        };
        return[out];
    };
    return[cast[desc, str]];
};

global define mc_ping[host, port] {
    var res = {"ok": false, "error": "Unreachable", "host": host, "port": port, "latency_ms": 0};
    attempt {
        start_timer<"mc_ping_rtt">[];
        var conn = [tcp.connect[host, port | timeout_ms: 2500]];
        var hs_payload = [bin.concat[
            bin.pack_varint[767],
            bin.pack_str[host],
            bin.pack_u16[port],
            bin.pack_varint[1]
        ]];
        tcp.write[conn, mc_frame[0, hs_payload]];
        tcp.write[conn, mc_frame[0, ""]];

        var pkt = [mc_read_packet[conn]];
        if[pkt = null or pkt["id"] != 0] then {
            tcp.close[conn];
            res = {"ok": false, "error": "Invalid status response", "host": host, "port": port, "latency_ms": 0};
            return[res];
        };

        var str_r = [bin.read_str[pkt["buf"] | offset: pkt["offset"]]];
        var info = [json.parse[str_r["value"]]];

        // Measure Ping/Pong RTT
        var t_send = [now_ms[]];
        tcp.write[conn, mc_frame[1, bin.pack_i64[t_send]]];
        var pong = [mc_read_packet[conn]];
        var rtt = [cast[<timer | "mc_ping_rtt"> * 1000, int]];
        timer<"mc_ping_rtt">[clear];
        tcp.close[conn];

        var ver_name = "unknown";
        var proto = 0;
        if[info.has["version"]] then {
            var vobj = [info["version"]];
            if[vobj.has["name"]] then { ver_name = cast[vobj["name"], str]; };
            if[vobj.has["protocol"]] then { proto = vobj["protocol"]; };
        };

        var online = [0];
        var max_p = [0];
        var plist[list] = [];
        if[info.has["players"]] then {
            var pobj = [info["players"]];
            if[pobj.has["online"]] then { online = pobj["online"]; };
            if[pobj.has["max"]] then { max_p = pobj["max"]; };
            if[pobj.has["sample"] and type[pobj["sample"]] = "list"] then {
                var smp = [pobj["sample"]];
                var si = [0];
                while[si < len[smp]] then {
                    var pl = [smp[si]];
                    if[type[pl] = "dic" and pl.has["name"]] then {
                        plist.add[cast[pl["name"], str]];
                    };
                    si = si + 1;
                };
            };
        };

        var motd = "";
        if[info.has["description"]] then { motd = mc_extract_text[info["description"]]; };

        res = {
            "ok": true,
            "host": host,
            "port": port,
            "version": ver_name,
            "protocol": proto,
            "online": online,
            "max": max_p,
            "players": plist,
            "motd": motd,
            "latency_ms": rtt
        };
    } handle[e] {
        attempt { timer<"mc_ping_rtt">[clear]; } handle[_] {};
        res = {"ok": false, "error": cast[e, str], "host": host, "port": port, "latency_ms": 0};
    };
    return[res];
};

// --- Source RCON Client (manage any running Java server.jar over TCP) ---

global define mc_pack_i32_le[v] {
    var u = [v];
    if[u < 0] then { u = u + 4294967296; };
    var b0 = [u % 256];
    var b1 = [(u / 256) % 256];
    var b2 = [(u / 65536) % 256];
    var b3 = [(u / 16777216) % 256];
    return[bin.concat[bin.pack_u8[b0], bin.pack_u8[b1], bin.pack_u8[b2], bin.pack_u8[b3]]];
};

global define mc_read_i32_le[buf, off] {
    var r0 = [bin.read_u8[buf | offset: off]];
    var r1 = [bin.read_u8[buf | offset: off + 1]];
    var r2 = [bin.read_u8[buf | offset: off + 2]];
    var r3 = [bin.read_u8[buf | offset: off + 3]];
    var u = [r0["value"] + r1["value"] * 256 + r2["value"] * 65536 + r3["value"] * 16777216];
    if[u >= 2147483648] then { u = u - 4294967296; };
    return[{"value": u, "next": off + 4}];
};

global define mc_rcon_send[conn, req_id, ptype, payload] {
    var plen = [10 + bin.len[payload]];
    var pkt = [bin.concat[
        mc_pack_i32_le[plen],
        mc_pack_i32_le[req_id],
        mc_pack_i32_le[ptype],
        payload,
        bin.pack_u8[0],
        bin.pack_u8[0]
    ]];
    return[tcp.write[conn, pkt]];
};

global define mc_rcon_read[conn] {
    var lbuf = [tcp.read_exact[conn, 4 | timeout_ms: 4000]];
    var lr = [mc_read_i32_le[lbuf, 0]];
    var plen = [lr["value"]];
    if[plen < 10 or plen > 65536] then {
        return[null];
    };
    var body = [tcp.read_exact[conn, plen | timeout_ms: 4000]];
    var id_r = [mc_read_i32_le[body, 0]];
    var ty_r = [mc_read_i32_le[body, 4]];
    var txt_raw = [bin.slice[body, 8, plen - 2]];
    return[{
        "id": id_r["value"],
        "type": ty_r["value"],
        "body": bin.raw_to_str[txt_raw]
    }];
};

global define mc_rcon_connect[host, port, password] {
    var conn = [tcp.connect[host, port | timeout_ms: 3000]];
    mc_rcon_send[conn, 1, 3, password];
    var resp = [mc_rcon_read[conn]];
    if[resp = null or resp["id"] = -1] then {
        tcp.close[conn];
        return[{"ok": false, "error": "RCON auth failed (check rcon.password)"}];
    };
    return[{"ok": true, "conn": conn, "next_id": 2}];
};

global define mc_rcon_cmd[rcon, cmd] {
    var conn = [rcon["conn"]];
    var rid = [rcon["next_id"]];
    mc_rcon_send[conn, rid, 2, cmd];
    var resp = [mc_rcon_read[conn]];
    if[resp = null] then {
        return[{"ok": false, "error": "No RCON response"}];
    };
    return[{"ok": true, "output": resp["body"]}];
};

global define mc_rcon_exec[host, port, password, cmd] {
    var res = {"ok": false, "output": "", "error": "Unknown error"};
    attempt {
        var session = [mc_rcon_connect[host, port, password]];
        if[not session["ok"]] then {
            return[{"ok": false, "output": "", "error": session["error"]}];
        };
        var out = [mc_rcon_cmd[session, cmd]];
        tcp.close[session["conn"]];
        if[out["ok"]] then {
            res = {"ok": true, "output": out["output"], "error": ""};
        } else {
            res = {"ok": false, "output": "", "error": out["error"]};
        };
    } handle[e] {
        res = {"ok": false, "output": "", "error": cast[e, str]};
    };
    return[res];
};
