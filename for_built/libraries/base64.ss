// base64.ss — Base64 & URL-safe encoding/decoding helpers
define b64encode[text] {
    return[terminal.command[f"python3 -c 'import base64, sys; print(base64.b64encode(sys.argv[1].encode()).decode())' 'f(text)'" | return_output: True]];
};

define b64decode[encoded_text] {
    return[terminal.command[f"python3 -c 'import base64, sys; print(base64.b64decode(sys.argv[1].encode()).decode())' 'f(encoded_text)'" | return_output: True]];
};

define urlsafe_b64encode[text] {
    return[terminal.command[f"python3 -c 'import base64, sys; print(base64.urlsafe_b64encode(sys.argv[1].encode()).decode())' 'f(text)'" | return_output: True]];
};

define urlsafe_b64decode[encoded_text] {
    return[terminal.command[f"python3 -c 'import base64, sys; print(base64.urlsafe_b64decode(sys.argv[1].encode()).decode())' 'f(encoded_text)'" | return_output: True]];
};
