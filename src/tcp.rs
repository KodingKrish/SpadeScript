//! Generic persistent raw TCP sockets (`tcp.*`) and binary helpers (`bin.*`).
//! Pure Rust std (zero external crates). `bin.*` works on native and WASM.

use crate::span::SpadeError;
use crate::vm::Value;
use std::cell::RefCell;
use std::rc::Rc;

fn make_raw(bytes: Vec<u8>) -> Value { Value::Raw(Rc::new(bytes)) }
fn raw_to_vec(v: &Value) -> Option<Vec<u8>> { if let Value::Raw(b) = v { Some((**b).clone()) } else { None } }

fn make_dic(pairs: Vec<(String, Value)>) -> Value {
    Value::Dic(Rc::new(RefCell::new(pairs)))
}

fn named_int(named: &[(String, Value)], key: &str) -> Option<i64> {
    named.iter().find(|(k, _)| k == key).and_then(|(_, v)| match v {
        Value::Int(i) => Some(*i),
        Value::Float(f) => Some(*f as i64),
        Value::Str(s) => s.trim().parse::<i64>().ok(),
        _ => None,
    })
}

fn as_i64(v: &Value, ctx: &str) -> Result<i64, SpadeError> {
    match v {
        Value::Int(i) => Ok(*i),
        Value::Float(f) => Ok(*f as i64),
        Value::Str(s) => s.trim().parse::<i64>()
            .map_err(|_| SpadeError::runtime(format!("{ctx}: expected int, got '{s}'"))),
        other => Err(SpadeError::runtime(format!("{ctx}: expected int, got {}", other.to_spade_string()))),
    }
}

fn encode_varint(val: i32, out: &mut Vec<u8>) {
    let mut u = val as u32;
    loop {
        if (u & !0x7f) == 0 {
            out.push(u as u8);
            return;
        }
        out.push(((u & 0x7f) | 0x80) as u8);
        u >>= 7;
    }
}

fn decode_varint(bytes: &[u8], offset: usize) -> Result<(i32, usize), SpadeError> {
    let (mut num_read, mut result, mut pos) = (0u32, 0u32, offset);
    loop {
        if pos >= bytes.len() {
            return Err(SpadeError::runtime("bin.read_varint: unexpected end of buffer"));
        }
        let b = bytes[pos];
        pos += 1;
        result |= ((b & 0x7f) as u32) << (7 * num_read);
        num_read += 1;
        if num_read > 5 {
            return Err(SpadeError::runtime("bin.read_varint: exceeds 5 bytes"));
        }
        if (b & 0x80) == 0 {
            break;
        }
    }
    Ok((result as i32, pos))
}

fn val_to_bytes(v: &Value) -> Result<Vec<u8>, SpadeError> {
    match v {
        Value::Raw(_) => Ok(raw_to_vec(v).unwrap_or_default()),
        Value::Str(s) => Ok(s.as_bytes().to_vec()),
        other => Err(SpadeError::runtime(format!("Expected raw or str bytes, got {}", other.to_spade_string()))),
    }
}

// --- bin.* (native + WASM) ---

pub fn cmd_bin_pack_varint(_r: Option<Value>, args: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let i = as_i64(args.first().ok_or_else(|| SpadeError::runtime("bin.pack_varint[int] requires 1 arg"))?, "bin.pack_varint")? as i32;
    let mut out = Vec::with_capacity(5);
    encode_varint(i, &mut out);
    Ok(make_raw(out))
}

pub fn cmd_bin_read_varint(_r: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let bytes = val_to_bytes(args.first().ok_or_else(|| SpadeError::runtime("bin.read_varint[raw] requires 1 arg"))?)?;
    let off = named_int(&named, "offset").unwrap_or(0).max(0) as usize;
    let (val, next) = decode_varint(&bytes, off)?;
    Ok(make_dic(vec![("value".into(), Value::Int(val as i64)), ("next".into(), Value::Int(next as i64))]))
}

pub fn cmd_bin_pack_str(_r: Option<Value>, args: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let s = args.first().ok_or_else(|| SpadeError::runtime("bin.pack_str[text] requires 1 arg"))?.to_spade_string();
    let sb = s.as_bytes();
    let mut out = Vec::with_capacity(5 + sb.len());
    encode_varint(sb.len() as i32, &mut out);
    out.extend_from_slice(sb);
    Ok(make_raw(out))
}

pub fn cmd_bin_read_str(_r: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let bytes = val_to_bytes(args.first().ok_or_else(|| SpadeError::runtime("bin.read_str[raw] requires 1 arg"))?)?;
    let off = named_int(&named, "offset").unwrap_or(0).max(0) as usize;
    let (slen, start) = decode_varint(&bytes, off)?;
    if slen < 0 { return Err(SpadeError::runtime("bin.read_str: negative length")); }
    let end = start.checked_add(slen as usize).ok_or_else(|| SpadeError::runtime("bin.read_str: overflow"))?;
    if end > bytes.len() { return Err(SpadeError::runtime("bin.read_str: unexpected EOF")); }
    Ok(make_dic(vec![
        ("value".into(), Value::Str(Rc::new(String::from_utf8_lossy(&bytes[start..end]).into_owned()))),
        ("next".into(), Value::Int(end as i64)),
    ]))
}

pub fn cmd_bin_pack_u8(_r: Option<Value>, args: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let v = as_i64(args.first().ok_or_else(|| SpadeError::runtime("bin.pack_u8[int] requires 1 arg"))?, "bin.pack_u8")?;
    Ok(make_raw(vec![(v & 0xff) as u8]))
}

pub fn cmd_bin_read_u8(_r: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let bytes = val_to_bytes(args.first().ok_or_else(|| SpadeError::runtime("bin.read_u8[raw] requires 1 arg"))?)?;
    let off = named_int(&named, "offset").unwrap_or(0).max(0) as usize;
    if off >= bytes.len() { return Err(SpadeError::runtime("bin.read_u8: out of bounds")); }
    Ok(make_dic(vec![("value".into(), Value::Int(bytes[off] as i64)), ("next".into(), Value::Int((off + 1) as i64))]))
}

pub fn cmd_bin_pack_u16(_r: Option<Value>, args: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let v = as_i64(args.first().ok_or_else(|| SpadeError::runtime("bin.pack_u16[int] requires 1 arg"))?, "bin.pack_u16")?;
    Ok(make_raw((v as u16).to_be_bytes().to_vec()))
}

pub fn cmd_bin_read_u16(_r: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let bytes = val_to_bytes(args.first().ok_or_else(|| SpadeError::runtime("bin.read_u16[raw] requires 1 arg"))?)?;
    let off = named_int(&named, "offset").unwrap_or(0).max(0) as usize;
    if off + 2 > bytes.len() { return Err(SpadeError::runtime("bin.read_u16: out of bounds")); }
    let val = u16::from_be_bytes([bytes[off], bytes[off + 1]]);
    Ok(make_dic(vec![("value".into(), Value::Int(val as i64)), ("next".into(), Value::Int((off + 2) as i64))]))
}

pub fn cmd_bin_pack_i32(_r: Option<Value>, args: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let v = as_i64(args.first().ok_or_else(|| SpadeError::runtime("bin.pack_i32[int] requires 1 arg"))?, "bin.pack_i32")?;
    Ok(make_raw((v as i32).to_be_bytes().to_vec()))
}

pub fn cmd_bin_read_i32(_r: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let bytes = val_to_bytes(args.first().ok_or_else(|| SpadeError::runtime("bin.read_i32[raw] requires 1 arg"))?)?;
    let off = named_int(&named, "offset").unwrap_or(0).max(0) as usize;
    if off + 4 > bytes.len() { return Err(SpadeError::runtime("bin.read_i32: out of bounds")); }
    let val = i32::from_be_bytes([bytes[off], bytes[off + 1], bytes[off + 2], bytes[off + 3]]);
    Ok(make_dic(vec![("value".into(), Value::Int(val as i64)), ("next".into(), Value::Int((off + 4) as i64))]))
}

pub fn cmd_bin_pack_i64(_r: Option<Value>, args: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let v = as_i64(args.first().ok_or_else(|| SpadeError::runtime("bin.pack_i64[int] requires 1 arg"))?, "bin.pack_i64")?;
    Ok(make_raw(v.to_be_bytes().to_vec()))
}

pub fn cmd_bin_read_i64(_r: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let bytes = val_to_bytes(args.first().ok_or_else(|| SpadeError::runtime("bin.read_i64[raw] requires 1 arg"))?)?;
    let off = named_int(&named, "offset").unwrap_or(0).max(0) as usize;
    if off + 8 > bytes.len() { return Err(SpadeError::runtime("bin.read_i64: out of bounds")); }
    let mut arr = [0u8; 8];
    arr.copy_from_slice(&bytes[off..off + 8]);
    Ok(make_dic(vec![("value".into(), Value::Int(i64::from_be_bytes(arr))), ("next".into(), Value::Int((off + 8) as i64))]))
}

pub fn cmd_bin_concat(_r: Option<Value>, args: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let mut out = Vec::new();
    for a in &args { out.extend_from_slice(&val_to_bytes(a)?); }
    Ok(make_raw(out))
}

pub fn cmd_bin_slice(_r: Option<Value>, args: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    if args.len() < 3 { return Err(SpadeError::runtime("bin.slice[raw, start, end] requires 3 args")); }
    let bytes = val_to_bytes(&args[0])?;
    let s = (as_i64(&args[1], "bin.slice")?.max(0) as usize).min(bytes.len());
    let e = (as_i64(&args[2], "bin.slice")?.max(0) as usize).min(bytes.len()).max(s);
    Ok(make_raw(bytes[s..e].to_vec()))
}

pub fn cmd_bin_len(_r: Option<Value>, args: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    Ok(Value::Int(val_to_bytes(args.first().ok_or_else(|| SpadeError::runtime("bin.len[raw] requires 1 arg"))?)?.len() as i64))
}

pub fn cmd_bin_raw_to_str(_r: Option<Value>, args: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let bytes = val_to_bytes(args.first().ok_or_else(|| SpadeError::runtime("bin.raw_to_str[raw] requires 1 arg"))?)?;
    Ok(Value::Str(Rc::new(String::from_utf8_lossy(&bytes).into_owned())))
}

// --- tcp.* (native persistent sockets) ---

#[cfg(not(target_arch = "wasm32"))]
mod net_imp {
    use super::*;
    use std::collections::HashMap;
    use std::io::{Read, Write};
    use std::net::{TcpListener, TcpStream, ToSocketAddrs};
    use std::sync::atomic::{AtomicI64, Ordering};
    use std::sync::{Mutex, OnceLock};
    use std::thread;
    use std::time::{Duration, Instant};

    struct TcpTable {
        listeners: HashMap<i64, TcpListener>,
        conns: HashMap<i64, TcpStream>,
    }

    static TABLE: OnceLock<Mutex<TcpTable>> = OnceLock::new();
    static NEXT_ID: AtomicI64 = AtomicI64::new(1);

    fn table() -> &'static Mutex<TcpTable> {
        TABLE.get_or_init(|| Mutex::new(TcpTable { listeners: HashMap::new(), conns: HashMap::new() }))
    }

    fn named_str(named: &[(String, Value)], key: &str) -> Option<String> {
        named.iter().find(|(k, _)| k == key).map(|(_, v)| v.to_spade_string())
    }

    fn clone_conn(cid: i64, ctx: &str) -> Result<TcpStream, SpadeError> {
        let g = table().lock().map_err(|_| SpadeError::runtime("tcp table poisoned"))?;
        let c = g.conns.get(&cid).ok_or_else(|| SpadeError::runtime(format!("{ctx}: unknown conn id {cid}")))?;
        c.try_clone().map_err(|e| SpadeError::runtime(format!("{ctx}: {e}")))
    }

    pub fn cmd_tcp_listen(_r: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        let port = match args.first() {
            Some(v) => as_i64(v, "tcp.listen")?,
            None => named_int(&named, "port").unwrap_or(8000),
        }.clamp(0, u16::MAX as i64) as u16;
        let host = named_str(&named, "host").unwrap_or_else(|| "0.0.0.0".to_string());
        let l = TcpListener::bind((host.as_str(), port))
            .map_err(|e| SpadeError::runtime(format!("tcp.listen[{host}:{port}] failed: {e}")))?;
        let id = NEXT_ID.fetch_add(1, Ordering::Relaxed);
        table().lock().map_err(|_| SpadeError::runtime("tcp table poisoned"))?.listeners.insert(id, l);
        Ok(Value::Int(id))
    }

    pub fn cmd_tcp_connect(_r: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        if args.len() < 2 { return Err(SpadeError::runtime("tcp.connect[host, port | timeout_ms: 5000] requires 2 args")); }
        let host = args[0].to_spade_string();
        let port = as_i64(&args[1], "tcp.connect")?.clamp(0, u16::MAX as i64) as u16;
        let timeout_ms = named_int(&named, "timeout_ms").unwrap_or(5000).max(1) as u64;
        let addr = (host.as_str(), port).to_socket_addrs()
            .map_err(|e| SpadeError::runtime(format!("tcp.connect resolve failed: {e}")))?
            .next().ok_or_else(|| SpadeError::runtime("tcp.connect: no address found"))?;
        let s = TcpStream::connect_timeout(&addr, Duration::from_millis(timeout_ms))
            .map_err(|e| SpadeError::runtime(format!("tcp.connect[{host}:{port}] failed: {e}")))?;
        let _ = s.set_nodelay(true);
        let id = NEXT_ID.fetch_add(1, Ordering::Relaxed);
        table().lock().map_err(|_| SpadeError::runtime("tcp table poisoned"))?.conns.insert(id, s);
        Ok(Value::Int(id))
    }

    pub fn cmd_tcp_accept(_r: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        let lid = as_i64(args.first().ok_or_else(|| SpadeError::runtime("tcp.accept[listener_id] requires 1 arg"))?, "tcp.accept")?;
        let timeout_ms = named_int(&named, "timeout_ms").unwrap_or(0).max(0) as u64;
        let listener = {
            let g = table().lock().map_err(|_| SpadeError::runtime("tcp table poisoned"))?;
            let l = g.listeners.get(&lid).ok_or_else(|| SpadeError::runtime(format!("tcp.accept: unknown listener {lid}")))?;
            l.try_clone().map_err(|e| SpadeError::runtime(format!("tcp.accept: {e}")))?
        };
        let stream = if timeout_ms > 0 {
            let _ = listener.set_nonblocking(true);
            let dl = Instant::now() + Duration::from_millis(timeout_ms);
            loop {
                match listener.accept() {
                    Ok((s, _)) => break s,
                    Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                        if Instant::now() >= dl { return Ok(Value::Null); }
                        thread::sleep(Duration::from_millis(5));
                    }
                    Err(e) => return Err(SpadeError::runtime(format!("tcp.accept: {e}"))),
                }
            }
        } else {
            let _ = listener.set_nonblocking(false);
            listener.accept().map_err(|e| SpadeError::runtime(format!("tcp.accept: {e}")))?.0
        };
        let _ = stream.set_nonblocking(false);
        let _ = stream.set_nodelay(true);
        let cid = NEXT_ID.fetch_add(1, Ordering::Relaxed);
        table().lock().map_err(|_| SpadeError::runtime("tcp table poisoned"))?.conns.insert(cid, stream);
        Ok(Value::Int(cid))
    }

    pub fn cmd_tcp_read(_r: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        let cid = as_i64(args.first().ok_or_else(|| SpadeError::runtime("tcp.read[conn_id] requires 1 arg"))?, "tcp.read")?;
        let max_b = args.get(1).map(|v| as_i64(v, "tcp.read")).transpose()?.unwrap_or(4096).clamp(1, 1024 * 1024) as usize;
        let tmo = named_int(&named, "timeout_ms").unwrap_or(5000).max(0) as u64;
        let mut s = clone_conn(cid, "tcp.read")?;
        let _ = s.set_read_timeout(if tmo > 0 { Some(Duration::from_millis(tmo)) } else { None });
        let mut buf = vec![0u8; max_b];
        match s.read(&mut buf) {
            Ok(n) => { buf.truncate(n); Ok(make_raw(buf)) }
            Err(e) if matches!(e.kind(), std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut | std::io::ErrorKind::ConnectionReset | std::io::ErrorKind::UnexpectedEof) => Ok(make_raw(Vec::new())),
            Err(e) => Err(SpadeError::runtime(format!("tcp.read: {e}"))),
        }
    }

    pub fn cmd_tcp_read_exact(_r: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        if args.len() < 2 { return Err(SpadeError::runtime("tcp.read_exact[conn_id, count] requires 2 args")); }
        let cid = as_i64(&args[0], "tcp.read_exact")?;
        let cnt = as_i64(&args[1], "tcp.read_exact")?.clamp(0, 4 * 1024 * 1024) as usize;
        let tmo = named_int(&named, "timeout_ms").unwrap_or(5000).max(0) as u64;
        let mut s = clone_conn(cid, "tcp.read_exact")?;
        let _ = s.set_read_timeout(if tmo > 0 { Some(Duration::from_millis(tmo)) } else { None });
        let mut buf = vec![0u8; cnt];
        s.read_exact(&mut buf).map_err(|e| SpadeError::runtime(format!("tcp.read_exact({cnt}): {e}")))?;
        Ok(make_raw(buf))
    }

    pub fn cmd_tcp_read_varint(_r: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        let cid = as_i64(args.first().ok_or_else(|| SpadeError::runtime("tcp.read_varint[conn_id] requires 1 arg"))?, "tcp.read_varint")?;
        let tmo = named_int(&named, "timeout_ms").unwrap_or(5000).max(0) as u64;
        let mut s = clone_conn(cid, "tcp.read_varint")?;
        let _ = s.set_read_timeout(if tmo > 0 { Some(Duration::from_millis(tmo)) } else { None });
        let (mut num_read, mut result) = (0u32, 0u32);
        let mut b = [0u8; 1];
        loop {
            match s.read(&mut b) {
                Ok(0) => return if num_read == 0 { Ok(Value::Null) } else { Err(SpadeError::runtime("tcp.read_varint: EOF")) },
                Ok(_) => {}
                Err(e) if num_read == 0 && matches!(e.kind(), std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut | std::io::ErrorKind::ConnectionReset) => return Ok(Value::Null),
                Err(e) => return Err(SpadeError::runtime(format!("tcp.read_varint: {e}"))),
            }
            result |= ((b[0] & 0x7f) as u32) << (7 * num_read);
            num_read += 1;
            if num_read > 5 { return Err(SpadeError::runtime("tcp.read_varint: exceeds 5 bytes")); }
            if (b[0] & 0x80) == 0 { return Ok(Value::Int((result as i32) as i64)); }
        }
    }

    pub fn cmd_tcp_write(_r: Option<Value>, args: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        if args.len() < 2 { return Err(SpadeError::runtime("tcp.write[conn_id, raw_or_str] requires 2 args")); }
        let cid = as_i64(&args[0], "tcp.write")?;
        let bytes = val_to_bytes(&args[1])?;
        let mut s = clone_conn(cid, "tcp.write")?;
        s.write_all(&bytes).map_err(|e| SpadeError::runtime(format!("tcp.write: {e}")))?;
        let _ = s.flush();
        Ok(Value::Int(bytes.len() as i64))
    }

    pub fn cmd_tcp_peer(_r: Option<Value>, args: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        let cid = as_i64(args.first().ok_or_else(|| SpadeError::runtime("tcp.peer[conn_id] requires 1 arg"))?, "tcp.peer")?;
        let s = clone_conn(cid, "tcp.peer")?;
        Ok(Value::Str(Rc::new(s.peer_addr().map(|a| a.to_string()).unwrap_or_default())))
    }

    pub fn cmd_tcp_close(_r: Option<Value>, args: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        let id = as_i64(args.first().ok_or_else(|| SpadeError::runtime("tcp.close[id] requires 1 arg"))?, "tcp.close")?;
        let mut g = table().lock().map_err(|_| SpadeError::runtime("tcp table poisoned"))?;
        g.conns.remove(&id);
        g.listeners.remove(&id);
        Ok(Value::Null)
    }
}

#[cfg(target_arch = "wasm32")]
mod net_imp {
    use super::*;
    fn err() -> Result<Value, SpadeError> { Err(SpadeError::runtime("tcp.* requires the native runtime")) }
    pub fn cmd_tcp_listen(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_tcp_connect(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_tcp_accept(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_tcp_read(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_tcp_read_exact(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_tcp_read_varint(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_tcp_write(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_tcp_peer(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
    pub fn cmd_tcp_close(_r: Option<Value>, _a: Vec<Value>, _n: Vec<(String, Value)>) -> Result<Value, SpadeError> { err() }
}

pub use net_imp::*;
