//! Pure-Rust built-in HTTP web server for SpadeScript (no Python required).
//! Supports two modes:
//!   1. PHP/SSR mode: `server.start`, `server.next`, `server.html`, `server.redirect`, `server.json`
//!   2. WASM JS-replacement mode: auto-serves `/__spade/spadescript.{wasm,js}` + `server.app`

use crate::span::SpadeError;
use crate::vm::Value;
#[cfg(not(target_arch = "wasm32"))]
use std::rc::Rc;

#[cfg(not(target_arch = "wasm32"))]
fn make_dic(pairs: Vec<(String, Value)>) -> Value {
    Value::Dic(Rc::new(std::cell::RefCell::new(pairs)))
}
#[cfg(not(target_arch = "wasm32"))]
fn dic_get_field(v: &Value, key: &str) -> Option<Value> {
    if let Value::Dic(d) = v {
        d.borrow().iter().find(|(k, _)| k == key).map(|(_, val)| val.clone())
    } else { None }
}

#[cfg(not(target_arch = "wasm32"))]
fn as_u16(v: &Value, default: u16) -> u16 {
    match v {
        Value::Int(i) => (*i).clamp(0, u16::MAX as i64) as u16,
        Value::Float(f) => (*f).clamp(0.0, u16::MAX as f64) as u16,
        Value::Str(s) => s.trim().parse::<u16>().unwrap_or(default),
        _ => default,
    }
}

#[cfg(not(target_arch = "wasm32"))]
fn named_str(named: &[(String, Value)], key: &str) -> Option<String> {
    named.iter().find(|(k, _)| k == key).map(|(_, v)| v.to_spade_string())
}

#[cfg(not(target_arch = "wasm32"))]
fn named_u16(named: &[(String, Value)], key: &str, default: u16) -> u16 {
    named.iter().find(|(k, _)| k == key).map(|(_, v)| as_u16(v, default)).unwrap_or(default)
}

#[cfg(not(target_arch = "wasm32"))]
mod imp {
    use super::*;
    use std::fs;
    use std::io::{Read, Write};
    use std::net::{TcpListener, TcpStream};
    use std::path::{Path, PathBuf};
    use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
    use std::sync::{Arc, Mutex, OnceLock, mpsc};
    use std::thread;
    use std::time::Duration;

    const MAX_HEADER_BYTES: usize = 64 * 1024;
    const MAX_BODY_BYTES: usize = 16 * 1024 * 1024;

    struct HttpResponse {
        status: u16,
        content_type: String,
        extra_headers: Vec<(String, String)>,
        body: Vec<u8>,
    }

    struct PendingReq {
        id: u64,
        method: String,
        path: String,
        raw_path: String,
        query: Vec<(String, String)>,
        form: Vec<(String, String)>,
        headers: Vec<(String, String)>,
        body: String,
        reply_tx: mpsc::Sender<HttpResponse>,
    }

    struct ServerState {
        stop: Arc<AtomicBool>,
        _port: u16,
        req_rx: Arc<Mutex<mpsc::Receiver<PendingReq>>>,
        replies: Arc<Mutex<std::collections::HashMap<u64, mpsc::Sender<HttpResponse>>>>,
    }

    static SERVER: OnceLock<Mutex<Option<ServerState>>> = OnceLock::new();
    static NEXT_REQ_ID: AtomicU64 = AtomicU64::new(1);

    fn server_slot() -> &'static Mutex<Option<ServerState>> {
        SERVER.get_or_init(|| Mutex::new(None))
    }

    fn status_text(code: u16) -> &'static str {
        match code {
            200 => "OK",
            201 => "Created",
            204 => "No Content",
            301 => "Moved Permanently",
            302 => "Found",
            303 => "See Other",
            307 => "Temporary Redirect",
            400 => "Bad Request",
            401 => "Unauthorized",
            403 => "Forbidden",
            404 => "Not Found",
            405 => "Method Not Allowed",
            500 => "Internal Server Error",
            504 => "Gateway Timeout",
            _ => "OK",
        }
    }

    fn mime_for_path(path: &Path) -> &'static str {
        match path.extension().and_then(|e| e.to_str()).map(|s| s.to_ascii_lowercase()).as_deref() {
            Some("html") | Some("htm") => "text/html; charset=utf-8",
            Some("css") => "text/css; charset=utf-8",
            Some("js") | Some("mjs") => "application/javascript; charset=utf-8",
            Some("wasm") => "application/wasm",
            Some("json") => "application/json; charset=utf-8",
            Some("svg") => "image/svg+xml",
            Some("png") => "image/png",
            Some("jpg") | Some("jpeg") => "image/jpeg",
            Some("gif") => "image/gif",
            Some("ico") => "image/x-icon",
            Some("txt") | Some("ss") => "text/plain; charset=utf-8",
            _ => "application/octet-stream",
        }
    }

    fn url_decode(input: &str) -> String {
        let bytes = input.as_bytes();
        let mut out = Vec::with_capacity(bytes.len());
        let mut i = 0;
        while i < bytes.len() {
            match bytes[i] {
                b'+' => {
                    out.push(b' ');
                    i += 1;
                }
                b'%' if i + 2 < bytes.len() => {
                    let h1 = (bytes[i + 1] as char).to_digit(16);
                    let h2 = (bytes[i + 2] as char).to_digit(16);
                    if let (Some(a), Some(b)) = (h1, h2) {
                        out.push(((a << 4) | b) as u8);
                        i += 3;
                    } else {
                        out.push(bytes[i]);
                        i += 1;
                    }
                }
                b => {
                    out.push(b);
                    i += 1;
                }
            }
        }
        String::from_utf8_lossy(&out).into_owned()
    }

    fn parse_kv_pairs(raw: &str) -> Vec<(String, String)> {
        if raw.trim().is_empty() {
            return Vec::new();
        }
        let mut out = Vec::new();
        for part in raw.split('&') {
            if part.is_empty() {
                continue;
            }
            if let Some((k, v)) = part.split_once('=') {
                out.push((url_decode(k), url_decode(v)));
            } else {
                out.push((url_decode(part), String::new()));
            }
        }
        out
    }

    fn find_header_end(buf: &[u8]) -> Option<usize> {
        buf.windows(4).position(|w| w == b"\r\n\r\n")
    }

    fn write_http_response(stream: &mut TcpStream, resp: &HttpResponse) {
        let mut head = format!(
            "HTTP/1.1 {} {}\r\nContent-Length: {}\r\nConnection: close\r\n",
            resp.status,
            status_text(resp.status),
            resp.body.len()
        );
        if !resp.content_type.is_empty() {
            head.push_str(&format!("Content-Type: {}\r\n", resp.content_type));
        }
        for (k, v) in &resp.extra_headers {
            head.push_str(&format!("{k}: {v}\r\n"));
        }
        head.push_str("\r\n");
        let _ = stream.write_all(head.as_bytes());
        if !resp.body.is_empty() {
            let _ = stream.write_all(&resp.body);
        }
        let _ = stream.flush();
    }

    fn detect_wasm_dir(explicit: Option<String>) -> Option<PathBuf> {
        if let Some(dir) = explicit {
            let p = PathBuf::from(dir);
            if p.is_dir() {
                return Some(p);
            }
        }
        let mut candidates = vec![PathBuf::from("web"), PathBuf::from("../web")];
        if let Ok(exe) = std::env::current_exe()
            && let Some(dir) = exe.parent()
        {
            candidates.push(dir.join("web"));
            candidates.push(dir.join("deps").join("web"));
            if let Some(parent) = dir.parent() {
                candidates.push(parent.join("web"));
            }
        }
        candidates.into_iter().find(|p| p.join("spadescript.wasm").is_file() || p.join("spadescript.js").is_file())
    }

    fn try_serve_builtin(path: &str, wasm_dir: Option<&Path>) -> Option<HttpResponse> {
        if path == "/favicon.ico" {
            return Some(HttpResponse {
                status: 204,
                content_type: String::new(),
                extra_headers: Vec::new(),
                body: Vec::new(),
            });
        }
        let fname = match path {
            "/__spade/spadescript.wasm" => "spadescript.wasm",
            "/__spade/spadescript.js" => "spadescript.js",
            _ => return None,
        };
        if let Some(dir) = wasm_dir {
            let target = dir.join(fname);
            if let Ok(bytes) = fs::read(&target) {
                return Some(HttpResponse {
                    status: 200,
                    content_type: mime_for_path(&target).to_string(),
                    extra_headers: vec![("Cache-Control".into(), "no-store".into())],
                    body: bytes,
                });
            }
        }
        Some(HttpResponse {
            status: 404,
            content_type: "text/plain; charset=utf-8".into(),
            extra_headers: Vec::new(),
            body: format!("SpadeScript WASM asset '{fname}' not found (put web/{fname} next to server).").into_bytes(),
        })
    }

    fn handle_conn(mut stream: TcpStream, req_tx: mpsc::Sender<PendingReq>, wasm_dir: Option<PathBuf>) {
        let _ = stream.set_read_timeout(Some(Duration::from_secs(10)));
        let _ = stream.set_write_timeout(Some(Duration::from_secs(10)));

        let mut buf = Vec::with_capacity(4096);
        let mut chunk = [0u8; 4096];
        let header_end = loop {
            match stream.read(&mut chunk) {
                Ok(0) => return,
                Ok(n) => {
                    buf.extend_from_slice(&chunk[..n]);
                    if let Some(pos) = find_header_end(&buf) {
                        break pos;
                    }
                    if buf.len() > MAX_HEADER_BYTES {
                        write_http_response(&mut stream, &HttpResponse {
                            status: 400,
                            content_type: "text/plain; charset=utf-8".into(),
                            extra_headers: Vec::new(),
                            body: b"Request headers too large".to_vec(),
                        });
                        return;
                    }
                }
                Err(_) => return,
            }
        };

        let header_text = String::from_utf8_lossy(&buf[..header_end]).into_owned();
        let mut lines = header_text.split("\r\n");
        let Some(req_line) = lines.next() else { return; };
        let mut parts = req_line.split_whitespace();
        let method = parts.next().unwrap_or("GET").to_ascii_uppercase();
        let raw_target = parts.next().unwrap_or("/").to_string();

        let mut headers = Vec::new();
        let mut content_len: usize = 0;
        let mut content_type = String::new();
        let mut expect_continue = false;
        for ln in lines {
            if let Some((k, v)) = ln.split_once(':') {
                let kl = k.trim().to_ascii_lowercase();
                let vt = v.trim().to_string();
                if kl == "content-length" {
                    content_len = vt.parse::<usize>().unwrap_or(0).min(MAX_BODY_BYTES);
                } else if kl == "content-type" {
                    content_type = vt.to_ascii_lowercase();
                } else if kl == "expect" && vt.eq_ignore_ascii_case("100-continue") {
                    expect_continue = true;
                }
                headers.push((kl, vt));
            }
        }

        let (raw_path_part, query_part) = match raw_target.split_once('?') {
            Some((p, q)) => (p, q),
            None => (raw_target.as_str(), ""),
        };
        let path = url_decode(raw_path_part);

        if let Some(resp) = try_serve_builtin(&path, wasm_dir.as_deref()) {
            write_http_response(&mut stream, &resp);
            return;
        }

        let body_start = header_end + 4;
        if expect_continue && buf.len() - body_start < content_len {
            let _ = stream.write_all(b"HTTP/1.1 100 Continue\r\n\r\n");
        }
        let mut body_bytes = buf[body_start..].to_vec();
        while body_bytes.len() < content_len {
            match stream.read(&mut chunk) {
                Ok(0) => break,
                Ok(n) => {
                    let take = n.min(content_len - body_bytes.len());
                    body_bytes.extend_from_slice(&chunk[..take]);
                }
                Err(_) => break,
            }
        }
        if body_bytes.len() > content_len {
            body_bytes.truncate(content_len);
        }

        let body = String::from_utf8_lossy(&body_bytes).into_owned();
        let query = parse_kv_pairs(query_part);
        let form = if content_type.contains("application/x-www-form-urlencoded") {
            parse_kv_pairs(&body)
        } else {
            Vec::new()
        };

        let (reply_tx, reply_rx) = mpsc::channel();
        let id = NEXT_REQ_ID.fetch_add(1, Ordering::Relaxed);
        let pending = PendingReq {
            id,
            method,
            path,
            raw_path: raw_target,
            query,
            form,
            headers,
            body,
            reply_tx,
        };

        if req_tx.send(pending).is_err() {
            return;
        }

        let resp = match reply_rx.recv_timeout(Duration::from_secs(30)) {
            Ok(r) => r,
            Err(_) => HttpResponse {
                status: 504,
                content_type: "text/plain; charset=utf-8".into(),
                extra_headers: Vec::new(),
                body: b"SpadeScript handler timed out waiting for reply".to_vec(),
            },
        };
        write_http_response(&mut stream, &resp);
    }

    fn stop_existing() {
        if let Ok(mut guard) = server_slot().lock()
            && let Some(st) = guard.take()
        {
            st.stop.store(true, Ordering::SeqCst);
        }
    }

    fn req_id_from_val(v: &Value) -> Result<u64, SpadeError> {
        match v {
            Value::Int(i) if *i > 0 => Ok(*i as u64),
            Value::Dic(_) => dic_get_field(v, "id")
                .and_then(|idv| match idv {
                    Value::Int(i) if i > 0 => Some(i as u64),
                    _ => None,
                })
                .ok_or_else(|| SpadeError::runtime("server reply: request dic is missing valid 'id'")),
            _ => Err(SpadeError::runtime("server reply: first argument must be the request dic from server.next[]")),
        }
    }

    fn send_reply(req_val: &Value, resp: HttpResponse) -> Result<(), SpadeError> {
        let id = req_id_from_val(req_val)?;
        let replies = {
            let guard = server_slot().lock().map_err(|_| SpadeError::runtime("server mutex poisoned"))?;
            let Some(st) = guard.as_ref() else {
                return Err(SpadeError::runtime("server is not running"));
            };
            Arc::clone(&st.replies)
        };
        let tx = {
            let mut rmap = replies.lock().map_err(|_| SpadeError::runtime("replies mutex poisoned"))?;
            rmap.remove(&id)
        };
        if let Some(sender) = tx {
            let _ = sender.send(resp);
            Ok(())
        } else {
            Err(SpadeError::runtime(format!("server reply: unknown or already answered request id {id}")))
        }
    }

    fn html_escape(s: &str) -> String {
        s.replace('&', "&amp;")
            .replace('<', "&lt;")
            .replace('>', "&gt;")
            .replace('"', "&quot;")
    }

    pub fn cmd_server_start(_rec: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        stop_existing();
        let port = args.first().map(|v| as_u16(v, 8080)).unwrap_or_else(|| named_u16(&named, "port", 8080));
        let host = named_str(&named, "host").unwrap_or_else(|| "127.0.0.1".to_string());
        let wasm_dir = detect_wasm_dir(named_str(&named, "wasm_dir"));

        let listener = TcpListener::bind((host.as_str(), port))
            .map_err(|e| SpadeError::runtime(format!("server.start[{host}:{port}] failed: {e}")))?;
        let actual_port = listener.local_addr().map(|a| a.port()).unwrap_or(port);
        let _ = listener.set_nonblocking(true);

        let stop = Arc::new(AtomicBool::new(false));
        let stop_bg = Arc::clone(&stop);
        let (req_tx, req_rx) = mpsc::channel::<PendingReq>();
        let replies = Arc::new(Mutex::new(std::collections::HashMap::new()));

        thread::spawn(move || {
            while !stop_bg.load(Ordering::SeqCst) {
                match listener.accept() {
                    Ok((stream, _)) => {
                        let _ = stream.set_nonblocking(false);
                        let tx = req_tx.clone();
                        let wd = wasm_dir.clone();
                        thread::spawn(move || handle_conn(stream, tx, wd));
                    }
                    Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                        thread::sleep(Duration::from_millis(8));
                    }
                    Err(_) => {
                        thread::sleep(Duration::from_millis(15));
                    }
                }
            }
        });

        let mut guard = server_slot().lock().map_err(|_| SpadeError::runtime("server mutex poisoned"))?;
        *guard = Some(ServerState {
            stop,
            _port: actual_port,
            req_rx: Arc::new(Mutex::new(req_rx)),
            replies,
        });
        Ok(Value::Int(actual_port as i64))
    }

    pub fn cmd_server_next(_rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        let (stop, req_rx, replies) = {
            let guard = server_slot().lock().map_err(|_| SpadeError::runtime("server mutex poisoned"))?;
            let Some(st) = guard.as_ref() else {
                return Err(SpadeError::runtime("server.next[]: call server.start[port] first"));
            };
            (Arc::clone(&st.stop), Arc::clone(&st.req_rx), Arc::clone(&st.replies))
        };

        let rx = req_rx.lock().map_err(|_| SpadeError::runtime("req_rx mutex poisoned"))?;
        let pending = loop {
            if stop.load(Ordering::SeqCst) {
                return Ok(Value::Null);
            }
            match rx.recv_timeout(Duration::from_millis(150)) {
                Ok(p) => break p,
                Err(mpsc::RecvTimeoutError::Timeout) => continue,
                Err(mpsc::RecvTimeoutError::Disconnected) => return Ok(Value::Null),
            }
        };
        drop(rx);

        {
            let mut rmap = replies.lock().map_err(|_| SpadeError::runtime("replies mutex poisoned"))?;
            rmap.insert(pending.id, pending.reply_tx);
        }

        let query_dic = make_dic(pending.query.into_iter().map(|(k, v)| (k, Value::Str(Rc::new(v)))).collect());
        let form_dic = make_dic(pending.form.into_iter().map(|(k, v)| (k, Value::Str(Rc::new(v)))).collect());
        let headers_dic = make_dic(pending.headers.into_iter().map(|(k, v)| (k, Value::Str(Rc::new(v)))).collect());

        Ok(make_dic(vec![
            ("id".to_string(), Value::Int(pending.id as i64)),
            ("method".to_string(), Value::Str(Rc::new(pending.method))),
            ("path".to_string(), Value::Str(Rc::new(pending.path))),
            ("raw_path".to_string(), Value::Str(Rc::new(pending.raw_path))),
            ("query".to_string(), query_dic),
            ("form".to_string(), form_dic),
            ("headers".to_string(), headers_dic),
            ("body".to_string(), Value::Str(Rc::new(pending.body))),
        ]))
    }

    pub fn cmd_server_html(_rec: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        if args.len() < 2 {
            return Err(SpadeError::runtime("server.html[req, html] requires 2 arguments"));
        }
        let status = named_u16(&named, "status", 200);
        let body = args[1].to_spade_string();
        let html = body;
        send_reply(&args[0], HttpResponse {
            status,
            content_type: "text/html; charset=utf-8".into(),
            extra_headers: vec![("Cache-Control".into(), "no-store".into())],
            body: html.into_bytes(),
        })?;
        Ok(Value::Null)
    }



    pub fn cmd_server_text(_rec: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        if args.len() < 2 {
            return Err(SpadeError::runtime("server.text[req, text] requires 2 arguments"));
        }
        let status = named_u16(&named, "status", 200);
        send_reply(&args[0], HttpResponse {
            status,
            content_type: "text/plain; charset=utf-8".into(),
            extra_headers: Vec::new(),
            body: args[1].to_spade_string().into_bytes(),
        })?;
        Ok(Value::Null)
    }

    pub fn cmd_server_json(_rec: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        if args.len() < 2 {
            return Err(SpadeError::runtime("server.json[req, value] requires 2 arguments"));
        }
        let status = named_u16(&named, "status", 200);
        let json_val = crate::dom::cmd_json_stringify(None, vec![args[1].clone()], Vec::new())?;
        send_reply(&args[0], HttpResponse {
            status,
            content_type: "application/json; charset=utf-8".into(),
            extra_headers: vec![("Cache-Control".into(), "no-store".into())],
            body: json_val.to_spade_string().into_bytes(),
        })?;
        Ok(Value::Null)
    }

    pub fn cmd_server_redirect(_rec: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        if args.len() < 2 {
            return Err(SpadeError::runtime("server.redirect[req, location] requires 2 arguments"));
        }
        let status = named_u16(&named, "status", 303);
        let loc = args[1].to_spade_string();
        send_reply(&args[0], HttpResponse {
            status,
            content_type: "text/plain; charset=utf-8".into(),
            extra_headers: vec![("Location".into(), loc)],
            body: Vec::new(),
        })?;
        Ok(Value::Null)
    }

    pub fn cmd_server_send(_rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        if args.len() < 4 {
            return Err(SpadeError::runtime("server.send[req, status, content_type, body] requires 4 arguments"));
        }
        let status = as_u16(&args[1], 200);
        let ctype = args[2].to_spade_string();
        let body = args[3].to_spade_string();
        send_reply(&args[0], HttpResponse {
            status,
            content_type: ctype,
            extra_headers: Vec::new(),
            body: body.into_bytes(),
        })?;
        Ok(Value::Null)
    }

    pub fn cmd_server_send_file(_rec: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        if args.len() < 2 {
            return Err(SpadeError::runtime("server.send_file[req, path] requires 2 arguments"));
        }
        let file_path = PathBuf::from(args[1].to_spade_string());
        match fs::read(&file_path) {
            Ok(bytes) => {
                let status = named_u16(&named, "status", 200);
                let ctype = named_str(&named, "content_type").unwrap_or_else(|| mime_for_path(&file_path).to_string());
                send_reply(&args[0], HttpResponse {
                    status,
                    content_type: ctype,
                    extra_headers: Vec::new(),
                    body: bytes,
                })?;
            }
            Err(e) => {
                send_reply(&args[0], HttpResponse {
                    status: 404,
                    content_type: "text/plain; charset=utf-8".into(),
                    extra_headers: Vec::new(),
                    body: format!("File not found: {e}").into_bytes(),
                })?;
            }
        }
        Ok(Value::Null)
    }

    pub fn cmd_server_app(_rec: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        if args.len() < 3 {
            return Err(SpadeError::runtime("server.app[req, title, client_spadescript_code] requires 3 arguments"));
        }
        let status = named_u16(&named, "status", 200);
        let title = html_escape(&args[1].to_spade_string());
        let client_code = args[2].to_spade_string();
        if client_code.to_ascii_lowercase().contains("</script") {
            return Err(SpadeError::runtime("server.app: client SpadeScript code must not contain literal '</script'"));
        }
        let mount_id = html_escape(&named_str(&named, "mount_id").unwrap_or_else(|| "app".into()));
        let extra_css = named_str(&named, "css").unwrap_or_default();
        let page = format!(
            "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"UTF-8\" />\n\
             <meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\" />\n\
             <title>{title}</title>\n<style>{extra_css}</style>\n</head>\n<body>\n\
             <div id=\"{mount_id}\">Loading SpadeScript WASM...</div>\n\
             <script src=\"/__spade/spadescript.js\"></script>\n\
             <script type=\"text/spadescript\" data-mode=\"app\" data-autoboot=\"1\">\n{client_code}\n</script>\n\
             </body>\n</html>"
        );
        send_reply(&args[0], HttpResponse {
            status,
            content_type: "text/html; charset=utf-8".into(),
            extra_headers: vec![("Cache-Control".into(), "no-store".into())],
            body: page.into_bytes(),
        })?;
        Ok(Value::Null)
    }

    pub fn cmd_server_stop(_rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        stop_existing();
        Ok(Value::Null)
    }
}

#[cfg(target_arch = "wasm32")]
mod imp {
    use super::*;
    fn err() -> Result<Value, SpadeError> {
        Err(SpadeError::runtime("server.* commands are only available on the native CLI/server runtime"))
    }
    pub fn cmd_server_start(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_server_next(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_server_html(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_server_text(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_server_json(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_server_redirect(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_server_send(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_server_send_file(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_server_app(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_server_stop(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
}

pub use imp::*;
