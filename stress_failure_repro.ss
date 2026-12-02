
                get "helper_mod";
                write[mod_global];
                write[mod_fn[21]];

                file[m:"w" | p:"out.txt"];
                file[m:"w" | p:"out.txt" | w:"alpha"];
                file[m:"a" | p:"out.txt" | w:"_beta"];
                write[file[mode;"read" | path:"out.txt" | raw:False]];
                var raw_bytes = [file[m:"r" | p:"out.txt" | raw:True]];
                write[len[raw_bytes]];
            