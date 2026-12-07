// codec_fast.ss — Fast JSON serialization & compact encoding (orjson style)
define encode_json[payload_str] {
    return[terminal.command[f"python3 -c 'import json, sys; print(json.dumps(sys.argv[1], separators=(\",\", \":\")))' 'f(payload_str)'" | return_output: True]];
};

define decode_json[json_str] {
    return[terminal.command[f"python3 -c 'import json, sys; print(json.loads(sys.argv[1]))' 'f(json_str)'" | return_output: True]];
};
