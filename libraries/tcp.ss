// libraries/tcp.ss — Importable SpadeScript TCP & Binary Helper Library
// Usage: get "../libraries/tcp";

global define tcp_serve[port] {
    return[tcp.listen[port | host: "0.0.0.0"]];
};

global define tcp_serve_local[port] {
    return[tcp.listen[port | host: "127.0.0.1"]];
};

global define tcp_send_text[conn, text] {
    return[tcp.write[conn, text]];
};

global define tcp_read_varint_packet[conn] {
    var plen = [tcp.read_varint[conn | timeout_ms: 4000]];
    if[plen = null or plen <= 0] then {
        return[null];
    };
    return[tcp.read_exact[conn, plen | timeout_ms: 4000]];
};
