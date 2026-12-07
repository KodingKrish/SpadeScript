// hashlib.ss — Cryptographic & fast digest helpers (md5, sha1, sha256, sha512)
define md5[text] {
    return[terminal.command[f"python3 -c 'import hashlib, sys; print(hashlib.md5(sys.argv[1].encode()).hexdigest())' 'f(text)'" | return_output: True]];
};

define sha1[text] {
    return[terminal.command[f"python3 -c 'import hashlib, sys; print(hashlib.sha1(sys.argv[1].encode()).hexdigest())' 'f(text)'" | return_output: True]];
};

define sha256[text] {
    return[terminal.command[f"python3 -c 'import hashlib, sys; print(hashlib.sha256(sys.argv[1].encode()).hexdigest())' 'f(text)'" | return_output: True]];
};

define sha512[text] {
    return[terminal.command[f"python3 -c 'import hashlib, sys; print(hashlib.sha512(sys.argv[1].encode()).hexdigest())' 'f(text)'" | return_output: True]];
};
